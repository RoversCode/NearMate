"""为短插话提供可选的声音线索。只在 ASR 线程分析当前 16 kHz 单声道快照。"""

from __future__ import annotations

import re
from typing import Literal

import numpy as np

AcousticCue = Literal["rising_ting", "level_ting", "hummed_ack", "nasal_pair"]

# 严格限定完整短语。疑问、引号、后接宾语或补充的文本不在这里纠正。
_LISTEN = frozenset(word + ending for word in ("听一下", "聽一下") for ending in ("", "啊", "呀", "吧"))
_WEN_CANDIDATES = frozenset({"问风", "問風", "问横", "問橫"})
_HUM_CANDIDATES = frozenset({"永恒", "永恆", "硬横", "硬橫", "暗横", "暗橫"})
# 短鼻音落在相似韵尾时，字面不足以判断。只允许进一步核对，不匹配通用指令。
_NASAL_FRAGMENT = re.compile(
    r"(?:[哦噢嗯][，,])?[\u4e00-\u9fff]{1,2}[哼亨恒恆衡横橫红紅阳陽雄]|[哦噢嗯][，,]行"
)

_RATE = 16000
_FRAME = 640  # 40 ms
_HOP = 160  # 10 ms
_MIN_LAG = 38  # 约 420 Hz
_MAX_LAG = 228  # 约 70 Hz
_SHORT_SAMPLES = 25600  # 只分析前 1.6 秒，包含 VAD 前导历史


def _voiced_runs(samples: np.ndarray) -> list[tuple[int, np.ndarray]]:
    """用归一化自相关估计各帧基频。低能量、无明显周期的帧不提供证据。"""
    frames = np.lib.stride_tricks.sliding_window_view(samples, _FRAME)[::_HOP]
    frames = frames - frames.mean(axis=1, keepdims=True)
    power = np.mean(frames * frames, axis=1)
    active = np.flatnonzero(power > max(32**2, power.max() * 0.01))
    if len(active) < 12:
        return []

    frames = frames[active]
    # 补零后 FFT 求线性自相关。不同延迟对应的重叠区间分别做能量归一化。
    spectrum = np.fft.rfft(frames, n=1024, axis=1)
    auto = np.fft.irfft(np.abs(spectrum) ** 2, n=1024, axis=1)
    energy = np.pad(np.cumsum(frames * frames, axis=1), ((0, 0), (1, 0)))
    lags = np.arange(_MIN_LAG - 1, _MAX_LAG + 2)
    overlap = energy[:, _FRAME - lags] + energy[:, -1:] - energy[:, lags]
    corr = 2 * auto[:, lags] / np.maximum(overlap, 1)
    middle = corr[:, 1:-1]
    peaks = np.where((middle >= corr[:, :-2]) & (middle > corr[:, 2:]), middle, 0)
    strongest = peaks.max(axis=1)
    # 取接近最强峰的首个周期，避免把二倍、三倍周期当成基频。
    voiced = strongest >= 0.72
    indices = active[voiced]
    if not len(indices):
        return []
    rows = np.flatnonzero(voiced)
    center = 1 + np.argmax(peaks[rows] >= strongest[rows, None] * 0.9, axis=1)
    # 峰在两个采样点之间时做抛物线插值，避免短语起点偏移几毫秒就改变声调判断。
    left, mid, right = corr[rows, center - 1], corr[rows, center], corr[rows, center + 1]
    delta = 0.5 * (right - left) / np.maximum(2 * mid - left - right, 1e-6)
    pitch = _RATE / (lags[center] + delta)
    boundaries = np.flatnonzero(np.diff(indices) > 2) + 1
    return [
        (int(indices[part[0]]), pitch[part])
        for part in np.split(np.arange(len(indices)), boundaries)
        if len(part) >= 5
    ]


def _rising_first_syllable(pitch: np.ndarray) -> bool:
    """只看首字起音后的小段走势，避免把后面“一下”的变调误当作首字上扬。"""
    if len(pitch) < 13:
        return False
    contour = np.median(np.lib.stride_tricks.sliding_window_view(pitch[:17], 3), axis=1)
    if np.max(contour) > np.min(contour) * 1.5:
        return False
    # 前 80 ms 的低点之后应有约半音以上的持续上扬。与说话人的绝对音高无关。
    low = np.min(contour[:8])
    return bool(np.count_nonzero(contour[8:] >= low * 1.055) >= 3)


def _level_listen(samples: np.ndarray, runs: list[tuple[int, np.ndarray]]) -> bool:
    """核对快速“听一下”。首字平稳，后面还须有独立的发声或明显的音节间能量谷。"""
    if len(runs) not in (1, 2):
        return False
    start, pitch = runs[0]
    first = pitch[:15]
    if len(first) < 13 or np.max(first) >= np.min(first) * 1.08:
        return False
    if len(runs) == 2:
        return len(pitch) <= 28 and len(runs[1][1]) >= 8
    if not 28 <= len(pitch) <= 46:
        return False
    # 低码率 Opus 可能把两段声音连成一段。20 ms 能量窗仍能区分弱音过渡和持续音。
    frames = np.lib.stride_tricks.sliding_window_view(samples, 2 * _HOP)[::_HOP]
    section = frames[start : start + len(pitch)]
    power = np.mean(section * section, axis=1)
    valley = 13 + int(np.argmin(power[13:-7]))
    peaks = min(np.max(power[: valley - 4]), np.max(power[valley + 4 :]))
    return bool(6 * power[valley] < peaks)


def _hummed_acknowledgement(runs: list[tuple[int, np.ndarray]]) -> bool:
    """短促的两段发声，第一段下落、第二段平稳。明显再降再升的“恒”保留原文。"""
    if len(runs) != 2:
        return False
    (start, first), (second_start, second) = runs
    gap = second_start - start - len(first)
    if not (10 <= len(first) <= 35 and 9 <= len(second) <= 42 and 2 <= gap <= 24):
        return False
    head, tail = np.median(first[:4]), np.median(first[-4:])
    lower, upper = np.quantile(second, (0.1, 0.9))
    # 第二段尚未说完时，分位距可能很小。另行排除有持续升调的“恒/横”。
    rising_end = np.median(second[-4:]) >= np.median(second[:4]) * 1.10
    return bool(not rising_end and head > tail * 1.13 and tail * 0.95 < lower and upper < lower * 1.13)


def _bass_share(samples: np.ndarray, start: int) -> float:
    """取几个相邻短窗中 500 Hz 以下能量占比的中位数。"""
    frames = np.lib.stride_tricks.sliding_window_view(samples, _FRAME)[::_HOP][start : start + 4]
    frames = (frames - frames.mean(axis=1, keepdims=True)) * np.hanning(_FRAME)
    spectrum = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    bass = spectrum[:, : 500 * _FRAME // _RATE].sum(axis=1)
    return float(np.median(bass / np.maximum(spectrum.sum(axis=1), 1)))


def _nasal_pair(samples: np.ndarray, runs: list[tuple[int, np.ndarray]]) -> bool:
    """对转写不稳的词要求更强的证据，排除普通声调相似的词和带 /w/ 的圆唇起音。"""
    (start, first), (next_start, second) = runs
    return (
        min(len(first), len(second)) >= 12
        and float(np.median(first[:4])) > float(np.median(first[-4:])) * 1.22
        and _bass_share(samples, start) < 0.62
        and _bass_share(samples, start + len(first) - 5) > 0.84
        and _bass_share(samples, next_start) > 0.65
        and _bass_share(samples, next_start + len(second) - 5) > 0.84
    )


def _two_falling_hums(samples: np.ndarray, runs: list[tuple[int, np.ndarray]]) -> bool:
    """两声分开的降调鼻音。字母连读或只有第二声下降时保留原文。"""
    if len(runs) != 2:
        return False
    gap = runs[1][0] - runs[0][0] - len(runs[0][1])
    return 12 <= gap <= 45 and all(
        12 <= len(pitch) <= 34
        and np.median(pitch[:4]) > np.median(pitch[-4:]) * 1.20
        and _bass_share(samples, start + len(pitch) - 5) > 0.85
        for start, pitch in runs
    )


def _token(text: str) -> str:
    if len(text) > 12:
        return ""
    return text.strip().rstrip("。.!！").strip()


def _spaced_hum_transcript(token: str) -> bool:
    # 同一对鼻音也可能被分成两组重复的语气词。疑问、实词和后文都不接受。
    if token == "n n":
        return True
    syllables = re.sub(r"[，,。.！!\s]", "", token)
    return re.fullmatch(r"([嗯恩唔啊哎诶欸哦噢]{2})\1", syllables) is not None


def candidate_cue(text: str, *, partial: bool = False) -> AcousticCue | None:
    """只选可能需要本地纠正的词。临时字幕可以只到“听一”，最终文本必须完整。"""
    token = _token(text)
    if token in _LISTEN or (partial and token in {"听一", "聽一"}):
        return "rising_ting"
    if token in _HUM_CANDIDATES or token in _WEN_CANDIDATES:
        return "hummed_ack"
    # 同一声“嗯哼”经通话编码有时多出一个前缀。仍须严格只有两段发声。
    if len(token) == 4 and token[0] in "哦噢嗯" and token[1] in "，," and token[2:] in _HUM_CANDIDATES:
        return "hummed_ack"
    if _NASAL_FRAGMENT.fullmatch(token) or (not partial and _spaced_hum_transcript(token)):
        return "nasal_pair"
    return None


def literal_short_reply(text: str) -> str | None:
    """短于普通轮门槛时，只核对完整的易混短词。疑问、片段、指令均不放行。"""
    token = _token(text)
    return token if token in _LISTEN or token in _HUM_CANDIDATES or token in _WEN_CANDIDATES else None


def short_speech_cue(text: str, pcm16: bytes, *, partial: bool = False) -> AcousticCue | None:
    """只返回本次短转写的线索，不改写识别结果，也不保留声音或音高。"""
    if not 3200 <= len(pcm16) <= 12 * _RATE * 2 or len(pcm16) % 2:
        return None
    candidate = candidate_cue(text, partial=partial)
    if candidate is None:
        return None
    pcm = np.frombuffer(pcm16, dtype="<i2")
    if len(pcm) > _SHORT_SAMPLES:
        # 等待补说可能给最终快照追加数秒近静音。后面若还有声音，不能截去后文。
        tail = pcm[_SHORT_SAMPLES - _RATE // 10 :]
        if tail.max() > 16 or tail.min() < -16:
            return None
    samples = pcm[:_SHORT_SAMPLES].astype(np.float32)
    runs = _voiced_runs(samples)
    if candidate == "nasal_pair" and _spaced_hum_transcript(_token(text)):
        return "nasal_pair" if _two_falling_hums(samples, runs) else None
    if candidate == "rising_ting":
        if runs and _rising_first_syllable(runs[0][1]):
            return "rising_ting"
        if _token(text) in {"听一下", "聽一下"} and _level_listen(samples, runs):
            return "level_ting"
    elif _hummed_acknowledgement(runs):
        if candidate == "nasal_pair":
            return "nasal_pair" if _nasal_pair(samples, runs) else None
        if _token(text) in _WEN_CANDIDATES and _bass_share(samples, runs[0][0]) >= 0.62:
            return None
        return "hummed_ack"
    return None
