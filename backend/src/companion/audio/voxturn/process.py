"""在独立进程持有 Metal 模型。切回 Smart Turn 后进程退出，整块显存可以释放。"""

from __future__ import annotations

import multiprocessing
import struct
from pathlib import Path
from threading import Lock
from time import perf_counter

import numpy as np

from companion.audio.voxturn.assets import InvalidAssets
from companion.audio.voxturn.weights import staging
from companion.runtime_assets.control import CancellationCheck, check_cancelled

_SAMPLES = 8 * 16000
WINDOW_BYTES = _SAMPLES * np.dtype(np.int16).itemsize
# 当句等待上限。超过后在后台回收，不让秒级等待阻塞收音。
_TIMEOUT = 0.4
# 负载高时实测有 2.59 秒才完成的有效判断。此预算仅供后台回收，绝不延长当句等待。
_DRAIN_TIMEOUT = 6.0


class DelayedReply(TimeoutError):
    """本轮来不及等待。回收这次回答前不能发下一轮音频。"""


def _configure_metal(mx) -> None:
    """限制本子进程空闲缓存。内存充足时减少停顿后唤回权重的开销。"""
    mx.set_cache_limit(64 * 1024**2)
    limit = 1280 * 1024**2
    info = mx.device_info()
    if info["memory_size"] >= 16 * 1024**3 and info["max_recommended_working_set_size"] >= limit:
        try:
            mx.set_wired_limit(limit)
        except (RuntimeError, ValueError):
            # 不修改设备的系统限制。驻留不可用时仍可按需调页。
            pass


def _run(root, buffer, channel, scratch):
    """音频只通过固定的共享内存传递。管道仅传控制字和一个概率，不记录声音。"""
    try:
        from companion.audio.voxturn import metal

        _configure_metal(metal.mx)
        try:
            engine = metal.MetalTurn(root, cache=True, scratch=scratch)
        except InvalidAssets:
            channel.send_bytes(b"asset")
            return
        samples = np.frombuffer(buffer, dtype=np.int16)
        if not 0 <= engine.predict(samples) <= 1:
            return
        channel.send_bytes(b"ready")
        while True:
            command = channel.recv_bytes(1)
            if command == b"~":
                # 不读共享音频，不回写分数。下一条判断仍有自己独立的响应期限。
                try:
                    engine.prefetch()
                except (RuntimeError, ValueError, MemoryError):
                    pass
                continue
            if command != b"?":
                break
            score = engine.predict(samples)
            channel.send_bytes(struct.pack("!d", score))
    except Exception:  # noqa: BLE001 -- 关闭管道传达失败，不输出权重路径和原生错误正文
        return
    finally:
        channel.close()


class VoxProcess:
    def __init__(self, root: Path, *, cancelled: CancellationCheck):
        with staging(root) as scratch:
            self._start(root, cancelled, scratch)

    def _start(self, root: Path, cancelled: CancellationCheck, scratch: Path | None) -> None:
        ctx = multiprocessing.get_context("spawn")
        self._cancelled = cancelled
        self._lock = Lock()
        buffer = ctx.RawArray("h", _SAMPLES)
        self._frame = np.frombuffer(buffer, dtype=np.int16)
        self._channel, child = ctx.Pipe()
        self._process = ctx.Process(
            target=_run, args=(root, buffer, child, scratch), name="NearMate-VoxTurn", daemon=True
        )
        self._closed = False
        self._late = False
        try:
            self._process.start()
        except BaseException:
            self._channel.close()
            raise
        finally:
            child.close()
        try:
            deadline = perf_counter() + 45
            while not self._channel.poll(0.08):
                check_cancelled(cancelled)
                if perf_counter() >= deadline:
                    raise TimeoutError("VoxTurn 初始化超时")
            reply = self._channel.recv_bytes(5)
            if reply == b"asset":
                raise InvalidAssets("VoxTurn 文件校验失败")
            if reply != b"ready":
                raise RuntimeError("VoxTurn 未就绪")
        except BaseException:
            self.close()
            raise

    @property
    def alive(self) -> bool:
        return not self._closed and self._process.is_alive()

    def prefetch(self) -> None:
        """只发一个无需回复的提示，不等待 GPU，也不在恢复期间插入新工作。"""
        with self._lock:
            if not self._late and self.alive and not self._cancelled():
                self._channel.send_bytes(b"~")

    def _read_score(self) -> float:
        reply = self._channel.recv_bytes(8)
        if len(reply) != 8:
            raise ValueError("VoxTurn 返回长度无效")
        score = struct.unpack("!d", reply)[0]
        if not 0 <= score <= 1:
            raise ValueError("VoxTurn 返回概率无效")
        return score

    def discard_delayed(self) -> None:
        """仅在后台收走迟到的回答。仍无响应的进程会被释放。"""
        deadline = perf_counter() + _DRAIN_TIMEOUT
        while True:
            check_cancelled(self._cancelled)
            remaining = deadline - perf_counter()
            if remaining <= 0:
                raise TimeoutError("VoxTurn 无响应")
            if self._channel.poll(min(0.1, remaining)):
                break
        with self._lock:
            self._read_score()
            self._late = False

    def predict(self, pcm16: bytes) -> float:
        if not pcm16 or len(pcm16) % 2:
            raise ValueError("无效 PCM16")
        with self._lock:
            if self._closed or not self._process.is_alive():
                raise RuntimeError("VoxTurn 不可用")
            if self._late:
                raise DelayedReply("VoxTurn 正在恢复")
            block = np.frombuffer(memoryview(pcm16)[-WINDOW_BYTES:], dtype="<i2")
            self._frame[-len(block) :] = block
            try:
                self._channel.send_bytes(b"?")
                if not self._channel.poll(_TIMEOUT):
                    self._late = True
                    raise DelayedReply("VoxTurn 判断超时")
                return self._read_score()
            finally:
                self._frame.fill(0)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._channel.close()
            self._process.join(0.4)
            if self._process.is_alive():
                self._process.terminate()
                self._process.join(1)
            if self._process.is_alive():
                self._process.kill()
                self._process.join(3)
            if not self._process.is_alive():
                self._process.close()
