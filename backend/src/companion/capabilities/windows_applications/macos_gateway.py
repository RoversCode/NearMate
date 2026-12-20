"""通过应用包、Launch Services 和 NSRunningApplication 实现 macOS 应用启动。"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from xml.parsers.expat import ExpatError

from companion.capabilities.windows_applications.models import (
    ApplicationRuntimeSnapshot,
    InstalledApplication,
)


# 只检查应用目录及其中的分组，避免进入 .app 内嵌的辅助应用和其它包。
_SYSTEM_APPLICATIONS = Path("/System/Applications")
_CRYPTEX_APPLICATIONS = Path("/System/Cryptexes/App/System/Applications")
_FINDER = Path("/System/Library/CoreServices/Finder.app")
_MAX_GROUP_DEPTH = 2
_MAX_PLIST_SIZE = 2 * 1024 * 1024
# 语音名称不一定与系统显示语言一致。文件名、原始名称和本地化名称也都参与匹配。
_ALIASES = {
    "com.apple.calculator": ("计算器",),
    "com.apple.calendar": ("日历",),
    "com.apple.ical": ("日历",),
    "com.apple.finder": ("访达", "文件管理器"),
    "com.apple.mail": ("邮件",),
    "com.apple.mobilephone": ("电话",),
    "com.apple.music": ("音乐", "苹果音乐", "Apple Music"),
    "com.apple.notes": ("备忘录",),
    "com.apple.photos": ("照片",),
    "com.apple.preview": ("预览",),
    "com.apple.safari": ("Safari 浏览器",),
    "com.apple.systempreferences": ("系统设置", "系统偏好设置"),
    "com.apple.terminal": ("终端",),
    "com.apple.textedit": ("文本编辑", "文本编辑器"),
    "com.google.chrome": ("Chrome", "谷歌浏览器"),
    "com.microsoft.edgemac": ("Edge", "Edge 浏览器"),
    "com.microsoft.vscode": ("VS Code",),
    "com.tencent.xinwechat": ("微信", "WeChat"),
    "org.mozilla.firefox": ("火狐", "火狐浏览器"),
}


def _bundle_paths(root: Path, depth: int = 0) -> Iterator[Path]:
    """不跟随应用目录里的软链接。新版 Safari 的系统源目录单独枚举。"""

    try:
        if root.is_symlink():
            return
        entries = sorted(root.iterdir(), key=lambda path: path.name.casefold())
    except OSError:
        return
    for path in entries:
        try:
            if path.name.startswith(".") or path.is_symlink() or not path.is_dir():
                continue
            if path.suffix.casefold() == ".app":
                yield path
            elif not path.suffix and depth < _MAX_GROUP_DEPTH:
                yield from _bundle_paths(path, depth + 1)
        except OSError:
            continue


def _name(value: object) -> str:
    if not isinstance(value, str) or not value.isprintable() or len(value) > 200:
        return ""
    if any(character in value for character in ("/", "\\", ":")):
        return ""
    return value.strip()


def _localized_name(path: Path) -> str:
    """保留 Finder 在当前系统语言下使用的名称，同时允许匹配英文包名。"""

    if sys.platform != "darwin":
        return ""
    try:
        import objc
        from Foundation import NSFileManager

        with objc.autorelease_pool():
            value = NSFileManager.defaultManager().displayNameAtPath_(str(path))
            return _name(value).removesuffix(".app")
    except (ImportError, OSError):
        return ""


def _read_bundle(path: Path) -> InstalledApplication | None:
    """只从普通 .app 的元数据构造目标，忽略无效包、替身、后台服务及卸载器。"""

    if not path.is_absolute() or path.suffix.casefold() != ".app":
        return None
    contents = path / "Contents"
    metadata = contents / "Info.plist"
    try:
        if (
            path.is_symlink() or contents.is_symlink() or metadata.is_symlink()
            or not metadata.is_file() or metadata.stat().st_size > _MAX_PLIST_SIZE
        ):
            return None
        with metadata.open("rb") as stream:
            info = plistlib.load(stream)
        if (
            not isinstance(info, dict)
            or info.get("CFBundlePackageType") != "APPL"
            or info.get("LSBackgroundOnly") in (True, "1", "YES", "true")
        ):
            return None
        identity = _name(info.get("CFBundleIdentifier"))
        executable_name = _name(info.get("CFBundleExecutable"))
        if not identity or not executable_name or executable_name in {".", ".."}:
            return None
        executable = contents / "MacOS" / executable_name
        if (
            executable.parent.is_symlink() or executable.is_symlink()
            or not executable.is_file() or not os.access(executable, os.X_OK)
        ):
            return None
        names = tuple(dict.fromkeys(filter(None, (
            _name(info.get("CFBundleDisplayName")),
            _name(info.get("CFBundleName")),
            _name(path.stem),
            _localized_name(path),
            executable_name,
            *_ALIASES.get(identity.casefold(), ()),
        ))))
        if any("卸载" in name or "uninstall" in name.casefold() for name in names):
            return None
        return InstalledApplication(
            display_name=names[0],
            application_id=identity,
            launch_target=str(path),
            executable_path=str(executable.resolve()),
            aliases=names[1:],
        )
    except (OSError, RuntimeError, ValueError, OverflowError, ExpatError, plistlib.InvalidFileException):
        return None


class MacOSApplicationGateway:
    """不读取窗口内容或申请辅助功能权限，按 Bundle ID 和路径识别主进程。"""

    platform_name = "macOS"
    minimum_name_score = 0.75

    def __init__(self, *, application_roots: Sequence[Path] | None = None) -> None:
        self._roots = application_roots

    @property
    def is_supported(self) -> bool:
        return sys.platform == "darwin"

    def list_installed_applications(self) -> tuple[InstalledApplication, ...]:
        if not self.is_supported:
            return ()
        roots = self._roots
        if roots is None:
            roots = (
                _SYSTEM_APPLICATIONS,
                _CRYPTEX_APPLICATIONS,
                Path("/Applications"),
                Path.home() / "Applications",
            )
        applications: dict[str, InstalledApplication] = {}
        if self._roots is None and (finder := _read_bundle(_FINDER)):
            applications[finder.application_id.casefold()] = finder
        for root in roots:
            for path in _bundle_paths(root):
                application = _read_bundle(path)
                if application is not None:
                    applications.setdefault(application.application_id.casefold(), application)
        return tuple(applications.values())

    def resolve_default_browser(
        self,
        applications: Sequence[InstalledApplication],
    ) -> InstalledApplication | None:
        """只查询系统的 URL 处理程序。查询用的 URL 从不交给浏览器。"""

        if not self.is_supported:
            return None
        import objc
        from AppKit import NSWorkspace
        from Foundation import NSURL

        with objc.autorelease_pool():
            browser_url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(
                NSURL.URLWithString_("https://example.invalid/")
            )
            if browser_url is None or not browser_url.isFileURL():
                return None
            path = Path(browser_url.path()).resolve()
        for application in applications:
            if Path(application.launch_target).resolve() == path:
                return application
        # 默认浏览器可能安装在其它卷上，仍须通过同样的应用包检查。
        return _read_bundle(path)

    def snapshot(self, application: InstalledApplication) -> ApplicationRuntimeSnapshot:
        if not self.is_supported:
            return ApplicationRuntimeSnapshot()
        import objc
        from AppKit import NSRunningApplication

        path = Path(application.launch_target).resolve()
        processes: set[int] = set()
        active = None
        with objc.autorelease_pool():
            for running in NSRunningApplication.runningApplicationsWithBundleIdentifier_(
                application.application_id
            ):
                url = running.bundleURL()
                if (
                    running.isTerminated() or not running.isFinishedLaunching()
                    or url is None or Path(url.path()).resolve() != path
                ):
                    continue
                pid = int(running.processIdentifier())
                if pid > 0:
                    processes.add(pid)
                    if running.isActive():
                        active = pid
        return ApplicationRuntimeSnapshot(
            process_ids=frozenset(processes),
            main_processes_only=True,
            active_process_id=active,
        )

    def focus_window(self, window_handle: int) -> bool:
        # macOS 不提供 Windows 窗口句柄，复用由 Launch Services 在 launch 中完成。
        return False

    def launch(self, application: InstalledApplication, *, new_instance: bool = False) -> bool:
        """用本地绝对路径提交应用启动，拒绝被替换的缓存条目，不接收其它参数。"""

        if not self.is_supported or _read_bundle(Path(application.launch_target)) != application:
            return False
        command = ["/usr/bin/open"]
        if new_instance:
            command.append("-n")
        command.append(application.launch_target)
        # 超时不能推断系统已拒绝请求。让异常交由上层收口，避免刷新后重复启动。
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=2.0,
        )
        return result.returncode == 0
