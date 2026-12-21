"""Replay every sub-second length and the app's full range of ASR windows on Metal."""

from __future__ import annotations
import argparse
import hashlib
from pathlib import Path
import time
import numpy as np


def widths():
    return [*range(1, 101), *(n * 100 + i for n in range(1, 12) for i in range(1, 100, 8)), 1200]


def run(args):
    from asr_original import short_input
    import mlx.core as mx
    import psutil
    import soundfile as sf
    import soxr
    from companion.audio.qwen_asr_gguf.inference.encoder import FastWhisperMel
    from streamvox.backends.apple.qwen_asr import AppleQwenEncoder, valid_frames
    from tools.apple_eval.generate import digest, write
    from tools.apple_eval.report import stats

    if not mx.metal.is_available() or args.passes < 2:
        raise ValueError("Use Metal and at least two passes")
    paths = [args.model / f"asr_{key}.mlx.json" for key in ("front", "back")]
    process = psutil.Process()
    source, rate = sf.read(args.speech, dtype="float32", always_2d=True)
    data = soxr.resample(source.mean(axis=1), rate, 16000)
    wave = np.resize(data, 192000)
    x = FastWhisperMel()(wave, dtype=np.float16)
    model = AppleQwenEncoder(*map(str, paths))
    if not model.fused:
        raise RuntimeError("Use the native encoder")
    passes = []
    lookup = {}
    errors = []
    try:
        for i in range(args.passes):
            elapsed = []
            order = widths()
            if i:
                np.random.default_rng(i).shuffle(order)
            for n in order:
                mel = np.ascontiguousarray(x[:, :n])
                start = time.perf_counter()
                y = model.encode(mel)
                elapsed.append(1000 * (time.perf_counter() - start))
                if len(y) != valid_frames(n) or not np.isfinite(y).all():
                    raise ValueError("Invalid feature length or value")
                sha = hashlib.sha256(y.tobytes()).hexdigest()
                if not i:
                    lookup[n] = sha
                    if n < 100:
                        z = short_input(model, mel)
                        errors.append(float(np.linalg.norm(y.astype("f") - z) / np.linalg.norm(z.astype("f"))))
                elif lookup[n] != sha:
                    raise ValueError(f"Order-sensitive features at {n}")
            mx.synchronize()
            passes.append(
                dict(
                    elapsed_ms=stats(elapsed),
                    active=mx.get_active_memory(),
                    cache=mx.get_cache_memory(),
                    rss=process.memory_info().rss,
                )
            )
            print(i, passes[-1], flush=True)
    finally:
        model.close()
    write(
        args.out,
        dict(
            components=[digest(f) for f in paths],
            input=digest(args.speech),
            permutations=passes,
            short_vs_eager=stats(errors),
            peak=mx.get_peak_memory(),
            unique_lengths=len(lookup),
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("model", "speech", "out"):
        p.add_argument("--" + name, required=True, type=Path)
    p.add_argument("--passes", type=int, default=4)
    run(p.parse_args())
