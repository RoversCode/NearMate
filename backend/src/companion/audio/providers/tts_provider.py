from __future__ import annotations

import os
import re
import sys
import time
import wave
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from threading import Event, RLock
from typing import Any

import numpy as np

from companion.audio.providers.base import TtsChunk
from companion.audio.leading_silence_gate import LeadingSilenceGate
from companion.audio.apple.pace import Pace, pause_allowance, spoken_budget
from companion.audio.streamvox_engine import check_moss_backend, check_realtime_backend, restore_confirmed_voice, streamvox_device
from companion.audio.streamvox_inference_options import (
    normalize_streamvox_inference_options as _normalize_inference_options,
)
from companion.audio.streamvox_models import (
    BREEZE_MODELS,
    BREEZE_REALTIME,
    default_streamvox_model,
    resolve_streamvox_model_profile,
)
from companion.core.streamvox_runtime_config import read_prepared_streamvox_voice
from companion.observability.logging_config import get_backend_logger

logger = get_backend_logger(__name__)


# 中文与英文句末标点都可触发 TTS 片段提交；逗号不切，避免太碎导致语音韵律破裂。
SENTENCE_BOUNDARY_PUNCTUATION = frozenset({"。", "！", "？", "!", "?", "；", ";"})
# 每个 StreamVox 模型都用同名默认音色做启动锚点，避免跨模型复用旧角色名。
DEFAULT_STREAMVOX_ROLE_NAME = "demo_role"


@dataclass(frozen=True)
class StreamVoxProviderConfig:
    """表示 StreamVox provider 的运行配置。

    Attributes:
        model: 当前使用的 StreamVox 模型名。
        device: 推理设备配置。
        llama_backend: GGUF 模型使用的 llama.cpp 后端策略。
        reference_audio_path: 默认音色使用的参考音频路径。
        role_name: 默认音色角色名。
        prompt_text: 参考音频对应的提示文本。
        language: 合成语言配置。
        streamvox_seed: StreamVox 推理随机种子。
        inference_options: 当前模型族专属推理参数。
        allow_missing_requested_role_creation: 是否允许用当前参考资产创建缺失的请求 role。
        track_performance: 是否启用 StreamVox 内部性能跟踪。
        model_directory: 已下载并通过清单校验的模型目录。
        voice_directory: 当前角色素材指纹对应的缓存目录。
        allow_development_fallback: 源码开发态是否允许使用旧的按模型名加载方式。
        onnx_provider: 已确认的 ONNX 后端。
        execution_config_path: 用户确认的执行配置文件。
        voice_setup_path: 用户确认的语音配置状态文件。
    """

    # Provider 只保存模型推理配置，语音准备状态由首次配置服务管理。
    # 已确认角色显式传入自己的模型。仅为未指定模型的开发入口选择本机默认。
    model: str = field(default_factory=default_streamvox_model)
    # 设备默认交给 StreamVox 自动选择，兼容 CPU/GPU 不同机器。
    device: str = "auto"
    # None 表示不显式传 llama_backend，由 StreamVox SDK 使用默认后端选择策略。
    llama_backend: str | None = None
    # StreamVox create_voice 需要的参考音频路径，通常来自 backend/ckpt/streamvox/Condition3.wav。
    reference_audio_path: Path | None = None
    # demo_role 是项目在每个 StreamVox 模型下维护的默认音色名；不同模型的同名角色由 StreamVox 自身隔离。
    role_name: str = DEFAULT_STREAMVOX_ROLE_NAME
    # 参考音频对应文本，用于构造 voice prompt。
    prompt_text: str = "所以今天我想要讨论另外两个问题，很相似。可是却不一样的问题，我相信自己是谁。"
    # StreamVox 默认中文输出；后续多语言可在 provider 配置层扩展。
    language: str = "chinese"
    # None 表示不向 StreamVox 显式传 seed，让 SDK 使用模型默认采样行为。
    streamvox_seed: int | None = None
    # 按模型族保存额外推理参数，例如 Qwen3 language、MOSS mode 或 VoxCPM2 control_text。
    inference_options: dict[str, Any] | None = None
    # 只有角色卡资产完整的启动路径会打开该开关；全局兜底和手动切换不能自动创建任意缺失 role。
    allow_missing_requested_role_creation: bool = False
    # 流式推理性能跟踪默认关闭，避免测试与生产日志噪声。
    track_performance: bool = False
    model_directory: Path | None = None
    voice_directory: Path | None = None
    onnx_provider: str | None = None
    execution_config_path: Path | None = None
    voice_setup_path: Path | None = None
    allow_development_fallback: bool = False


def split_text_for_tts(text: str) -> list[str]:
    """按句末标点优先切分待合成文本。

    Args:
        text: 待切分的完整文本。

    Returns:
        适合逐段送入 TTS 的文本片段列表。
    """

    # 空白内容没有播报意义，直接返回空列表让上层继续等待更多 LLM token。
    if not text.strip():
        return []

    # current 保存当前候选片段；遇到句末标点后立即提交，降低边生成边播的等待时间。
    segments: list[str] = []
    current = ""
    for char in text:
        current += char

        # 标点级切句的业务意图是“短句一到就送 TTS”，但不在逗号处切断自然语气。
        if char in SENTENCE_BOUNDARY_PUNCTUATION:
            segment = current.strip()
            if segment:
                segments.append(segment)
            current = ""

    # 没有结束标点的尾段仍需返回，便于 LLM 完成时 flush 最后一段未闭合文本。
    tail = current.strip()
    if tail:
        segments.append(tail)

    return segments


def _estimate_speech_ms(text: str) -> float:
    """仅估算开始播放的时间。英文按单词、中文按字计，保留常见句间停顿。"""
    units = re.findall(r"[a-zA-Z]+(?:['’][a-zA-Z]+)?|\d|[^\W\d_]|[。！？，、；：.!?,;:]", text)
    duration = 380
    for token in units:
        if token[0].isascii() and token[0].isalpha():
            duration += 460 if not token.isupper() else min(len(token) * 280, 1400)
        elif token[0].isalnum():
            duration += 255
        else:
            duration += 145
    return min(120000.0, float(duration))


def _initial_decode_rtf(engine: Any, duration_ms: float) -> float:
    """从 StreamVox 3 的当前流统计中扣除一次性的文本和参考音预填充。"""
    metrics = getattr(engine, "last_telemetry", None)
    if metrics is None or duration_ms <= 0:
        return 0.0
    return max(0.0, metrics.first_chunk_ms - metrics.prefill_ms) / duration_ms


@dataclass(frozen=True, slots=True)
class _MacPlayout:
    generation_id: str
    until: float
    decode_rtf: float
    deficit_ms: float | None = None
    pace: Pace = Pace()


@dataclass(frozen=True, slots=True)
class _MacPlaybackStart:
    """估算开始播放前需要积累的 PCM。只在开头生效，不更改样本和播放速度。"""

    model: str
    text_length: int
    first_ms: float
    initial_rtf: float
    previous_rtf: float
    startup_ms: float
    previous_deficit_ms: float | None = None
    estimated_ms: float = 0.0
    stable_history: bool = False
    pause_allowance_ms: float = 0.0
    breeze_limits: tuple[float, float | None] = (0.0, None)
    packet_schedule_ms: tuple[float, ...] = ()
    faster_than_estimate: bool = False

    def _qwen_reserve(self, count: int, ratio: float) -> float:
        """预计从当前包到第一次稳态长包所需的播放余量，已到达的包不重复扣除。"""
        plan = self.packet_schedule_ms or (160.0, 160.0, 320.0)
        remaining = plan[count:] or plan[-1:]
        before = needed = 0.0
        # 在最近一轮接近播放速度时，为波动预留至多半包。
        jitter = min(0.5, max(0.0, (max(self.initial_rtf, self.previous_rtf, ratio) - 0.68) * 3))
        for duration in remaining:
            needed = max(needed, (before + duration) * ratio - before + max(24.0, duration * jitter))
            before += duration
        return needed

    def onset_reserve_ms(self, count: int, total_ms: float, decode_ms: float) -> float:
        """首响前可裁掉的部分必须是下一包到达前用不到的音频。"""
        qwen = self.model.startswith("qwen3-tts-")
        moss = self.model == "moss-tts-nano-onnx"
        if not (qwen or moss or self.model == "voxcpm2-gguf"):
            # 持续慢于播放的模型需要完整起播余量。
            return total_ms
        if count > 1 and total_ms > self.first_ms:
            ratio = decode_ms / (total_ms - self.first_ms)
        else:
            ratio = self.initial_rtf + 0.08
        ratio = max(0.14 if moss else 0.47, ratio, min(self.previous_rtf, ratio + 0.15))
        if ratio >= 0.95:
            return total_ms
        if qwen:
            if count == 1:
                return total_ms
            if not self.packet_schedule_ms and count >= 3:
                # 旧版较早进入稳态。首个长包可能伴随一次额外的调度等待。
                return min(total_ms, 336.0)
            floor = 0.54 if self.packet_schedule_ms and self.model.endswith("0.6b-gguf") else 0.72
            return min(total_ms, self._qwen_reserve(count, max(floor, ratio)))
        if moss:
            wait = max(160 * ratio, 480 * ratio - 160) if count == 1 else 320 * ratio
            return min(total_ms, wait + 24)
        # VoxCPM2 的第二包能反映实际扩散耗时。负载平稳时再留 40 ms，
        # 长前缀、首次加载较慢或先前出现过欠载时保留一整包。
        if (
            count == 2
            and 0 < self.initial_rtf < 0.6
            and ratio < 0.65
            and self.previous_rtf < 0.7
            and not self.previous_deficit_ms
        ):
            return min(total_ms, 160 * ratio + 40)
        return min(total_ms, 160.0)

    def _reserve_for_stream(
        self,
        count: int,
        ratio: float,
        total_ms: float,
        next_ms: float,
        *,
        peak_interval: float | None = None,
    ) -> bool:
        """保留下一块和预计欠载所需的时长。首包预填充不参与持续耗时估算。"""
        breeze = self.model in BREEZE_MODELS
        uncertainty = 0.0
        if self.estimated_ms and (ratio >= 1.01 or self.previous_rtf >= 1.03):
            # 仅在生成跟不上播放时，为停顿、数字读法与语气变化另留余量。
            uncertainty = self.pause_allowance_ms * min(1.0, max(0.62, 4 * (ratio - 1.0)))
        if self.previous_rtf and (breeze or count < 10):
            # 从首段的两个短包过渡至稳态。上一句的负载只提供有界的保守修正。
            prior = min(self.previous_rtf, ratio + 0.2)
            trust = min(0.4, (4 if breeze else 1.5) / count)
            ratio += max(0.0, prior - ratio) * trust
        if ratio <= 0.82:
            return total_ms >= next_ms * ratio + 32
        budget = self.estimated_ms or 320 + 210 * self.text_length
        duration = budget + uncertainty
        if breeze and count >= 6 and ratio >= 1.2:
            lower, upper = self.breeze_limits
            # 不凭单个快速分包减少等待。上一段已经结束、当前有连续实测，
            # 两次负载接近且无长间隔时，才按长段预算缓冲。
            if (
                upper is not None
                and 1.2 <= self.previous_rtf <= 1.6
                and ratio <= 1.6
                and abs(self.previous_rtf - ratio) <= 0.12
                and peak_interval is not None
                and 0 < peak_interval <= ratio * 1.2
            ):
                duration = min(duration, upper)
            duration = max(duration, lower)
        remaining = max(0.0, duration - total_ms)
        protected = ratio + (0.06 if ratio >= 0.92 else 0.03)
        if self.model == "s2-pro-4b-gguf" and ratio > 1.5 and peak_interval is not None:
            # 只补偿剩余音频的调度抖动。近期语速快且负载平稳时，已有的时长余量就足够。
            if not self.faster_than_estimate or peak_interval > 1.2 * ratio:
                jitter = min(0.1, max(0.0, peak_interval - ratio))
                protected += min(jitter, next_ms * ratio / max(remaining, 1.0))
        if breeze and ratio >= 1.2 and budget < 1600:
            # 单字应答也可能带长气口和尾音。字数推断在这里经常低估。
            remaining = max(remaining, 1600 - total_ms)
        if breeze and 0.93 <= ratio < 1.5:
            # 单帧 80 ms，接近实时的前几帧不能抵消后续的调度波动。
            # 只为尚未生成的部分预留余量，较长句段最多多计两个百分点。
            cushion = 0.11 + min(0.02, max(0.0, (budget - 6000) / 600000))
            protected = max(protected, min(1 + cushion, ratio + cushion + 0.03))
        reserve = remaining * max(0.0, protected - 1)
        return total_ms >= next_ms + 54 + reserve

    def must_hold(self, ahead_ms: float) -> bool:
        """上一句尚未播完时，仅使用这次回答实际留存的播放余量。"""
        if not self.needs_buffer():
            return False
        if ahead_ms <= 0:
            return True
        streaming = (self.model == "s2-pro-4b-gguf" and self.first_ms < 70) or (
            self.model in BREEZE_MODELS and self.first_ms <= 85
        )
        if not streaming:
            return False
        # S2 的后续包有四帧。上段只剩几十毫秒时，不能据此跳过下一段的防断音缓冲。
        packet_ms = self.first_ms * (4 if self.model.startswith("s2-") else 1)
        ratio = self.previous_rtf or self.initial_rtf
        return ahead_ms < packet_ms + self.estimated_ms * max(0.0, ratio - 1.0)

    def needs_buffer(self) -> bool:
        if self.model.startswith("qwen3-tts-"):
            if self.estimated_ms >= 8000 or (self.estimated_ms >= 4000 and self.initial_rtf >= 0.5):
                return True
            # SDK 提供连续短包时，按到达首个长包前的累计供音量判断。
            if (
                self.packet_schedule_ms
                and 0 < self.initial_rtf < 0.73
                and self.previous_rtf < 0.85
                and self.startup_ms < 1.12 * self.first_ms
                and (self.previous_deficit_ms or 0.0) < 16
                and self._qwen_reserve(1, max(self.initial_rtf + 0.14, self.previous_rtf)) <= self.first_ms
            ):
                return False
            if 0.0 < self.initial_rtf < 0.50 and self.previous_rtf < 0.54 and not self.previous_deficit_ms:
                return False
            return (
                self.initial_rtf >= 0.54
                or self.previous_rtf >= 0.58
                or self.startup_ms > self.first_ms * 0.65
                or (self.previous_deficit_ms or 0.0) > 25
            )
        if self.model == "s2-pro-4b-gguf" and self.first_ms < 70:
            return self.initial_rtf >= 0.34 or self.previous_rtf >= 0.4 or self.startup_ms >= self.first_ms
        if self.model == BREEZE_REALTIME and self.first_ms <= 85:
            # Prefill is a one-time cost. Hold back only for contention or a recent underrun.
            return (
                not 0 < self.initial_rtf < 0.80
                or self.previous_rtf >= 0.90
                or (self.previous_deficit_ms or 0) > 16
                or self.startup_ms >= 3 * self.first_ms
            )
        if self.model in BREEZE_MODELS and self.first_ms <= 85:
            return self.initial_rtf >= 0.7 or self.previous_rtf >= 0.84 or self.startup_ms >= self.first_ms
        if self.model == "moss-tts-nano-onnx":
            # MOSS 起步由 1 帧跳到 2、4 帧。空闲时立即交付，负载升高才等待第二包。
            if 0.0 < self.initial_rtf < 0.25 and self.previous_rtf < 0.25 and not self.previous_deficit_ms:
                return False
            return (
                self.startup_ms >= 0.36 * self.first_ms
                or self.previous_rtf >= 0.4
                or (self.previous_deficit_ms or 0.0) > 25
            )
        if self.model == "voxcpm2-gguf":
            # 预填充较长，真正应该预警的是扣除预填充后单块的扩散和解码成本。
            return (
                self.initial_rtf >= 0.8 or self.previous_rtf >= 0.97 or self.startup_ms >= 3 * self.first_ms
                or (self.estimated_ms >= 4000 and self.initial_rtf >= 0.5 and self.previous_rtf >= 0.55)
            )
        # 语义预填充是一次性开销。Breeze 首包只需做一次主干增量计算，
        # 因此需要在用时超过首包长度时较早观察第二包。
        is_s2 = self.model == "s2-pro-4b-gguf"
        if self.model in BREEZE_MODELS and self.text_length >= 16 and self.startup_ms > self.first_ms * 1.15:
            return True
        if self.previous_deficit_ms == 0 and 0 < self.previous_rtf < 0.90 and 0 < self.initial_rtf < 0.85:
            return False
        prefill_ms = 115 if is_s2 else 50
        long_sentence_at_risk = self.initial_rtf >= 0.77 if is_s2 else self.startup_ms >= self.first_ms * 0.88
        return (
            self.initial_rtf >= 0.87
            or (self.previous_rtf >= 0.96 and self.initial_rtf >= 0.80)
            or (self.text_length >= 24 and long_sentence_at_risk)
            or self.startup_ms > self.first_ms + prefill_ms
        )

    def ready(
        self,
        count: int,
        decode_ms: float,
        total_ms: float,
        latest_ms: float,
        *,
        peak_interval: float | None = None,
    ) -> bool:
        # 排除首包预热。上一句已经较慢时，单次快速分包不一定代表负载恢复。
        # 将上一句与首包的测量各视为一次观测，随新包到达逐渐降低其影响。
        ratio = decode_ms / (total_ms - self.first_ms)
        if self.model.startswith("qwen3-tts-"):
            if (
                self.packet_schedule_ms
                and ratio < 0.93
                and self.previous_rtf < 0.95
                and (peak_interval or 0.0) <= 1.0
                and total_ms >= self._qwen_reserve(count, max(ratio, self.previous_rtf))
            ):
                return True
            if (
                count == 2
                and ratio < 0.86
                and self.previous_rtf < 0.92
                and self.initial_rtf < 0.8
                and (self.previous_deficit_ms or 0.0) < 80
                and total_ms >= self.onset_reserve_ms(count, total_ms, decode_ms) + 4
            ):
                return True
            return self._reserve_for_stream(count, ratio, total_ms, 320.0)
        if self.model == "s2-pro-4b-gguf" and self.first_ms < 70:
            return count >= 3 and self._reserve_for_stream(
                count, ratio, total_ms, 4 * self.first_ms, peak_interval=peak_interval
            )
        if self.model in BREEZE_MODELS and self.first_ms <= 85:
            # 刚完成的两到三句都能跟上播放，而且本次实际到包间隔稳定，才缩短预留。
            # 不沿用上一轮的待播 PCM。等待不足两次测量、负载突变及长文本均保留原策略。
            if (
                self.stable_history
                and count >= 3
                and 75.0 <= latest_ms <= 85.0
                and 0.0 < self.estimated_ms <= 10000.0
                and self.startup_ms <= 400.0
                and 0.0 < self.initial_rtf <= 1.18
                and 0.0 < self.previous_rtf <= 1.01
                and self.previous_deficit_ms is not None
                and self.previous_deficit_ms <= 20.0
                and peak_interval is not None
                and 0.0 < peak_interval < 1.06
            ):
                speed = ratio + 0.4 * max(0.0, self.previous_rtf - ratio)
                reserve = max(0.0, self.estimated_ms - total_ms) * max(0.0, speed + 0.035 - 1.0)
                if speed <= 1.005 and total_ms >= self.first_ms + 54 + reserve:
                    return True
            # 连续两次以上的到包间隔都有余量，且上一句没有欠载时，短句可以较早播放。
            # 均值会掩盖抖动，任一间隔落后、时长未知或长文本都沿用保守的缓冲策略。
            if (
                count >= 3
                and peak_interval is not None
                and 0.0 < peak_interval <= 0.97
                and 0.0 < self.estimated_ms <= 8000.0
                and 0.0 < self.initial_rtf < 1.0
                and 0.0 < self.previous_rtf < 0.99
                and self.previous_deficit_ms is not None
                and self.previous_deficit_ms < 20.0
            ):
                speed = ratio + 0.25 * max(0.0, self.previous_rtf - ratio)
                reserve = max(0.0, self.estimated_ms - total_ms) * max(0.0, speed + 0.04 - 1.0)
                if total_ms >= self.first_ms + 54 + reserve:
                    return True
            return (count >= 3 or (ratio < 0.72 and self.previous_rtf < 0.82)) and self._reserve_for_stream(
                count, ratio, total_ms, self.first_ms, peak_interval=peak_interval
            )
        if self.model == "voxcpm2-gguf":
            # 单包为 160 ms。起步接近或低于播放速度时，再观察两包以抵御
            # 短时的 Metal 调度抖动，持续落后时补足预计的整句差额。
            if ratio < 0.9:
                return True
            duration_ms = min(45000, 320 + 145 * self.text_length)
            reserve_ms = duration_ms * (1 - 1 / max(1.0, ratio))
            return count >= 4 and total_ms >= reserve_ms + latest_ms / 2
        if self.model == "moss-tts-nano-onnx" and count == 2:
            # 前两包只有 240 ms。生成 320 ms 的第一块稳态语音需要接近或超过
            # 这段余量时，再观察一次，避免第三包之前出现短暂的停顿。
            return ratio < 0.5 and self.startup_ms < self.first_ms * 0.43 and self.previous_rtf < 0.5
        if (
            self.model in BREEZE_MODELS
            and self.text_length >= 24
            and self.startup_ms >= self.first_ms * 1.5
            and (count < 4 or total_ms < 3 * self.first_ms)
        ):
            # 新版稳态每块一帧，按已积累的时间判断，避免包数相同但余量减半。
            return False
        sustained_s2 = self.model == "s2-pro-4b-gguf" and self.text_length >= 16
        if sustained_s2 and ratio >= 0.78:
            # SDK 3 的首块有五帧，第二块三帧。观察到第一块稳态的四帧
            # 即可估速，过渡块的生成时间无法代表后半句。
            if (count < 3 or latest_ms < 0.7 * self.first_ms) and (
                not self.previous_rtf or self.previous_rtf >= 0.98
            ):
                return False
            if count < 3 and ratio >= 0.90:
                return False
            # 上一段和当前段都接近实时，长句后半段的调度停顿可能耗尽第三包的余量。
            if count < 4 and self.text_length >= 24 and self.previous_rtf >= 0.94 and ratio >= 0.88:
                return False
        if self.previous_rtf >= 0.96 and self.initial_rtf >= 0.8 and ratio >= 0.78:
            if count == 2 and self.previous_rtf >= 1 and self.initial_rtf >= 0.90:
                return False
            previous = min(self.previous_rtf, 1.25)
            ratio = (ratio * (count - 1) + previous + self.initial_rtf) / (count + 1)
        # 每个汉字约占 200 ms，仅作为流式合成尚不知道总时长时的估计。
        # 若生成慢于播放，先补足预计差额，并留出下一包和短暂调度波动的时间。
        duration_ms = min(45000, 320 + 195 * self.text_length)
        # 上一句的实际最大缺口比按整句实时率外推更准确。模型维持在实时附近
        # 且已经收到稳态包时，覆盖预计剩余耗时、历史缺口和一包调度波动即可。
        if sustained_s2 and count >= 3 and latest_ms >= self.first_ms * 0.7 and (
            self.previous_deficit_ms is not None or not self.previous_rtf
        ):
            remaining_ms = max(0.0, duration_ms - total_ms)
            deficit_ms = remaining_ms * max(0.0, ratio - 1.0)
            if self.previous_deficit_ms is not None:
                # 按当前生成速度恢复的程度减小历史余量，避免一次系统停顿影响后续多轮。
                history = self.previous_deficit_ms * min(1.0, max(0.0, (ratio - 0.85) / 0.15))
                deficit_ms = max(deficit_ms, min(history, 1000.0))
            return total_ms >= latest_ms + 60 + deficit_ms
        safe_ratio = max(1.0, ratio + 0.05)
        reserve_ms = duration_ms * (1 - 1 / safe_ratio)
        if self.text_length >= 16 and self.previous_rtf >= 1 and self.initial_rtf >= 0.86 and ratio >= 0.90:
            # 上一轮已慢于实时、本轮也没有明显恢复。仅由历史推断的余量不超过
            # 一秒。当前实测明显更慢时仍需补足整句的预计差额。
            busy_ratio = min(1.25, self.previous_rtf + 0.16)
            reserve_ms = max(reserve_ms, min(1000, duration_ms * (1 - 1 / busy_ratio)))
        return total_ms >= latest_ms + 45 + reserve_ms


class StreamVoxTtsProvider:
    """把文本句段转换为 StreamVox 流式音频块。"""

    def __init__(
        self,
        *,
        engine: Any | None = None,
        role_name: str | None = None,
        config: StreamVoxProviderConfig | None = None,
        is_generation_active: Callable[[str], bool] | None = None,
    ) -> None:
        """初始化 StreamVox provider。

        Args:
            engine: 可选的已构造 StreamVox engine，主要用于测试注入。
            role_name: 可选的默认角色名；未传入时会确保默认角色存在。
            config: provider 运行配置。
            is_generation_active: generation 有效性检查函数，用于打断时及时停止合成。
        """

        # engine 生命周期锁保证模型切换不会关闭仍在流式推理中的底层引擎。
        self._engine_lock = RLock()
        self._next_hint_at = 0.0
        self._hint_stop: Event | None = None
        self._mac_playout: _MacPlayout | None = None
        # 配置集中保存，避免 stream_segment 每次重复声明模型、语言和音色策略。
        self.config = config or StreamVoxProviderConfig()
        # generation 检查用于插话打断；未传入时默认当前 generation 始终有效。
        self._is_generation_active = is_generation_active or (lambda generation_id: True)
        # engine 注入用于单元测试；生产路径未注入时必须在构造阶段立即加载真实 StreamVox。
        self._engine = self._build_engine(engine=engine)
        # sample_rate 来自真实 StreamVox runtime，不再依赖 TtsChunk 的 24000Hz 默认值。
        self._sample_rate = int(self._engine.runtime.sample_rate)

        requested_role_name = role_name if role_name is not None else self.config.role_name
        self._role_name = self._resolve_requested_role_or_default(
            engine=self._engine,
            config=self.config,
            requested_role_name=requested_role_name,
        )

    def _build_engine(self, *, engine: Any | None = None, config: StreamVoxProviderConfig | None = None) -> Any:
        """创建或接收一个 StreamVox engine。

        Args:
            engine: 外部注入的 engine。
            config: 创建 engine 时使用的配置；未传入时使用当前实例配置。

        Returns:
            可用于合成的 StreamVox engine。
        """

        # active_config 允许 switch_config 先构造新 engine，再决定是否替换当前运行态。
        active_config = config or self.config
        # 记录 engine 初始化耗时，用于区分模型加载、授权和设备选择带来的启动成本。
        engine_started_at = time.perf_counter()
        if engine is None:
            from streamvox import TTSEngine

            if active_config.execution_config_path is None or active_config.voice_setup_path is None:
                if not active_config.allow_development_fallback or os.environ.get("NEARMATE_PACKAGED") == "1":
                    raise RuntimeError("正式语音需要用户已确认的语音配置状态")
                # 源码开发态沿用旧的按模型名加载方式，避免首次开发启动被安装版语音门禁阻断。
                created_engine = TTSEngine(
                    model=active_config.model,
                    device=active_config.device,
                    llama_backend=_streamvox_llama_backend_arg(active_config.llama_backend),
                    verify_model_sha256=False,
                )
                engine_source = "development_legacy"
            else:
                prepared = read_prepared_streamvox_voice(
                    execution_config_path=active_config.execution_config_path,
                    voice_setup_path=active_config.voice_setup_path,
                    model=active_config.model,
                    role_name=active_config.role_name,
                )
                if (
                    active_config.model_directory != prepared.model_directory
                    or active_config.voice_directory != prepared.voice_directory
                    or active_config.onnx_provider != prepared.onnx_provider
                    or active_config.llama_backend != prepared.llama_backend
                ):
                    raise RuntimeError("正式语音参数与已确认状态不一致")
                if active_config.model_directory is None or active_config.voice_directory is None:
                    raise RuntimeError("正式语音需要已确认的模型目录和角色缓存目录")
                model_directory = active_config.model_directory.resolve()
                if not active_config.model_directory.is_absolute() or not (model_directory / "manifest.json").is_file():
                    raise RuntimeError("本地模型尚未下载完整，请先完成语音配置")
                if not active_config.voice_directory.is_absolute() or not active_config.voice_directory.is_dir():
                    raise RuntimeError("当前角色缓存目录不存在，请先完成语音配置")
                if active_config.onnx_provider not in {"cuda", "directml", "cpu"}:
                    raise RuntimeError("正式语音需要明确确认 ONNX 执行方式")
                created_engine = TTSEngine(
                    model=str(model_directory),
                    voice_store_dir=prepared.voice_directory / "voices",
                    device=streamvox_device(prepared.onnx_provider, prepared.llama_backend),
                    llama_backend=_streamvox_llama_backend_arg(active_config.llama_backend),
                    onnx_provider=active_config.onnx_provider,
                    verify_model_sha256=True,
                )
                engine_source = "constructed"
            try:
                check_moss_backend(created_engine, active_config.model, active_config.llama_backend)
                check_realtime_backend(created_engine, active_config.model, active_config.llama_backend)
                if engine_source == "constructed":
                    restore_confirmed_voice(
                        created_engine, prepared.voice_directory, prepared.role_name, prepared.context,
                    )
            except BaseException:
                created_engine.shutdown()
                raise
        else:
            created_engine = engine
            engine_source = "injected"
        engine_elapsed_ms = (time.perf_counter() - engine_started_at) * 1000
        logger.info(
            "StreamVox engine initialized model=%s device=%s llama_backend=%s source=%s elapsed_ms=%.2f",
            active_config.model,
            active_config.device,
            active_config.llama_backend,
            engine_source,
            engine_elapsed_ms,
        )
        return created_engine

    def _shutdown_engine(self, engine: Any, *, reason: str) -> None:
        """关闭一个 StreamVox engine。

        Args:
            engine: 待关闭的 engine。
            reason: 关闭原因，用于日志诊断。
        """

        # 部分 fake 或旧版 StreamVox engine 可能没有 shutdown，生命周期收口在能力存在时执行。
        shutdown_engine = getattr(engine, "shutdown", None)
        if callable(shutdown_engine):
            logger.info("StreamVox engine shutdown reason=%s", reason)
            shutdown_engine()

    def runtime_state(self) -> dict[str, Any]:
        """返回当前 StreamVox 运行状态。

        Returns:
            面向控制台和管理接口的运行状态快照。
        """

        return {
            "model": self.config.model,
            "device": self.config.device,
            "llama_backend": self.config.llama_backend,
            "onnx_provider": self.config.onnx_provider,
            "model_directory": str(self.config.model_directory) if self.config.model_directory else None,
            "voice_directory": str(self.config.voice_directory) if self.config.voice_directory else None,
            "actual_backends": getattr(self._engine, "actual_backends", {}),
            "role_name": str(self._role_name),
            "streamvox_seed": self.config.streamvox_seed,
            "inference_options": _normalize_inference_options(
                model=self.config.model,
                inference_options=self.config.inference_options,
            ),
            "sample_rate": self._sample_rate,
            "roles": self.list_roles(),
        }

    def list_roles(self) -> list[str]:
        """列出当前模型下已缓存的角色。

        Returns:
            当前模型下可用的角色名列表。
        """

        # roles 是外部 SDK 返回值，统一转成普通字符串列表，避免前端收到 tuple 或其它可迭代对象。
        return [str(role) for role in self._engine.list_voices()]

    def ensure_default_role(self) -> str:
        """确保当前模型下存在默认持久音色。

        Returns:
            当前可用的默认角色名。
        """

        return self._ensure_default_role_for_engine(engine=self._engine, config=self.config)

    def _resolve_requested_role_or_default(
        self,
        *,
        engine: Any,
        config: StreamVoxProviderConfig,
        requested_role_name: str | None,
    ) -> str:
        """解析请求音色，不存在时回落到默认音色。

        Args:
            engine: 目标 StreamVox engine。
            config: 与该 engine 对应的配置。
            requested_role_name: 外部希望使用的 role。

        Returns:
            当前模型下最终可用的 role 名称。
        """

        normalized_requested_role_name = (requested_role_name or "").strip()
        roles = [str(role) for role in engine.list_voices()]
        if normalized_requested_role_name and normalized_requested_role_name in roles:
            self._prepare_streaming_role(engine, normalized_requested_role_name)
            logger.info(
                "StreamVox prompt initialized role_name=%s reference_audio_path=%s source=requested_existing elapsed_ms=%.2f",
                normalized_requested_role_name,
                config.reference_audio_path,
                0.0,
            )
            return normalized_requested_role_name

        if normalized_requested_role_name:
            if config.allow_missing_requested_role_creation:
                return self._create_requested_role_for_engine(
                    engine=engine,
                    config=config,
                    requested_role_name=normalized_requested_role_name,
                )
            logger.warning(
                "StreamVox requested role missing; falling back to default role requested_role_name=%s default_role_name=%s",
                normalized_requested_role_name,
                DEFAULT_STREAMVOX_ROLE_NAME,
            )
        return self._ensure_default_role_for_engine(
            engine=engine,
            config=self._config_with_role_name(config, DEFAULT_STREAMVOX_ROLE_NAME),
        )

    @staticmethod
    def _prepare_streaming_role(engine, role_name: str) -> None:
        """在角色切换时恢复本地参考前缀，避免第一句话才去加载音色缓存。"""
        if sys.platform == "darwin":
            prepare = getattr(engine, "preload_voice", None)
            if callable(prepare):
                prepare(role_name)

    def _create_requested_role_for_engine(
        self,
        *,
        engine: Any,
        config: StreamVoxProviderConfig,
        requested_role_name: str,
    ) -> str:
        """用受信任资产创建缺失的请求音色。

        Args:
            engine: 目标 StreamVox engine。
            config: 包含参考音频和 prompt 的 provider 配置。
            requested_role_name: 需要创建的角色卡音色名。

        Returns:
            创建完成后的 role 名称。
        """

        normalized_prompt_text = config.prompt_text.strip()
        if config.reference_audio_path is None or not normalized_prompt_text:
            raise ValueError("创建角色卡 StreamVox 音色需要 reference_audio_path 和 prompt_text")
        prompt_started_at = time.perf_counter()
        engine.create_voice(
            voice_id=requested_role_name,
            audio_path=str(config.reference_audio_path),
            prompt_text=normalized_prompt_text,
            persist=True,
        )
        prompt_elapsed_ms = (time.perf_counter() - prompt_started_at) * 1000
        logger.info(
            "StreamVox requested role initialized role_name=%s reference_audio_path=%s source=created_requested elapsed_ms=%.2f",
            requested_role_name,
            config.reference_audio_path,
            prompt_elapsed_ms,
        )
        return requested_role_name

    def _ensure_default_role_for_engine(self, *, engine: Any, config: StreamVoxProviderConfig) -> str:
        """确保指定 engine 对应模型下存在默认持久音色。

        Args:
            engine: 目标 StreamVox engine。
            config: 与该 engine 对应的配置。

        Returns:
            已存在或新创建的默认角色名。
        """

        # prompt 初始化是启动路径的关键耗时，单独计时便于定位默认音色首次构建成本。
        prompt_started_at = time.perf_counter()
        roles = [str(role) for role in engine.list_voices()]
        if config.role_name in roles:
            self._prepare_streaming_role(engine, config.role_name)
            prompt_elapsed_ms = (time.perf_counter() - prompt_started_at) * 1000
            logger.info(
                "StreamVox prompt initialized role_name=%s reference_audio_path=%s source=existing elapsed_ms=%.2f",
                config.role_name,
                config.reference_audio_path,
                prompt_elapsed_ms,
            )
            return config.role_name

        # 默认音色必须落盘缓存，业务意图是首句正式合成不再承担参考音频编码开销。
        if config.reference_audio_path is None:
            # 这是运行态缺少已准备素材，而不是调用参数格式错误；上层统一按
            # RuntimeError 将它转成可恢复的配置阻断。
            raise RuntimeError("当前角色音色尚未准备：创建 StreamVox 默认音色需要 reference_audio_path")
        engine.create_voice(
            voice_id=config.role_name,
            audio_path=str(config.reference_audio_path),
            prompt_text=config.prompt_text,
            persist=True,
        )
        prompt_elapsed_ms = (time.perf_counter() - prompt_started_at) * 1000
        logger.info(
            "StreamVox prompt initialized role_name=%s reference_audio_path=%s source=created elapsed_ms=%.2f",
            config.role_name,
            config.reference_audio_path,
            prompt_elapsed_ms,
        )
        return config.role_name

    def _config_with_role_name(self, config: StreamVoxProviderConfig, role_name: str) -> StreamVoxProviderConfig:
        """用指定 role_name 派生 provider 配置。"""

        return StreamVoxProviderConfig(
            model=config.model,
            device=config.device,
            llama_backend=config.llama_backend,
            reference_audio_path=config.reference_audio_path,
            role_name=role_name,
            prompt_text=config.prompt_text,
            language=config.language,
            streamvox_seed=config.streamvox_seed,
            inference_options=config.inference_options,
            allow_missing_requested_role_creation=config.allow_missing_requested_role_creation,
            track_performance=config.track_performance,
            model_directory=config.model_directory,
            voice_directory=config.voice_directory,
            onnx_provider=config.onnx_provider,
            execution_config_path=config.execution_config_path,
            voice_setup_path=config.voice_setup_path,
            allow_development_fallback=config.allow_development_fallback,
        )

    def _switch_runtime_options_without_engine_rebuild(
        self,
        *,
        config: StreamVoxProviderConfig,
        role_name: str,
    ) -> dict[str, Any]:
        """在当前 engine 内切换默认音色和推理参数。

        Args:
            config: 已归一化的新运行配置。
            role_name: 目标默认音色名。

        Returns:
            更新后的运行状态快照。
        """

        # 同模型同设备只需要改变运行态配置，重建 engine 会造成无意义的模型卸载和重新加载。
        next_role_name = self._resolve_requested_role_or_default(
            engine=self._engine,
            config=config,
            requested_role_name=role_name,
        )
        self.config = config
        self._role_name = next_role_name
        return self.runtime_state()

    def delete_role(self, role_name: str) -> Any:
        """删除当前模型下的指定缓存角色。

        Args:
            role_name: 待删除的角色名。

        Returns:
            StreamVox SDK 返回的删除结果。
        """

        # 角色名先裁剪，避免 UI 传入不可见空白导致 StreamVox 尝试删除错误角色。
        normalized_role_name = role_name.strip()
        if not normalized_role_name:
            raise ValueError("StreamVox role_name must not be blank")
        return self._engine.delete_voices(normalized_role_name)

    def create_role(self, *, role_name: str, audio_path: Path, prompt_text: str) -> dict[str, Any]:
        """在当前模型下创建可复用角色。

        Args:
            role_name: 新角色名。
            audio_path: 参考音频路径。
            prompt_text: 参考音频对应文本。

        Returns:
            创建完成后的运行状态快照。
        """

        # 控制台输入可能携带首尾空白，进入 StreamVox 缓存键前统一裁剪，避免同一角色出现不可见差异。
        normalized_role_name = role_name.strip()
        # 参考文本必须和音频内容对应；空文本会显著降低克隆可靠性，因此在 provider 层直接拒绝。
        normalized_prompt_text = prompt_text.strip()
        if not normalized_role_name or not normalized_prompt_text:
            raise ValueError("StreamVox role_name and prompt_text must not be blank")

        # 角色缓存是当前模型粒度的事实源；已存在角色不能静默覆盖，避免用户误删稳定音色资产。
        existing_roles = self.list_roles()
        if normalized_role_name in existing_roles:
            raise ValueError(f"StreamVox role already exists: {normalized_role_name}")

        # 自定义角色是长期可复用资产，必须 persist=True，正式聊天和试听才能只传 role_name 保持低首包延迟。
        prompt_started_at = time.perf_counter()
        self._engine.create_voice(
            voice_id=normalized_role_name,
            audio_path=str(audio_path),
            prompt_text=normalized_prompt_text,
            persist=True,
        )
        prompt_elapsed_ms = (time.perf_counter() - prompt_started_at) * 1000
        logger.info(
            "StreamVox custom role created role_name=%s model=%s audio_path=%s elapsed_ms=%.2f",
            normalized_role_name,
            self.config.model,
            audio_path,
            prompt_elapsed_ms,
        )
        return self.runtime_state()

    def preview_role(self, *, role_name: str, text: str) -> dict[str, Any]:
        """使用已缓存角色生成试听 WAV。

        Args:
            role_name: 试听使用的角色名。
            text: 试听文本。

        Returns:
            包含 WAV 字节和采样率的试听结果。
        """

        # 试听是人工操作，不参与 generation 打断；这里仍裁剪输入，防止空白请求占用 TTS 资源。
        normalized_role_name = role_name.strip()
        normalized_text = text.strip()
        if not normalized_role_name or not normalized_text:
            raise ValueError("StreamVox preview role_name and text must not be blank")

        # 试听只允许已创建角色，避免在 preview 路径即时构造 prompt，破坏正式链路的低延迟语义。
        if normalized_role_name not in self.list_roles():
            raise ValueError(f"StreamVox role does not exist: {normalized_role_name}")

        # engine.stream 返回流式 float waveform；试听接口需要完整音频，因此在这里合并成一个 WAV 响应。
        preview_started_at = time.perf_counter()
        pcm16_chunks: list[bytes] = []
        raw_chunk_count = 0
        inference_kwargs = self._stream_inference_kwargs()
        try:
            for audio_chunk in self._engine.stream(
                normalized_text,
                voice=normalized_role_name,
                track_performance=self.config.track_performance,
                **inference_kwargs,
            ):
                raw_chunk_count += 1
                pcm16_chunk = _float_audio_to_pcm16(audio_chunk)
                if pcm16_chunk:
                    pcm16_chunks.append(pcm16_chunk)
        except Exception:
            # 试听失败最常见于模型切换、角色缓存或模型族推理参数不匹配，必须把当前运行态一次性打全。
            logger.exception(
                "StreamVox role preview failed model=%s role_name=%s current_role_name=%s roles=%s "
                "sample_rate=%s inference_kwargs=%s raw_chunk_count=%s",
                self.config.model,
                normalized_role_name,
                self._role_name,
                self.list_roles(),
                self._sample_rate,
                inference_kwargs,
                raw_chunk_count,
            )
            raise

        pcm16 = b"".join(pcm16_chunks)
        wav_bytes = _pcm16_to_wav_bytes(pcm16=pcm16, sample_rate=self._sample_rate)
        preview_elapsed_ms = (time.perf_counter() - preview_started_at) * 1000
        logger.info(
            "StreamVox role preview finished role_name=%s text_length=%s elapsed_ms=%.2f "
            "raw_chunk_count=%s pcm16_bytes=%s sample_rate=%s",
            normalized_role_name,
            len(normalized_text),
            preview_elapsed_ms,
            raw_chunk_count,
            len(pcm16),
            self._sample_rate,
        )
        return {
            "wav_bytes": wav_bytes,
            "sample_rate": self._sample_rate,
        }

    def get_prompt_data(self, *, role_name: str) -> Any | None:
        """读取当前模型下指定角色的 StreamVox prompt 数据。

        Args:
            role_name: 需要查询的角色名。

        Returns:
            StreamVox SDK 返回的 PromptData；不存在时返回 None。
        """

        normalized_role_name = role_name.strip()
        if not normalized_role_name:
            raise ValueError("StreamVox role_name must not be blank")
        get_prompt_data = getattr(self._engine, "get_voice", None)
        if not callable(get_prompt_data):
            raise ValueError("StreamVox engine does not support get_voice")
        return get_prompt_data(normalized_role_name)

    def switch_config(
        self,
        *,
        model: str,
        device: str,
        llama_backend: str | None,
        role_name: str,
        streamvox_seed: int | None = None,
        inference_options: dict[str, Any] | None = None,
        before_switch: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """在独占 engine 生命周期期间切换 StreamVox 配置。

        Args:
            model: 新模型名。
            device: 新设备配置。
            llama_backend: 新 llama.cpp 后端策略。
            role_name: 新默认角色名。
            streamvox_seed: 新推理随机种子。
            inference_options: 新模型族专属推理参数。
            before_switch: 输入预检通过后、等待 engine 生命周期锁之前执行的回调。

        Returns:
            切换完成后的运行状态快照。
        """

        # 配置字段统一裁剪，避免空白模型或角色进入 SDK 造成难以理解的底层错误。
        normalized_model = model.strip()
        normalized_device = device.strip() or "auto"
        normalized_llama_backend = _normalize_llama_backend(llama_backend)
        normalized_role_name = role_name.strip()
        normalized_seed = _normalize_streamvox_seed(streamvox_seed)
        normalized_inference_options = _normalize_inference_options(
            model=normalized_model,
            inference_options=inference_options,
        )
        if not normalized_model:
            raise ValueError("StreamVox model and role_name must not be blank")

        # 管理命令必须在取消当前回复前完成无副作用预检；空角色才回落到默认锚点。
        preflight_role_name = normalized_role_name or DEFAULT_STREAMVOX_ROLE_NAME
        if not preflight_role_name:
            raise ValueError("StreamVox model and role_name must not be blank")
        next_config = replace(
            self.config,
            model=normalized_model,
            device=normalized_device,
            llama_backend=normalized_llama_backend,
            role_name=preflight_role_name,
            streamvox_seed=normalized_seed,
            inference_options=normalized_inference_options,
        )
        if self.config.execution_config_path is not None and self.config.voice_setup_path is not None:
            prepared = read_prepared_streamvox_voice(
                execution_config_path=self.config.execution_config_path,
                voice_setup_path=self.config.voice_setup_path,
                model=normalized_model,
                role_name=preflight_role_name,
            )
            next_config = replace(
                next_config,
                model_directory=prepared.model_directory,
                voice_directory=prepared.voice_directory,
                onnx_provider=prepared.onnx_provider,
                llama_backend=prepared.llama_backend,
                device=streamvox_device(prepared.onnx_provider, prepared.llama_backend),
            )
        elif normalized_model != self.config.model:
            raise RuntimeError("跨模型切换需要先完成新模型的语音配置")
        if before_switch is not None:
            before_switch()

        with self._engine_lock:
            self._end_hint()
            # 模型切换沿用已确认的角色绑定，避免用模型名猜测另一份缓存。
            self._mac_playout = None
            if normalized_model != self.config.model:
                normalized_role_name = preflight_role_name
            if not normalized_role_name:
                raise ValueError("StreamVox model and role_name must not be blank")

            # 新配置沿用授权、参考音频、prompt 文本和性能策略，只替换控制台可变项。
            if (
                normalized_model == self.config.model
                and normalized_device == self.config.device
                and normalized_llama_backend == self.config.llama_backend
                and next_config.onnx_provider == self.config.onnx_provider
                and next_config.model_directory == self.config.model_directory
                and next_config.voice_directory == self.config.voice_directory
            ):
                return self._switch_runtime_options_without_engine_rebuild(
                    config=next_config,
                    role_name=normalized_role_name,
                )

            # StreamVox 不同模型的原生后端会占用大量显存；切换前先释放旧 engine，避免新旧模型同时驻留。
            old_engine = self._engine
            self._shutdown_engine(old_engine, reason="switch_config_before_rebuild")

            # 旧 engine 已释放后再准备新 engine；加载失败时向上抛错，由控制台展示明确失败信息。
            next_engine: Any | None = None
            try:
                next_engine = self._build_engine(config=next_config)
                next_sample_rate = int(next_engine.runtime.sample_rate)
                next_role_name = self._resolve_requested_role_or_default(
                    engine=next_engine,
                    config=next_config,
                    requested_role_name=normalized_role_name,
                )
            except Exception:
                # 新 engine 已创建但 prompt 或采样率读取失败时，清理新资源，避免失败模型继续占用显存。
                if next_engine is not None:
                    try:
                        self._shutdown_engine(next_engine, reason="switch_config_failed")
                    except Exception:
                        logger.exception("StreamVox failed to shutdown new engine after switch failure")
                raise

            # 新运行态完全可用后再替换实例字段，避免失败配置污染当前 provider。
            self.config = next_config
            self._engine = next_engine
            self._sample_rate = next_sample_rate
            self._role_name = next_role_name
            return self.runtime_state()

    def anticipate_reply(self, cancelled: Callable[[], bool]) -> Event | None:
        """引擎空闲时提前调入冷页，不能让模型切换或上一轮播放阻塞在线请求。"""
        if sys.platform != "darwin" or self.config.model != BREEZE_REALTIME or cancelled():
            return None
        if not self._engine_lock.acquire(blocking=False):
            return None
        try:
            if self.config.model != BREEZE_REALTIME or time.perf_counter() < self._next_hint_at:
                return None
            from companion.audio.apple.breeze_prefetch import schedule

            self._end_hint()
            self._hint_stop = schedule(self._engine.runtime, cancelled)
            if self._hint_stop is not None:
                self._next_hint_at = time.perf_counter() + 6.0
            return self._hint_stop
        finally:
            self._engine_lock.release()

    def _end_hint(self) -> None:
        if self._hint_stop is not None:
            self._hint_stop.set()
            self._hint_stop = None

    def begin_playback_measurement(self):
        """Mac 的首句测量与合成共用一次输出，不触发额外推理。"""
        if sys.platform != "darwin":
            return None
        from companion.audio.apple.conversation import begin

        return begin(self._engine, start=time.perf_counter())

    def stream_opening(
        self, text: str, generation_id: str
    ) -> tuple[LeadingSilenceGate | None, Iterable[TtsChunk]]:
        """同一轮只在开头做一次静音检测。非原生路径沿用输出通道的门控。"""
        gate = None
        if sys.platform == "darwin" and getattr(self._engine, "actual_backends", {}).get("mlx"):
            gate = LeadingSilenceGate(self._sample_rate, adaptive=True)
        return gate, self.stream_segment(text, generation_id, leading_gate=gate)

    def stream_segment(
        self, text: str, generation_id: str, *, leading_gate: LeadingSilenceGate | None = None
    ) -> Iterable[TtsChunk]:
        """把单段文本转换为流式 PCM16 音频块。

        Args:
            text: 当前待合成的文本句段。
            generation_id: 所属 generation 标识。
            leading_gate: Apple 播放通道提供的首句门控。未提供时返回完整 PCM。

        Yields:
            当前句段对应的流式 TTS 音频块。
        """

        # 空白 segment 没有可播报内容，直接结束迭代，避免制造无意义 final 音频块。
        if not text.strip():
            return

        # 启动前先检查 generation 是否仍有效，避免被取消的回复继续占用 TTS 资源。
        if not self._is_generation_active(generation_id):
            return

        # 句段迭代期间持有生命周期锁，确保模型切换不会关闭正在产出音频的底层 engine。
        with self._engine_lock:
            self._end_hint()
            # StreamVox 原生返回 numpy waveform chunk；provider 负责转换为网关可发送的 PCM16 字节。
            stream = self._engine.stream(
                text,
                voice=self._role_name,
                track_performance=self.config.track_performance,
                **self._stream_inference_kwargs(),
            )

            # 记录本 segment 是否已经产出过真实音频；只有有音频时才需要发送结束 marker。
            has_audio = False
            # segment_started_at 用于计算当前句段从提交给 StreamVox 到每个 chunk 到达的累计耗时。
            segment_started_at = time.perf_counter()
            # raw_chunk_index 是 StreamVox 原始 chunk 序号，空音频 chunk 也会计入，便于诊断上游输出形态。
            raw_chunk_index = 0
            # audio_chunk_count 只统计真正 yield 给播放通道的非空音频块。
            audio_chunk_count = 0
            # 没有真实音频时保留零值，保证空流的结束日志也能稳定生成。
            first_audio_elapsed_ms = 0.0
            buffered: list[TtsChunk] | None = None
            backends = getattr(self._engine, "actual_backends", {})
            apple_stream = sys.platform == "darwin" and (
                (
                    self.config.model
                    in {"s2-pro-4b-gguf", *BREEZE_MODELS, "voxcpm2-gguf", "moss-tts-nano-onnx"}
                    and bool(backends.get("mlx"))
                )
                or (self.config.model.startswith("qwen3-tts-") and "predictor" in (backends.get("mlx") or ()))
                or (self.config.model == "moss-tts-nano-onnx" and backends.get("llama") == "metal")
            )
            # 同一轮回答可包含多个句段，只有开头需要建立播放余量。仅记住上一段
            # 已交付 PCM 的预计结束时刻，不缓存音频，取消或换代后不能复用旧余量。
            previous, self._mac_playout = self._mac_playout, None
            playout_until = previous.until if previous and previous.generation_id == generation_id else 0.0
            pace = previous.pace.after_pause(segment_started_at - previous.until) if previous else Pace()
            pace_basis = 0.0
            generated_ms = 0.0
            deficit_ms = 0.0
            start_policy = None
            buffered_ms = 0.0
            last_decode_ms = peak_interval = 0.0
            startup_ms = 0.0
            qwen_cpu = (
                sys.platform == "darwin"
                and self.config.llama_backend == "cpu"
                and self.config.model in {"qwen3-tts-clone-0.6b-gguf", "qwen3-tts-clone-1.7b-gguf"}
            )
            check_playback_rate = qwen_cpu or (
                sys.platform == "darwin" and self.config.model in {"s2-pro-4b-gguf", "voxcpm2-gguf", *BREEZE_MODELS}
            )

            def prepare(
                chunk: TtsChunk, now: float, queued_ms: float = 0.0, *, done: bool = False
            ) -> TtsChunk | None:
                """同批待发的块无需再次预留。只给已交付的 PCM 记播放余量。"""
                nonlocal playout_until
                if leading_gate is not None:
                    reserve = 0.0
                    if not leading_gate.completed and not done and start_policy is not None:
                        decode = (now - segment_started_at) * 1000 - first_audio_elapsed_ms
                        reserve = start_policy.onset_reserve_ms(audio_chunk_count, generated_ms, decode)
                    parts = leading_gate.push(chunk.pcm16, reserve_ms=max(0.0, reserve - queued_ms))
                    if not parts:
                        return None
                    if parts[0] is not chunk.pcm16:
                        chunk = replace(chunk, pcm16=parts[0])
                if apple_stream:
                    playout_until = max(playout_until, now) + len(chunk.pcm16) / (2 * self._sample_rate)
                return chunk

            for audio_chunk in stream:
                chunk_received_at = time.perf_counter()
                raw_chunk_index += 1
                # 每块产出前都检查 generation，插话取消后立即丢弃剩余音频。
                if not self._is_generation_active(generation_id):
                    return

                # 当前 StreamVox chunk 先转码；空 PCM 没有播放价值，必须跳过以免前端收到空普通 chunk。
                current_pcm16 = _float_audio_to_pcm16(audio_chunk)
                if not current_pcm16:
                    continue
                duration_ms = len(current_pcm16) * 1000 / (2 * self._sample_rate)
                if apple_stream and audio_chunk_count:
                    elapsed_ms = (chunk_received_at - segment_started_at) * 1000
                    deficit_ms = max(deficit_ms, elapsed_ms - first_audio_elapsed_ms - generated_ms)
                generated_ms += duration_ms

                if audio_chunk_count == 0:
                    first_audio_elapsed_ms = (chunk_received_at - segment_started_at) * 1000
                    startup_ms = first_audio_elapsed_ms
                    if apple_stream:
                        if (self.config.model == "s2-pro-4b-gguf" and duration_ms < 70) or (
                            self.config.model in BREEZE_MODELS and duration_ms <= 85
                        ):
                            pace_basis = spoken_budget(text)
                        predicted_ms = pace.budget(pace_basis) if pace_basis else _estimate_speech_ms(text)
                        start_policy = _MacPlaybackStart(
                            model=self.config.model,
                            text_length=len(text),
                            first_ms=duration_ms,
                            startup_ms=first_audio_elapsed_ms,
                            initial_rtf=_initial_decode_rtf(self._engine, duration_ms),
                            previous_rtf=previous.decode_rtf if previous else 0.0,
                            previous_deficit_ms=previous.deficit_ms if previous else None,
                            packet_schedule_ms=tuple(
                                getattr(getattr(self._engine, "last_telemetry", None), "packet_schedule_ms", ())
                            ),
                            estimated_ms=predicted_ms,
                            stable_history=pace.steady,
                            faster_than_estimate=pace.faster_than_estimate,
                            breeze_limits=(
                                pace.breeze_limits(text, pace_basis)
                                if self.config.model in BREEZE_MODELS
                                else (0.0, None)
                            ),
                            pause_allowance_ms=pause_allowance(
                                text,
                                pace_basis,
                                expressive=self.config.model in BREEZE_MODELS,
                                predicted_ms=predicted_ms,
                            ),
                        )
                        if start_policy.must_hold(1000 * (playout_until - chunk_received_at)):
                            buffered = []
                    elif check_playback_rate and first_audio_elapsed_ms > duration_ms + (0 if qwen_cpu else 250):
                        # Qwen 首包要扣除声码器的四帧预读，CPU 模式下多备一块再开始播放。
                        buffered = []
                    logger.info(
                        "StreamVox 首个音频块已生成，generation_id=%s，文本长度=%s，耗时=%.2f毫秒，原始chunk序号=%s",
                        generation_id,
                        len(text),
                        first_audio_elapsed_ms,
                        raw_chunk_index,
                    )

                has_audio = True
                audio_chunk_count += 1
                chunk = TtsChunk(
                    generation_id=generation_id,
                    pcm16=current_pcm16,
                    sample_rate=self._sample_rate,
                    is_final=False,
                )
                if buffered is None:
                    if (out := prepare(chunk, chunk_received_at)) is not None:
                        yield out
                else:
                    buffered.append(chunk)
                    buffered_ms += duration_ms
                    if len(buffered) < 2:
                        continue
                    decode_ms = (chunk_received_at - segment_started_at) * 1000 - startup_ms
                    if start_policy is not None:
                        if duration_ms > 0:
                            peak_interval = max(peak_interval, (decode_ms - last_decode_ms) / duration_ms)
                        last_decode_ms = decode_ms
                        ready_to_play = start_policy.ready(
                            len(buffered), decode_ms, buffered_ms, duration_ms, peak_interval=peak_interval
                        )
                    elif qwen_cpu:
                        # Qwen 的前两包仅有三帧和四帧，稳定阶段每包六帧。起步明显
                        # 较慢时从第三包开始实测持续速度，避免按四帧的耗时误判。
                        startup_ms += decode_ms
                        ready_to_play = decode_ms <= 6 * 80 and startup_ms <= 1100
                        if not ready_to_play:
                            start_policy = _MacPlaybackStart(
                                model=self.config.model,
                                text_length=len(text),
                                first_ms=buffered_ms,
                                startup_ms=startup_ms,
                                initial_rtf=0.0,
                                previous_rtf=0.0,
                            )
                    else:
                        # 原始 GGUF 路径持续过慢时保留整句保护，冷启动后恢复正常则立即交付。
                        ready_to_play = len(buffered) == 2 and decode_ms <= duration_ms
                    if ready_to_play:
                        queued_ms = buffered_ms
                        for ready in buffered:
                            if not self._is_generation_active(generation_id):
                                return
                            queued_ms -= len(ready.pcm16) * 500 / self._sample_rate
                            if (out := prepare(ready, chunk_received_at, queued_ms)) is not None:
                                yield out
                        buffered = None

            if buffered:
                end = time.perf_counter()
                for chunk in buffered:
                    if not self._is_generation_active(generation_id):
                        return
                    if (out := prepare(chunk, end, done=True)) is not None:
                        yield out

            if leading_gate is not None and not leading_gate.completed and has_audio:
                if not self._is_generation_active(generation_id):
                    return
                for tail in leading_gate.finish():
                    final_audio = TtsChunk(generation_id, tail, self._sample_rate)
                    if (out := prepare(final_audio, time.perf_counter(), done=True)) is not None:
                        yield out

            segment_total_ms = (time.perf_counter() - segment_started_at) * 1000
            logger.info(
                "StreamVox 句段合成结束，generation_id=%s，文本长度=%s，总耗时=%.2f毫秒，"
                "原始chunk总数=%s，首chunk耗时=%.2f毫秒，实际音频块数=%s，是否产出音频=%s，采样率=%s",
                generation_id,
                len(text),
                segment_total_ms,
                raw_chunk_index,
                first_audio_elapsed_ms,
                audio_chunk_count,
                has_audio,
                self._sample_rate,
            )

            # 没有任何真实音频时自然结束，不额外制造空 final marker，避免前端收到无意义播放事件。
            if not has_audio:
                return

            # 结束前再次检查 generation，避免取消发生在最后一块之后时还发送 final 标记。
            if not self._is_generation_active(generation_id):
                return

            if apple_stream and start_policy is not None:
                # 首包的文本预填充不能当作持续开销。极短句的尾包不足以估算后续速度。
                tail_ms = generated_ms - start_policy.first_ms
                decode_ms = (chunk_received_at - segment_started_at) * 1000 - first_audio_elapsed_ms
                decode_rtf = decode_ms / tail_ms if tail_ms >= 500 else 0.0
                deficit = deficit_ms if tail_ms >= 500 else None
                self._mac_playout = _MacPlayout(
                    generation_id=generation_id,
                    until=playout_until,
                    decode_rtf=decode_rtf,
                    deficit_ms=deficit,
                    pace=pace.observe(pace_basis, generated_ms).record_delivery(decode_rtf, deficit),
                )
            # 独立 final marker 表示 segment 结束；音频块本身保持非 final，避免为了标记结尾延迟首包。
            yield TtsChunk(
                generation_id=generation_id,
                pcm16=b"",
                sample_rate=self._sample_rate,
                is_final=True,
            )

    def _stream_inference_kwargs(self) -> dict[str, Any]:
        """构造当前模型正式推理和试听共用的 StreamVox 参数。

        Returns:
            可直接展开给 `engine.stream` 的关键字参数。
        """

        kwargs = _normalize_inference_options(
            model=self.config.model,
            inference_options=self.config.inference_options,
        )
        if self.config.streamvox_seed is not None:
            kwargs["seed"] = self.config.streamvox_seed

        # 历史默认 language 仍作为 Qwen3 兜底，避免旧配置没有 inference_options 时静默改成 SDK 默认。
        if (
            resolve_streamvox_model_profile(self.config.model).family == "qwen3"
            and "language" not in kwargs
        ):
            kwargs["language"] = self.config.language
        return kwargs


def _float_audio_to_pcm16(audio_chunk: np.ndarray) -> bytes:
    """把 StreamVox 浮点波形块转换为 PCM16 字节。

    Args:
        audio_chunk: StreamVox 返回的浮点波形块。

    Returns:
        转换后的 PCM16 原始字节。
    """

    # StreamVox 返回 float waveform，先转为一维 float32 并裁剪到可播放范围。
    audio = np.asarray(audio_chunk, dtype=np.float32).reshape(-1)
    if audio.size == 0:
        return b""

    # 使用 32767 与测试/播放侧约定一致，避免 -1.0 乘 32768 带来的不对称边界。
    clipped_audio = np.clip(audio, -1.0, 1.0)
    pcm16 = (clipped_audio * 32767.0).astype(np.int16)
    return pcm16.tobytes()


def _normalize_llama_backend(value: str | None) -> str | None:
    """归一化 StreamVox llama.cpp 后端策略。

    Args:
        value: 控制台或配置文件传入的后端策略；None 表示不显式指定。

    Returns:
        统一小写后的后端策略；空值返回 None。

    Raises:
        ValueError: 传入不支持的后端策略。
    """

    if value is None:
        return None

    normalized_value = value.strip().lower()
    if not normalized_value:
        return None

    if normalized_value not in {"cuda", "vulkan", "metal", "cpu"}:
        raise ValueError("StreamVox llama_backend must be cuda, vulkan, metal, cpu or null")
    return normalized_value


def _streamvox_llama_backend_arg(value: str | None) -> str | None:
    """把内部后端策略转换为 StreamVox SDK 参数。

    Args:
        value: 已归一化或待归一化的后端策略。

    Returns:
        传给 TTSEngine 的 llama_backend；None 表示不给 SDK 显式后端。
    """

    normalized_value = _normalize_llama_backend(value)
    return normalized_value


def _normalize_streamvox_seed(value: Any) -> int | None:
    """归一化 StreamVox 推理随机种子。

    Args:
        value: 控制台、配置文件或管理命令传入的候选值。

    Returns:
        整数种子或 None。

    Raises:
        ValueError: 传入布尔值、非整数或负数。
    """

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("StreamVox seed must be an integer or null")
    if value < 0:
        raise ValueError("StreamVox seed must be greater than or equal to 0")
    return value


def _pcm16_to_wav_bytes(*, pcm16: bytes, sample_rate: int) -> bytes:
    """把单声道 PCM16 字节封装成 WAV 文件字节。

    Args:
        pcm16: 原始 PCM16 音频字节。
        sample_rate: 音频采样率。

    Returns:
        可直接返回给客户端或播放器的 WAV 文件字节。
    """

    # BytesIO 承载内存 WAV，避免试听接口为了临时结果写磁盘文件。
    buffer = BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        # 当前 StreamVox provider 统一输出单声道 PCM16，播放链路和测试都按这个契约解析。
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm16)
    return buffer.getvalue()
