"""Bind the product manifest to the Apple asset pins embedded in StreamVox."""

from __future__ import annotations

import platform
import sys
from urllib.parse import urlencode


def is_arm64_mac() -> bool:
    """Rosetta and non-macOS hosts keep the universal catalog."""
    return sys.platform == "darwin" and platform.machine() == "arm64"


def product_pins(payload: dict) -> dict[str, dict]:
    """Resolve the model only if both packages identify the same immutable revision."""
    entries = payload.get("apple_silicon")
    if not entries or not is_arm64_mac():
        return {}
    from streamvox.assets.apple import recommended

    result = {}
    for entry in entries:
        key = entry["model_id"]
        pin = recommended(key)
        if not pin:
            continue
        if key in result or any(
            pin[name] != entry.get(name) for name in ("model_id", "repository", "revision", "manifest_sha256")
        ):
            raise ValueError(f"NearMate 与 StreamVox 的 Mac 模型版本不匹配：{key}")
        result[key] = pin
    return result


def realtime_manifest(payload: dict) -> dict:
    """Replace only the ASR network. Silero VAD and all unrelated assets stay untouched."""
    pin = product_pins(payload).get("qwen3-asr-0.6b")
    if pin is None:
        return payload
    replaced = {
        "qwen_asr/qwen3_asr_encoder_frontend.fp16.onnx",
        "qwen_asr/qwen3_asr_encoder_backend.fp16.onnx",
        "qwen_asr/qwen3_asr_llm.f16.gguf",
    }
    # 打包和离线修复可能分别解析同一份表。先移除上一次解析的 ASR 文件，
    # 包括许可文件和可能已经更名的分片，保留共享的 Silero VAD。
    assets = [
        item
        for item in payload["assets"]
        if item["path"] not in replaced
        and not (item.get("apple_native") and item["path"].startswith("qwen_asr/"))
    ]
    base = f"https://www.modelscope.cn/api/v1/models/{pin['repository']}/repo?"
    for item in pin["files"]:
        name = item["path"]
        query = urlencode({"Revision": pin["revision"], "FilePath": name})
        assets.append(
            {
                "path": "qwen_asr/" + name.removeprefix("ckpt/"),
                "size_bytes": item["size_bytes"],
                "sha256": item["sha256"],
                "urls": [base + query],
                "license": "Apache-2.0",
                "source": "https://huggingface.co/Qwen/Qwen3-ASR-0.6B",
                "apple_native": True,
            }
        )
    return {**payload, "assets": assets}
