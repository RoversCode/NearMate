"""线程间有界或无界队列，允许事件循环直接等待同一批数据。"""

from __future__ import annotations

import asyncio
import queue
from collections import deque
from collections.abc import Callable
from typing import Generic, TypeVar

T = TypeVar("T")


def _wake(waiter: asyncio.Future[None]) -> None:
    # 写入后到回调运行前，消费者可能已经被取消或超时。
    if not waiter.done():
        waiter.set_result(None)


class NotifyQueue(queue.Queue, Generic[T]):
    """沿用 Queue 的互斥锁和非空条件，避免另一个 Event 与实际队列状态不一致。"""

    def __init__(self, maxsize: int = 0) -> None:
        super().__init__(maxsize=maxsize)
        self._async_waiters: set[asyncio.Future[None]] = set()

    def _put(self, item: T) -> None:
        # Queue.put 在持有 mutex 时调用，包括 put_nowait。一次批量到达只唤醒一次。
        super()._put(item)
        if self._async_waiters:
            self._wake_async_locked()

    def _wake_async_locked(self) -> None:
        for waiter in self._async_waiters:
            try:
                waiter.get_loop().call_soon_threadsafe(_wake, waiter)
            except RuntimeError:
                # 事件循环已退出。不要让通知失败影响已入队的数据。
                continue
        self._async_waiters.clear()

    async def wait_for_data_async(self, timeout: float | None = None) -> bool:
        """异步等待但不取走数据。检查和登记在同一把锁内，避免错过跨线程写入。"""
        loop = asyncio.get_running_loop()
        with self.mutex:
            if self._qsize():
                return True
            waiter = loop.create_future()
            self._async_waiters.add(waiter)
        try:
            async with asyncio.timeout(timeout):
                await waiter
        except TimeoutError:
            pass
        finally:
            with self.mutex:
                self._async_waiters.discard(waiter)
        return not self.empty()

    def wait_and_get(self, timeout: float | None = None) -> T | None:
        """等待数据可用并取走一条，超时或其他消费者先取走时返回 None。"""
        if not self.wait_for_data(timeout):
            return None
        try:
            return self.get_nowait()
        except queue.Empty:
            return None

    def wait_for_data(self, timeout: float | None = None) -> bool:
        """同步等待队列非空或显式通知，不消费数据。"""
        with self.not_empty:
            if not self._qsize():
                self.not_empty.wait(timeout)
            return bool(self._qsize())

    def clear(self) -> None:
        """清空未处理数据并唤醒写入方。"""
        with self.mutex:
            self.queue.clear()
            self.unfinished_tasks = 0
            self.all_tasks_done.notify_all()
            self.not_full.notify_all()

    def remove_matching(self, predicate: Callable[[T], bool]) -> list[T]:
        """移除所有满足条件的待消费数据。"""
        removed: list[T] = []
        with self.mutex:
            kept: deque[T] = deque()
            for item in self.queue:
                if predicate(item):
                    removed.append(item)
                else:
                    kept.append(item)
            if not removed:
                return []

            self.queue.clear()
            self.queue.extend(kept)
            self.unfinished_tasks = max(0, self.unfinished_tasks - len(removed))
            self.all_tasks_done.notify_all()
            self.not_full.notify_all()
        return removed

    def notify(self) -> None:
        """停止时也可以主动唤醒等待者，不移动队列数据。"""
        with self.not_empty:
            self.not_empty.notify_all()
            self._wake_async_locked()
