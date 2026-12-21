"""Replay measured recognition inputs on the shipped Apple path.

Each complete transcript is available at the end of engine.asr(). The
latency is for one recognition call, excluding file reads and microphone
capture. Keep the waveforms and original traces on the evaluation machine.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import time

import numpy as np


def schedule(inputs, repeat):
    if not inputs or not 0 <= repeat <= len(inputs) or len({v["key"] for v in inputs}) != len(inputs):
        raise ValueError("Need unique recordings and a valid repeat count")
    rows = [inputs[i] for i in np.random.default_rng(32504).permutation(len(inputs))]
    return rows[:1] + rows + rows[:repeat]


def probe(before, after):
    if [x["key"] for x in before] != [x["key"] for x in after]:
        raise ValueError("Mismatched repeated recordings")
    same = sum(x["output"] == y["output"] for x, y in zip(before, after, strict=True))
    return dict(n=len(before), matched=same, changed=len(before) - same)


def annotate(calls, records, count):
    """Label the service trace, identifying any difference from the paired replay."""
    trace = []
    for i, (call, row) in enumerate(zip(calls, records, strict=True)):
        if call["key"] != row["key"]:
            raise ValueError("Service trace has an unexpected recording")
        part = "cold" if i == 0 else "hot" if i <= count else "repeat"
        trace.append(dict(row, part=part, match=row["output"] == call["output"]))
    return trace


def signature(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def stimuli(file, folder):
    from tools.apple_eval.generate import digest
    from tools.apple_eval.asr_review import review_panel

    panel, files = review_panel(file, folder)
    language = json.loads(file.read_bytes())["language"]
    for r in panel["rows"]:
        key = Path(r["audio"]).stem
        yield dict(
            key=key,
            source=files[key],
            audio_s=r["seconds"],
            corpus=folder.name,
            language=language,
            output=signature(r["texts"][1]),
        )
    if panel["trace"] != digest(file):
        raise ValueError("Trace changed")


def measure(rows):
    from tools.apple_eval.report import stats

    if not rows:
        return None
    seconds = sum(v["audio_s"] for v in rows)
    total = sum(v["elapsed_s"] for v in rows)
    return dict(
        n=len(rows),
        audio_s=seconds,
        measured_s=total,
        weighted_rtf=total / seconds,
        latency_ms=stats([1000 * r["elapsed_s"] for r in rows]),
        rtf=stats([r["elapsed_s"] / r["audio_s"] for r in rows]),
        mlx_mib=stats([r["mlx_mib"] for r in rows]),
        cache_mib=stats([r["cache_mib"] for r in rows]),
        footprint_mib=stats([r["footprint_mib"] for r in rows]),
    )


def main(args):
    from companion.core.native_runtime_env import configure_native_runtime_environment

    configure_native_runtime_environment()
    from companion.audio.bootstrap.qwen_asr_engine_adapter import (
        build_qwen_asr_config_from_model_dir,
        create_qwen_asr_engine,
    )
    from companion.audio.qwen_asr_gguf.inference.audio import load_audio
    from tools.apple_eval.generate import Memory, digest, write
    from tools.apple_eval.power import Monitor
    from tools.apple_eval.resources import energy
    import mlx.core as mx

    recordings = [i for file, folder in args.panel for i in stimuli(file, folder)]
    calls = schedule(recordings, args.repeat)
    if not mx.metal.is_available():
        raise RuntimeError("Metal required")
    run = time.time_ns()
    args.out.mkdir(exist_ok=True, parents=True)
    summary = args.out / "summary.json"
    trace = args.out / "trace.private.json"
    if summary.exists() or trace.exists():
        raise FileExistsError("Use a new output folder")
    info = dict(
        backend="Metal + MLX",
        language_model=digest(next(args.model.glob("*.gguf"))),
        indexes=[digest(args.model / ("asr_" + k + ".mlx.json")) for k in ("front", "back")],
        traces={d.name: digest(f) for f, d in args.panel},
    )
    config = build_qwen_asr_config_from_model_dir(args.model)
    config = replace(
        config, engine=replace(config.engine, onnx_provider="mlx", llm_backend="metal", verbose=False)
    )
    records = []
    with Monitor(args.macmon, args.out / f"power-{run}.jsonl"), Memory() as memory:
        mx.reset_peak_memory()
        begin = time.perf_counter()
        engine = create_qwen_asr_engine(config)
        try:
            info["load_s"] = time.perf_counter() - begin
            if (
                engine.model.actual_backend != "metal"
                or not engine.encoder.accepts_partial_window
                or engine.stop_tokens != {151643, 151645}
            ):
                raise RuntimeError("Unexpected recognizer or backend")
            print("loaded", round(info["load_s"], 4), flush=True)
            for i, r in enumerate(calls):
                audio = load_audio(str(r["source"]))
                when = time.time()
                t0 = time.perf_counter()
                result = engine.asr(
                    audio,
                    context="",
                    language=r["language"],
                    chunk_size_sec=engine.config.chunk_size,
                    memory_chunks=engine.config.memory_num,
                )
                elapsed = time.perf_counter() - t0
                current = signature(result.text)
                records.append(
                    dict(
                        key=r["key"],
                        output=current,
                        unix=when,
                        elapsed_s=elapsed,
                        audio_s=r["audio_s"],
                        corpus=r["corpus"],
                        mlx_mib=mx.get_active_memory() / 2**20,
                        cache_mib=mx.get_cache_memory() / 2**20,
                        footprint_mib=memory.sample(),
                    )
                )
                if i % 48 == 0:
                    print("measured", i, len(calls), round(elapsed, 4), flush=True)
            info["peak"] = dict(
                footprint_mib=memory.peak / 2**20, rss_mib=memory.peak_rss, mlx_mib=mx.get_peak_memory() / 2**20
            )
        finally:
            engine.shutdown()
    primary = records[1 : len(recordings) + 1]
    count = args.repeat
    write(trace, annotate(calls, records, len(recordings)))
    info.update(
        trace_sha256=digest(trace),
        first_ms=records[0]["elapsed_s"] * 1000,
        first_audio_s=records[0]["audio_s"],
        warmup=probe(records[:1], primary[:1]),
        comparison=probe(calls[1 : len(recordings) + 1], primary),
        hot=measure(primary),
        by_corpus={name: measure([r for r in primary if r["corpus"] == name]) for name in info["traces"]},
        repeat=probe(primary[:count], records[len(recordings) + 1 :]),
        early=measure(primary[:count]),
        late=measure(records[len(recordings) + 1 :]),
        power=energy(args.out, {run: primary}),
    )
    write(summary, info)
    print(info["comparison"], info["repeat"], info["peak"], info["hot"]["weighted_rtf"], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", required=True, type=Path)
    p.add_argument("--panel", nargs=2, required=True, action="append", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--macmon", type=Path)
    p.add_argument("--repeat", type=int, default=96)
    main(p.parse_args())
