"""Only completed, playable turns may replace the machine-specific reference."""

from types import SimpleNamespace

import pytest


@pytest.fixture
def sample(monkeypatch, tmp_path):
    from companion.audio.apple import conversation as c

    manifest = tmp_path / "manifest.json"
    manifest.write_text("verified test model")
    pin = dict(model_id="voice", format="streamvox.apple.1", manifest_sha256=c.cached_sha256(manifest))
    engine = SimpleNamespace(model="voice", model_dir=tmp_path, actual_backends={"mlx": ["talker"]})
    monkeypatch.setattr(c, "_recent", {})
    monkeypatch.setattr(c, "REFERENCE", {pin["manifest_sha256"]: (c.RealtimeAssessment(36, 0.89, 210, 0), 70)})
    monkeypatch.setattr(c, "detect", lambda: SimpleNamespace(name="Apple M5", total_mib=16384, available_mib=12000))
    return c, pin, engine


def test_model_revision_and_machine_bound_reporting(sample, monkeypatch):
    c, pin, _ = sample
    first = c.assessment(pin)
    assert first["supported"] and first["source"] == "reference" and first["same_hardware"]
    assert first["samples"] == 36 and first["onset_ms"] == 210
    assert c.assessment(dict(pin, manifest_sha256="1" * 64)) is None
    assert c.assessment(dict(pin, format="universal")) is None
    monkeypatch.setattr(c, "detect", lambda: SimpleNamespace(name="Apple M2", total_mib=8192, available_mib=6500))
    assert c.assessment(pin)["same_hardware"] is False
    monkeypatch.setattr(c, "detect", lambda: None)
    assert c.assessment(pin) is None


def test_real_first_sound_and_uncovered_audio_supersede_a_reference(sample):
    c, pin, engine = sample
    gate = SimpleNamespace(voice_start_sample=6500, trimmed_samples=3300)
    for _ in range(3):
        assert c.assessment(pin)["source"] == "reference"
        turn = c.begin(engine, start=1.0)
        turn.observe(1.1, 32000, 16000, gate)
        turn.observe(2.25, 32000, 16000, gate)
        c.record(turn.finish())
    actual = c.assessment(pin)
    assert actual["source"] == "session" and actual["samples"] == 3
    assert actual["onset_ms"] == 300 and actual["rtf"] == pytest.approx(1.25 / 2.20625, abs=0.0001)
    assert "hot_packet_ms" not in actual
    assert actual["interruptions"] == 3 and not actual["supported"]
    for _ in range(12):
        turn = c.begin(engine, start=1)
        turn.observe(1.11, 96000, 16000, gate)
        c.record(turn.finish())
    assert c.assessment(pin)["samples"] == 12 and c.assessment(pin)["supported"]


def test_no_measurement_from_cancelled_silent_or_non_metal_playback(sample):
    c, pin, engine = sample
    gate = SimpleNamespace(voice_start_sample=0, trimmed_samples=0)
    for _ in range(4):
        turn = c.begin(engine, start=1.0)
        turn.observe(1.05, 96000, 16000, gate)
        assert c.begin(engine, start=1.0).finish() is None
    assert c.assessment(pin)["source"] == "reference"
    engine.actual_backends = {}
    assert c.begin(engine, start=1.0) is None


def test_published_apple_tts_models_have_bound_timings(monkeypatch):
    from companion.audio.apple import conversation as c
    from streamvox.assets.apple import catalog

    monkeypatch.setattr(c, "detect", lambda: SimpleNamespace(name="Apple M5", total_mib=16384, available_mib=12000))
    monkeypatch.setattr(c, "_recent", {})
    models = {key: c.assessment(pin) for key, pin in catalog().items() if key != "qwen3-asr-0.6b"}
    # The published universal wheel does not need the standalone Mac variant.
    import platform
    import sys

    realtime = "breeze-tts-2-realtime-apple"
    assert len(c.REFERENCE) == 7
    if sys.platform == "darwin" and platform.machine() == "arm64":
        assert len(models) == 7 and models[realtime]["supported"]
    else:
        assert len(models) in {6, 7}
        if realtime in models:
            assert models[realtime]["supported"]
    assert all(v and v["hot_packet_ms"] > 0 and v["source"] == "reference" for v in models.values())
    assert models["moss-tts-nano-onnx"]["supported"]
    assert models["qwen3-tts-clone-0.6b-gguf"]["supported"]
    assert models["qwen3-tts-clone-1.7b-gguf"]["supported"]
    assert models["voxcpm2-gguf"]["supported"]
    assert not models["s2-pro-4b-gguf"]["supported"]
    assert not models["breeze-tts-2-gguf"]["supported"]


def test_audio_worker_measurement_crosses_bridge_once_and_stays_private(sample):
    from queue import Queue

    from companion.realtime.assistant_events import RuntimeEvent
    from companion.realtime.assistant_process_bridge import AssistantProcessBridge

    c, pin, engine = sample
    gate = SimpleNamespace(voice_start_sample=0, trimmed_samples=0)
    events = []
    for _ in range(3):
        turn = c.begin(engine, 1.0)
        turn.observe(1.55, 64000, 16000, gate)
        data = turn.finish()
        assert set(data) == {"manifest", "elapsed_ms", "audio_ms", "onset_ms", "gap_ms"}
        events.append(RuntimeEvent(type="assistant.tts_timing", source="assistant_output_lanes", payload=data))
    assert c.assessment(pin)["source"] == "reference"
    events.append(RuntimeEvent(type="assistant.tts_timing", source="assistant_output_lanes", payload={}))
    bridge = AssistantProcessBridge(
        assistant_runtime=SimpleNamespace(drain_events=lambda: events),
        assistant_request_queue=Queue(),
        assistant_control_queue=Queue(),
        event_queue=Queue(),
        audio_output_scheduler=SimpleNamespace(),
    )
    assert bridge.drain_assistant_runtime_once()
    assert bridge.event_queue.empty()
    assert c.assessment(pin)["samples"] == 3
    assert c.assessment(pin)["source"] == "session"
    assert c.assessment(pin)["onset_ms"] == 550
    assert c.assessment(pin)["supported"]


def test_memory_notice_uses_live_estimate_without_switching_models(sample):
    c, pin, _ = sample
    pin = dict(pin, min_working_mib=7168)
    device = SimpleNamespace(name="Apple M5", total_mib=16384, available_mib=4096)
    result = c.assessment(pin, device=device)
    assert "4.0 GiB" in result["memory_note"] and "7.0 GiB" in result["memory_note"]
    assert result["supported"] and result["samples"] == 36
    assert "memory_note" not in c.assessment(pin, device=device, active=True)
    device.available_mib = 8000
    assert "memory_note" not in c.assessment(pin, device=device)
