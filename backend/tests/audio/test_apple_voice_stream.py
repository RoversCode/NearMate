"""在 Apple Silicon 上直接对照原始权重、参考图和分块音频。"""

from __future__ import annotations

import json
import os
import platform
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
VOICES = ROOT / "backend/data/streamvox/ckpts"
S2 = VOICES / "s2-pro-4b-gguf/ckpt"
BREEZE = VOICES / "breeze-tts-2-gguf/ckpt"
pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or platform.machine() != "arm64" or os.getenv("NEARMATE_TEST_MAC_MODELS") != "1",
    reason="需要原始模型、Apple Silicon 和 NEARMATE_TEST_MAC_MODELS=1",
)


@pytest.mark.parametrize("bits", [3, 4])
@pytest.mark.parametrize("group_size", [64, 128])
def test_weight_packing_preserves_row_boundaries_and_improves_error(bits, group_size):
    import mlx.core as mx
    from companion.audio.apple.voice_transformer import pack_q8

    rng = np.random.default_rng(2026)
    blocks = rng.integers(-127, 128, (129, 80, 34), dtype=np.int8)
    blocks[..., :2] = (
        rng.uniform(0.0001, 0.002, blocks.shape[:2]).astype(np.float16).view(np.int8).reshape(129, 80, 2)
    )
    blocks[0] = 0
    raw = blocks.view(np.uint8)
    w, scale, offset = pack_q8(raw, bits, group_size=group_size)
    assert w.shape == (129, 80 * bits)
    assert scale.shape == offset.shape == (129, 2560 // group_size)
    decoded = np.asarray(mx.dequantize(w, scale, offset, bits=bits, group_size=group_size))
    original = (blocks[:, :, 2:] * blocks[:, :, :2].view(np.float16)).reshape(129, -1)
    assert decoded.shape == original.shape
    assert np.array_equal(decoded[0], original[0])
    # 每组共享一对比例与偏移。不同组长有不同的误差下限，分别和 MLX 同布局比较。
    standard = mx.quantize(mx.array(original), group_size=group_size, bits=bits)
    reference = np.asarray(mx.dequantize(*standard, group_size=group_size, bits=bits))
    error = np.linalg.norm(decoded.astype("f") - original)
    assert error < 0.95 * np.linalg.norm(reference.astype("f") - original)
    if group_size == 64:
        assert error / np.linalg.norm(original.astype("f")) < (0.14 if bits == 3 else 0.073)


def test_calibrated_packing_does_not_cross_groups_or_mix_rows():
    import mlx.core as mx
    from companion.audio.apple.voice_transformer import pack_q8

    rng = np.random.default_rng(781)
    blocks = rng.integers(-127, 128, (3, 12, 34), dtype=np.int8)
    blocks[..., :2] = np.array([0.001], dtype=np.float16).view(np.int8)
    blocks[1, :4] = 0
    blocks[2, 4:8] = 0
    raw = blocks.view(np.uint8)
    importance = mx.array(np.linspace(0.01, 3, 384, dtype=np.float32))
    packed = pack_q8(raw, 3, importance, group_size=128)
    full = np.asarray(mx.dequantize(*packed, bits=3, group_size=128))
    for start in (0, 4, 8):
        sub = pack_q8(
            raw[:, start : start + 4].copy(), 3, importance[start * 32 : start * 32 + 128], group_size=128
        )
        actual = np.asarray(mx.dequantize(*sub, bits=3, group_size=128))
        np.testing.assert_array_equal(actual, full[:, start * 32 : start * 32 + 128])
    with pytest.raises(ValueError):
        pack_q8(raw[:, :6].copy(), 3, group_size=128)


def test_unrecognized_gguf_cannot_run_specialized_graph(tmp_path):
    from companion.audio.apple.voice_transformer import VoiceTransformer

    file = tmp_path / "fast_hf_q8_0.gguf"
    file.write_bytes(b"GGUF" + b"\\0" * 100)
    with pytest.raises(ValueError, match="摘要|版本"):
        VoiceTransformer(file)


def test_qwen_and_ernie_rotary_layout_and_s2_candidate_set():
    import mlx.core as mx
    from companion.audio.apple.voice_transformer import VoiceTransformer

    def group_sizes(layer):
        return tuple(
            width // layer[index][1].shape[1] for index, width in ((1, 2560), (4, 4096), (6, 2560), (7, 9728))
        )

    model = VoiceTransformer(S2 / "slow_hf_q8_0.gguf")
    try:
        assert model.head_rows == 4097
        assert model.head_dim == 128
        assert model.traditional is False
        assert all(group_sizes(layer) == (64, 64, 64, 128) for layer in model.layers)
        assert mx.get_active_memory() < 2850 * 1024**2
    finally:
        model.close()
    model = VoiceTransformer(S2 / "fast_hf_q8_0.gguf")
    try:
        assert model.head_rows == 4096
        assert model.traditional is True
        assert all(group_sizes(layer) == (64, 64, 128, 128) for layer in model.layers)
    finally:
        model.close()


def test_breeze_encoder_respects_padding_and_two_directions():
    from companion.audio.apple.breeze_text import BreezeTextEncoder
    from streamvox.models.breeze.ort import OrtGraph

    path = BREEZE / "text_encoder.onnx"
    ref = OrtGraph(path, "cpu")
    rng = np.random.default_rng(940)
    examples = []
    try:
        for n in (8, 37, 265):
            ids = rng.integers(10, 200000, (2, n), dtype=np.int64)
            ids[:, 1] = 256000
            mask = np.ones_like(ids)
            mask[0, -4:] = 0
            feeds = {"input_ids": ids, "attention_mask": mask}
            examples.append((feeds, ref.run(feeds)["embeddings"]))
    finally:
        ref.close()
    import mlx.core as mx

    before = mx.get_active_memory()
    encoder = BreezeTextEncoder(path)
    try:
        assert mx.get_active_memory() - before < 900 * 1024**2
        for feeds, expected in examples:
            actual = encoder.run(feeds)["embeddings"]
            similarity = np.sum(actual * expected, axis=-1) / (
                np.linalg.norm(actual, axis=-1) * np.linalg.norm(expected, axis=-1)
            )
            assert np.isfinite(similarity).all() and np.min(similarity) > 0.99995
    finally:
        encoder.close()


def test_breeze_codec_keeps_every_streaming_state_and_resets():
    import mlx.core as mx
    from companion.audio.apple.breeze_codec import BreezeCodec
    from streamvox.models.breeze.ort import OrtGraph

    path = BREEZE / "decoder_step.onnx"
    spec = json.loads((BREEZE / "codec_metadata.json").read_text())["state_specs"]
    ref = OrtGraph(path, "cpu")
    codec = BreezeCodec(path)
    rng = np.random.default_rng(2026)
    initial = {s["name"]: np.zeros(s["shape"], dtype=np.float32) for s in spec}
    a = b = initial
    try:
        for i in range(76):
            feeds = {
                "codes": rng.integers(0, 2048, size=(1, 1, 16), dtype=np.int64),
                "position": np.array([i], np.int64),
            }
            expected = ref.run({**feeds, **a})
            actual = codec.run({**feeds, **b})
            assert actual["audio"].shape == (1, 1920)
            assert np.isfinite(actual["audio"]).all()
            assert np.corrcoef(actual["audio"].ravel(), expected["audio"].ravel())[0, 1] > 0.993
            a = {k: expected["next_" + k] for k in a}
            b = {k: actual["next_" + k] for k in b}
            if i == 0:
                first = feeds, actual["audio"]
        reset = codec.run({**first[0], **initial})
        np.testing.assert_allclose(reset["audio"], first[1], atol=1e-5)
        assert all(isinstance(x, mx.array) for x in b.values())
    finally:
        codec.close()
        ref.close()


def test_s2_resume_after_serialization_cross_thread_and_legacy_cache(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import yaml
    from streamvox import TTSEngine
    from streamvox.models.s2_pro.runtime import (
        deserialize_prompt_asset,
        serialize_prompt_asset,
    )

    monkeypatch.setenv("STREAMVOX_HOME", str(tmp_path))
    monkeypatch.delenv("NEARMATE_MAC_TTS_REFERENCE", raising=False)
    engine = TTSEngine(
        model=str(S2.parent),
        device="cpu",
        llama_backend="metal",
        onnx_provider="cpu",
        verify_model_sha256=True,
    )
    try:
        assert engine.runtime_info.metadata.get("apple_streaming") is True
        role = ROOT / "backend/data/character-cards/huohua"
        binding = yaml.safe_load((role / "card.yaml").read_text())["meta"]["voice_binding"]
        prompt = engine.make_prompt(
            role_name="sample",
            audio_path=str(role / "voice/reference.wav"),
            prompt_text=binding["prompt_text"],
            persist=True,
        )
        engine.prepare_streaming_role("sample")
        assert engine.runtime.decoder.metal_thread is True
        assert prompt.decoder_tail_codes.size == 0
        assert len(prompt.slow_prefix_state) < 64 * 1024
        recovered = deserialize_prompt_asset(serialize_prompt_asset(prompt))

        def speak(asset):
            chunks = list(engine.stream("我听见了。", role_name=asset))
            assert 0 < len(chunks[0]) <= 8 * 2048 and all(np.isfinite(c).all() for c in chunks)
            return np.concatenate(chunks)

        first = speak(recovered)
        assert first.size > 12000
        recovered.slow_prefix_state = b"legacy-state"
        with ThreadPoolExecutor(max_workers=1) as worker:
            again = worker.submit(speak, recovered).result(timeout=60)
        np.testing.assert_allclose(first, again, atol=1e-4)
        # 已准备同名角色时每句不再读取一次大体积的历史状态。删除后不能播旧音色。
        interrupted = engine.stream("我想与你谈谈今天的计划。", role_name="sample")
        next(interrupted)
        interrupted.close()
        with monkeypatch.context() as changes:
            changes.setattr(engine.prompt_cache, "load", lambda *_: pytest.fail("重复读取音色"))
            np.testing.assert_allclose(first, speak("sample"), atol=1e-4)
        engine.del_roles("sample")
        with pytest.raises(ValueError, match="does not exist"):
            speak("sample")
        assert not engine.runtime.decoder.stream_subscribers
    finally:
        engine.shutdown()


def test_s2_small_chunks_preserve_ort_audio_and_convolution_history(monkeypatch):
    """同一组语音码以 6+4+... 代替 21 帧送入时，音频和历史边界应连续。"""
    from streamvox.models.s2_pro.codec import TrueStreamingCodecDecoderOrtRuntime

    def decoder(providers):
        return TrueStreamingCodecDecoderOrtRuntime(
            S2,
            providers=providers,
            decode_name="codec_decode_stream.onnx",
            meta_name="codec_true_streaming_meta.json",
        )

    monkeypatch.delenv("NEARMATE_MAC_TTS_REFERENCE", raising=False)
    codes = np.random.default_rng(7).integers(0, 4096, (1, 10, 53), dtype=np.int64)
    ref = decoder(["CPUExecutionProvider"])
    expected = ref.decode_codes(codes)
    fast = decoder(["MLX", "CPUExecutionProvider"])
    assert fast.apple is not None
    actual = [fast.decode_codes(codes[..., :6])]
    for i in range(6, codes.shape[-1], 4):
        actual.append(fast.decode_codes(codes[..., i : i + 4]))
    actual = np.concatenate(actual, axis=-1)
    assert fast.apple is not None
    import mlx.core as mx

    assert isinstance(fast._metal_state["quantizer_post_transformer_k_cache"], mx.array)
    assert actual.shape == expected.shape == (1, 1, 53 * 2048)
    assert np.isfinite(actual).all()
    assert np.corrcoef(actual.ravel(), expected.ravel())[0, 1] > 0.995
    snapshot = fast.snapshot_decode_state()
    assert {key: state.shape for key, state in snapshot.items()} == {
        key: state.shape for key, state in ref.snapshot_decode_state().items()
    }
    ref.restore_decode_state(snapshot)
    continuation = ref.decode_codes(codes[..., :4])

    # 模拟图执行失败，检查 CPU 在同一个位置继续，不能重放开头。
    def fail(*args):
        raise RuntimeError("forced fallback")

    monkeypatch.setattr(fast.apple, "run", fail)
    resumed = fast.decode_codes(codes[..., :4])
    assert fast.apple is None and fast._metal_state is None
    np.testing.assert_allclose(resumed, continuation, atol=1e-5)


@pytest.mark.parametrize("cfg", [True, False])
@pytest.mark.parametrize("top_k,top_p", [(0, 0.93), (3, 1.0), (127, 0.55)])
def test_breeze_sampling_retains_top_k_ties_and_official_order(cfg, top_k, top_p):
    import mlx.core as mx
    from companion.audio.apple.breeze_depth import depth_probabilities
    from streamvox.models.breeze.sampling import sampling_probabilities

    rng = np.random.default_rng(335)
    for scores in (rng.standard_normal(2048).astype("f"), np.ones(2048, "f")):
        reference = sampling_probabilities(scores, temperature=0.7, top_k=top_k, top_p=top_p, cfg_depth=cfg)
        actual = depth_probabilities(mx.array(scores), 0.7, top_k, top_p, cfg)
        actual = np.asarray(actual)
        if not np.array_equal(actual > 0, reference > 0):
            # 串行与并行 float32 前缀和在 0.93 附近相差约 7e-7。只允许边界
            # 的一个候选不同，并以 float64 的累计概率复核，没有改动的项占比相同。
            assert cfg and top_k == 0
            assert np.count_nonzero((actual > 0) != (reference > 0)) == 1
            full = sampling_probabilities(scores, temperature=0.7, top_k=0, top_p=1, cfg_depth=True)
            order = np.argsort(-full, kind="stable")
            cumulative = np.cumsum(full[order], dtype=np.float64)
            assert np.min(np.abs(cumulative - top_p)) < 1e-6
            full[order[1:][cumulative[:-1] > top_p]] = 0
            reference = full / full.sum()
        np.testing.assert_allclose(actual, reference, atol=1e-6)


def test_breeze_cross_thread_instruction_reset_and_cancellation(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import yaml
    from streamvox import TTSEngine

    monkeypatch.setenv("STREAMVOX_HOME", str(tmp_path))
    monkeypatch.delenv("NEARMATE_MAC_TTS_REFERENCE", raising=False)
    engine = TTSEngine(
        model=str(BREEZE.parent),
        device="cpu",
        llama_backend="metal",
        onnx_provider="cpu",
        verify_model_sha256=True,
    )
    try:
        assert engine.runtime_info.metadata.get("apple_streaming") is True
        assert engine.runtime_info.metadata["text_encoder_backend"] == "mlx"
        assert engine.runtime_info.metadata["generation_backend"] == "mlx"
        role = ROOT / "backend/data/character-cards/huohua"
        binding = yaml.safe_load((role / "card.yaml").read_text())["meta"]["voice_binding"]
        prompt = engine.make_prompt(
            role_name="sample",
            audio_path=str(role / "voice/reference.wav"),
            prompt_text=binding["prompt_text"],
            persist=True,
        )
        engine.prepare_streaming_role("sample")
        assert engine.runtime.audio_encoder is None

        def stream(**options):
            return engine.stream("我听见了。", role_name=prompt, seed=42, max_new_tokens=6, **options)

        interrupted = stream()
        try:
            first = next(interrupted)
            assert np.isfinite(first).all()
        finally:
            interrupted.close()

        def speak(**options):
            chunks = list(stream(**options))
            assert len(chunks) and all(np.isfinite(c).all() for c in chunks)
            return np.concatenate(chunks)

        with ThreadPoolExecutor(max_workers=1) as worker:
            repeated = worker.submit(speak).result(timeout=90)
            np.testing.assert_allclose(first, repeated[: first.size], atol=1e-4)
            assert (
                worker.submit(speak, instruction="轻声说", cfg_scale=2.0, depth_top_p=0.87, chunk_frames=3)
                .result(timeout=90)
                .size
                > 0
            )
            assert worker.submit(speak, do_sample=False).result(timeout=90).size > 0
        np.testing.assert_allclose(speak(), repeated, atol=1e-4)
    finally:
        engine.shutdown()


def test_breeze_mapped_audio_embedding_preserves_original_table():
    from companion.audio.apple.breeze_stream import BreezeAudioEmbedding
    from streamvox.models.breeze.ort import OrtGraph

    path = BREEZE / "audio_embedding.onnx"
    ref, fast = OrtGraph(path, "cpu"), BreezeAudioEmbedding(path)
    rng = np.random.default_rng(77)
    try:
        for frames in (1, 9, 191):
            codes = rng.integers(0, 2051, (1, frames, 16), dtype=np.int64)
            codes[0, 0, :] = 2049
            feeds = {"codes": codes}
            expected = ref.run(feeds)["embeddings"]
            np.testing.assert_allclose(fast.run(feeds)["embeddings"], expected, rtol=2e-6, atol=1e-6)
    finally:
        fast.close()
        ref.close()


def test_breeze_backbone_prefill_incremental_and_two_sequences():
    from companion.audio.apple.breeze_backbone import BreezeBackbone
    from streamvox.models.breeze.llama import LlamaDecoder

    path = BREEZE / "backbone.gguf"
    ref = LlamaDecoder(path, backend="metal", n_ctx=256, n_seq_max=2, embeddings=True)
    steps = []
    rng = np.random.default_rng(734)
    try:
        for length, positions, seq, output in [
            (124, [0], [0], False),
            (10, [124], [0], True),
            (19, [0], [1], True),
            (1, [134, 19], [0, 1], True),
            (1, [135, 20], [0, 1], True),
        ]:
            feeds = {
                "embeddings": rng.normal(0, 0.1, (len(seq), length, 2048)).astype(np.float32),
                "positions": positions,
                "sequence_ids": seq,
                "output": output,
            }
            steps.append((feeds, ref.decode(**feeds)))
    finally:
        ref.close()

    model = BreezeBackbone(path, 256)
    try:
        for inputs, reference in steps:
            actual = model.decode(**inputs)
            for name in ("hidden", "logits"):
                if reference[name] is None:
                    assert actual[name] is None
                else:
                    scores, target = actual[name], reference[name]
                    similarities = (scores * target).sum(-1) / (
                        np.linalg.norm(scores, axis=-1) * np.linalg.norm(target, axis=-1)
                    )
                    assert np.min(similarities) > 0.998, (name, similarities)
        model.remove_sequence(0, 124)
        restored = model.decode(**steps[1][0])
        model.reset()
        model.decode(**steps[0][0])
        actual = model.decode(**steps[1][0])
        np.testing.assert_allclose(restored["logits"], actual["logits"], atol=1e-4)
    finally:
        model.close()
