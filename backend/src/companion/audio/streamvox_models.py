from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


BREEZE_ORIGINAL = "breeze-tts-2-gguf"
BREEZE_REALTIME = "breeze-tts-2-realtime-apple"
BREEZE_MODELS = frozenset((BREEZE_ORIGINAL, BREEZE_REALTIME))
STANDARD_DEFAULT = "qwen3-tts-clone-0.6b-gguf"


def default_streamvox_model() -> str:
    """Use the Mac realtime profile for new configurations only on eligible hardware."""
    from companion.core.runtime_profile import runtime_profile_defaults
    from companion.runtime_assets.apple import is_arm64_mac

    if is_arm64_mac() and runtime_profile_defaults().llama_backend == "metal":
        import streamvox

        # A legacy SDK can read the base family but cannot select the specialized kernels.
        variants = getattr(streamvox, "list_model_variants", None)
        if not callable(variants) or variants(BREEZE_ORIGINAL).get("realtime") != BREEZE_REALTIME:
            return STANDARD_DEFAULT
        from streamvox.assets.apple import recommended

        if recommended(BREEZE_REALTIME) is not None:
            return BREEZE_REALTIME
    return STANDARD_DEFAULT


def matches_model_manifest(model: str, manifest: dict) -> bool:
    """The two installations share a voice profile type, never a variant identity."""
    apple = manifest.get("apple")
    if model == BREEZE_REALTIME:
        return (
            manifest.get("model") == BREEZE_ORIGINAL
            and isinstance(apple, dict)
            and apple.get("variant") == BREEZE_REALTIME
            and apple.get("mode") == "realtime-v1"
        )
    if isinstance(apple, dict) and (apple.get("variant") == BREEZE_REALTIME or apple.get("mode") == "realtime-v1"):
        return False
    return manifest.get("model") == model


StreamVoxModelFamily = Literal["qwen3", "moss", "s2", "voxcpm2", "breeze", "unknown"]


@dataclass(frozen=True)
class StreamVoxModelProfile:
    """描述 StreamVox 模型族及其文本正则化策略。

    Attributes:
        model: 规范化后的完整模型名称。
        family: 统一后的模型族名称。
        force_remaining_digits: 是否强制转换语义规则未覆盖的阿拉伯数字。
    """

    model: str
    family: StreamVoxModelFamily
    force_remaining_digits: bool


def resolve_streamvox_model_profile(model: str) -> StreamVoxModelProfile:
    """解析 StreamVox 模型名称对应的共享运行画像。

    Args:
        model: StreamVox 配置中的模型名称。

    Returns:
        包含模型族和残留数字策略的不可变画像。
    """

    normalized_model = model.strip().lower()
    if normalized_model.startswith("qwen3-tts-clone-"):
        return StreamVoxModelProfile(
            model=normalized_model,
            family="qwen3",
            force_remaining_digits=True,
        )
    if normalized_model == "moss-tts-nano-onnx":
        return StreamVoxModelProfile(
            model=normalized_model,
            family="moss",
            force_remaining_digits=True,
        )
    if normalized_model in BREEZE_MODELS:
        return StreamVoxModelProfile(
            model=normalized_model,
            family="breeze",
            force_remaining_digits=True,
        )
    if normalized_model == "s2-pro-4b-gguf":
        return StreamVoxModelProfile(
            model=normalized_model,
            family="s2",
            force_remaining_digits=False,
        )
    if normalized_model == "voxcpm2-gguf":
        return StreamVoxModelProfile(
            model=normalized_model,
            family="voxcpm2",
            force_remaining_digits=False,
        )
    return StreamVoxModelProfile(
        model=normalized_model,
        family="unknown",
        force_remaining_digits=False,
    )
