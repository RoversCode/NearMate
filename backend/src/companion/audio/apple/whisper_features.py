"""Smart Turn 使用的定长 Whisper 特征。一次处理全部帧，保留参考实现的精度转换顺序。"""

from __future__ import annotations

import numpy as np

from companion.audio.qwen_asr_gguf.inference.encoder import FastWhisperMel


class SmartTurnFeatures:
    def __init__(self):
        mel = FastWhisperMel(n_mels=80, filter_dtype=np.float64)
        self.filters = mel.filters.T
        self.window = mel.window

    def extract(self, samples: np.ndarray) -> np.ndarray:
        """输入为上游已经前置补零的 8 秒单声道窗口。"""
        normalized = (samples - samples.mean()) / np.sqrt(samples.var() + 1e-7)
        padded = np.pad(normalized, 200, mode="reflect")
        frames = np.lib.stride_tricks.sliding_window_view(padded, 400)[::160]
        stft = np.fft.rfft(frames * self.window).astype(np.complex64)
        power = np.abs(stft, dtype=np.float64) ** 2
        mel = self.filters @ power.T
        log = np.log10(np.maximum(mel, 1e-10)).astype(np.float32)[:, :-1]
        return ((np.maximum(log, log.max() - 8.0) + 4.0) * 0.25)[None]
