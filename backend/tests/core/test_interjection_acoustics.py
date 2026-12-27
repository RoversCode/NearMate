"""用独立生成的周期波验证相对声调，测试不依赖个人录音或特定系统音色。"""

from __future__ import annotations

import numpy as np
import pytest
from companion.realtime.interjection_acoustics import short_speech_cue


def syllable(hz: float, ratios: tuple[float, ...], ms: int = 250) -> bytes:
    pitches = hz * np.interp(np.linspace(0, 1, ms * 16), np.linspace(0, 1, len(ratios)), ratios)
    phase = np.cumsum(pitches * (2 * np.pi / 16000))
    signal = np.sin(phase) + 0.3 * np.sin(2 * phase)
    return (signal * 6500).astype("<i2").tobytes()


def ting(hz: float = 170, *, rising: bool = True) -> bytes:
    onset = (1, 0.94, 1.07, 1.11, 1.09) if rising else (1, 1.01, 1, 0.98, 0.93)
    return (
        bytes(32 * 180)
        + syllable(hz, onset)
        + syllable(hz, (1, 0.88), 120)
        + bytes(32 * 90)
        + syllable(hz, (1, 0.7), 150)
        + bytes(32 * 250)
    )


def two_syllables(hz: float = 160, *, humming: bool = True) -> bytes:
    ending = (1.05, 1, 1, 1.07) if humming else (1, 0.83, 0.80, 1.25)
    return (
        bytes(32 * 170)
        + syllable(hz, (1.28, 1.25, 1.05, 0.91), 180)
        + bytes(32 * 85)
        + syllable(hz, ending)
        + bytes(32 * 230)
    )


@pytest.mark.parametrize("pitch", [95, 135, 205, 290])
def test_relative_contour_only_for_a_bare_ambiguous_utterance(pitch):
    assert short_speech_cue("听一下。", ting(pitch)) == "rising_ting"
    assert short_speech_cue("聽一下", ting(pitch)) == "rising_ting"
    assert short_speech_cue("听一下。", ting(pitch, rising=False)) is None
    assert short_speech_cue("硬横。", two_syllables(pitch)) == "hummed_ack"
    assert short_speech_cue("永恒。", two_syllables(pitch)) == "hummed_ack"
    assert short_speech_cue("永恒。", two_syllables(pitch, humming=False)) is None


@pytest.mark.parametrize(
    "text",
    [
        "听一下这段录音",
        "你听一下",
        "请听一下",
        "听一下？",
        "听一下，改成周五。",
        "我想听一下",
        "听一听",
        "停一下，我想改时间",
        "停车场在哪里",
        "听写",
        "“听一下”",
        "永恒是什么意思",
        "永恒？",
        "硬横怎么写",
        "我叫永恒",
        "嗯哼，继续",
        "",
        "我同意",
        "允许这次操作",
        "听一下，",
        "听一下…然后回答我",
    ],
)
def test_ordinary_utterances_do_not_enter_the_acoustic_path(text):
    assert short_speech_cue(text, ting()) is None
    assert short_speech_cue(text, two_syllables()) is None


@pytest.mark.parametrize("text", ["听一下", "永恒", "硬横"])
def test_poor_or_ambiguous_signal_is_not_evidence(text):
    rng = np.random.default_rng(808)
    for pcm in (
        b"",
        b"x",
        bytes(32000),
        bytes([1]) * 32000,
        rng.integers(-7000, 7000, 16000, dtype="<i2").tobytes(),
        syllable(200, (1, 1), 1000),
        syllable(200, (1, 1.05), 60),
        ting() + syllable(205, (1, 1.05), 2000),
    ):
        assert short_speech_cue(text, pcm) is None


@pytest.mark.parametrize("pitch", [130, 265, 270, 275])
def test_sustained_small_rise_is_stable_across_frame_alignment(pitch):
    first = syllable(pitch, (1, 1, 1.068, 1.068, 1.02), 216)
    ending = syllable(pitch, (1, 0.91), 110) + bytes(32 * 80) + syllable(pitch, (1, 0.84), 190)
    for shift in range(10):
        assert short_speech_cue("听一下", bytes(shift * 32) + first + ending) == "rising_ting"


@pytest.mark.parametrize("text", ["问风。", "問風", "问横", "問橫"])
def test_wen_misrecognition_needs_an_open_onset_in_addition_to_the_two_tones(text):
    # “问风”的声调也可以先降再平。低频集中的 /w/ 起音要保留原词。
    assert short_speech_cue(text, two_syllables()) is None
    hz = np.interp(np.linspace(0, 1, 180 * 16), [0, 0.25, 0.65, 1], [280, 274, 225, 205])
    phase = np.cumsum(hz * (2 * np.pi / 16000))
    opening = np.linspace(1, 0, len(hz))
    first = np.sin(phase) + (1.9 * opening) * np.sin(2 * phase)
    pcm = (first * 6000).astype("<i2").tobytes() + bytes(32 * 85) + syllable(220, (1.05, 1, 1, 1.07))
    assert short_speech_cue(text, pcm) == "hummed_ack"
    assert short_speech_cue(text + "是什么意思", pcm) is None
    assert short_speech_cue("闻风", pcm) is None


@pytest.mark.parametrize("hz", [118, 171, 207, 252])
def test_a_shallow_but_persistent_rise_on_heng_keeps_the_literal_word(hz):
    # 尾部截短时，“恒”的整体波动可能很小，头尾仍有清晰的上扬。
    first = syllable(hz, (1.21, 1.16, 1.02, 1), 210)
    last = syllable(hz, (1.01, 1, 1.035, 1.1, 1.15), 210)
    assert short_speech_cue("永恒", first + bytes(32 * 90) + last) is None


@pytest.mark.parametrize("text", ["听一下啊！", "聽一下呀", "听一下吧。"])
def test_a_single_final_particle_keeps_the_first_syllable_contrast(text):
    assert short_speech_cue(text, ting()) == "rising_ting"
    assert short_speech_cue(text, ting(rising=False)) is None
    assert short_speech_cue(text + "我还没说完", ting()) is None
    assert short_speech_cue(text + "？", ting()) is None
    assert short_speech_cue("请" + text, ting()) is None


@pytest.mark.parametrize("hz", [110, 210, 315])
def test_an_early_listen_probe_needs_level_pitch_and_a_second_syllable(hz):
    first = syllable(hz, (1, 1.03, 1.03, 1, 0.96), 210)
    short = first + bytes(32 * 45) + syllable(hz, (1.01, 1, 0.91), 175)
    assert short_speech_cue("听一下。", short, partial=True) == "level_ting"
    assert short_speech_cue("听一下。", short) == "level_ting"
    assert short_speech_cue("听一下。", first, partial=True) is None
    assert short_speech_cue("听一", short, partial=True) is None
    assert short_speech_cue("听一下吧。", short, partial=True) is None


def test_codec_bridging_the_syllables_does_not_hide_the_energy_valley():
    clean = syllable(240, (1, 1.03, 1, 0.94), 405)
    x = np.frombuffer(clean, dtype="<i2")
    envelope = np.interp(np.arange(len(x)) / 16, [0, 160, 202, 245, 405], [0.6, 0.6, 0.1, 1, 1])
    compressed = (x * envelope).astype("<i2").tobytes()
    assert short_speech_cue("听一下", compressed, partial=True) == "level_ting"
    assert short_speech_cue("听一下", clean, partial=True) is None
    assert short_speech_cue("听一下", compressed) == "level_ting"


def test_delayed_final_asr_can_ignore_codec_silence_but_must_not_truncate_speech():
    tail = np.tile(np.array([-1, 0, 1, 0], dtype="<i2"), 24000).tobytes()
    assert short_speech_cue("永恒", two_syllables() + tail) == "hummed_ack"
    assert short_speech_cue("听一下", ting() + tail) == "rising_ting"
    assert short_speech_cue("永恒", two_syllables() + tail + syllable(151, (1, 1))) is None
    assert short_speech_cue("听一下", ting() + tail + b"\x00\x80") is None


@pytest.mark.parametrize("text", ["哦，永恒。", "哦,永恒", "嗯，永恆。"])
def test_spurious_leading_filler_still_needs_the_exact_two_note_hum(text):
    assert short_speech_cue(text, two_syllables()) == "hummed_ack"
    assert short_speech_cue(text, two_syllables(humming=False)) is None
    extra = syllable(203, (1, 0.95), 140)
    assert short_speech_cue(text, extra + two_syllables()) is None
    for phrase in ("哦，永恒是什么意思", "哦，听一下", "嗯，改成明天", "不是，永恒。"):
        assert short_speech_cue(phrase, two_syllables()) is None


def nasal_pair():
    # 起音的低频占比较小，第一段收尾和第二段逐渐集中到低频。
    hz = np.interp(np.linspace(0, 1, 190 * 16), [0, 0.25, 0.65, 1], [285, 277, 225, 201])
    phase = np.cumsum(hz * (2 * np.pi / 16000))
    opening = np.interp(np.linspace(0, 1, len(hz)), [0, 0.32, 0.62, 1], [2, 1.2, 0.05, 0.05])
    first = np.sin(phase) + opening * np.sin(2 * phase)
    return (first * 6000).astype("<i2").tobytes() + bytes(32 * 80) + syllable(218, (1.05, 1, 1, 1.07))


@pytest.mark.parametrize("text", ["万亨。", "万恒。", "暗红", "欧阳", "欧阳亨。", "哦，英雄", "哦，行。"])
def test_short_unstable_homophones_need_spectral_evidence_in_both_snapshots(text):
    for partial in (True, False):
        assert short_speech_cue(text, nasal_pair(), partial=partial) == "nasal_pair"
        assert short_speech_cue(text, two_syllables(), partial=partial) is None
        assert short_speech_cue(text, two_syllables(humming=False), partial=partial) is None
        assert short_speech_cue(text + "的书", nasal_pair(), partial=partial) is None


@pytest.mark.parametrize(
    "text",
    [
        "同意",
        "不行",
        "确认",
        "好啊",
        "哦，确认",
        "取消",
        "嗯，同意",
        "发送",
        "继续",
        "暂停",
        "银行",
        "执行",
        "哦，行？",
    ],
)
def test_a_nasal_voice_does_not_change_action_or_confirmation_words(text):
    assert short_speech_cue(text, nasal_pair(), partial=True) is None
    assert short_speech_cue(text, nasal_pair()) is None


@pytest.mark.parametrize("pitch", [105, 175, 240])
def test_spaced_lowercase_n_requires_two_separate_falling_hums(pitch):
    first = syllable(pitch, (1.17, 1.13, 1, 0.86), 215)
    second = syllable(pitch, (1.11, 1, 0.84, 0.74), 185)
    phrase = first + bytes(32 * 310) + second
    assert short_speech_cue("n n", phrase) == "nasal_pair"
    assert short_speech_cue("n n", phrase + bytes(32 * 4500)) == "nasal_pair"
    for text in ("n", "N N", "nn", "n n?", "n n 是什么意思？", "n n，再等等"):
        assert short_speech_cue(text, phrase) is None
    for audio in (first, first + second, two_syllables(pitch), phrase + bytes(32 * 200) + first):
        assert short_speech_cue("n n", audio) is None


@pytest.mark.parametrize("text", ["啊！哎，啊！哎。", "啊，嗯！啊，嗯。", "啊哎啊哎"])
def test_repeated_filler_needs_two_distinct_falling_hums_and_final_text(text):
    first = syllable(210, (1.17, 1.13, 1, 0.86), 215)
    second = syllable(210, (1.11, 1, 0.84, 0.74), 185)
    pair = first + bytes(32 * 210) + second
    assert short_speech_cue(text, pair) == "nasal_pair"
    assert short_speech_cue(text, pair, partial=True) is None
    for phrase in ("啊哎，啊哎？", "啊哎，停一下。", "啊，哎，我想改一下。", "啊！哎，啊！哎，不是。", "好嘞，好嘞。"):
        assert short_speech_cue(phrase, pair) is None
    for signal in (first, first + second, two_syllables(), pair + bytes(32 * 300) + first):
        assert short_speech_cue(text, signal) is None
