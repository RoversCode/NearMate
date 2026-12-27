"""固定版中文 EOT 分类输入和按需下载。仅使用分词数据与权重。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from companion.runtime_assets.control import CancellationCheck, ProgressCallback
from companion.runtime_assets.io import (
    download_fixed_asset,
    safe_asset_path,
    verify_asset,
)

# AustinXiao/voxturn fe3d4a31 和 Qwen/Qwen3-ASR-0.6B-hf 7f1569a4。
_WEIGHTS = {
    "q/tokenizer.json": "fe1fad59be22a41ee293363fcf95fdedbc7c93f3b49270b1d2e18bd1399a7a05",
    "q/model.safetensors": "d3f212dd20abecd315d830bc54ae3865e56ebfc3276484e57b771288ba27fd35",
    "vox/questions.json": "3a2a7bc92f6c348515e728a39d8e3b5894837290c7c7c1d50fb17f3175d91f80",
    "vox/voxturn-v1.safetensors": "8c381c008e6ce323645b1d74167c34ce025162d28e6477179c3354422cf58646",
}


_SIZES = {
    "q/tokenizer.json": 11429653,
    "q/model.safetensors": 1564928088,
    "vox/questions.json": 9295,
    "vox/voxturn-v1.safetensors": 47318332,
}
SIZE_MB = round(sum(_SIZES.values()) / 1_000_000)


def _sources(name: str) -> list[str]:
    origin, filename = name.split("/")
    if origin == "q":
        return [
            "https://www.modelscope.cn/api/v1/models/Qwen/Qwen3-ASR-0.6B-hf/repo?Revision=c4650525d0d40f32f1517abe624a89be04386bef&FilePath="
            + filename,
            "https://huggingface.co/Qwen/Qwen3-ASR-0.6B-hf/resolve/7f1569a48a89f3e3f4dc3a5c9d28bddd903bc76c/"
            + filename,
        ]
    return [
        "https://huggingface.co/AustinXiao/voxturn/resolve/fe3d4a319c4e74279544188bd0e8292325852dbc/"
        + filename
    ]


def present(root: Path) -> bool:
    """只用于界面估算是否要下载。启动前由隔离进程完整校验。"""
    try:
        for name, size in _SIZES.items():
            path = safe_asset_path(root, name)
            if not path.is_file() or path.stat().st_size != size:
                return False
    except (OSError, ValueError):
        return False
    return True


def download(root: Path, progress: ProgressCallback, cancelled: CancellationCheck) -> None:
    for name, digest in _WEIGHTS.items():
        download_fixed_asset(
            _sources(name),
            safe_asset_path(root, name),
            _SIZES[name],
            digest,
            is_cancelled=cancelled,
            progress=progress,
        )


class InvalidAssets(ValueError):
    """缓存校验失败。只有再次明确选择下载才修复。"""


def verify(root: Path) -> None:
    try:
        for name, digest in _WEIGHTS.items():
            verify_asset(safe_asset_path(root, name), _SIZES[name], digest)
    except ValueError:
        raise InvalidAssets("VoxTurn 文件校验失败") from None


def mel_filters() -> np.ndarray:
    """Whisper 16 kHz, 400 点 STFT, Slaney 128 维 Mel 滤波器。"""
    mel = np.linspace(0, 15 + np.log(8) * 27 / np.log(6.4), 130)
    points = np.where(mel < 15, mel * 200 / 3, 1000 * np.exp((mel - 15) * np.log(6.4) / 27))
    hz = np.arange(201) * 40
    rising = (hz[None, :] - points[:-2, None]) / np.diff(points)[:-1, None]
    falling = (points[2:, None] - hz[None, :]) / np.diff(points)[1:, None]
    scale = 2 / (points[2:] - points[:-2])
    return (np.maximum(0, np.minimum(rising, falling)) * scale[:, None]).astype(np.float32)


def inputs(root: Path, task: str = "eot") -> dict:
    """使用权重作者定义的问题和选项顺序，只读取分类头，不解码生成文本。"""
    from tokenizers import Tokenizer

    verify(root)
    t = Tokenizer.from_file(str(root / "q/tokenizer.json"))

    def encode(s: str) -> list[int]:
        return t.encode(s, add_special_tokens=False).ids

    item = json.loads((root / "vox/questions.json").read_bytes())[task]
    if item["labels"] != {"eot": ["yes", "no"], "resume": ["soon", "later", "no"]}[task]:
        raise ValueError("Unsupported label order")
    start = encode("<|im_start|>system\n<|im_end|>\n<|im_start|>user\n") + encode("<|audio_start|>")
    end = encode("<|audio_end|>") + encode("\n【用户正在说话】")
    end += encode("\n问题：" + item["phrasings"]["zh"][0] + "\n选项：")
    positions = []
    for choice in item["labels"]:
        end += encode(" " + item["options"]["zh"][choice])
        positions.append(len(start) + 104 + len(end) - 1)
    return {"head": start, "tail": end, "positions": positions}
