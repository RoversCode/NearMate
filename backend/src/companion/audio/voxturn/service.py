"""每台设备共享一个 VoxTurn 实例。模型选择在每次开口时冻结，直到这句话结束。"""

from __future__ import annotations

import platform
import sys
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Event, RLock, Timer
from time import perf_counter

from companion.audio.providers.base import SmartTurnDecision
from companion.audio.voxturn import assets
from companion.audio.voxturn.process import WINDOW_BYTES, DelayedReply, VoxProcess
from companion.observability.logging_config import get_backend_logger
from companion.runtime_assets.control import check_cancelled
from companion.runtime_assets.io import safe_asset_path

# 基于 200 ms 停顿的中文回放单独校准，不能复用 Smart Turn 的 0.70 / 0.50。
FINISH = 0.175
AMBIGUOUS = 0.08
_RETRY_DELAY = 5.0
_RETRY_COOLDOWN = 60.0
_PREFETCH_IDLE = 6.0
_MISS_WINDOW = 60.0
_PAUSE_SECONDS = 30.0
logger = get_backend_logger(__name__)


def _load(directory: Path, *, download, progress, cancelled):
    if download:
        assets.download(directory, progress, cancelled)
    check_cancelled(cancelled)
    progress("正在校验文件并预热 Metal")
    if not assets.present(directory):
        raise FileNotFoundError("VoxTurn 文件不完整")
    return VoxProcess(directory, cancelled=cancelled)


class VoxTurnLease:
    """只供当前输入轮持有。推理失败由调用方将同一段音频交还给 Smart Turn。"""

    def __init__(self, owner: TurnDetection, engine: VoxProcess):
        self._owner = owner
        self._engine = engine
        self._released = False

    def submit(self, pcm16: bytes | bytearray) -> Future[tuple[SmartTurnDecision | None, float]]:
        """独立于收音循环等待推理。耗时从提交计到模型返回，不含下一帧的轮询间隔。"""
        start = perf_counter()
        snapshot = bytes(memoryview(pcm16)[-WINDOW_BYTES:])

        def classify():
            result = self.decide_turn_end(snapshot)
            return result, (perf_counter() - start) * 1000

        return self._owner.submit(self._engine, classify)

    def decide_turn_end(self, pcm16: bytes) -> SmartTurnDecision | None:
        if self._released:
            return None
        try:
            probability = self._engine.predict(pcm16)
            if not 0 <= probability <= 1:
                raise ValueError("VoxTurn 返回了无效概率")
        except DelayedReply:
            self._owner.delayed(self._engine)
            return None
        except (RuntimeError, OSError, EOFError, ValueError, ArithmeticError) as exc:
            self._owner.failed(self._engine, exc)
            return None
        return SmartTurnDecision(is_turn_finished=probability >= FINISH, probability=probability)

    def close(self):
        if not self._released:
            self._released = True
            self._owner.release(self._engine)


class TurnDetection:
    def __init__(self, root: Path, *, supported: bool | None = None, load=_load):
        self._root = Path(root)
        self._directory = self._root / "voxturn-v1"
        self._supported = (
            (sys.platform == "darwin" and platform.machine() == "arm64") if supported is None else supported
        )
        self._load = load
        self._lock = RLock()
        self._jobs = ThreadPoolExecutor(max_workers=1, thread_name_prefix="turn-detection")
        self._inflight: Future | None = None
        self._retry: Timer | None = None
        self._retry_after = 0.0
        self._last_activity = 0.0
        self._cancel = Event()
        self._engine: VoxProcess | None = None
        self._users = 0
        self._last: dict | None = None
        self._last_unavailable = False
        self._double_miss_at: float | None = None
        self._pause_until = 0.0
        self._last_vox_wait_ms: float | None = None
        self._selected = "smart_turn"
        self._phase = "ready"
        self._message = ""
        self._needs_repair = False
        self._started = False
        self._closed = False

    def start(self) -> None:
        """启动只恢复已确认的本地选择。没有缓存时保持 Smart Turn 可用。"""
        with self._lock:
            if self._started or not self._supported or self._closed:
                return
            self._started = True
            try:
                marker = safe_asset_path(self._root, "voxturn.enabled")
                if marker.is_file():
                    self.select("voxturn", download=False)
            except (OSError, ValueError):
                self._phase = "error"
                self._message = "无法读取本机设置，已使用 Smart Turn。"

    def record(self, *, vox: bool, elapsed_ms: float, vox_wait_ms: float | None = None) -> None:
        with self._lock:
            self._double_miss_at = None
            self._last_unavailable = False
            self._last_vox_wait_ms = None if vox_wait_ms is None else round(max(0.0, vox_wait_ms), 1)
            self._last = {
                "model": "voxturn" if vox else "smart_turn",
                "elapsed_ms": round(max(0.0, elapsed_ms), 1),
            }

    def record_unavailable(self, vox_wait_ms: float | None) -> None:
        """两路声学判断均不可用时，不能把上一次的模型和耗时当成本次结果。"""
        with self._lock:
            self._last = None
            self._last_unavailable = True
            self._last_vox_wait_ms = None if vox_wait_ms is None else round(max(0.0, vox_wait_ms), 1)
            # 正常的单次回退不影响下句话。只有两路都没有给出分数，才可能需要让出算力。
            previous, self._double_miss_at = self._double_miss_at, None
            if not vox_wait_ms or self._selected != "voxturn" or self._engine is None:
                return
            now = perf_counter()
            if previous is None or now - previous > _MISS_WINDOW:
                self._double_miss_at = now
                return
            self._pause_until = now + _PAUSE_SECONDS
            logger.warning("接话模型连续两次未给出分数，暂缓 VoxTurn %.0f 秒", _PAUSE_SECONDS)

    @property
    def prefer_cpu_backup(self) -> bool:
        """上一句还在回收或两路接连超时时，让备用判断避开同一条 GPU 队列。"""
        with self._lock:
            return self._selected == "voxturn" and self._engine is not None and (
                self._phase == "preparing" or perf_counter() < self._pause_until
            )

    def status(self) -> dict:
        # 路径检查不占用麦克风线程也要用的状态锁。
        cached = self._supported and assets.present(self._directory)
        with self._lock:
            if self._engine is not None and not self._engine.alive:
                self.failed(self._engine)
            # 只在开口或读取状态时检查期限。没有定时唤醒、驻留探测或额外模型加载。
            paused = self._phase == "ready" and perf_counter() < self._pause_until
            return {
                "last_decision": self._last,
                "last_unavailable": self._last_unavailable,
                "last_vox_wait_ms": self._last_vox_wait_ms,
                "supported": self._supported,
                "selected": self._selected,
                "active": "voxturn"
                if self._selected == "voxturn" and self._engine is not None and self._phase == "ready" and not paused
                else "smart_turn",
                "phase": "paused" if paused else self._phase,
                "message": (
                    f"两种接话模型连续两次都未返回分数。暂用 Smart Turn，{_PAUSE_SECONDS:.0f} 秒保护期结束后自动恢复 VoxTurn。"
                    if paused else self._message
                ),
                "cached": cached and not self._needs_repair,
                "size_mb": assets.SIZE_MB,
            }

    def select(self, model: str, *, download: bool = False) -> None:
        if model not in {"smart_turn", "voxturn"} or (download and model != "voxturn"):
            raise ValueError("无效的轮次判断模型")
        if not self._supported and model == "voxturn":
            raise ValueError("此体验版仅支持 Apple Silicon")
        with self._lock:
            if self._closed:
                raise RuntimeError("语音服务已关闭")
            self._started = True
            if model == self._selected and self._phase != "error":
                if self._phase == "ready" and model == "voxturn":
                    self._pause_until = 0.0
                return
            self._pause_until = 0.0
            self._double_miss_at = None
            if model == "smart_turn":
                safe_asset_path(self._root, "voxturn.enabled").unlink(missing_ok=True)
                self._cancel_retry()
                recovering = self._phase == "preparing"
                self._selected, self._phase, self._message = model, "ready", ""
                if not self._users or recovering:
                    self._retire()
                return
            self._cancel_retry()
            self._retry_after = 0.0
            if self._engine is not None:
                # 说话中切回刚才的模型，不需要再分配第二份显存。
                self._persist()
                self._selected, self._phase, self._message = model, "ready", ""
                return
            self._begin_prepare(download)

    def _begin_prepare(self, download: bool) -> None:
        self._cancel.set()
        self._cancel = Event()
        self._selected, self._phase, self._message = "voxturn", "preparing", "正在检查本机文件"
        self._jobs.submit(self._prepare, self._cancel, download)

    def _persist(self) -> None:
        marker = safe_asset_path(self._root, "voxturn.enabled")
        marker.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not marker.is_file():
            marker.touch(mode=0o600)

    def _prepare(self, cancel: Event, download: bool) -> None:
        def progress(value):
            with self._lock:
                if not cancel.is_set():
                    self._message = value

        engine = None
        try:
            check_cancelled(cancel.is_set)
            engine = self._load(
                self._directory, download=download, progress=progress, cancelled=cancel.is_set
            )
            with self._lock:
                if cancel.is_set():
                    return
                self._persist()
                self._engine, engine = engine, None
                self._last_activity = perf_counter()
                self._needs_repair = False
                self._phase, self._message = "ready", ""
        except assets.InvalidAssets:
            with self._lock:
                if not cancel.is_set():
                    self._needs_repair = True
                    self._phase = "error"
                    self._message = "VoxTurn 文件校验失败，正在使用 Smart Turn。再次选择 VoxTurn 可下载修复。"
        except Exception as exc:  # noqa: BLE001 -- 原生模型初始化故障不得中断 Smart Turn 或泄露内部路径
            with self._lock:
                if not cancel.is_set():
                    logger.warning("VoxTurn 初始化失败 kind=%s", type(exc).__name__)
                    self._phase = "error"
                    self._message = "VoxTurn 未能就绪，已使用 Smart Turn。请检查文件、网络或可用内存后重试。"
        finally:
            if engine is not None:
                engine.close()

    def acquire(self, *, anticipate: bool = False) -> VoxTurnLease | None:
        with self._lock:
            if self._selected != "voxturn" or self._phase != "ready" or self._engine is None or self._closed:
                return None
            now = perf_counter()
            if now < self._pause_until:
                return None
            self._users += 1
            if anticipate and now - self._last_activity >= _PREFETCH_IDLE:
                self._last_activity = now
                self._jobs.submit(self._prefetch, self._engine)
            return VoxTurnLease(self, self._engine)

    def _prefetch(self, engine: VoxProcess) -> None:
        try:
            engine.prefetch()
        except (RuntimeError, OSError, EOFError) as exc:
            self.failed(engine, exc)

    def submit(self, engine: VoxProcess, classify) -> Future[tuple[SmartTurnDecision | None, float]]:
        """旧停顿已在推理或回收时，不让新的判断在其后排队再等一次超时。"""
        with self._lock:
            if (
                engine is not self._engine
                or self._phase != "ready"
                or (self._inflight is not None and not self._inflight.done())
            ):
                fallback = Future()
                fallback.set_result((None, 0.0))
                return fallback
            self._last_activity = perf_counter()
            self._inflight = self._jobs.submit(classify)
            return self._inflight

    def release(self, engine: VoxProcess) -> None:
        with self._lock:
            if engine is self._engine:
                self._users -= 1
                if not self._users and self._selected == "smart_turn":
                    self._retire()

    def delayed(self, engine: VoxProcess) -> None:
        with self._lock:
            if engine is not self._engine or self._phase != "ready":
                return
            if self._selected != "voxturn":
                self._retire()
                return
            self._phase = "preparing"
            self._message = "VoxTurn 响应较慢，本句已交给 Smart Turn。正在恢复。"
            self._jobs.submit(self._recover, engine)

    def _recover(self, engine: VoxProcess) -> None:
        started = perf_counter()
        try:
            engine.discard_delayed()
        except (RuntimeError, OSError, EOFError, ValueError) as exc:
            self.failed(engine, exc)
            return
        with self._lock:
            if engine is self._engine:
                self._phase, self._message = "ready", ""
                logger.info("VoxTurn 已回收迟到结果，额外等待 %.1f ms", (perf_counter() - started) * 1000)

    def failed(self, engine: VoxProcess, error: Exception | None = None) -> None:
        with self._lock:
            if engine is not self._engine:
                return
            self._retire()
            if self._selected != "voxturn":
                return
            self._phase = "error"
            invalid = isinstance(error, (ValueError, ArithmeticError))
            reason = "返回无效结果" if invalid else "响应超时或中断"
            retry = not invalid and perf_counter() >= self._retry_after
            action = "稍后自动重试一次。" if retry else "可重新加载。"
            self._message = f"VoxTurn {reason}，正在使用 Smart Turn。{action}"
            logger.warning(
                "VoxTurn 已回退 kind=%s retry=%s",
                type(error).__name__ if error else "ProcessExited", retry,
            )
            if retry:
                self._schedule_retry()

    def _schedule_retry(self) -> None:
        """只从已确认的文件重试一次。预热失败或短时间内再次退出时不循环拉起。"""
        def reload_cached():
            with self._lock:
                if self._retry is not timer or self._closed:
                    return
                self._retry = None
                self._retry_after = perf_counter() + _RETRY_COOLDOWN
                self._begin_prepare(download=False)

        timer = Timer(_RETRY_DELAY, reload_cached)
        timer.daemon = True
        self._retry = timer
        timer.start()

    def _cancel_retry(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None

    def _retire(self) -> None:
        self._cancel.set()
        self._pause_until = 0.0
        self._double_miss_at = None
        self._inflight = None
        if self._engine is not None:
            self._jobs.submit(self._engine.close)
            self._engine = None
            self._users = 0

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._cancel_retry()
            self._retire()
        self._jobs.shutdown(wait=False)
