"""NearMate 安装 profile 的运行期选择。

安装器通过环境变量 ``NEARMATE_RUNTIME_PROFILE`` 告诉 Backend 当前随包的
原生运行环境。这里集中保存 profile 到实际 provider/backend 的映射，避免
ASR 和 StreamVox TTS 按安装 profile 选择后端；Text EOU 固定 CPU，避免小模型在不同 GPU provider 上产生不可接受的概率差异。
"""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass
from typing import Literal


RuntimeProfile = Literal["cuda", "universal", "macos"]


def default_runtime_profile() -> RuntimeProfile:
    """源码直接运行时也使用本机执行环境。"""
    return "macos" if sys.platform == "darwin" else "cuda"


def has_fixed_runtime_profile() -> bool:
    """macOS 只安装原生加速组件，不能沿用 Windows 的 CUDA / DirectML 选择。"""
    return (
        default_runtime_profile() == "macos"
        or os.environ.get("NEARMATE_PACKAGED") == "1"
        or bool(os.environ.get("NEARMATE_RUNTIME_PROFILE", "").strip())
    )


@dataclass(frozen=True, slots=True)
class RuntimeProfileDefaults:
    """描述一个 NearMate 安装 profile 的 GPU 组件默认后端。"""

    name: RuntimeProfile
    asr_onnx_provider: str
    streamvox_onnx_provider: str
    text_eou_provider: str
    llama_backend: Literal["cuda", "vulkan", "metal", "cpu"]


_PROFILE_DEFAULTS: dict[RuntimeProfile, RuntimeProfileDefaults] = {
    "macos": RuntimeProfileDefaults(
        name="macos",
        asr_onnx_provider="mlx",
        streamvox_onnx_provider="cpu",
        text_eou_provider="CPUExecutionProvider",
        llama_backend="metal",
    ),
    "cuda": RuntimeProfileDefaults(
        name="cuda",
        asr_onnx_provider="cuda",
        streamvox_onnx_provider="cuda",
        text_eou_provider="CPUExecutionProvider",
        llama_backend="cuda",
    ),
    "universal": RuntimeProfileDefaults(
        name="universal",
        asr_onnx_provider="dml",
        streamvox_onnx_provider="directml",
        text_eou_provider="CPUExecutionProvider",
        llama_backend="vulkan",
    ),
}


def resolve_runtime_profile(value: str | None = None) -> RuntimeProfile:
    """读取并校验当前安装 profile。

    Args:
        value: 可选的显式 profile；为空时读取 ``NEARMATE_RUNTIME_PROFILE``。

    Returns:
        macOS 默认选择 metal，其它环境沿用原有默认值。

    Raises:
        ValueError: profile 不是受支持的值时抛出。
    """

    raw_value = value if value is not None else os.environ.get("NEARMATE_RUNTIME_PROFILE", default_runtime_profile())
    normalized = raw_value.strip().lower()
    if normalized not in _PROFILE_DEFAULTS:
        raise ValueError("NEARMATE_RUNTIME_PROFILE 只能是 cuda、universal 或 macos")
    return normalized  # type: ignore[return-value]


def runtime_profile_defaults(value: str | None = None) -> RuntimeProfileDefaults:
    """返回当前 profile 的 provider/backend 默认值。

    Args:
        value: 可选的显式 profile。

    Returns:
        不可变的 profile 默认值快照。
    """

    profile = resolve_runtime_profile(value)
    if profile == "macos" and platform.machine() == "x86_64":
        # b8683 的 Intel 包不含 Metal，MLX 也只在 Apple Silicon 上安装。
        return RuntimeProfileDefaults(
            name=profile, asr_onnx_provider="cpu", streamvox_onnx_provider="cpu",
            text_eou_provider="CPUExecutionProvider", llama_backend="cpu",
        )
    return _PROFILE_DEFAULTS[profile]


def normalize_execution_selection(
    onnx_provider: str,
    llama_backend: str,
    value: str | None = None,
) -> tuple[str, str]:
    """把持久化执行选择收敛到当前安装 profile 支持的后端组合。

    Args:
        onnx_provider: 持久化的 ONNX provider 名称。
        llama_backend: 持久化的 llama.cpp 后端名称。
        value: 可选的显式安装 profile；为空时读取当前环境。

    Returns:
        当前 profile 支持的 `(onnx_provider, llama_backend)`。兼容选择原样保留，
        来自另一种安装包的旧选择改用当前 profile 的 GPU 默认值。
    """

    defaults = runtime_profile_defaults(value)
    profile_onnx_provider = defaults.streamvox_onnx_provider
    if onnx_provider in {profile_onnx_provider, "cpu"} and llama_backend in {
        defaults.llama_backend,
        "cpu",
    }:
        return onnx_provider, llama_backend
    return profile_onnx_provider, defaults.llama_backend
