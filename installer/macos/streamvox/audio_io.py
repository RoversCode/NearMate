"""StreamVox macOS 参考音频读取。保持 float32、声道顺序及 soxr HQ 补齐规则。"""

from __future__ import annotations

import math

import numpy as np
import soundfile as sf
import soxr


def resample(samples, *, orig_sr, target_sr):
    audio = np.asarray(samples)
    if not np.isfinite(audio).all():
        raise ValueError("参考音频包含无效样本")
    if orig_sr == target_sr:
        return audio
    if audio.ndim > 1:
        return np.stack([resample(channel, orig_sr=orig_sr, target_sr=target_sr) for channel in audio])
    length = math.ceil(len(audio) * (target_sr / orig_sr))
    converted = soxr.resample(audio, orig_sr, target_sr, quality="soxr_hq")
    if converted.size < length:
        return np.pad(converted, (0, length - converted.size))
    return converted[:length]


def load(path, *, sr, mono=True):
    try:
        audio, rate = sf.read(path, dtype="float32")
    except sf.SoundFileRuntimeError:
        # 保留 SDK 原先支持的其它格式，普通参考录音不加载 numba/LLVM。
        import librosa

        return librosa.load(path, sr=sr, mono=mono)
    audio = audio.T
    if mono and audio.ndim > 1:
        audio = audio.mean(axis=0)
    if sr is None:
        return audio, rate
    return resample(audio, orig_sr=rate, target_sr=sr), sr
