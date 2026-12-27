"""无额外线程池等待时仍保证跨线程通知、关闭、超时与并发写入。"""

import asyncio
from threading import Thread

import pytest
from companion.realtime.notify_queue import NotifyQueue
from companion.realtime.runtime_event_queue_drainer import RuntimeEventQueueDrainer


async def test_wait_for_events_does_not_occupy_executor_and_never_consumes_data(monkeypatch):
    drainer = object.__new__(RuntimeEventQueueDrainer)
    queue = drainer.event_queue = NotifyQueue()
    monkeypatch.setattr(asyncio, "to_thread", lambda *a: pytest.fail("事件通知不应借用全局线程池"))
    assert not await drainer.wait_for_events(timeout=0.001)
    cancelled = asyncio.create_task(drainer.wait_for_events())
    await asyncio.sleep(0)
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled
    waiting = asyncio.create_task(drainer.wait_for_events(timeout=1))
    await asyncio.sleep(0)
    producer = Thread(target=lambda: [queue.put_nowait(i) for i in range(100)])
    producer.start()
    assert await waiting
    producer.join(1)
    assert await drainer.wait_for_events(timeout=0)
    assert [queue.get_nowait() for _ in range(100)] == list(range(100))
    assert not await drainer.wait_for_events(timeout=0.001)


async def test_queue_ignores_cancelled_and_times_out_without_holding_closed_loops():
    queue = NotifyQueue()
    for _ in range(3):
        assert not await queue.wait_for_data_async(0)
        assert not queue._async_waiters
    waiters = [asyncio.create_task(queue.wait_for_data_async(1)) for _ in range(4)]
    await asyncio.sleep(0)
    queue.put(1)
    waiters[0].cancel()
    results = await asyncio.gather(*waiters, return_exceptions=True)
    assert isinstance(results[0], asyncio.CancelledError)
    assert results[1:] == [True, True, True] and not queue._async_waiters
    assert queue.wait_and_get(timeout=0) == 1
    assert not queue.wait_for_data(timeout=0)
    queue.put(2)
    queue.put(3)
    assert queue.remove_matching(lambda x: x == 2) == [2]
    assert queue.wait_for_data(timeout=0)
    queue.clear()
    assert not queue.wait_for_data(timeout=0)
