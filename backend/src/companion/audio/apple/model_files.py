"""在本次启动内共享只读模型的校验结果，避免多个推理组件重复读取整份文件。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path


def sha256_file(path: Path | str, *, check_cancelled: Callable[[], None] | None = None) -> str:
    """与 SDK 共用按文件身份失效的进程内缓存，每个分块都可取消。"""
    from streamvox.assets.verified_files import checked_sha256

    return checked_sha256(path, use_cached=True, check_cancelled=check_cancelled)


def file_digests(
    files: list[Path],
    *,
    check_cancelled: Callable[[], None] | None = None,
    report: Callable[[Path], None] | None = None,
) -> list[str]:
    """逐文件顺序读取，小线程池并行处理不同文件。进度回调和清单结果保持原顺序。"""
    from streamvox.assets.verified_files import file_digests as sdk_file_digests

    return sdk_file_digests(files, use_cached=True, check_cancelled=check_cancelled, report=report)
