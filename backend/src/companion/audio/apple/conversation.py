"""根据 Mac 实机参考数据与本次会话的播放时间判断语音合成是否适合实时对话。"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict
from pathlib import Path
from threading import Lock

from streamvox.assets.apple import Device, detect
from streamvox.assets.verified_files import cached_sha256
from streamvox.realtime import PlaybackMeter, RealtimeAssessment, TurnTiming, assess_realtime

# 只匹配实测清单。模型或播放策略更新后重新测量。
# 顺序为样本数、总耗时 / 总音频时长、首响中位毫秒、缺口超过 80 毫秒的句数。
# 元组末项为热启动首包中位数（毫秒），仅用于展示。起播与语速实测见 tools/apple_eval/RESULTS.md。
REFERENCE: dict[str, tuple[RealtimeAssessment, int]] = {
    # moss-tts-nano-onnx
    "dd88597d49090a4ca2b3e57a860b5fed174de0257339ccd38299b4c2c961be99": (
        RealtimeAssessment(32, 0.103318, 80.339, 0), 16,
    ),
    # qwen3-tts-clone-0.6b-gguf
    "cadc3eeb1e63182efedc5907ad2f68609c269c36b49e54e09fcc3fa96370dc0c": (
        RealtimeAssessment(32, 0.415246, 299.042, 0), 72,
    ),
    # qwen3-tts-clone-1.7b-gguf
    "68e289736a796fcdf4d29b0359e0b7e3841a338761db8d38cdebf3c504959dd6": (
        RealtimeAssessment(32, 0.632824, 315.483, 0), 103,
    ),
    # voxcpm2-gguf
    "7236c542a98a4e99456fc2d7848638373441dc33fa017802d8d89f12f5c73e7f": (
        RealtimeAssessment(32, 0.522803, 251.095, 0), 111,
    ),
    # StreamVox 24k Realtime Apple. NearMate 开场门控，3 个合成音色各读 12 句。
    "44f03fa38b74432855b59e3e3564560aeb942faa86f9b3de5d1034dfe3a27477": (
        RealtimeAssessment(36, 0.712494, 109.690, 0), 89,
    ),
    # breeze-tts-2-gguf
    "d92f479dcc18de20af334fa6c31738dadf8a45584f3255a694c19c59fe1f1287": (
        RealtimeAssessment(36, 1.590623, 3942.951, 0), 193,
    ),
    # s2-pro-4b-gguf
    "eee0e691a5b924564e18510f9dbc57dc926440dc5110f098c97aece7b2eb5979": (
        RealtimeAssessment(21, 1.927038, 2835.790, 0), 135,
    ),
}


_lock = Lock()
_recent: dict[str, deque[TurnTiming]] = {}


def assessment(pin: dict, *, device: Device | None = None, active: bool = False) -> dict | None:
    """用设备实测判断性能。当前可用内存只提示启动风险，不参与精度选择。"""
    if pin.get("format") != "streamvox.apple.1":
        return None
    device = device or detect()
    if not device:
        return None
    identity = (device.name, device.total_mib)
    digest = pin["manifest_sha256"]
    with _lock:
        turns = tuple(_recent.get(digest, ()))
    local = len(turns) >= 3 and sum(r.audio_ms for r in turns) >= 6000
    if local:
        result = assess_realtime(turns)
        hardware = identity
        details: dict[str, int | str] = {}
    elif digest in REFERENCE:
        result, hot_ms = REFERENCE[digest]
        hardware = ("Apple M5", 16384)
        details = {"hot_packet_ms": hot_ms}
    else:
        return None
    # 当前引擎已经占用内存，不能把剩余容量与它启动前所需的容量再次比较。
    required = pin.get("min_working_mib", 0)
    if not active and 0 < device.available_mib < required:
        details["memory_note"] = (
            f"本机可用约 {device.available_mib / 1024:.1f} GiB，运行参考 {required / 1024:.1f} GiB。"
            "切换模型可释放部分内存，内存紧张时首响可能变慢。"
        )
    return {
        "supported": result.supported,
        "source": "session" if local else "reference",
        "device": f"{hardware[0]} · {hardware[1] / 1024:g} GB",
        "same_hardware": hardware == identity,
        "samples": result.samples,
        **details,
        "rtf": result.rtf if abs(result.rtf - 1) < 0.0001 else round(result.rtf, 4),
        "onset_ms": round(result.onset_ms),
        "interruptions": result.interruptions,
    }


class Turn:
    """只记录送入播放队列的时间和时长。无文本、音频或个人标识。"""

    def __init__(self, digest: str, start: float):
        self._digest = digest
        self._start = start
        self._meter = PlaybackMeter()
        self._trimmed = 0.0
        self._voice_sample = None
        self._leading = 0.0

    def observe(self, now, size, rate, gate):
        if not size or gate is None or gate.voice_start_sample is None or rate <= 0:
            return
        duration = size * 500.0 / rate
        self._meter.push((now - self._start) * 1000, duration)
        # 微弱起音可能先于常规音量若干包。仅在测到起音或达到常规音量时更新。
        if self._voice_sample != gate.voice_start_sample:
            self._voice_sample = gate.voice_start_sample
            self._trimmed = gate.trimmed_samples * 1000 / rate
            self._leading = (self._voice_sample - gate.trimmed_samples) * 1000 / rate
            if (partial := self._meter.finish()) is not None:
                self._leading += partial.gap_ms

    def finish(self) -> dict | None:
        """只在子进程产生计时数据，向主进程交付可序列化的数值。"""
        item = self._meter.finish()
        if item is None:
            return None
        # 合成 RTF 包括原始前导静音。播放缺口只能用真正进入队列的 PCM 计算。
        values = asdict(item)
        values["audio_ms"] += self._trimmed
        values["onset_ms"] += self._leading
        return {"manifest": self._digest, **values}


def record(payload: dict) -> None:
    """由主进程的助手桥接线程保存，忽略旧清单、静音和损坏的测量。"""
    digest = payload.get("manifest")
    if not isinstance(digest, str) or digest not in REFERENCE:
        return
    try:
        item = TurnTiming(*(payload[k] for k in ("audio_ms", "elapsed_ms", "onset_ms", "gap_ms")))
        assess_realtime([item])
    except (KeyError, TypeError, ValueError, OverflowError):
        return
    with _lock:
        _recent.setdefault(digest, deque(maxlen=12)).append(item)


def begin(engine, start: float) -> Turn | None:
    if not getattr(engine, "actual_backends", {}).get("mlx"):
        return None
    directory = getattr(engine, "model_dir", None)
    if not directory:
        return None
    try:
        digest = cached_sha256(Path(directory) / "manifest.json")
    except (OSError, ValueError):
        return None
    return Turn(digest, start)
