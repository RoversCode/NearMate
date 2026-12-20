"""提供 Windows 和 macOS 已安装应用发现、匹配和同步启动能力。"""

from companion.capabilities.windows_applications.macos_gateway import MacOSApplicationGateway
from companion.capabilities.windows_applications.models import (
    ApplicationLaunchResult,
    ApplicationRuntimeSnapshot,
    InstalledApplication,
    LaunchMode,
)
from companion.capabilities.windows_applications.service import (
    ApplicationLaunchService,
    WindowsApplicationLaunchService,
    match_installed_applications,
    normalize_application_name,
)
from companion.capabilities.windows_applications.windows_gateway import (
    WindowsApplicationGateway,
)

__all__ = [
    "ApplicationLaunchResult",
    "ApplicationLaunchService",
    "MacOSApplicationGateway",
    "ApplicationRuntimeSnapshot",
    "InstalledApplication",
    "LaunchMode",
    "WindowsApplicationGateway",
    "WindowsApplicationLaunchService",
    "match_installed_applications",
    "normalize_application_name",
]
