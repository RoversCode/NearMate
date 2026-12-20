"""对已物化 Skill 运行入口做离线测试，不加载语音模型。"""

from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import pytest


_SKILLS = Path(__file__).resolve().parents[2] / "assets" / "agent-workspace" / ".claude" / "skills"


def _load_skill_script(skill: str, name: str):
    spec = spec_from_file_location(name, _SKILLS / skill / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_packaged_transcription_uses_runtime_python_without_source_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _load_skill_script("media-transcribe", "transcribe_media")
    runtime = tmp_path / "Near Mate.app" / "Contents" / "Resources" / "runtime"
    python = runtime / "python" / "bin" / "python3.12"
    python.parent.mkdir(parents=True)
    python.write_bytes(b"fixture")
    python.chmod(0o755)
    argv = ["transcribe_media.py", "--input", "录音 文件.wav", "--output-dir", "结果"]
    monkeypatch.setenv("NEARMATE_RUNTIME_ROOT", str(runtime))
    monkeypatch.setenv("NEARMATE_PACKAGED", "1")
    monkeypatch.setattr(script, "sys", SimpleNamespace(platform="darwin", argv=argv))
    monkeypatch.setattr(script, "_find_repo_root", lambda: pytest.fail("不能读取源码树"))
    commands = []

    def run(command, *, check):
        assert check is False
        commands.append(command)
        return SimpleNamespace(returncode=3)

    monkeypatch.setattr(script.subprocess, "run", run)
    assert script.main() == 3
    assert commands == [[str(python), "-I", "-B", "-m", "companion.audio.offline_transcribe", *argv[1:]]]
    monkeypatch.setenv("NEARMATE_RUNTIME_ROOT", "./relative")
    with pytest.raises(RuntimeError, match="NEARMATE_RUNTIME_ROOT"):
        script.main()
    assert len(commands) == 1


def test_development_transcription_prefers_macos_interpreter_when_windows_venv_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _load_skill_script("media-transcribe", "transcribe_media")
    monkeypatch.setattr(script, "sys", SimpleNamespace(platform="darwin"))
    for name in ("Scripts/python.exe", "bin/python"):
        candidate = tmp_path / ".venv" / name
        candidate.parent.mkdir(parents=True)
        candidate.write_bytes(b"fixture")
        candidate.chmod(0o755)
    assert script._find_venv_python(tmp_path) == tmp_path / ".venv" / "bin" / "python"


def test_media_conversion_does_not_overwrite_an_alias_of_its_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _load_skill_script("ffmpeg-convert", "convert_media")
    source = tmp_path / "recording.wav"
    source.write_bytes(b"fixture")
    output = tmp_path / "other-name.wav"
    output.hardlink_to(source)
    monkeypatch.setattr(
        "sys.argv", ["convert_media.py", "--input", str(source), "--output", str(output)],
    )
    monkeypatch.setattr(script.subprocess, "run", lambda *_a, **_kw: pytest.fail("不能执行覆盖"))
    with pytest.raises(ValueError, match="覆盖输入文件"):
        script.main()
    assert source.read_bytes() == b"fixture"
