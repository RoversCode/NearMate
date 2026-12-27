"""Replay assistant speech through the real sidecar APM without opening any devices."""

import asyncio
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
import soxr
from audio_aec_poc.livekit_aec import LiveKitAecProcessor
from audio_aec_poc.pipeline import float32_to_pcm16
from audio_aec_sidecar import pipeline
from audio_aec_sidecar.assistant_reference import AssistantReference
from audio_aec_sidecar.config import SidecarConfig
from audio_aec_sidecar.macos_aec import MacEchoCanceller
from livekit import rtc

BACKEND = Path(__file__).resolve().parents[3] / "backend"
SPEECH = sorted((BACKEND / "data/character-cards/huohua/wake-response/audio").glob("*.wav"))


def sentence(index):
    samples, rate = sf.read(SPEECH[index], dtype="float32")
    return soxr.resample(samples, rate, 48000)


def rms(samples):
    return np.sqrt(np.mean(samples**2))


@pytest.mark.parametrize("offset", range(6))
def test_tap_loss_between_alignment_samples(offset):
    # The two decoders can be out of phase by any number of samples. Exercise
    # every phase of the 48 kHz to 8 kHz delay estimator, including half a step.
    noise = np.random.default_rng(1234).normal(0, 0.2, 48000 * 4)
    speaker = np.convolve(noise, np.ones(3) / 3, mode="same")
    mic = np.roll(speaker, 4 * 480) * 0.45
    downlink = np.roll(speaker, -3 * 480 + offset)
    frames = iter(downlink.reshape(-1, 480))
    aec = MacEchoCanceller(
        SimpleNamespace(read_frame=lambda: float32_to_pcm16(next(frames)), reset=lambda: None),
        lambda: LiveKitAecProcessor(sample_rate=48000, channels=1),
    )
    tap = speaker.copy()
    tap[175 * 480:] = 0
    clean = b"".join(
        aec.process_frame(float32_to_pcm16(system), float32_to_pcm16(raw))
        for system, raw in zip(tap.reshape(-1, 480), mic.reshape(-1, 480), strict=True)
    )
    window = slice(230 * 480, 330 * 480)
    assert rms(np.frombuffer(clean, "<i2")[window] / 32768) < 0.32 * rms(mic[window])


async def replay(monkeypatch, fault):
    # Playback is continuous within each utterance. The same devices and LiveKit
    # publication survive a pause, even if the tap stops representing playback.
    playback = np.zeros(48000 * 11, dtype=np.float32)
    for second, index in [(0, 0), (2, 1), (5, 2), (7, 3), (9, 4)]:
        audio = sentence(index)
        start = second * 48000 + 4800
        playback[start:start + len(audio)] = audio
    assistant = np.roll(playback, -3 * 480)
    tap = playback.copy()
    fault_start = 5 * 48000
    if fault in ("silent", "playout_shift", "headphones", "drift"):
        tap[fault_start:] = 0
        if fault == "playout_shift":
            # The two LiveKit subscribers can resume with different jitter
            # buffers after an idle gap. The downlink now leads by 160 ms.
            assistant[4 * 48000:] = np.roll(playback, -16 * 480)[4 * 48000:]
        elif fault == "drift":
            # A jitter buffer gradually catches up by 20 ms during a word.
            samples = np.arange(len(playback))
            advance = np.clip((samples - 5.45 * 48000) / (0.8 * 48000), 0, 1)
            assistant = np.interp(samples + (7 + 2 * advance) * 480, samples, playback)
    elif fault == "late":
        # A 16 ms slip puts the system reference behind the 10 ms acoustic echo.
        tap[fault_start:] = np.roll(playback[fault_start:], 768)
    elif fault == "unrelated":
        tap[fault_start:] = np.random.default_rng(3).normal(0, 0.01, len(tap) - fault_start)
    elif fault == "recovered":
        # Only the system tap can cancel the next utterance after recovery.
        tap[fault_start:7 * 48000] = 0
        assistant[7 * 48000:] = 0
    mic = np.roll(playback, 480) * 0.095
    if fault == "headphones":
        mic.fill(0)
    mic += np.random.default_rng(1).normal(0, 0.0005, len(mic))
    # An independent utterance overlaps the final reply.
    near = sentence(5)
    mic[9 * 48000:9 * 48000 + len(near)] += near * 0.4

    packets = asyncio.Queue()
    published = []
    room = rtc.Room()
    track = SimpleNamespace(kind=rtc.TrackKind.KIND_AUDIO)
    publication = SimpleNamespace(name="assistant-audio", track=track, set_subscribed=lambda _: None)
    room._remote_participants["backend"] = SimpleNamespace(track_publications={"a": publication})

    class Stream:
        def __init__(self, *args, **kwargs):
            pass

        async def __aiter__(self):
            while True:
                yield SimpleNamespace(frame=SimpleNamespace(data=await packets.get()))

        async def aclose(self):
            pass

    class Capture:
        def __init__(self, **kwargs):
            self.cursor = 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def read_frame_pair(self):
            frame = slice(self.cursor, self.cursor + 480)
            self.cursor += 480
            packets.put_nowait(float32_to_pcm16(assistant[frame]))
            return tap[frame, None], mic[frame, None]

    class Publisher:
        async def publish_pcm16(self, frame):
            published.append(frame)
            await asyncio.sleep(0)

    monkeypatch.setattr(rtc, "AudioStream", Stream)
    monkeypatch.setattr(pipeline, "CoreAudioCapture", Capture)
    reference = AssistantReference(room, sample_rate=48000)
    try:
        await pipeline.run_sidecar_pipeline_once(
            SidecarConfig("ws://localhost", "test", "room", "mac-aec", 1, warmup_seconds=0),
            Publisher(), frame_count=len(mic) // 480, capture_factory=Capture,
            assistant_reference=reference,
        )
    finally:
        await reference.aclose()
    clean = np.frombuffer(b"".join(published), dtype="<i2").astype(np.float32) / 32768
    assert len(clean) * 3 == len(mic)
    return mic, clean


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["silent", "late", "unrelated", "playout_shift", "recovered", "drift"])
async def test_echo_stays_cancelled_when_tap_degrades_without_a_route_change(monkeypatch, fault):
    mic, clean = await replay(monkeypatch, fault)
    for start in (2, 5, 7):
        raw = mic[start * 48000:(start + 2) * 48000]
        output = clean[start * 16000:(start + 2) * 16000]
        assert rms(raw) > 0.002
        assert rms(output) < 0.32 * rms(raw), f"assistant echo leaked at {start}s"
    assert rms(clean[9 * 16000:]) > 0.4 * rms(mic[9 * 48000:])


@pytest.mark.asyncio
async def test_downlink_alone_does_not_suppress_an_unrelated_speaker(monkeypatch):
    mic, clean = await replay(monkeypatch, "headphones")
    assert rms(clean[9 * 16000:]) > 0.75 * rms(mic[9 * 48000:])


@pytest.mark.asyncio
@pytest.mark.skipif(not (BACKEND / "ckpt/qwen_asr/silero_vad.onnx").exists(), reason="needs local VAD weights")
@pytest.mark.parametrize("fault", ["silent", "late", "playout_shift", "drift"])
async def test_only_near_end_speech_opens_a_turn_after_tap_loss(monkeypatch, fault):
    from companion.audio.providers.vad_provider import (
        SileroVadProvider,
        SileroVadProviderConfig,
        SileroVadRuntimeConfig,
    )
    from companion.config.realtime_audio import load_realtime_audio_config

    _, clean = await replay(monkeypatch, fault)
    config = SileroVadRuntimeConfig(BACKEND / "ckpt/qwen_asr/silero_vad.onnx")
    vad = SileroVadProvider(SileroVadProviderConfig(config))
    window = config.frame_samples * 2
    threshold = load_realtime_audio_config().vad.speech_start_window_count

    def starts_turn(samples):
        pcm = float32_to_pcm16(samples)
        flags = (vad.is_speech_frame(pcm[i:i + window]) for i in range(0, len(pcm) - window + 1, window))
        return any(speech and len(list(run)) >= threshold for speech, run in groupby(flags))

    assert not starts_turn(clean[5 * 16000:9 * 16000])
    assert starts_turn(clean[9 * 16000:])
