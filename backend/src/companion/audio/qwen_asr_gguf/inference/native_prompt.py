"""Qwen3-ASR 的原生分块提示和语言标记处理。"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .schema import DecodeResult


def prompt_parts(context: str | None, language: str | None, history: str) -> tuple[str, str]:
    """按官方 chat_template.json 构造音频前后两部分。"""
    left = f"<|im_start|>system\n{context or ''}<|im_end|>\n<|im_start|>user\n<|audio_start|>"
    right = "<|audio_end|><|im_end|>\n<|im_start|>assistant\n"
    if language:
        right += f"language {language}"
    if language or history:
        right += "<asr_text>" + history
    return left, right


def strip_language(result: DecodeResult, text_token: int) -> None:
    """只处理模型在自动语种模式下生成的头部，热词位置与文本一起移动。"""
    metadata, tag, words = result.text.partition("<asr_text>")
    if not tag or not metadata.strip().lower().startswith("language "):
        return
    if text_token not in result.stable_tokens:
        return
    start = result.stable_tokens.index(text_token) + 1
    result.text = words
    result.stable_tokens = result.stable_tokens[start:]
    result.topk_token_ids = result.topk_token_ids[start:]
    result.topk_token_probs = result.topk_token_probs[start:]


def transcribe_chunk(
    decode: Callable[[str | None], DecodeResult],
    audio: np.ndarray,
    language: str | None,
    text_token: int,
    standalone: bool,
    *,
    window_probe: Callable[[], DecodeResult] | None = None,
) -> DecodeResult:
    """极低电平下先允许模型判断无语音，避免强制生成指定语言。

    峰值只决定是否增加一次检查。不会按音量截断录音或删除短词。
    两次解码复用同一份编码结果。已有稳定文本的窗口不执行额外检查。
    分块时由调用方提供覆盖整个历史音频窗口的检查，解码完整的语种头。
    """
    probe = None
    if ((standalone and language) or window_probe is not None) and np.max(
        np.abs(audio), initial=0
    ) < 1.0 / 1024:
        probe = window_probe() if window_probe is not None else decode(None)
        strip_language(probe, text_token)
        if not probe.text.strip():
            return probe
    result = decode(language)
    if not language and standalone:
        strip_language(result, text_token)
    if probe is not None:
        result.t_prefill += probe.t_prefill
        result.t_generate += probe.t_generate
        result.n_prefill += probe.n_prefill
        result.n_generate += probe.n_generate
    return result
