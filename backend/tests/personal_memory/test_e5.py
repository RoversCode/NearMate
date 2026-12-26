"""语义检索必须与发布权重的官方池化约定一致，不能把填充词带入平均值。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest
from companion.personal_memory.e5 import E5Encoder, mean_pool


def test_masked_pooling_normalizes_only_visible_tokens():
    hidden = np.array([[[1, 2], [2, 2], [100, 200]]], dtype=np.float32)
    actual = mean_pool(hidden, np.array([[1, 1, 0]]))
    np.testing.assert_allclose(actual, [[0.6, 0.8]], atol=1e-6)


@pytest.mark.parametrize("bad", [float("inf"), float("nan"), 0.0])
def test_reject_unusable_vectors(bad):
    with pytest.raises(ValueError):
        mean_pool(np.full((2, 1, 384), bad), np.ones((2, 1)))


@pytest.mark.skipif(not os.getenv("NEARMATE_E5_TEST"), reason="optional real E5 model comparison")
def test_local_encoder_matches_official_onnx():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    root = Path(os.environ["NEARMATE_E5_TEST"])
    texts = ["午饭吃什么？", "I prefer short answers.", "日曜日は何をしますか？", "天气 " * 115]
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=256)
    tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    ref = ort.InferenceSession(str(root / "onnx/model.onnx"), opts, providers=["CPUExecutionProvider"])
    backends = ["int8"]
    if sys.platform == "darwin":
        backends.append("mlx")
    if "CUDAExecutionProvider" in ort.get_available_providers():
        backends.append("cuda")
    for backend in backends:
        encoder = E5Encoder(root, backend)
        for prefix in ["query", "passage"]:
            batch = tokenizer.encode_batch([f"{prefix}: {s}" for s in texts])
            ids = np.array([item.ids for item in batch], dtype=np.int64)
            mask = np.array([item.attention_mask for item in batch], dtype=np.int64)
            hidden = ref.run(
                None,
                {
                    "input_ids": ids,
                    "attention_mask": mask,
                    "token_type_ids": np.zeros_like(ids),
                },
            )[0]
            expected = mean_pool(hidden, mask)
            actual = encoder.encode(texts, query=prefix == "query")
            assert actual.shape == (4, 384) and actual.dtype == np.float32
            np.testing.assert_allclose(np.linalg.norm(actual, axis=1), 1.0, atol=1e-5)
            assert (actual * expected).sum(axis=1).min() > (0.975 if backend == "int8" else 0.999)
            single = encoder.encode(texts[:1], query=prefix == "query")
            assert (single * expected[:1]).sum() > (0.975 if backend == "int8" else 0.999)


def test_both_accelerated_encoders_use_the_same_pinned_fp16_artifact(monkeypatch, tmp_path):
    from companion.personal_memory import e5_assets

    assets = []
    monkeypatch.setattr(e5_assets, "E5Encoder", lambda _, backend: backend)

    def collect(urls, destination, size_bytes, sha256, **kwargs):
        assert urls[0].startswith("https://www.modelscope.cn/") and "Revision=" in urls[0]
        assert urls[1].startswith("https://huggingface.co/") and "/main/" not in urls[1]
        assets.append((destination.relative_to(tmp_path).as_posix(), size_bytes, sha256))

    monkeypatch.setattr(e5_assets, "download_fixed_asset", collect)
    for backend in ["mlx", "cuda", "int8"]:
        assert (
            e5_assets.load_encoder(
                tmp_path, backend, download=True, progress=lambda _: None, is_cancelled=lambda: False
            )
            == backend
        )
    assert assets[:2] == assets[2:4]
    assert assets[1][0] == "onnx/model_O4.onnx"
    assert assets[5][0] == "onnx/model_qint8_avx512_vnni.onnx"
    assert e5_assets.size_mb("mlx") == 252 and e5_assets.size_mb("int8") == 135


def test_offline_startup_never_downloads_an_absent_model(tmp_path, monkeypatch):
    from companion.personal_memory import e5_assets

    monkeypatch.setattr(e5_assets, "download_fixed_asset", lambda *_, **kw: pytest.fail("unexpected download"))
    with pytest.raises(ValueError, match="不存在"):
        e5_assets.load_encoder(
            tmp_path, "mlx", download=False, progress=lambda _: None, is_cancelled=lambda: False
        )
