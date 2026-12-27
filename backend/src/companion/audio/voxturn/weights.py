"""VoxTurn v1 可丢弃的 Metal 权重缓存，只信任本版本核对过的合并结果。"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from shutil import disk_usage
from tempfile import TemporaryDirectory

from companion.runtime_assets.io import safe_asset_path, verify_asset

# 由下面的 pack 和 MLX 0.33.0 save_safetensors 生成，沿用应用的 MLX_ENABLE_TF32=0。
# 合并结果不匹配时只在内存使用本次原始计算结果。
FILENAME = "metal-fp16-v1.safetensors"
_PACKED_BYTES = 1_253_736_064
_PACKED_SHA256 = "1702bf7c5bc57e5cc5f0a6b2e97666b4dcd2276c036071365d848f9f156b3ae2"
# 第一层 QKV 的前 256 KiB，提前排除不同精度的输出，避免每次启动都白写 1.25 GB。
# 探针只决定是否尝试写入。所有发布和读取仍独立校验完整文件。
_PROBE_SHA256 = "9ba02564e1789cdb513ac85093bee95c4b10b2382229b38fe02c267dcf551cee"
_GROUPS = ("audio", "decoder", "bridge")


def verified_cache(directory: Path) -> Path | None:
    try:
        path = safe_asset_path(directory, FILENAME)
        verify_asset(path, _PACKED_BYTES, _PACKED_SHA256)
        return path
    except (OSError, ValueError):
        return None


@contextmanager
def staging(directory: Path) -> Iterator[Path | None]:
    """由父进程持有临时目录，模型在写入期间被终止也能回收未完成的文件。"""
    try:
        safe_asset_path(directory, FILENAME)
        workspace = TemporaryDirectory(dir=directory, prefix=".metal-", ignore_cleanup_errors=True)
    except (OSError, ValueError):
        yield None
        return
    with workspace as name:
        yield Path(name)


def publish(
    directory: Path,
    write: Callable[[Path], None],
    *,
    scratch: Path | None = None,
    probe: memoryview | None = None,
) -> Path | None:
    """空间不足时不写。中断或并发加载时，读者只能看到完整版本。"""
    try:
        path = safe_asset_path(directory, FILENAME)
        if disk_usage(directory).free < 2 * _PACKED_BYTES:
            return None
        if probe is not None and hashlib.sha256(probe).hexdigest() != _PROBE_SHA256:
            return None
        with staging(directory) if scratch is None else nullcontext(scratch) as folder:
            if folder is None or folder.absolute().parent != path.parent:
                return None
            temp = safe_asset_path(folder, FILENAME)
            write(temp)
            verify_asset(temp, _PACKED_BYTES, _PACKED_SHA256)
            temp.chmod(0o600)
            os.replace(temp, path)
        return path
    except (OSError, ValueError, RuntimeError, MemoryError):
        return None


def _layer_key(key: str, width: int) -> str:
    # safetensors 同类型张量按名字排序。把第 2 层放在第 10 层前，按计算顺序读取。
    if not key.startswith("layers."):
        return key
    _, layer, suffix = key.split(".", 2)
    return f"layers.{int(layer):0{width}d}.{suffix}"


def pack(encoder: dict, decoder: dict, projection: dict) -> dict:
    return {
        f"{group}.{_layer_key(key, 2)}": value
        for group, entries in zip(_GROUPS, (encoder, decoder, projection), strict=True)
        for key, value in entries.items()
    }


def unpack(tensors: dict) -> tuple[dict, dict, dict]:
    groups: dict[str, dict] = {name: {} for name in _GROUPS}
    for key, value in tensors.items():
        group, name = key.split(".", 1)
        groups[group][_layer_key(name, 1)] = value
    return groups["audio"], groups["decoder"], groups["bridge"]
