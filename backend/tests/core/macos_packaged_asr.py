"""用安装包自己的解释器处理种子音频，隔离 CPU 和 Metal 各自的 llama.cpp 全局状态。"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path


def transcribe(backend: str, output: Path) -> None:
    from companion.core.native_runtime_env import configure_native_runtime_environment

    configure_native_runtime_environment()
    from companion.audio.bootstrap.qwen_asr_engine_adapter import (
        build_qwen_asr_config_from_model_dir,
        create_qwen_asr_engine,
    )
    from companion.audio.qwen_asr_gguf.inference.audio import load_audio
    from companion.core.runtime_paths import BACKEND_ROOT, SEED_CHARACTER_CARDS_ROOT

    provider = "mlx" if backend == "metal" else "cpu"
    config = build_qwen_asr_config_from_model_dir(BACKEND_ROOT / "ckpt/qwen_asr")
    settings = replace(config.engine, onnx_provider=provider, llm_backend=backend, verbose=False)
    engine = create_qwen_asr_engine(replace(config, engine=settings))
    try:
        texts = {}
        for path in sorted(SEED_CHARACTER_CARDS_ROOT.rglob("*.wav")):
            result = engine.asr(
                load_audio(str(path)), context="", language="Chinese", chunk_size_sec=12.0, memory_chunks=1
            )
            texts[path.relative_to(SEED_CHARACTER_CARDS_ROOT).as_posix()] = result.text
        # 推理过程中如果自动回落，不能将两次 CPU 的结果误认为跨后端一致。
        assert engine.model.actual_backend == backend
        assert engine.encoder.onnx_provider == provider
        if (BACKEND_ROOT / "ckpt/qwen_asr/asr_front.mlx.json").is_file():
            assert backend == "metal" and engine.encoder.accepts_partial_window
        output.write_text(json.dumps(texts, ensure_ascii=False), encoding="utf-8")
    finally:
        engine.shutdown()


if __name__ == "__main__":
    transcribe(sys.argv[1], Path(sys.argv[2]))
