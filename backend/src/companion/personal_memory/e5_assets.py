"""明确开启时才会下载本机语义编码器。常规启动只校验现有文件。"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from companion.core.runtime_profile import resolve_runtime_profile
from companion.personal_memory.e5 import E5Encoder
from companion.runtime_assets.control import (
    CancellationCheck,
    ProgressCallback,
    check_cancelled,
)
from companion.runtime_assets.io import (
    download_fixed_asset,
    safe_asset_path,
    verify_asset,
)

_HF = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
_ORIGINAL = "bdd905ef05181adf3ebbfaac5cd5bd4ed9a58760"
_OPTIMIZED = "38a2543ef215b4c731b83358339eabb37e79c3f3"


@dataclass(frozen=True)
class _Asset:
    path: str
    size: int
    digest: str
    revision: str

    def sources(self) -> list[str]:
        return [
            (
                "https://www.modelscope.cn/api/v1/models/intfloat/multilingual-e5-small/repo"
                f"?Revision={self.revision}&FilePath={quote(self.path, safe='')}"
            ),
            f"https://huggingface.co/intfloat/multilingual-e5-small/resolve/{_HF}/{self.path}",
        ]


_TOKENIZER = _Asset(
    "tokenizer.json", 17082730, "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39", _ORIGINAL
)
_FP16 = _Asset(
    "onnx/model_O4.onnx",
    235052531,
    "4654c156f3e4171abc9c716cdb771bf9116455d15ac1aab364aeeede0e3205b0",
    _OPTIMIZED,
)
_WEIGHTS = {
    "mlx": _FP16,
    "cuda": _FP16,
    "int8": _Asset(
        "onnx/model_qint8_avx512_vnni.onnx",
        118346824,
        "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88",
        _OPTIMIZED,
    ),
}


def native_backend() -> str:
    profile = resolve_runtime_profile()
    if sys.platform == "darwin" and profile == "macos":
        return "mlx"
    return "cuda" if sys.platform == "win32" and profile == "cuda" else "int8"


def size_mb(backend: str) -> int:
    return round((_TOKENIZER.size + _WEIGHTS[backend].size) / 1_000_000)


def load_encoder(
    directory: Path, backend: str, *, download: bool, progress: ProgressCallback,
    is_cancelled: CancellationCheck, should_load: Callable[[], bool] | None = None,
) -> E5Encoder | None:
    for asset in (_TOKENIZER, _WEIGHTS[backend]):
        target = safe_asset_path(directory, asset.path)
        if download:
            download_fixed_asset(
                asset.sources(), target, asset.size, asset.digest, is_cancelled=is_cancelled, progress=progress
            )
        else:
            verify_asset(target, asset.size, asset.digest, is_cancelled=is_cancelled)
    check_cancelled(is_cancelled)
    # 显式开启要完整地下载和校验，但在此期间角色可能已经切换，或刚保存了首条记忆。
    if should_load is not None and not should_load():
        return None
    progress("正在预热语义检索")
    return E5Encoder(directory, backend)
