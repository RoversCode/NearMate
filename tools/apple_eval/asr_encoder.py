"""Alternate the original ONNX-derived and offline-fused MLX encoders on the same real mel frames."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import numpy as np
import soundfile as sf
import soxr


def main():
    from companion.audio.qwen_asr_gguf.inference.encoder import FastWhisperMel
    from streamvox.backends.apple.qwen_asr import AppleQwenEncoder

    p = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "native", "speech", "out"):
        p.add_argument("--" + name, required=True, type=Path)
    args = p.parse_args()
    names = [
        ("qwen3_asr_encoder_frontend.fp16.onnx", "qwen3_asr_encoder_backend.fp16.onnx"),
        ("asr_front.mlx.json", "asr_back.mlx.json"),
    ]
    models = []
    loads = []
    mel = FastWhisperMel()
    for folder, pair in zip((args.original, args.native), names, strict=True):
        t = time.perf_counter()
        model = AppleQwenEncoder(*(str(folder / file) for file in pair))
        loads.append(time.perf_counter() - t)
        model.encode(np.zeros((128, 200), dtype=np.float16))
        models.append(model)
    rows = []
    try:
        for i, path in enumerate(sorted(args.speech.glob("*.wav"))):
            x, sr = sf.read(path, dtype="float32")
            if x.ndim > 1:
                x = x.mean(axis=1)
            features = mel(soxr.resample(x, sr, 16000), dtype=np.float16)
            elapsed = [0.0, 0.0]
            results = [None, None]
            for k in (i % 2, 1 - i % 2):
                start = time.perf_counter()
                output = models[k].encode(features)
                elapsed[k] = (time.perf_counter() - start) * 1e3
                results[k] = np.array(output, dtype=np.float64)
            a, b = results
            rows.append(
                dict(
                    key=path.stem,
                    frames=features.shape[1],
                    times_ms=elapsed,
                    relative_l2=float(np.linalg.norm(a - b) / np.linalg.norm(a)),
                    cosine=float(np.sum(a * b) / (np.linalg.norm(a) * np.linalg.norm(b))),
                )
            )
            if len(rows) % 40 == 0:
                print(len(rows), np.median([r["times_ms"] for r in rows], axis=0), flush=True)
    finally:
        for net in models:
            net.close()
    args.out.write_text(json.dumps(dict(load_s=loads, rows=rows), indent=2, allow_nan=False) + "\n")
    print(
        "summary",
        loads,
        np.percentile([r["times_ms"] for r in rows], [50, 95, 99], axis=0),
        "error",
        np.percentile([r["relative_l2"] for r in rows], [50, 95, 99]),
        flush=True,
    )


if __name__ == "__main__":
    main()
