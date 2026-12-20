"""仅在进程内复用同一份未变化的语音模型摘要。"""

import hashlib
import os
from pathlib import Path

import pytest


def test_hash_once_for_same_verified_file_and_invalidate_on_replace(tmp_path, monkeypatch):
    from companion.audio.apple import model_files

    model = tmp_path / "语音模型.gguf"
    model.write_bytes(b"ab" * 200)
    original = model.stat()
    reads = []
    digest = hashlib.file_digest

    def track(file, *args, **kwargs):
        reads.append(file.name)
        return digest(file, *args, **kwargs)

    monkeypatch.setattr(hashlib, "file_digest", track)
    expected = hashlib.sha256(model.read_bytes()).hexdigest()
    assert model_files.sha256_file(model) == expected
    assert model_files.sha256_file(str(model)) == expected
    assert len(reads) == 1

    other = tmp_path / "new"
    other.write_bytes(b"cd" * 200)
    os.utime(other, ns=(original.st_atime_ns, original.st_mtime_ns))
    other.replace(model)
    assert model_files.sha256_file(model) != expected
    model.write_bytes(b"ef" * 200)
    assert model_files.sha256_file(model) == hashlib.sha256(b"ef" * 200).hexdigest()
    assert len(reads) == 3
    model.unlink()
    with pytest.raises(FileNotFoundError):
        model_files.sha256_file(model)


def test_change_during_hash_is_rejected_and_not_cached(tmp_path, monkeypatch):
    from companion.audio.apple import model_files

    model = tmp_path / "model.bin"
    model.write_bytes(b"original")
    digest = hashlib.file_digest

    def mutate(file, *args, **kwargs):
        result = digest(file, *args, **kwargs)
        model.write_bytes(b"unexpected")
        return result

    with monkeypatch.context() as changes:
        changes.setattr(hashlib, "file_digest", mutate)
        with pytest.raises(OSError, match="变化"):
            model_files.sha256_file(model)
    assert model_files.sha256_file(model) == hashlib.sha256(model.read_bytes()).hexdigest()


def test_verify_parallel_fails_closed_and_order_is_input_order(tmp_path: Path):
    from companion.audio.apple import model_files

    files = [tmp_path / str(i) for i in range(10)]
    for i, file in enumerate(files):
        file.write_bytes(bytes(i + 1))
    assert model_files.file_digests(files) == [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
    files[3].unlink()
    with pytest.raises(FileNotFoundError):
        model_files.file_digests(files)


def test_setup_verification_is_cancellable_and_reused_by_the_sdk(tmp_path, monkeypatch):
    from companion.audio.apple import model_files

    model = tmp_path / "large.gguf"
    model.write_bytes(b"a" * (4 * 1024**2))
    checks = []

    def stop():
        checks.append(1)
        if len(checks) == 3:
            raise InterruptedError("cancel")

    with pytest.raises(InterruptedError):
        model_files.sha256_file(model, check_cancelled=stop)
    expected = model_files.sha256_file(model, check_cancelled=lambda: None)
    assert expected == hashlib.sha256(model.read_bytes()).hexdigest()
    monkeypatch.setattr(hashlib, "file_digest", lambda *args: pytest.fail("重复读取相同的模型文件"))
    assert model_files.sha256_file(model) == expected


def test_real_time_tokenizer_can_warm_before_the_first_turn(tmp_path, monkeypatch):
    from companion.realtime import text_tokenizer

    fixture = tmp_path / "tokenizer.json"
    fixture.write_text("{}")
    loads = []
    monkeypatch.setattr(text_tokenizer, "DEFAULT_TOKENIZER_PATH", fixture)
    monkeypatch.setattr(
        text_tokenizer,
        "Tokenizer",
        type("Tokenizer", (), {"from_file": staticmethod(lambda path: loads.append(path) or object())}),
    )
    text_tokenizer._load_default_tokenizer.cache_clear()
    try:
        text_tokenizer.prewarm_text_tokenizer()
        text_tokenizer.prewarm_text_tokenizer()
        assert loads == [str(fixture)]
    finally:
        text_tokenizer._load_default_tokenizer.cache_clear()
