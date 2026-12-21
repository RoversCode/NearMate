"""Alternate two frontend implementations against a shared Metal decoder and identical audio."""

from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import time

import numpy as np


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def valid_tail(chunk, real_samples):
    """Drop only verified padding from the final window. Preserve recorded silence."""
    if not 0 < real_samples <= len(chunk) or np.any(chunk[real_samples:]):
        raise ValueError("Incorrect ASR window length or nonzero tail")
    return chunk[: max(160, real_samples)]


class TimedEncoder:
    def __init__(self, model, *, runtime=False):
        if runtime and getattr(model, "accepts_partial_window", False) is not True:
            raise ValueError("Need the native MLX checkpoint for the production trial")
        self.accepts_partial_window = runtime
        self.model = model
        self.seconds = 0
        self.remaining = None

    def encode(self, *args, **kwargs):
        t = time.perf_counter()
        if self.remaining is not None:
            audio = args[0]
            used = min(self.remaining, len(audio))
            args = (valid_tail(audio, used), *args[1:])
            self.remaining -= used
        data = self.model.encode(*args, **kwargs)
        self.seconds += time.perf_counter() - t
        return data


def run(args):
    from companion.core.native_runtime_env import configure_native_runtime_environment

    configure_native_runtime_environment()
    from companion.audio.bootstrap.qwen_asr_engine_adapter import (
        build_qwen_asr_config_from_model_dir,
        create_qwen_asr_engine,
        to_engine_config,
    )
    from companion.audio.qwen_asr_gguf.inference.encoder import QwenAudioEncoder

    inputs = []
    for root in args.speech:
        for path in sorted(root.glob("*.wav")):
            ref = json.loads(path.with_suffix(".json").read_bytes())
            if ref["sha256"] != sha256(path):
                raise ValueError("Edited speech control")
            inputs.append((path, ref))
    np.random.default_rng(20261220).shuffle(inputs)
    if args.limit:
        inputs = inputs[: args.limit]
    if args.valid_tail or args.runtime:
        from companion.audio.qwen_asr_gguf.inference.audio import load_audio

        if args.greedy:
            raise ValueError("Do not vary the encoder input and greedy backend simultaneously")
        if args.valid_tail:
            args.original = args.native
    if args.greedy:
        # One model, two independent decoder contexts, identical native Mel features.
        args.original = args.native
    configs = []
    for path in (args.original, args.native):
        cfg = build_qwen_asr_config_from_model_dir(path)
        configs.append(
            replace(cfg, engine=replace(cfg.engine, onnx_provider="mlx", llm_backend="metal", verbose=False))
        )
    old, new = map(to_engine_config, configs)
    gguf = sha256(args.original / old.llm_fn)
    if gguf != sha256(args.native / new.llm_fn):
        raise ValueError("Two different language model weights")
    engine = create_qwen_asr_engine(configs[0])
    if engine.model.actual_backend != "metal":
        raise RuntimeError("Metal decoder required")
    second = QwenAudioEncoder(
        frontend_path=str(args.native / new.encoder_frontend_fn),
        backend_path=str(args.native / new.encoder_backend_fn),
        onnx_provider="mlx",
    )
    original = engine.encoder
    models = [TimedEncoder(original), TimedEncoder(second, runtime=args.runtime)]
    records = []
    base_context = engine.ctx
    if args.greedy:
        from companion.audio.qwen_asr_gguf.inference import llama
        import ctypes

        if engine.hotword_radar is not None:
            raise ValueError("Hotword ranking reads the full distribution")
        gpu_context = engine._make_context(engine._ctx_capacity)
        greedy = llama.LlamaSampler()
        bind = llama.llama.llama_set_sampler
        bind.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_void_p]
        bind.restype = ctypes.c_bool
        sampled = llama.llama.llama_get_sampled_token_ith
        sampled.argtypes = [ctypes.c_void_p, ctypes.c_int32]
        sampled.restype = ctypes.c_int32
        if not bind(gpu_context.ptr, 0, greedy.ptr):
            raise RuntimeError("Metal sampler unsupported by this llama.cpp library")
    decode = engine._decode
    chunks = []

    def track(*args, **kwargs):
        r = decode(*args, **kwargs)
        chunks.append(r)
        return r

    engine._decode = track
    try:
        for j, (file, meta) in enumerate(inputs[:1] + inputs):
            trial = dict(file=file.stem, sha256=meta["sha256"], speaker=meta["role"], seconds=meta["audio_s"])
            audio = load_audio(str(file)) if args.valid_tail or args.runtime else None
            for i in (j % 2, 1 - j % 2):
                chunks.clear()
                if args.greedy:
                    engine.ctx = gpu_context if i else base_context
                model = models[i]
                engine.encoder = model
                model.seconds = 0
                start = time.perf_counter()
                if audio is not None:
                    model.remaining = len(audio) if args.valid_tail and i else None
                    result = engine.asr(
                        audio,
                        context="",
                        language=args.language,
                        chunk_size_sec=engine.config.chunk_size,
                        memory_chunks=engine.config.memory_num,
                    )
                    if args.valid_tail and i and model.remaining != 0:
                        raise RuntimeError("Samples lost during ASR")
                else:
                    result = engine.transcribe(str(file), language=args.language)
                wall = time.perf_counter() - start
                if args.greedy and i and (engine.ctx is not gpu_context or sampled(gpu_context.ptr, -1) < 0):
                    raise RuntimeError("Backend sampling did not run or a different context was allocated")
                trial[("original", "native")[i]] = dict(
                    first=i == j % 2,
                    text=result.text.strip(),
                    elapsed_ms=wall * 1e3,
                    encode_ms=model.seconds * 1e3,
                    prefill_ms=sum(c.t_prefill for c in chunks) * 1e3,
                    decode_ms=sum(c.t_generate for c in chunks) * 1e3,
                    tokens=sum(c.n_generate for c in chunks),
                    rtf=wall / meta["audio_s"],
                )
            if not j:
                continue
            records.append(trial)
            if j % 12 == 0:
                print(
                    "paired",
                    j,
                    len(inputs),
                    sum(r["original"]["text"] == r["native"]["text"] for r in records),
                    flush=True,
                )
    finally:
        engine.encoder = original
        engine.ctx = base_context
        if args.greedy:
            bind(gpu_context.ptr, 0, None)
            del gpu_context
            greedy.free()
        second.shutdown()
        engine.shutdown()
    out = dict(
        gguf=gguf,
        backend_sampling=args.greedy,
        valid_tail=args.valid_tail,
        runtime=args.runtime,
        language=args.language,
        rows=records,
    )
    for k in ("elapsed_ms", "encode_ms", "prefill_ms", "decode_ms", "rtf"):
        x = np.array([[r[s][k] for s in ("original", "native")] for r in records])
        out[k] = dict(
            medians=np.median(x, axis=0).tolist(),
            p95=np.percentile(x, 95, axis=0).tolist(),
            mean_delta=float(np.diff(x, axis=1).mean()),
            median_delta=float(np.median(x[:, 1] - x[:, 0])),
        )
        print(k, out[k], flush=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "native", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--speech", type=Path, nargs="+", required=True)
    p.add_argument("--limit", type=int)
    p.add_argument("--language", choices=("Chinese", "English"))
    modes = p.add_mutually_exclusive_group()
    modes.add_argument(
        "--runtime", action="store_true", help="Compare old universal window to the actual native app framing"
    )
    modes.add_argument(
        "--valid-tail", action="store_true", help="Keep real waveform lengths on the native arm only"
    )
    modes.add_argument(
        "--greedy", action="store_true", help="Compare backend greedy and host greedy on identical weights"
    )
    run(p.parse_args())


if __name__ == "__main__":
    main()
