"""根据 Mac 实机参考数据与本次会话的播放时间判断语音合成是否适合实时对话。"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict
from pathlib import Path
from threading import Lock

from streamvox.assets.apple import Device, detect
from streamvox.assets.verified_files import cached_sha256
from streamvox.realtime import PlaybackMeter, RealtimeAssessment, TurnTiming, assess_realtime

# 只匹配实测清单。模型更新后要复测，不能沿用同名旧模型的数据。
# 顺序为样本数、总耗时 / 总音频时长、首响中位毫秒、缺口超过 80 毫秒的句数。
# 元组末项为热启动首包中位数（毫秒），仅用于展示。原始数据和方法见 StreamVox 3.1 docs/apple-results.md。
REFERENCE: dict[str, tuple[RealtimeAssessment, int]] = {
    # moss-tts-nano-onnx
    "dd88597d49090a4ca2b3e57a860b5fed174de0257339ccd38299b4c2c961be99": (
        RealtimeAssessment(48, 0.113349, 179.24, 0), 28,
    ),
    # qwen3-tts-clone-0.6b-gguf
    "cadc3eeb1e63182efedc5907ad2f68609c269c36b49e54e09fcc3fa96370dc0c": (
        RealtimeAssessment(12, 0.453982, 494.26, 0), 78,
    ),
    # qwen3-tts-clone-1.7b-gguf
    "68e289736a796fcdf4d29b0359e0b7e3841a338761db8d38cdebf3c504959dd6": (
        RealtimeAssessment(12, 0.704065, 642.37, 0), 119,
    ),
    # voxcpm2-gguf
    "7236c542a98a4e99456fc2d7848638373441dc33fa017802d8d89f12f5c73e7f": (
        RealtimeAssessment(12, 0.645241, 546.96, 0), 229,
    ),
    # breeze-tts-2-gguf
    "d92f479dcc18de20af334fa6c31738dadf8a45584f3255a694c19c59fe1f1287": (
        RealtimeAssessment(288, 1.466351, 2230.51, 0), 164,
    ),
    # s2-pro-4b-gguf
    "eee0e691a5b924564e18510f9dbc57dc926440dc5110f098c97aece7b2eb5979": (
        RealtimeAssessment(48, 2.099562, 6252.21, 2), 155,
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
        "rtf": round(result.rtf, 4),
        "onset_ms": round(result.onset_ms),
        "interruptions": result.interruptions,
    }


class Turn:
    """只记录送入播放队列的时间和时长。无文本、音频或个人标识。"""

    def __init__(self, digest: str, start: float):
        self._digest = digest
        self._start = start
        self._meter = PlaybackMeter()
        self._started = False
        self._trimmed = 0.0

    def observe(self, now, size, rate, gate):
        if not size or gate is None or gate.voice_start_sample is None or rate <= 0:
            return
        duration = size * 500.0 / rate
        leading = 0.0
        if not self._started:
            offset = gate.voice_start_sample * 1000 / rate
            leading = min(offset, gate.max_preserved_silence_ms, duration)
            self._trimmed = max(0.0, offset - gate.max_preserved_silence_ms)
            self._started = True
        self._meter.push((now - self._start) * 1000, duration, leading_ms=leading)

    def finish(self) -> dict | None:
        """只在子进程产生计时数据，向主进程交付可序列化的数值。"""
        item = self._meter.finish()
        if item is None:
            return None
        # 合成 RTF 包括原始前导静音。播放缺口只能用真正进入队列的 PCM 计算。
        values = asdict(item)
        values["audio_ms"] += self._trimmed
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
