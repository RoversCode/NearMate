"""定位 macOS 的宿主工具，不修改只读应用包或全局环境。"""

from __future__ import annotations

from importlib.util import find_spec
import os
from pathlib import Path
import sys


def bundled_macos_cua_binary() -> Path | None:
    """0.22.1 的 get_binary_path() 每次都会 chmod。签名后直接用包内入口。"""

    spec = find_spec("cua_driver")
    if spec is None or not spec.origin:
        return None
    binary = Path(spec.origin).absolute().parent / "bin" / "cua-driver"
    return binary if binary.is_file() and os.access(binary, os.X_OK) else None


def macos_agent_path(*, cua_enabled: bool) -> str:
    """Finder/Dock 不加载 shell profile，显式补齐虚拟环境和 Homebrew 路径。"""

    paths = []
    if cua_enabled and (binary := bundled_macos_cua_binary()) is not None:
        # Browser CLI 与 Embedded Host 必须命中同一版本，不能落到全局驱动。
        paths.append(str(binary.parent))
    paths.extend((
        str(Path(sys.executable).parent),
        *os.environ.get("PATH", "").split(os.pathsep),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ))
    return os.pathsep.join(dict.fromkeys(path for path in paths if os.path.isabs(path)))
