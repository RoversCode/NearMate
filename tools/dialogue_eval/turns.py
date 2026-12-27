"""同一段中文音频、同一个停顿时刻，分别运行 NearMate 和 VoxTurn 的分类器。"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend/src"))
_DATASET = "eeb9193e3ac5516ff250f7353a06babef6feefa31a81a1920f85289c4aea073e"


def check_file(path: Path, expected: str) -> None:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError(f"Unexpected input digest for {path.name}")


def pause_window(signal: np.ndarray, cutoff: int) -> np.ndarray:
    if not 0 < cutoff <= len(signal) or signal.ndim != 1:
        raise ValueError("Invalid sample boundary")
    data = signal[max(0, cutoff - 128000) : cutoff]
    return np.pad(data, (128000 - len(data), 0))


def prepare(parquet: Path, target: Path, delay: int) -> None:
    import pyarrow.parquet as pq
    import soundfile as sf

    check_file(parquet, _DATASET)
    pauses, audio = [], []
    table = pq.read_table(parquet, columns=["id", "silence_spans", "audio"])
    for index, row in enumerate(table.to_pylist()):
        samples, rate = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="int16")
        if rate != 16000 or samples.ndim != 1:
            raise ValueError("Expected mono PCM16, 16 kHz")
        fold = int(hashlib.sha256(row["id"].encode()).hexdigest()[:6], 16) % 4
        for number, span in enumerate(row["silence_spans"]):
            a, b = round(span["start"] * rate), round(span["end"] * rate)
            if b - a < delay * 16:
                continue
            pauses.append(
                {
                    "idx": index,
                    "fold": fold,
                    "pause": number,
                    "hold": span["label"] == "hold",
                    "ms": (b - a) / 16,
                }
            )
            audio.append(pause_window(samples, a + delay * 16))
    target.mkdir(parents=True, exist_ok=True)
    np.save(target / "audio.npy", np.stack(audio))
    (target / "bench-meta.json").write_text(json.dumps(pauses), encoding="utf8")
    print(f"{len(pauses)} decisions, {sum(p['hold'] for p in pauses)} holds, {delay} ms")


def ranking_auc(positive, negative) -> float:
    diff = positive[:, None] - negative[None, :]
    return float(np.mean(diff > 0) + 0.5 * np.mean(diff == 0))


def out_of_fold(score, hold, fold, target):
    passed = np.zeros(len(hold), dtype=bool)
    thresholds = []
    for test in range(4):
        training = score[(fold != test) & ~hold]
        level = float(np.quantile(training, 1 - target))
        passed[fold == test] = score[fold == test] >= level
        thresholds.append(level)
    return passed, thresholds


def predictions(rows, score, target=0.8):
    hold = np.array([r["hold"] for r in rows])
    folds = np.array([r["fold"] for r in rows])
    passed, levels = out_of_fold(score, hold, folds, target)
    return hold, passed, levels


def summarize(rows, results, target=0.8) -> dict:
    if results.shape != (len(rows), 2) or not np.isfinite(results).all():
        raise ValueError("Missing or invalid scores")
    score = results[:, 0]
    hold, passed, levels = predictions(rows, score, target)
    cut = [r["idx"] for r, hit in zip(rows, passed & hold, strict=True) if hit and r["ms"] >= 400]
    return {
        "auc": round(ranking_auc(score[~hold], score[hold]), 6),
        "thresholds": [round(t, 5) for t in levels],
        "detected_endings": int((passed & ~hold).sum()),
        "endings": int((~hold).sum()),
        "false_holds": int((passed & hold).sum()),
        "holds": int(hold.sum()),
        "turns_at_400ms": len(set(cut)),
        "turns": len({r["idx"] for r in rows}),
        "ms_p50_p95_p99": np.percentile(results[10:, 1], [50, 95, 99]).round(3).tolist(),
    }


def paired_interval(rows, first, second, target, *, draws=3000):
    """对整段录音进行配对重采样，返回前者减后者的句中误判率差值区间，单位为百分点。"""
    hold = np.array([r["hold"] for r in rows])
    folds = np.array([r["fold"] for r in rows])
    groups, member = np.unique([r["idx"] for r in rows], return_inverse=True)
    rng = np.random.default_rng(20261225)
    effects = []
    for _ in range(draws):
        counts = np.bincount(rng.integers(0, len(groups), size=len(groups)), minlength=len(groups))
        selected = np.repeat(np.arange(len(rows)), counts[member])
        h, fold = hold[selected], folds[selected]
        if not h.any() or len(set(fold[~h])) < 2:
            continue
        a = out_of_fold(first[selected], h, fold, target)[0]
        b = out_of_fold(second[selected], h, fold, target)[0]
        effects.append((a[h].mean() - b[h].mean()) * 100)
    if len(effects) < draws * 0.95:
        raise ValueError("Too few independently labelled turns for paired resampling")
    return np.percentile(effects, [2.5, 97.5]).round(2).tolist()


def predictor(name: str, root: Path, task: str):
    if name == "metal":
        from companion.audio.voxturn.metal import MetalTurn

        return MetalTurn(root, task).predict
    if name == "cuda":
        from turn_cuda import CudaTurn

        return CudaTurn(root, task).predict
    if task != "eot":
        raise ValueError("Smart Turn only predicts eot")
    from companion.audio.providers.smart_turn_provider import (
        RealSmartTurnProvider,
        SmartTurnProviderConfig,
        SmartTurnRuntimeConfig,
    )

    provider = "mlx" if sys.platform == "darwin" else "CPUExecutionProvider"
    runtime = SmartTurnRuntimeConfig(model_path=root / "smart-turn-v3.2-gpu.onnx", provider=provider)
    smart = RealSmartTurnProvider(config=SmartTurnProviderConfig(runtime_config=runtime))
    return lambda frame: smart.decide_turn_end(frame.tobytes()).probability


def score_cases(directory: Path, name: str, root: Path, task: str, output: Path):
    start = time.perf_counter()
    predict = predictor(name, root, task)
    load_time = time.perf_counter() - start
    rows = json.loads((directory / "bench-meta.json").read_bytes())
    signals = np.load(directory / "audio.npy", mmap_mode="c", allow_pickle=False)
    if signals.shape != (len(rows), 128000) or signals.dtype != np.int16:
        raise ValueError("Unexpected windows")
    observations = []
    for frame in signals:
        start = time.perf_counter()
        probability = float(predict(frame))
        elapsed = 1000 * (time.perf_counter() - start)
        if not 0 <= probability <= 1:
            raise ValueError("Unexpected probability")
        observations.append([probability, elapsed])
    output.write_text(json.dumps(observations), encoding="utf8")
    print(json.dumps({"startup_s": round(load_time, 3), **summarize(rows, np.asarray(observations))}))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    modes = p.add_subparsers(dest="mode", required=True)
    create = modes.add_parser("prepare")
    create.add_argument("parquet", type=Path)
    create.add_argument("directory", type=Path)
    create.add_argument("--delay", type=int, choices=[200, 400, 600, 800], default=200)
    infer = modes.add_parser("score")
    infer.add_argument("directory", type=Path)
    infer.add_argument("model", choices=["smart", "metal", "cuda"])
    infer.add_argument("asset_root", type=Path)
    infer.add_argument("output", type=Path)
    infer.add_argument("--task", choices=["eot", "resume"], default="eot")
    report = modes.add_parser("report")
    report.add_argument("directory", type=Path)
    report.add_argument("scores", type=Path, nargs="+")
    report.add_argument("--recall", type=float, default=0.80)
    report.add_argument("--paired", action="store_true", help="对两个模型的误判率差计算配对区间")
    args = p.parse_args()
    if args.mode == "prepare":
        prepare(args.parquet, args.directory, args.delay)
    elif args.mode == "score":
        score_cases(args.directory, args.model, args.asset_root, args.task, args.output)
    else:
        rows = json.loads((args.directory / "bench-meta.json").read_bytes())
        if args.paired and len(args.scores) != 2:
            p.error("--paired requires exactly two files")
        scores = []
        for file in args.scores:
            values = np.asarray(json.loads(file.read_bytes()))
            print(file.name, json.dumps(summarize(rows, values, args.recall)))
            scores.append(values[:, 0])
        if args.paired:
            print("paired_reduction_95pct_pp", paired_interval(rows, *scores, args.recall))


if __name__ == "__main__":
    main()
