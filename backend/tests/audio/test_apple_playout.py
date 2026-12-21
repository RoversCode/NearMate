"""Use the same PCM16 gate when checking local playback instead of counting discarded silence."""

import hashlib
from pathlib import Path
import runpy
import wave

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3] / "tools/apple_eval"


def sample(tmp_path, data, packets):
    f = tmp_path / "stream.wav"
    with wave.open(str(f), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", ""))
        output.writeframes(data.astype("<i2").tobytes())
    record = dict(rate=16000, chunks=packets, sha256=hashlib.sha256(f.read_bytes()).hexdigest())
    return f, record


def test_leading_gate_counts_negative_full_scale_samples_as_signal():
    from companion.audio.leading_silence_gate import LeadingSilenceGate
    from companion.audio.silence import is_silence_fast

    tone = np.array([-32768, 32767] * 80, dtype="<i2").tobytes()
    assert not is_silence_fast(tone)
    gate = LeadingSilenceGate(16000)
    assert gate.push(tone) == [tone] and gate.voice_start_sample == 0


def test_gate_replay_accounts_for_trimmed_time_and_following_packet():
    from companion.audio.leading_silence_gate import LeadingSilenceGate

    gate = LeadingSilenceGate(16000)
    assert gate.voice_start_sample is None
    assert not gate.push(bytes(16000))
    assert gate.voice_start_sample is None
    tone = np.full(1600, 1000, dtype="<i2").tobytes()
    assert gate.push(tone) == [bytes(6400) + tone]
    assert gate.voice_start_sample == 8000


def test_prefix_gate_replay_detects_shortfall_after_trim_and_real_speech_onset(tmp_path):
    run = runpy.run_path(str(ROOT / "playout.py"))["gated"]
    data = np.r_[np.zeros(8000), np.full(3200, 1000)]
    path, record = sample(tmp_path, data, [(70, 4000), (120, 4000), (180, 1600), (620, 1600)])
    actual = run(path, record, 125.0)
    assert actual["start"] == 180.0
    assert actual["audible"] == 380.0
    assert actual["trimmed"] == 300.0
    assert actual["remaining_late"] == 140.0
    late = run(path, record, 325.0)
    assert late["audible"] == 525 and late["remaining_late"] == 0
    record["sha256"] = "1" * 64
    with pytest.raises(ValueError, match="changed"):
        run(path, record, 125.0)


def test_missing_signal_and_waveform_length_mismatch_are_not_fast_audio(tmp_path):
    run = runpy.run_path(str(ROOT / "playout.py"))["gated"]
    file, record = sample(tmp_path, np.zeros(320), [(62, 160), (99, 160)])
    assert run(file, record, 62) is None
    record["chunks"][1] = (99, 159)
    with pytest.raises(ValueError, match="length"):
        run(file, record, 62)


def test_replay_uses_emitted_duration_and_tracks_sound_after_a_weak_first_packet(tmp_path):
    run = runpy.run_path(str(ROOT / "playout.py"))["replay"]
    # Quiet lead, audible breath, short pause, then the original normal-volume threshold.
    data = np.r_[np.zeros(1600), np.full(1600, 33), np.zeros(1600), np.full(6400, 1300)]
    path, record = sample(tmp_path, data, [(22, 3200), (72, 4000), (131, 4000)])
    record.update(text="第一次。", first_ms=22, prefill_ms=8, unix=10)
    row, history = run("moss-tts-nano-onnx", record, (0.0, None), audio=path)
    gate = row["gate"]
    assert gate["start"] == 22 and gate["remaining_late"] == 0
    assert 0 < gate["trimmed"] < 100
    assert gate["audible"] == pytest.approx(22 + 300 - gate["trimmed"])
    assert history[-1] == pytest.approx(10 + (22 + 700 - gate["trimmed"]) / 1000)


def test_permutations_keep_the_same_speaker_history_and_match_the_seed():
    shuffle = runpy.run_path(str(ROOT / "playout.py"))["stress_orders"]
    samples = []
    for name in ("speaker-a", "speaker-b"):
        for i in range(3):
            key = f"{name}-{i}"
            r = dict(
                role=name,
                chunks=[[99.0, 1920], [185.0, 1920], [283.0, 1920]],
                rate=24000,
                text="Check the image again.",
                first_ms=99.0,
                prefill_ms=12.0,
            )
            samples.append((42, i, key, r))
    model = "breeze-tts-2-gguf"
    gates = {key: dict(minimum=611, gate_open=185) for _, _, key, _ in samples}
    report = shuffle(samples, model, gates, 5)
    assert report == shuffle(samples, model, gates, 5)
    assert report["trials"] == 30 and report["groups"] == 2
    assert report["control"]["late80"] == 30 and report["candidate"]["late80"] == 30
    assert report["candidate"]["worst_late"] > 80
    with pytest.raises(ValueError):
        shuffle(samples[:-1], model, gates, 5)
    with pytest.raises(ValueError):
        shuffle(samples, model, gates, 0)
