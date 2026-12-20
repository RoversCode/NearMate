"""正式合成和首次试听共用的 StreamVox 设备检查及音色升级。"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from streamvox import TTSEngine


def streamvox_device(onnx_provider: str, llama_backend: str) -> str:
    """ONNX 编解码在主机上运行时，语言模型仍可选择 Metal、CUDA 或 Vulkan。"""
    return "cpu" if onnx_provider == llama_backend == "cpu" else "gpu"


def check_moss_backend(engine: TTSEngine, model: str, llama_backend: str | None) -> None:
    """避免用户选择 Metal 后误用没有 GGUF 的旧 MOSS 目录。"""
    if model != "moss-tts-nano-onnx" or llama_backend != "metal":
        return
    if engine.actual_backends.get("llama") != "metal" or engine.runtime_info.metadata.get("engine_mode") != "gguf":
        raise RuntimeError("MOSS 的 Metal 加速需要完整 GGUF 模型，请在语音设置中更新并校验模型。")


def restore_confirmed_voice(engine: TTSEngine, directory: Path, role: str, context: dict) -> None:
    """仅从已确认的录音快照重建 2.x 音色。保留原有缓存，不加载旧版序列化对象。"""
    if role in engine.list_voices():
        return
    suffix = Path(context.get("reference_audio", "")).suffix
    reference = directory / f"reference{suffix}"
    if not reference.is_file() or reference.is_symlink() or reference.resolve().parent != directory.resolve():
        raise RuntimeError("原有音色缺少已确认的参考录音，请到语音设置中重新准备。")
    with reference.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != context.get("reference_audio_sha256"):
            raise RuntimeError("原有音色的参考录音已变化，请重新准备并确认。")
    engine.create_voice(role, audio_path=str(reference), prompt_text=context["prompt_text"], persist=True)
