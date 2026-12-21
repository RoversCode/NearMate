"""用 NearMate 的 Qwen3-ASR Metal + MLX 给本机盲听样本生成独立的识别结果。"""

from __future__ import annotations

import argparse
from dataclasses import replace
import hashlib
import json
import re
from pathlib import Path
import time


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def selected(text: str, forced_language: str | None) -> bool:
    if forced_language is None:
        return True
    has_han = bool(re.search(r"[\u3400-\u9fff]", text))
    if forced_language == "Chinese":
        return has_han
    if forced_language == "English":
        return not has_han and bool(re.search("[a-zA-Z]", text))
    raise ValueError(forced_language)


def reader_stops(engine, reader: str) -> frozenset[int]:
    """原 TTS 实验固定当时的 GGUF 终止条件，单独复验可使用官方双终点。"""
    if reader == "study":
        return frozenset((engine.model.eos_token, engine.ID_IM_END))
    if reader == "upstream":
        return engine.stop_tokens
    raise ValueError("未知识别对照")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--reader", choices=("study", "upstream"), default="upstream")
    language = parser.add_mutually_exclusive_group()
    language.add_argument(
        "--english-only", action="store_true", help="只对纯英文条目指定识别语言。不提供目标单词。"
    )
    language.add_argument(
        "--chinese", action="store_true", help="对含汉字的条目指定中文，包括中英混读。不提供目标词。"
    )
    args = parser.parse_args()
    forced_language = "English" if args.english_only else "Chinese" if args.chinese else None
    from companion.core.native_runtime_env import configure_native_runtime_environment

    configure_native_runtime_environment()
    from companion.audio.bootstrap.qwen_asr_engine_adapter import (
        build_qwen_asr_config_from_model_dir,
        create_qwen_asr_engine,
    )
    from companion.core.runtime_paths import BACKEND_ROOT

    root = args.model or BACKEND_ROOT / "ckpt" / "qwen_asr"
    config = build_qwen_asr_config_from_model_dir(root)
    config = replace(
        config, engine=replace(config.engine, onnx_provider="mlx", llm_backend="metal", verbose=False)
    )
    files = {
        str(p.relative_to(root)): digest(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.suffix in {".onnx", ".gguf", ".safetensors", ".json", ".data"}
    }
    metadata = {"weights": files, "language": forced_language or "auto", "encoder": "mlx", "decoder": "metal"}
    if args.reader == "upstream":
        # 原始研究目录的历史清单不含此键。策略不同就不能复用旧转写。
        metadata["end_tokens"] = "qwen3-asr-generation-config"
    args.out.mkdir(exist_ok=True, parents=True)
    stamp = args.out / "recognizer.json"
    if stamp.exists() and json.loads(stamp.read_bytes()) != metadata:
        raise ValueError("识别模型发生变化，请指定独立的输出目录。")
    stamp.write_text(json.dumps(metadata, indent=2) + "\n")
    pending = {}
    for folder in args.folders:
        for wav in sorted(folder.glob("*.wav")):
            result = wav.with_suffix(".json")
            if not result.is_file():
                continue
            record = json.loads(result.read_bytes())
            if "error" in record:
                continue
            if not selected(record["text"], forced_language):
                continue
            sha = digest(wav)
            if sha != record["sha256"]:
                raise ValueError(f"音频摘要不符 {wav}")
            path = args.out / f"{sha}.json"
            if not path.exists():
                pending[path] = wav
    if not pending:
        return
    t = time.perf_counter()
    engine = create_qwen_asr_engine(config)
    engine.stop_tokens = reader_stops(engine, args.reader)
    original = engine.encoder
    # Use one fixed 12-second windowing policy throughout synthesis comparisons.
    # Do not allow changes to the native ASR timing policy to move the TTS baseline.
    if getattr(engine.encoder, "accepts_partial_window", False) is True:
        from paired_asr import TimedEncoder

        engine.encoder = TimedEncoder(engine.encoder)
    print("LOADED", round(time.perf_counter() - t, 4), flush=True)
    try:
        for i, (path, wav) in enumerate(pending.items()):
            t = time.perf_counter()
            result = engine.transcribe(str(wav), language=forced_language)
            elapsed = time.perf_counter() - t
            row = {"sha256": path.stem, "text": result.text.strip(), "elapsed_s": round(elapsed, 5)}
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
            tmp.replace(path)
            if i < 3 or (i + 1) % 20 == 0:
                print("ASR", i + 1, len(pending), wav.stem, round(elapsed, 4), row["text"][:100], flush=True)
            if (args.out / "STOP").exists():
                break
    finally:
        engine.encoder = original
        engine.shutdown()


if __name__ == "__main__":
    main()
