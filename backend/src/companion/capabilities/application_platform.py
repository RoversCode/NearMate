"""保持已安装应用工具的公开名称与宿主平台、历史消息一致。"""

from __future__ import annotations

import sys


OPEN_INSTALLED_WINDOWS_APP_TOOL = "open_installed_windows_app"
OPEN_INSTALLED_MACOS_APP_TOOL = "open_installed_macos_app"
APPLICATION_PLATFORMS = {
    OPEN_INSTALLED_WINDOWS_APP_TOOL: "Windows",
    OPEN_INSTALLED_MACOS_APP_TOOL: "macOS",
}


def native_application_tool() -> str:
    """未适配的平台沿用原有工具及其 unsupported_platform 响应。"""

    if sys.platform == "darwin":
        return OPEN_INSTALLED_MACOS_APP_TOOL
    return OPEN_INSTALLED_WINDOWS_APP_TOOL
