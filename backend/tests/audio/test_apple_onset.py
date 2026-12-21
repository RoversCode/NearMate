"""Cover onset protection, available samples after trimming and fast playback by delivery traces."""

from types import SimpleNamespace

import numpy as np
import pytest

from companion.audio.leading_silence_gate import LeadingSilenceGate
from companion.audio.providers import tts_provider as tts


def pcm(rate, ms, value):
    return np.full(round(rate * ms / 1000), value, dtype="<i2").tobytes()


@pytest.mark.parametrize("rate", [16000, 24000, 44100, 48000])
def test_only_quiet_prefix_is_removed_across_split_frames(rate):
    gate = LeadingSilenceGate(rate, adaptive=True)
    quiet = pcm(rate, 360, 0)
    # Much quieter than the main onset. A faint consonant followed by a pause must survive.
    breath = pcm(rate, 25, 23) + pcm(rate, 250, 0)
    loud = pcm(rate, 90, -32768)
    data = quiet + breath + loud
    pieces = [data[:442], data[442 : len(quiet) + 106], data[len(quiet) + 106 : -146], data[-146:]]
    out = b"".join(part for block in pieces for part in gate.push(block))
    assert gate.completed and not gate.finish()
    assert 0 < gate.trimmed_samples <= len(quiet) // 2 - rate // 100
    assert out == data[gate.trimmed_samples * 2 :]
    assert out.endswith(breath + loud)
    assert gate.voice_start_sample >= (len(quiet) + len(breath)) // 2 - rate // 100
    # Never gate a second pause or sentence.
    assert gate.push(quiet + loud) == [quiet + loud]


@pytest.mark.parametrize("reserve", [0, 140, 300, 520, 800])
def test_trim_budget_never_spends_next_packet_reserve(reserve):
    gate = LeadingSilenceGate(24000, adaptive=True)
    quiet = pcm(24000, 430, 0)
    voice = pcm(24000, 90, 1500)
    assert gate.push(quiet, reserve_ms=reserve) == []
    (kept,) = gate.push(voice, reserve_ms=reserve)
    duration = len(kept) / 48
    assert duration >= min(520, reserve)
    assert duration <= min(520, max(125, reserve + 2))
    assert kept.endswith(voice)
    assert gate.trimmed_samples * 2 + len(kept) == len(quiet + voice)


def test_keep_quiet_word_even_if_last_chunk_does_not_fill_the_next_frame():
    rate = 24000
    gate = LeadingSilenceGate(rate, adaptive=True)
    soft_word = pcm(rate, 60, 35) + pcm(rate, 1, 1800)
    (tail,) = gate.push(pcm(rate, 300, 0) + soft_word)
    assert tail.endswith(soft_word)
    assert gate.voice_start_sample is not None and not gate.finish()
    short = LeadingSilenceGate(rate, adaptive=True)
    assert not short.push(pcm(rate, 300, 0) + pcm(rate, 1, 1800))
    assert short.finish()[0].endswith(pcm(rate, 1, 1800))
    empty = LeadingSilenceGate(rate, adaptive=True)
    assert not empty.push(pcm(rate, 800, 0)) and not empty.finish()


def test_single_short_transient_is_protected_before_vowel():
    rate = 24000
    gate = LeadingSilenceGate(rate, adaptive=True)
    start = pcm(rate, 40, 0)
    syllable = b"\x70\x00" + pcm(rate, 80, 0) + pcm(rate, 60, 500)
    (out,) = gate.push(start + syllable)
    assert out.endswith(syllable)


def test_session_timing_uses_actual_trim_and_raw_audio_for_rtf():
    from companion.audio.apple.conversation import Turn

    rate = 24000
    gate = LeadingSilenceGate(rate, adaptive=True)
    original = pcm(rate, 430, 0) + pcm(rate, 210, 2000)
    (clip,) = gate.push(original, reserve_ms=275.0)
    turn = Turn("pin", 0)
    turn.observe(0.33, len(clip), rate, gate)
    turn.observe(0.64, rate, rate, gate)
    result = turn.finish()
    assert result["onset_ms"] == pytest.approx(330 + len(clip) / 48 - 210)
    assert result["gap_ms"] == pytest.approx(310 - len(clip) / 48)
    assert result["audio_ms"] == pytest.approx(1140)


def fake_model(monkeypatch, arrivals, packets, name="qwen3-tts-clone-1.7b-gguf", rtf=0.60):
    clock = [0.0]
    rate = 24000

    def stream(*a, **kwargs):
        base = clock[0]
        for elapsed, packet in zip(arrivals, packets, strict=True):
            clock[0] = base + elapsed / 1000
            yield np.frombuffer(packet, dtype="<i2").astype("f") / 32767

    monkeypatch.setattr(tts.sys, "platform", "darwin")
    monkeypatch.setattr(tts, "time", SimpleNamespace(perf_counter=lambda: clock[0]))
    engine = SimpleNamespace(
        runtime=SimpleNamespace(sample_rate=rate),
        actual_backends={"mlx": ["predictor"]},
        last_telemetry=SimpleNamespace(first_chunk_ms=arrivals[0], prefill_ms=arrivals[0] - rtf * 160),
        list_voices=lambda: ["r"],
        stream=stream,
    )
    provider = tts.StreamVoxTtsProvider(
        engine=engine,
        role_name="r",
        config=tts.StreamVoxProviderConfig(model=name),
    )
    return clock, provider


@pytest.mark.parametrize("lead", [30, 110, 430, 560])
def test_qwen_keeps_third_packet_covered_and_only_counts_emitted_audio(monkeypatch, lead):
    arrivals = [119, 246, 470, 695, 911, 1137]
    signal = pcm(24000, lead, 0) + pcm(24000, 1600 - lead, 1600)
    packets = [
        signal[a * 48 : b * 48]
        for a, b in zip([0, 160, 320, 640, 960, 1280], [160, 320, 640, 960, 1280, 1600])
    ]
    clock, provider = fake_model(monkeypatch, arrivals, packets)
    gate, stream = provider.stream_opening("十二月的海边。", "generation")
    sent = []
    for chunk in stream:
        if not chunk.is_final:
            sent.append((clock[0] * 1000, chunk.pcm16))
    assert gate.completed
    started = sent[0][0]
    total = 0
    for at, data in sent:
        assert at <= started + total / 48 + 1e-6
        total += len(data)
    assert b"".join(data for _, data in sent) == signal[2 * gate.trimmed_samples :]
    assert provider._mac_playout.until == pytest.approx((started + total / 48) / 1000)
    if lead < 160:
        assert started <= 246.01
    else:
        assert started <= 470.01


def test_early_breath_does_not_move_the_normal_volume_meter():
    from companion.audio.apple.conversation import Turn

    gate = LeadingSilenceGate(24000, adaptive=True)
    turn = Turn("pin", 0)
    # Non-aligned arrival between frames. The first weak signal can already play.
    first = pcm(24000, 60, 0) + pcm(24000, 43, 24)
    second = pcm(24000, 197, 0) + pcm(24000, 90, 2200)
    (before,) = gate.push(first, reserve_ms=80)
    turn.observe(0.1, len(before), 24000, gate)
    assert before.endswith(pcm(24000, 43, 24))
    assert gate.voice_start_sample == 1440
    (after,) = gate.push(second)
    turn.observe(0.24, len(after), 24000, gate)
    assert gate.voice_start_sample == 7200
    assert before + after == (first + second)[2 * gate.trimmed_samples :]
    result = turn.finish()
    assert result["onset_ms"] == pytest.approx(240 + 197)
    assert result["gap_ms"] == pytest.approx(140 - len(before) / 48)
    assert result["audio_ms"] == pytest.approx(390)


def test_adaptive_gate_does_not_touch_existing_non_apple_playback(monkeypatch):
    clock, provider = fake_model(monkeypatch, [100, 200], [pcm(24000, 160, 0), pcm(24000, 160, 1600)])
    monkeypatch.setattr(tts.sys, "platform", "win32")
    gate, stream = provider.stream_opening("原样保留", "legacy")
    assert gate is None
    assert next(iter(stream)).pcm16 == pcm(24000, 160, 0)
    assert clock[0] == 0.1


def test_interrupted_buffer_cannot_release_audio_or_credit(monkeypatch):
    clock, provider = fake_model(
        monkeypatch,
        [120, 350, 620],
        [pcm(24000, 160, 1000)] * 3,
        rtf=1.0,
    )
    provider._is_generation_active = lambda generation: clock[0] < 0.25
    gate, stream = provider.stream_opening("等待下一包时打断。", "cancel")
    assert not list(stream)
    assert gate.voice_start_sample is None and provider._mac_playout is None


@pytest.mark.parametrize(
    "start,arrivals,lead,previous",
    [
        (0.55, [112, 317, 478, 594, 723, 830, 1098, 1315], 70, 0.71),
        (0.59, [120, 248, 354, 468, 580, 688, 1088, 1312], 510, 0.84),
        (0.52, [110, 229, 327, 429, 540, 635, 836, 1044], 30, 0.62),
    ],
)
def test_apple_native_schedule_covers_load_spikes_and_fast_responses(
    monkeypatch, start, arrivals, lead, previous
):
    samples = pcm(24000, lead, 0) + pcm(24000, 1600 - lead, 1300)
    sizes = (160,) * 6 + (320,) * 2
    offsets = np.cumsum((0,) + sizes) * 48
    packets = [samples[a:b] for a, b in zip(offsets[:-1], offsets[1:], strict=True)]
    clock, provider = fake_model(monkeypatch, arrivals, packets, rtf=start)
    provider._engine.last_telemetry.packet_schedule_ms = sizes[:-1]
    provider._mac_playout = tts._MacPlayout("previous", 0.0, previous)
    text = "请在下午三点半打开日历，看看周五的安排。" if lead == 70 else "请听我说。"
    gate, stream = provider.stream_opening(text, "now")
    out = bytearray()
    began = None
    for chunk in stream:
        if not chunk.pcm16:
            continue
        if began is None:
            began = clock[0]
        assert clock[0] <= began + len(out) / 48000 + 1e-6
        out.extend(chunk.pcm16)
    assert out == samples[2 * gate.trimmed_samples :]
    if lead == 30:
        assert began == pytest.approx(arrivals[0] / 1000)


def test_slow_speakers_keep_a_jitter_reserve_for_the_remaining_duration():
    from dataclasses import replace

    s2 = tts._MacPlaybackStart(
        "s2-pro-4b-gguf",
        16,
        2048000 / 44100,
        2.17,
        2.21,
        130.0,
        estimated_ms=4340,
        pause_allowance_ms=155,
    )
    unit = s2.first_ms
    total = unit * 55
    assert not s2.ready(15, (total - unit) * 2.1, total, unit * 4, peak_interval=2.32)
    assert replace(s2, faster_than_estimate=True).ready(
        15,
        (total - unit) * 2.1,
        total,
        unit * 4,
        peak_interval=2.32,
    )
    assert s2.ready(16, (total + 3 * unit) * 2.1, total + 4 * unit, unit * 4, peak_interval=2.32)
    short = tts._MacPlaybackStart(
        "breeze-tts-2-gguf",
        3,
        80,
        1.31,
        1.62,
        146,
        estimated_ms=974,
        pause_allowance_ms=165,
    )
    assert not short.ready(7, 480 * 1.63, 560, 80, peak_interval=2.06)
