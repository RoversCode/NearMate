"""Read prefixes, quiet speech, leading/trailing silence, and silence-only windows.

All modes use the same native weights and the same Metal decoder. The best
matching prefix of a transcript is only a diagnostic when no timestamped
ground truth is available. A silent response gets zero correct characters.
No reference words are passed to the decoder. Keep transcriptions local.
"""

from __future__ import annotations
import argparse
from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path
import time
import numpy as np


def prefix_counts(reference, observed):
    # Distance from the emitted string to any prefix of reference, breaking
    # ties by the largest number of exact matches along that alignment.
    prev = [(i, 0) for i in range(len(reference) + 1)]
    for j, actual in enumerate(observed, 1):
        row = [(j, 0)]
        for i, target in enumerate(reference, 1):
            x, n = prev[i - 1]
            y, m = prev[i]
            z, t = row[-1]
            row.append(min((x + (actual != target), n - (actual == target)), (y + 1, m), (z + 1, t)))
        prev = row
    cost, negative_matches = min(prev)
    return cost, -negative_matches


def cases(samples):
    for ms in (180, 470, 850, 1350, 2400):
        count = 16 * ms
        if count < len(samples):
            yield f"partial-{ms}", samples[:count], 8
    yield "quiet", samples * np.float32(0.01), 12
    yield "silence", np.pad(samples, (8000, 16_000)), 12


def boundary_cases(samples):
    """Exercise leading, trailing and internal 12 s boundaries without losing words."""
    limit = 12 * 16_000
    if samples.ndim != 1 or not 0 < len(samples) <= limit:
        raise ValueError("Boundary tests require one complete recording of at most 12 s")
    peak = np.max(np.abs(samples))
    if not np.isfinite(peak) or not peak:
        raise ValueError("Expected finite, non-silent input")
    yield "after-silence", np.pad(samples, (limit, 0)), 12
    yield "last-ms", np.pad(samples, (limit - len(samples), 16)), 12
    split = np.pad(samples, (limit - len(samples) // 2, 0))
    yield "center-split", split, 12
    yield "weak-split", split * np.float32(2**-11 / peak), 12


def prompt_parts(context, language):
    # Follow the upstream Qwen3-ASR chat_template.json for a single window.
    before = f"<|im_start|>system\n{context or ''}<|im_end|>\n<|im_start|>user\n<|audio_start|>"
    after = "<|audio_end|><|im_end|>\n<|im_start|>assistant\n"
    if language:
        after += f"language {language}<asr_text>"
    return before, after


def clean_tag(text):
    head, sep, tail = text.partition("<asr_text>")
    return tail.strip() if sep and head.strip().lower().startswith("language ") else text


class Window:
    def __init__(self, encoder, mode, size):
        self.encoder = encoder
        self.mode = mode
        self.remaining = size

    def encode(self, audio):
        from paired_asr import valid_tail
        from asr_original import padded_input, short_input

        count = min(len(audio), self.remaining)
        self.remaining -= count
        exact = valid_tail(audio, count)
        if self.mode == "fixed":
            return self.encoder.encode(audio)
        if self.mode in ("floor", "template_floor"):
            exact = audio[: max(count, 32_000)]
        if self.mode in ("short", "template") and len(exact) < 16_000:
            start = time.perf_counter()
            mel = self.encoder.mel_extractor(exact, dtype=self.encoder.input_dtype)
            values = short_input(self.encoder._apple, mel)
            return values, time.perf_counter() - start
        if self.mode == "valid" and len(exact) < 16_000:
            start = time.perf_counter()
            mel = self.encoder.mel_extractor(exact, dtype=self.encoder.input_dtype)
            values = padded_input(self.encoder._apple, mel)
            return values, time.perf_counter() - start
        return self.encoder.encode(exact)


def aggregate(rows):
    from tools.apple_eval.metrics import edit_counts, normalize
    from tools.apple_eval.report import stats

    data = defaultdict(lambda: defaultdict(list))
    for record in rows:
        case = record["case"]
        name = record["corpus"] + "/" + case
        target = normalize(record["truth"])
        for mode, result in record["measurements"].items():
            text = normalize(result["text"])
            prefix = case.startswith("partial")
            errors, matched = prefix_counts(target, text) if prefix else (sum(edit_counts(target, text)), 0)
            data[name][mode].append((errors, matched, len(text), len(target), result["elapsed_ms"]))
    final = {}
    for name, conditions in sorted(data.items()):
        final[name] = {}
        for mode, group in conditions.items():
            err, matched, length, chars, delay = zip(*group, strict=True)
            final[name][mode] = dict(
                n=len(group),
                errors=sum(err),
                exact_matches_in_prefix=sum(matched) if "partial-" in name else None,
                chars=sum(chars),
                emitted_chars=sum(length),
                nonempty=sum(bool(v) for v in length),
                p95_errors=stats(err)["p95"],
                worst=max(err),
                elapsed_ms=stats(delay),
            )
    return final


def run(args):
    from asr_original import subset, digest
    from companion.core.native_runtime_env import configure_native_runtime_environment

    configure_native_runtime_environment()
    from companion.audio.bootstrap.qwen_asr_engine_adapter import (
        build_qwen_asr_config_from_model_dir,
        create_qwen_asr_engine,
    )
    from companion.audio.qwen_asr_gguf.inference.audio import load_audio
    from tools.apple_eval.generate import write

    inputs = []
    for folder in args.speech:
        rows = []
        for file in sorted(folder.glob("*.wav")):
            meta = json.loads(file.with_suffix(".json").read_bytes())
            if digest(file) != meta["sha256"]:
                raise ValueError("Speech checksum mismatch")
            rows.append(dict(meta, path=file, corpus=folder.name))
        if args.boundaries:
            keep = [v for v in rows if 0 < v["audio_s"] <= 12]
            inputs.extend(subset(keep, args.per_role))
        elif args.brief:
            if not rows or any(not 0 < len(v["text"]) <= 3 or not 0 < v["audio_s"] <= 12 for v in rows):
                raise ValueError("Use the independent short utterance set")
            inputs.extend(rows)
        else:
            inputs.extend(subset(rows, args.per_role))
    np.random.default_rng(764).shuffle(inputs)
    if args.limit:
        inputs = inputs[: args.limit]
    rng = np.random.default_rng(178)
    config = build_qwen_asr_config_from_model_dir(args.model)
    engine = create_qwen_asr_engine(
        replace(config, engine=replace(config.engine, onnx_provider="mlx", llm_backend="metal", verbose=False))
    )
    original = engine.encoder
    legacy_prompt = engine._build_prompt_embd

    def upstream(audio, prefix, context, language):
        if prefix:
            raise ValueError("Only compare standalone inputs with the upstream template")
        left, right = prompt_parts(context, language)
        table = engine.embedding_table
        return np.concatenate([table[engine.model.tokenize(left)], audio, table[engine.model.tokenize(right)]])

    if engine.model.actual_backend != "metal" or not original._apple.fused:
        raise RuntimeError("Native MLX + Metal required")
    rows = []

    def test(record, case, audio, seconds):
        row = dict(
            sha256=record["sha256"],
            truth=record["text"],
            corpus=record["corpus"],
            case=case,
            samples=len(audio),
            measurements={},
        )
        methods = ["fixed", "valid"] if len(audio) >= 16_000 else ["fixed", "valid", "short"]
        if args.templates:
            methods = ["fixed", "short", "floor", "template", "template_floor"]
        if args.runtime:
            methods = ["fixed", "runtime"]
        rng.shuffle(methods)
        for mode in methods:
            original._apple.clear_prefix()
            engine.encoder = original if mode == "runtime" else Window(original, mode, len(audio))
            engine._build_prompt_embd = upstream if mode.startswith("template") else legacy_prompt
            start = time.perf_counter()
            result = engine.asr(
                audio, context="", language=args.language, chunk_size_sec=seconds, memory_chunks=1
            )
            elapsed = time.perf_counter() - start
            if mode != "runtime" and engine.encoder.remaining:
                raise ValueError("Incomplete ASR input")
            text = result.text.strip()
            if mode.startswith("template") and not args.language:
                text = clean_tag(text)
            row["measurements"][mode] = dict(text=text, elapsed_ms=1000 * elapsed)
        rows.append(row)

    try:
        for j, record in enumerate(inputs, 1):
            audio = load_audio(str(record["path"]))
            if args.boundaries:
                for k, x, seconds in boundary_cases(audio):
                    test(record, k, x, seconds)
            elif args.brief:
                test(record, "complete", audio, 12)
            elif args.templates:
                for ms in (180, 470, 500, 600, 700, 850, 1000, 1350):
                    if len(audio) > 16 * ms:
                        test(record, f"partial-{ms}", audio[: 16 * ms], 8)
                if len(audio) <= 192_000:
                    test(record, "complete", audio, 12)
            else:
                for k, x, seconds in cases(audio):
                    test(record, k, x, seconds)
            if j % 4 == 0:
                print(j, len(rows), flush=True)
        for ms in (10, 80, 180, 470, 850, 999, 1000, 1350, 2400, 8010, 12000, 12001):
            if args.templates and ms > 12000:
                continue
            for kind in ("zero", "noise"):
                audio = np.zeros(ms * 16, dtype=np.float32)
                if kind == "noise":
                    audio += rng.standard_normal(len(audio), dtype=np.float32) * np.float32(1e-4)
                record = dict(text="", corpus="no-speech", sha256=None)
                test(record, kind, audio, 12)
    finally:
        engine.encoder = original
        engine._build_prompt_embd = legacy_prompt
        engine.shutdown()
    write(args.out, dict(rows=rows, language=args.language, summary=aggregate(rows)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--speech", nargs="+", type=Path, required=True)
    parser.add_argument("--per-role", type=int, default=1)
    parser.add_argument("--limit", type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--brief", action="store_true", help="Use all complete 1–3 character speech clips")
    mode.add_argument("--boundaries", action="store_true", help="Place full speech around chunk boundaries")
    parser.add_argument("--language", choices=("Chinese", "English"))
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--runtime", action="store_true")
    choice.add_argument("--templates", action="store_true")
    args = parser.parse_args()
    if args.boundaries and not args.runtime:
        parser.error("--boundaries requires --runtime")
    run(args)
