"""内存映射缓存只包含固定的合并权重。非 Apple 机器上也检查文件发布与回退。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def cache(tmp_path, monkeypatch):
    from companion.audio.voxturn import weights

    payload = b"verified payload"
    monkeypatch.setattr(weights, "_PACKED_BYTES", len(payload))
    monkeypatch.setattr(weights, "_PACKED_SHA256", hashlib.sha256(payload).hexdigest())
    return weights, tmp_path / weights.FILENAME, payload


def test_only_a_complete_pinned_cache_can_be_published(cache):
    weights, path, blob = cache
    path.write_bytes(b"x" * len(blob))
    assert weights.verified_cache(path.parent) is None
    assert weights.publish(path.parent, lambda p: p.write_bytes(b"bad")) is None
    assert path.read_bytes() == b"x" * len(blob)
    assert weights.publish(path.parent, lambda p: p.write_bytes(blob)) == path
    assert weights.verified_cache(path.parent) == path
    assert sorted(path.parent.iterdir()) == [path]


def test_cache_never_follows_links_or_overwrites_external_files(cache):
    weights, path, blob = cache
    original = path.with_name("other")
    original.write_bytes(blob)
    path.symlink_to(original)
    assert weights.verified_cache(path.parent) is None
    assert (
        weights.publish(path.parent, lambda p: pytest.fail("不能通过链接发布缓存"))
        is None
    )
    assert original.read_bytes() == blob and path.is_symlink()


def test_cache_can_be_skipped_on_low_space_or_errors(cache, monkeypatch):
    weights, path, _ = cache

    def no_write(p):
        p.write_bytes(b"incomplete")
        raise OSError("disk full")

    assert weights.publish(path.parent, no_write) is None
    assert not list(path.parent.iterdir())
    monkeypatch.setattr(weights, "disk_usage", lambda _: SimpleNamespace(free=0))
    assert (
        weights.publish(path.parent, lambda p: pytest.fail("空间不足时无需转换"))
        is None
    )


def test_cache_layout_checks_numeric_layer_order(cache):
    weights, _, _ = cache
    example = (
        {"layers.10.fc1": 1, "layers.2.fc1": 2},
        {"norm.weight": 3},
        {"linear_1": 4},
    )
    packed = weights.pack(*example)
    assert sorted(packed) == [
        "audio.layers.02.fc1",
        "audio.layers.10.fc1",
        "bridge.linear_1",
        "decoder.norm.weight",
    ]
    assert weights.unpack(packed) == example


@pytest.mark.skipif(not os.getenv("NEARMATE_VOX_TEST"), reason="需要本地 VoxTurn 资产")
def test_real_process_cache_is_identical_on_first_use_reload_and_repair(tmp_path):
    import subprocess

    import mlx.core as mx
    import numpy as np
    from companion.audio.voxturn.metal import MetalTurn

    source = Path(os.environ["NEARMATE_VOX_TEST"]).resolve(strict=True)
    folder = tmp_path / "model"
    folder.mkdir()
    for name in ("q", "vox"):
        subprocess.run(["/bin/cp", "-cR", source / name, folder], check=True)
    signal = np.random.default_rng(321).integers(-3000, 3000, 128000, dtype=np.int16)
    base = MetalTurn(folder).predict(signal)
    mx.clear_cache()
    assert not list(folder.glob("*.safetensors"))
    from companion.audio.voxturn.weights import FILENAME

    location = folder / FILENAME
    original_inode = None
    for mode in ("initial", "read", "repair"):
        if mode == "repair":
            with location.open("r+b") as file:
                file.seek(-1, 2)
                replaced = file.read(1)[0] ^ 1
                file.seek(-1, 2)
                file.write(bytes([replaced]))
        ref = MetalTurn(folder, cache=True)
        assert ref.predict(signal) == base
        assert ref.mapped
        assert list(folder.glob("*.safetensors")) == [location]
        if mode == "read":
            assert location.stat().st_ino == original_inode
        else:
            original_inode = location.stat().st_ino
        del ref
        mx.clear_cache()


def test_parent_owns_the_conversion_scratch_even_when_child_dies(cache):
    weights, path, blob = cache
    with weights.staging(path.parent) as scratch:
        assert scratch.parent == path.parent
        (scratch / weights.FILENAME).write_bytes(blob[:4])
        assert weights.verified_cache(path.parent) is None
    assert not scratch.exists()
    with weights.staging(path.parent) as scratch:
        assert (
            weights.publish(path.parent, lambda p: p.write_bytes(blob), scratch=scratch)
            == path
        )
    assert not scratch.exists() and weights.verified_cache(path.parent) == path


def test_incompatible_precision_never_writes_a_large_cache(cache, monkeypatch):
    weights, path, blob = cache
    monkeypatch.setattr(weights, "_PROBE_SHA256", hashlib.sha256(blob).hexdigest())

    def writer(p):
        p.write_bytes(blob)

    assert (
        weights.publish(path.parent, writer, probe=memoryview(b"incompatible")) is None
    )
    assert not list(path.parent.iterdir())
    assert weights.publish(path.parent, writer, probe=memoryview(blob)) == path


def test_cache_hit_only_submits_the_packed_matrices_and_selected_rows_to_metal(
    tmp_path, monkeypatch
):
    mx = pytest.importorskip("mlx.core")
    import numpy as np
    from companion.audio.voxturn import metal, weights

    (tmp_path / "q").mkdir()
    (tmp_path / "vox").mkdir()
    vocab = mx.array([[0.7, -0.6], [1.9, -2.6], [0.01, 0.3], [-123, 150]], mx.bfloat16)
    head = mx.array([[1.2, -2.0]], mx.float32)
    bias = mx.array([0.4], mx.float32)
    mx.save_safetensors(
        str(tmp_path / "q/model.safetensors"),
        {"model.language_model.embed_tokens.weight": vocab},
    )
    mx.save_safetensors(
        str(tmp_path / "vox/voxturn-v1.safetensors"),
        {"head.weight": head, "head.bias": bias},
    )
    path = tmp_path / weights.FILENAME
    mx.save_safetensors(str(path), weights.pack(*[{"w": mx.ones(2, mx.float16)}] * 3))
    ids = {"head": [3, 1, 1], "tail": [2, 0], "positions": [0, 1]}
    monkeypatch.setattr(metal, "inputs", lambda *_: ids)
    monkeypatch.setattr(weights, "verified_cache", lambda _: path)
    opened = []
    original = metal._open

    def track(source, mapped):
        opened.append(source)
        return original(source, mapped)

    monkeypatch.setattr(metal, "_open", track)
    model = metal.MetalTurn(tmp_path, cache=True)
    assert model.mapped
    assert opened == [path]
    assert model.head.dtype == model.bias.dtype == mx.float32
    np.testing.assert_array_equal(np.asarray(model.head), np.asarray(head))
    np.testing.assert_array_equal(np.asarray(model.bias), np.asarray(bias))
    for name, value in (("head", model.start), ("tail", model.last)):
        old = vocab[mx.array(ids[name])].astype(mx.float16)[None, :, :]
        np.testing.assert_array_equal(np.asarray(value), np.asarray(old))
