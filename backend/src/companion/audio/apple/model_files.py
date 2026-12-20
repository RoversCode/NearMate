"""在本次启动内共享只读模型的校验结果，避免多个推理组件重复读取整份文件。"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


def _identity(stat: os.stat_result):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@dataclass
class _Verification:
    digest: str | None = None


@lru_cache(maxsize=1024)
def _entry(path: Path, identity: tuple[int, ...]) -> _Verification:
    # 同文件并发首次加载时最多多算一次。结果仅在校验完成且文件身份不变时发布。
    return _Verification()


def sha256_file(path: Path | str, *, check_cancelled: Callable[[], None] | None = None) -> str:
    path = Path(path).resolve(strict=True)
    identity = _identity(path.stat())
    entry = _entry(path, identity)
    if check_cancelled:
        check_cancelled()
    if entry.digest is not None:
        return entry.digest
    with path.open("rb", buffering=0) as file:
        if _identity(os.fstat(file.fileno())) != identity:
            raise OSError(f"校验前模型文件已变化 {path.name}")
        if check_cancelled is None:
            digest = hashlib.file_digest(file, "sha256")
        else:
            digest = hashlib.sha256()
            while data := file.read(1024 * 1024):
                check_cancelled()
                digest.update(data)
        if _identity(os.fstat(file.fileno())) != identity or _identity(path.stat()) != identity:
            raise OSError(f"校验期间模型文件已变化 {path.name}")
        entry.digest = digest.hexdigest()
        return entry.digest


def file_digests(
    files: list[Path],
    *,
    check_cancelled: Callable[[], None] | None = None,
    report: Callable[[Path], None] | None = None,
) -> list[str]:
    """逐文件顺序读取，小线程池并行处理不同文件。进度回调和清单结果保持原顺序。"""
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="voice-check") as pool:
        tasks = {
            file: pool.submit(sha256_file, file, check_cancelled=check_cancelled)
            for file in sorted(files, key=lambda f: f.stat().st_size, reverse=True)
        }
        results = []
        try:
            for file in files:
                if report:
                    report(file)
                results.append(tasks[file].result())
        except BaseException:
            for task in tasks.values():
                task.cancel()
            raise
        return results
