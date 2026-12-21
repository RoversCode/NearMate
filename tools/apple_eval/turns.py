"""Functional controls for the two end-of-turn decisions on full and partial utterances.

Only the MLX inference is timed. Original ONNX sessions provide reference probabilities,
never a CPU performance baseline or assumed ground-truth labels for conversational intent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time

import numpy as np


def comparison(values, thresholds):
    data = np.asarray(values, dtype=np.float64)
    if not (
        data.ndim == 2
        and len(data)
        and data.shape[1] == 2
        and np.isfinite(data).all()
        and np.min(data) >= 0
        and np.max(data) <= 1
    ):
        raise ValueError("Invalid turn scores")
    errors = np.abs(data[:, 0] - data[:, 1])
    changed = {str(t): int(np.sum((data[:, 0] >= t) != (data[:, 1] >= t))) for t in thresholds}
    return dict(
        n=len(data),
        mean_abs=float(np.mean(errors)),
        p99_abs=float(np.percentile(errors, 99)),
        max_abs=float(np.max(errors)),
        worst=np.argsort(-errors)[:12].tolist(),
        different_at_threshold=changed,
    )


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def control(path):
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])


def rows(folders):
    for directory in folders:
        for f in sorted(directory.glob("*.wav")):
            rec = json.loads(f.with_suffix(".json").read_bytes())
            if sha(f) != rec["sha256"]:
                raise ValueError("Changed input recording")
            yield f, rec


def smart(path, examples):
    from companion.audio.providers.smart_turn_provider import prepare_smart_turn_input
    from companion.audio.apple.whisper_features import SmartTurnFeatures
    from streamvox.backends.apple.smart_turn import AppleSmartTurn
    import soundfile as sf
    import soxr

    features = SmartTurnFeatures()
    baseline = control(path)
    t = time.perf_counter()
    candidate = AppleSmartTurn(path)
    load_s = time.perf_counter() - t
    results = []
    try:
        for f, rec in examples:
            x, rate = sf.read(f, dtype="float32", always_2d=True)
            y = x.mean(axis=1)
            if rate != 16000:
                y = soxr.resample(y, rate, 16000)
            for length in [len(y), int(len(y) * 0.62)]:
                prepared = prepare_smart_turn_input(y[:length], sample_rate=16000, max_seconds=8)
                mel = features.extract(prepared)
                expected = float(np.ravel(baseline.run(None, {"input_features": mel})[0])[0])
                t = time.perf_counter()
                observed = candidate.predict(mel)
                elapsed = 1000 * (time.perf_counter() - t)
                results.append(
                    dict(
                        clip=rec["sha256"], length=length, expected=expected, observed=observed, gpu_ms=elapsed
                    )
                )
            if len(results) % 120 == 0:
                print("smart-turn", len(results), flush=True)
    finally:
        candidate.close()
    scores = comparison([(r["expected"], r["observed"]) for r in results], [0.5, 0.7])
    scores["time_ms"] = np.percentile([r["gpu_ms"] for r in results[1:]], [50, 95, 99]).tolist()
    return dict(load_s=load_s, sha256=sha(path), report=scores, results=results)


def text_inputs(path, examples, mixed):
    from tokenizers import Tokenizer
    from companion.audio.providers.text_eou_provider import clean_text_for_eou, MAX_HISTORY_TOKENS

    tokenizer = Tokenizer.from_file(str(path / "tokenizer/tokenizer.json"))
    tokenizer.enable_truncation(max_length=MAX_HISTORY_TOKENS, direction="left")
    tokenizer.enable_padding(
        length=MAX_HISTORY_TOKENS, pad_id=tokenizer.token_to_id("[PAD]"), pad_token="[PAD]"
    )
    for _, rec in examples:
        if not mixed and rec["text"].isascii():
            continue
        text = clean_text_for_eou(rec["text"])
        for size in [len(text), max(1, len(text) // 2)]:
            encoding = tokenizer.encode(text[:size], add_special_tokens=False)
            yield (
                rec["sha256"],
                size,
                {
                    "input_ids": np.array([encoding.ids], dtype=np.int64),
                    "attention_mask": np.array([encoding.attention_mask], dtype=np.int64),
                },
            )


def text(path, lang, examples):
    from companion.audio.apple.text_eou import create_sme_session
    from companion.audio.providers.text_eou_provider import _softmax

    model = path / (lang + "_best_model_q8.onnx")
    session = create_sme_session(model)
    if session is None:
        raise ValueError("Requires an SME Mac, prepared graph, and packaged operator")
    baseline = control(model)
    results = []
    for fingerprint, n, inputs in text_inputs(path, examples, lang == "multilingual"):
        scores = [float(_softmax(s.run(None, inputs)[0])[0, -1]) for s in (baseline, session)]
        results.append(dict(clip=fingerprint, length=n, expected=scores[0], observed=scores[1]))
        if len(results) % 120 == 0:
            print(lang, len(results), flush=True)
    return dict(
        sha256=sha(model),
        report=comparison([(r["expected"], r["observed"]) for r in results], [0.08, 0.5, 0.95]),
        results=results,
    )


def main():
    from companion.core.native_runtime_env import configure_native_runtime_environment

    configure_native_runtime_environment()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--speech", type=Path, nargs="+", required=True)
    p.add_argument("--assets", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--limit", type=int)
    p.add_argument(
        "--models",
        nargs="+",
        choices=["smart", "chinese", "multilingual"],
        default=["smart", "chinese", "multilingual"],
    )
    args = p.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    examples = list(rows(args.speech))[: args.limit]
    for name in args.models:
        result = (
            smart(args.assets / "smart-turn-v3.2-gpu.onnx", examples)
            if name == "smart"
            else text(args.assets / "turn_detector", name, examples)
        )
        (args.out / (name + ".json")).write_text(json.dumps(result, allow_nan=False) + "\n", encoding="utf-8")
        print(name, result["report"], flush=True)


if __name__ == "__main__":
    main()
