from pathlib import Path

import pytest

from companion.audio.bootstrap.speaker_verification_runtime import (
    build_speaker_verification_runtime_config,
)
from companion.core.settings import Settings
from companion.core.speaker_verification_assets import SpeakerVerificationAssetStore


def test_enrollment_accepts_recordings_outside_the_installed_backend(tmp_path: Path) -> None:
    data = tmp_path / "Application Support" / "NearMate"
    store = SpeakerVerificationAssetStore(data / "speaker_verification_samples")
    sample = store.save_sample(content=b"\x01\x00" * 512)
    settings = Settings.model_construct(
        bootstrap_db_path=str(data / "companion.sqlite3"),
        speaker_whitelist_audio_paths=[str(item.audio_path) for item in store.list_samples()],
    )

    config = build_speaker_verification_runtime_config(settings)

    assert config.whitelist_audio_paths == (sample.audio_path,)
    assert config.model_path == Path(settings.speaker_verification_model_path).resolve()


@pytest.mark.parametrize("relative_path", ["../other.wav", "subdir/sample-1.wav", "samples.json"])
def test_enrollment_rejects_other_user_files(tmp_path: Path, relative_path: str) -> None:
    samples = tmp_path / "speaker_verification_samples"
    settings = Settings.model_construct(
        bootstrap_db_path=str(tmp_path / "companion.sqlite3"),
        speaker_whitelist_audio_paths=[str(samples / relative_path)],
    )

    with pytest.raises(ValueError):
        build_speaker_verification_runtime_config(settings)


def test_enrollment_rejects_redirected_sample_directory(tmp_path: Path) -> None:
    samples = tmp_path / "speaker_verification_samples"
    outside = tmp_path / "other"
    outside.mkdir()
    try:
        samples.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("当前系统不支持创建目录符号链接")
    settings = Settings.model_construct(
        bootstrap_db_path=str(tmp_path / "companion.sqlite3"),
        speaker_whitelist_audio_paths=[str(samples / "sample-1.wav")],
    )

    with pytest.raises(ValueError):
        build_speaker_verification_runtime_config(settings)


def test_user_recording_directory_cannot_supply_the_embedding_model(tmp_path: Path) -> None:
    settings = Settings.model_construct(
        bootstrap_db_path=str(tmp_path / "companion.sqlite3"),
        speaker_verification_model_path=str(tmp_path / "speaker_verification_samples" / "model.onnx"),
    )

    with pytest.raises(ValueError, match="必须位于仓库内"):
        build_speaker_verification_runtime_config(settings)
