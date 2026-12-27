"""在已经生成的本机应用上核验归档布局、模型位置和原生架构。"""

from __future__ import annotations

import json
import os
import platform
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

DEFAULT_APP = (
    Path(__file__).resolve().parents[3]
    / "dist"
    / ("macos-arm64" if platform.machine() == "arm64" else "macos-x64")
    / "NearMate.app"
)
APP = Path(os.environ.get("NEARMATE_TEST_MAC_APP", DEFAULT_APP)).resolve()
RUNTIME = APP / "Contents/Resources/runtime"
SITE = RUNTIME / "python/lib/python3.12/site-packages"

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.getenv("NEARMATE_TEST_MAC_BUNDLE") != "1",
    reason="请先运行 macos:build，并设置 NEARMATE_TEST_MAC_BUNDLE=1",
)


def test_signed_runtime_is_self_contained_and_has_no_local_profile():
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--deep", APP], check=True)
    manifest = json.loads((RUNTIME / "runtime-manifest.json").read_text())
    assert manifest["profile"] == "macos"
    assert (SITE / "companion/core/main.py").is_file()
    for item in manifest["files"]:
        path = Path(item["path"])
        assert not path.is_absolute() and ".." not in path.parts
        assert path.suffix not in {".sqlite3", ".pyc", ".pyo"}
        assert path.name not in {"execution-config.json", "voice-setup.json", "direct_url.json"}
        assert not item["path"].startswith("backend/data/character-cards/")
    for path in RUNTIME.rglob("*"):
        if path.is_symlink():
            assert path.resolve(strict=True).is_relative_to(RUNTIME)


def test_python_metadata_follows_the_installed_bundle():
    root = RUNTIME / "python"
    config = subprocess.check_output(
        [
            root / "bin/python3.12", "-I", "-B", "-c",
            "import json, sysconfig; print(json.dumps(sysconfig.get_config_vars('BINDIR', 'LIBDIR')))",
        ],
        text=True,
    )
    assert list(map(Path, json.loads(config))) == [root / "bin", root / "lib"]
    library = root / "lib/libpython3.12.dylib"
    install_id = subprocess.check_output(["/usr/bin/otool", "-D", library], text=True)
    assert install_id.splitlines()[-1] == f"@rpath/{library.name}"


def test_core_audio_libraries_only_ship_the_target_architecture():
    libs = [*(SITE / "onnxruntime/capi").glob("*.so"), *(SITE / "sherpa_onnx/lib").glob("*.dylib")]
    assert len(libs) >= 3
    for lib in libs:
        architectures = subprocess.check_output(["/usr/bin/lipo", "-archs", lib], text=True).split()
        assert architectures == [platform.machine()], lib.name


def test_sherpa_alias_does_not_duplicate_the_runtime():
    lib = SITE / "sherpa_onnx/lib"
    assert (lib / "libonnxruntime.dylib").samefile(lib / "libonnxruntime.1.17.1.dylib")


def test_minimum_system_version_covers_native_dependencies():
    info = plistlib.loads((APP / "Contents/Info.plist").read_bytes())
    minimum = tuple(map(int, info["LSMinimumSystemVersion"].split(".")))
    for binary in [
        RUNTIME / "tools/ffmpeg/bin/ffmpeg",
        RUNTIME / "tools/livekit/livekit-server",
        *(SITE / "mlx/lib").glob("libmlx.dylib"),
    ]:
        headers = subprocess.check_output(
            ["/usr/bin/otool", "-arch", platform.machine(), "-l", binary], text=True
        )
        for row in headers.splitlines():
            if row.strip().startswith("minos "):
                assert tuple(map(int, row.split()[-1].split("."))) <= minimum


def test_mac_agent_tools_run_without_homebrew_or_personal_settings(tmp_path):
    from installer.macos.verify import bundle_environment

    python = RUNTIME / "python/bin/python3.12"
    env = bundle_environment(RUNTIME, python, str(tmp_path))
    env.update(
        HOME=str(tmp_path),
        CFFIXED_USER_HOME=str(tmp_path),
        CLAUDE_CONFIG_DIR=str(tmp_path / "claude-test"),
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        DISABLE_AUTOUPDATER="1",
    )
    for tool, label in (("claude", "Claude Code"), ("cua-driver", "cua-driver")):
        assert (python.parent / tool).resolve(strict=True).is_relative_to(SITE)
        version = subprocess.check_output([tool, "--version"], env=env, cwd=tmp_path, timeout=30, text=True)
        assert label in version


@pytest.mark.skipif(
    platform.machine() != "arm64" or os.getenv("NEARMATE_TEST_MAC_MODELS") != "1",
    reason="需要 Apple Silicon 与完整的实时语音资源",
)
def test_seed_recordings_use_the_packaged_metal_encoder(tmp_path):
    from installer.macos.verify import bundle_environment

    python = RUNTIME / "python/bin/python3.12"
    probe = Path(__file__).with_name("macos_packaged_asr.py")
    reference = None
    # 原生包不再重复携带 ONNX 编码器。仅旧的通用包有两条可比较的路径。
    models = RUNTIME / "backend/ckpt/qwen_asr"
    native = (models / "asr_front.mlx.json").is_file()
    if native:
        assert (models / "asr_back.mlx.json").is_file()
        assert not list(models.glob("qwen3_asr_encoder*.onnx"))
    for backend in (("metal",) if native else ("cpu", "metal")):
        work = tmp_path / backend
        work.mkdir()
        output = work / "transcripts.json"
        subprocess.run(
            [python, "-I", "-B", "-X", "utf8", probe, backend, output],
            cwd=work,
            env=bundle_environment(RUNTIME, python, str(work)),
            check=True,
            timeout=240,
        )
        transcripts = json.loads(output.read_text(encoding="utf-8"))
        assert len(transcripts) >= 26
        assert all(text.strip() for text in transcripts.values())
        if reference is None:
            reference = transcripts
        else:
            assert transcripts == reference


@pytest.mark.skipif(os.getenv("NEARMATE_TEST_MAC_SESSION") != "1", reason="需要启用本地通话回环测试")
def test_packaged_echo_suppression_with_and_without_system_audio(tmp_path):
    """真实的本地 LiveKit 编解码和 AEC，只把硬件边界替换为可重复的合成音频。"""
    from installer.macos.verify import bundle_environment

    python = RUNTIME / "python/bin/python3.12"
    probe = Path(__file__).with_name("macos_packaged_echo.py")
    subprocess.run(
        [python, "-I", "-B", "-X", "utf8", probe],
        cwd=tmp_path,
        env=bundle_environment(RUNTIME, python, str(tmp_path)),
        timeout=90,
        check=True,
    )
