"""MOSS controls are optional and identical for character previews and conversations."""

from types import SimpleNamespace

import pytest
from companion.audio.providers.tts_provider import StreamVoxProviderConfig, StreamVoxTtsProvider
from companion.audio.streamvox_inference_options import normalize_streamvox_inference_options

MODEL = "moss-tts-nano-onnx"


def test_existing_mode_seed_and_cross_model_controls():
    assert normalize_streamvox_inference_options(MODEL, {}) == {"mode": 0}
    assert normalize_streamvox_inference_options(
        MODEL, {"icl": True, "mode": 1, "seed": 7, "temperature": 0.6}
    ) == {"mode": 1}


def test_moss_synthesis_rules_applied_in_preview_and_conversation():
    wanted = {
        "max_length": 50,
        "phrase_mode": "original",
        "mode": 0,
        "audio_top_p": 0.94,
        "text_temperature": 1.1,
        "audio_temperature": 0.92,
        "audio_repetition_penalty": 1.1,
        "do_sample": True,
        "audio_top_k": 25,
    }
    raw = {**wanted, "seed": 777, "cfg_scale": 1.25, "language": "auto"}
    provider = StreamVoxTtsProvider(
        engine=SimpleNamespace(runtime=SimpleNamespace(sample_rate=24000), list_voices=lambda: ["role"]),
        role_name="role",
        config=StreamVoxProviderConfig(model=MODEL, streamvox_seed=42, inference_options=raw),
    )
    assert normalize_streamvox_inference_options(MODEL, raw) == wanted
    assert provider._stream_inference_kwargs() == dict(wanted, seed=42)


@pytest.mark.parametrize(
    "raw",
    [
        {"phrase_mode": "other"},
        {"max_length": False},
        {"max_length": 0},
        {"text_temperature": 0},
        {"audio_top_p": 2},
        {"do_sample": "yes"},
        {"audio_repetition_penalty": float("nan")},
        {"mode": True},
        {"mode": 0.0},
    ],
)
def test_moss_normalizes_only_valid_values(raw):
    with pytest.raises((ValueError, TypeError)):
        normalize_streamvox_inference_options(MODEL, raw)


def test_moss_allows_explicit_end_guard_for_sampled_cloning():
    for toggle in [True, False]:
        data = {"mode": 0, "end_guard": toggle}
        assert normalize_streamvox_inference_options(MODEL, data) == data
    for data in [{"mode": 1, "end_guard": True}, {"do_sample": False, "end_guard": True}, {"end_guard": 1}]:
        with pytest.raises((TypeError, ValueError)):
            normalize_streamvox_inference_options(MODEL, data)


def test_moss_packet_overrides_and_role_seed_are_independent():
    value = {"mode": 0, "first_chunk_frames": 1, "steady_chunk_frames": 4}
    assert normalize_streamvox_inference_options(MODEL, dict(value, seed=7)) == value
    with pytest.raises(ValueError):
        normalize_streamvox_inference_options(MODEL, {"steady_chunk_frames": 0})
