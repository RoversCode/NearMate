"""在隔离的 .app 目录测试 Launch Services 边界，不实际控制桌面。"""

from __future__ import annotations

from collections import deque
from contextlib import nullcontext
from pathlib import Path
import plistlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

from companion.capabilities.windows_applications import (
    ApplicationLaunchService,
    ApplicationRuntimeSnapshot,
    InstalledApplication,
    MacOSApplicationGateway,
)


@pytest.fixture()
def gateway(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MacOSApplicationGateway:
    monkeypatch.setattr(MacOSApplicationGateway, "is_supported", property(lambda _: True))
    return MacOSApplicationGateway(application_roots=(tmp_path / "Applications",))


def _bundle(tmp_path: Path, name: str, identity: str, **fields: object) -> Path:
    bundle = tmp_path / "Applications" / f"{name}.app"
    executable = bundle / "Contents" / "MacOS" / Path(name).name
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"fixture only")
    executable.chmod(0o755)
    (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundlePackageType": "APPL",
        "CFBundleExecutable": executable.name,
        "CFBundleIdentifier": identity,
        "CFBundleName": executable.name,
        **fields,
    }, fmt=plistlib.FMT_BINARY))
    return bundle


def test_catalog_includes_grouped_localized_bundles_and_skips_helpers(
    gateway: MacOSApplicationGateway, tmp_path: Path,
) -> None:
    calculator = _bundle(tmp_path, "Utilities/Calculator", "com.apple.calculator")
    _bundle(tmp_path, "应用/编辑器", "org.example.editor", CFBundleDisplayName="示例编辑器")
    _bundle(tmp_path, "应用/编辑器.app/Contents/Helper", "org.example.helper")
    _bundle(tmp_path, "Uninstall Editor", "org.example.remove")
    _bundle(tmp_path, "Background", "org.example.daemon", LSBackgroundOnly=True)
    _bundle(tmp_path, "Malformed", "org.example.malformed", CFBundleExecutable="../invalid")
    _bundle(tmp_path, "Component", "org.example.component", CFBundlePackageType="BNDL")
    bad = _bundle(tmp_path, "Broken", "org.example.broken")
    (bad / "Contents" / "Info.plist").write_bytes(b"invalid plist")
    duplicate = _bundle(tmp_path, "重复编辑器", "org.example.editor")
    assert duplicate.exists()

    catalog = gateway.list_installed_applications()

    assert len(catalog) == 2
    calc = next(app for app in catalog if app.application_id == "com.apple.calculator")
    assert calc.launch_target == str(calculator)
    assert "计算器" in calc.aliases
    editor = next(app for app in catalog if app.application_id == "org.example.editor")
    assert editor.display_name == "示例编辑器"
    assert "编辑器" in editor.aliases


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX 文件与目录链接")
def test_catalog_and_launch_reject_linked_or_changed_bundles(
    gateway: MacOSApplicationGateway, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _bundle(tmp_path, "Safe", "org.example.safe")
    other = _bundle(tmp_path / "elsewhere", "Other", "org.example.other")
    (app.parent / "Redirect.app").symlink_to(other, target_is_directory=True)
    (app.parent / "Folder").symlink_to(other.parent, target_is_directory=True)
    (registered,) = gateway.list_installed_applications()
    app.rename(tmp_path / "moved.app")
    app.symlink_to(other, target_is_directory=True)
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("不能启动失效条目"))
    assert not gateway.launch(registered)
    assert not gateway.launch(InstalledApplication("URL", "url", "https://example.invalid"))
    assert gateway.list_installed_applications() == ()


def test_default_browser_uses_registered_bundle_without_visiting_url(
    gateway: MacOSApplicationGateway, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _bundle(tmp_path, "Sample Browser", "org.example.browser")
    queries = []
    browser_url = SimpleNamespace(isFileURL=lambda: True, path=lambda: str(path))
    workspace = SimpleNamespace(
        URLForApplicationToOpenURL_=lambda url: queries.append(url) or browser_url,
    )
    monkeypatch.setitem(sys.modules, "objc", SimpleNamespace(autorelease_pool=nullcontext))
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(
        NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace),
    ))
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(
        NSURL=SimpleNamespace(URLWithString_=lambda url: url),
    ))
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("不能发起网页访问"))
    (candidate,) = gateway.list_installed_applications()
    assert gateway.resolve_default_browser([candidate]) is candidate
    assert queries == ["https://example.invalid/"]


def test_only_finished_main_processes_from_the_same_bundle_can_verify_launch(
    gateway: MacOSApplicationGateway, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _bundle(tmp_path, "Example", "org.example.app")
    (application,) = gateway.list_installed_applications()

    def running(pid: int, path: Path, *, launched: bool = True) -> SimpleNamespace:
        return SimpleNamespace(
            bundleURL=lambda: SimpleNamespace(path=lambda: str(path)),
            isTerminated=lambda: False,
            isFinishedLaunching=lambda: launched,
            processIdentifier=lambda: pid,
            isActive=lambda: True,
        )

    processes = (running(22, path), running(33, tmp_path / "Imposter.app"), running(44, path, launched=False))
    monkeypatch.setitem(sys.modules, "objc", SimpleNamespace(autorelease_pool=nullcontext))
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(
        NSRunningApplication=SimpleNamespace(
            runningApplicationsWithBundleIdentifier_=lambda identity: (
                processes if identity == "org.example.app" else ()
            )
        )
    ))
    result = gateway.snapshot(application)
    assert result.process_ids == frozenset({22})
    assert result.active_process_id == 22
    assert result.main_processes_only


@pytest.mark.parametrize(
    ("mode", "snapshots", "expected", "flags"),
    [
        ("reuse_existing", [(), ()], "launch_requested", []),
        ("reuse_existing", [(21,), (21,)], "focused_existing", []),
        ("new_instance", [(21,), (21, 45), (21, 45)], "new_instance_created", ["-n"]),
    ],
)
def test_launch_uses_only_resolved_bundle_and_verifies_the_requested_mode(
    gateway: MacOSApplicationGateway, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    mode: str, snapshots: list[tuple[int, ...]], expected: str, flags: list[str],
) -> None:
    path = _bundle(tmp_path, "Calculator", "com.apple.calculator")
    observations = deque(ApplicationRuntimeSnapshot(
        process_ids=frozenset(ids), main_processes_only=True,
        active_process_id=ids[0] if ids else None,
    ) for ids in snapshots)
    commands = []

    def run(command, **kwargs):
        assert not kwargs.get("shell")
        commands.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(gateway, "snapshot", lambda _app: observations.popleft())
    service = ApplicationLaunchService(gateway=gateway, sleep=lambda _: None)
    result = service.open_application(application_name="计算器", launch_mode=mode)
    assert result.to_tool_payload() == {
        "state": "completed",
        "outcome": expected,
        "application_name": "Calculator",
    }
    assert commands == [["/usr/bin/open", *flags, str(path)]]


def test_weak_match_and_non_application_targets_do_not_launch(
    gateway: MacOSApplicationGateway, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bundle(tmp_path, "Calculator", "com.apple.calculator")
    monkeypatch.setattr(gateway, "snapshot", lambda _: pytest.fail("不能读取进程或启动应用"))
    service = ApplicationLaunchService(gateway=gateway)
    for name in ("https://example.org", "/Applications/Calculator.app", "~/Desktop", "Calculator --flag"):
        assert service.open_application(application_name=name).reason == "invalid_application_name"
    assert service.open_application(application_name="Apple Mail").reason == "application_not_found"
