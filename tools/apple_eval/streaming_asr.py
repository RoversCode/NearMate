"""Measure 500 ms partial updates. Each prefix includes its own mel normalization."""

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
    for name in ("model", "speech", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--limit", type=int)
    a = p.parse_args()
    mel = FastWhisperMel()
    control, test = (
        AppleQwenEncoder(*(str(a.model / f"asr_{key}.mlx.json") for key in ("front", "back"))) for _ in range(2)
    )
    rows = []
    try:
        for f in sorted(a.speech.glob("*.wav"))[: a.limit]:
            test.clear_prefix()
            raw, sr = sf.read(f, dtype="float32", always_2d=True)
            s = soxr.resample(raw.mean(axis=1), sr, 16000)
            for count in [*range(16000, len(s), 8000), len(s)]:
                x = mel(s[:count], dtype=np.float16)
                order = [control, test] if len(rows) % 2 else [test, control]
                times = {}
                out = {}
                control.clear_prefix()
                for net in order:
                    start = time.perf_counter()
                    out[net] = net.encode(x)
                    times[net] = 1.0e3 * (time.perf_counter() - start)
                before, after = (out[m].astype("f") for m in (control, test))
                rows.append(
                    dict(
                        voice=f.stem,
                        seconds=count / 16000,
                        reused=test.reused_chunks,
                        reference=times[control],
                        cached=times[test],
                        max_abs=float(np.max(np.abs(before - after))),
                        rel_l2=float(np.linalg.norm(before - after) / max(1.0e-8, np.linalg.norm(before))),
                    )
                )
            if len(rows) % 100 < 6:
                print(f.stem, len(rows), flush=True)
    finally:
        test.close()
        control.close()
    a.out.write_text(json.dumps(rows, indent=2, allow_nan=False))
    for metric in ("reused", "reference", "cached", "max_abs", "rel_l2"):
        print(metric, np.percentile([r[metric] for r in rows], [50, 95, 99, 100]), flush=True)


if __name__ == "__main__":
    main()
