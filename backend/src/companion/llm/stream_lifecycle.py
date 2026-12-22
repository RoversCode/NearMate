from __future__ import annotations

import socket
from collections.abc import Callable, Iterable, Iterator
from threading import Event, Lock
from typing import Protocol, TypeVar

import httpx

from companion.observability.logging_config import get_backend_logger


T = TypeVar("T")
logger = get_backend_logger(__name__)


class CancellationSignal(Protocol):
    """定义 LLM 流生命周期需要的最小取消信号。"""

    def is_set(self) -> bool:
        """判断是否已经取消。"""


def resolve_cancellation_reason(
    cancellation_signal: object | None,
    *,
    fallback: str,
) -> str:
    """读取取消信号携带的业务原因。

    Args:
        cancellation_signal: CancellationToken、Event 或空值。
        fallback: 信号没有声明原因时使用的稳定文案。

    Returns:
        已去除首尾空白的业务取消原因。
    """

    reason = getattr(cancellation_signal, "reason", "")
    if isinstance(reason, str) and reason.strip():
        return reason.strip()
    return fallback


def _wake_http1_reader(stream: object) -> bool:
    """在 macOS 上，另一线程 close 可能无法唤醒阻塞的 recv，导致续说一直等到超时。

    仅处理未归还连接池的 HTTP/1 独占响应。HTTP/2 及不提供该扩展的传输交给 SDK。
    """
    response = getattr(stream, "response", None)
    if not isinstance(response, httpx.Response) or response.is_closed:
        return False
    if response.extensions.get("http_version") not in (b"HTTP/1.0", b"HTTP/1.1"):
        return False
    network_stream = response.extensions.get("network_stream")
    get_info = getattr(network_stream, "get_extra_info", None)
    if not callable(get_info):
        return False
    try:
        connection = get_info("socket")
        if isinstance(connection, socket.socket) and not response.is_closed:
            connection.shutdown(socket.SHUT_RDWR)
            return True
    except (OSError, RuntimeError, ValueError):
        # 对端可能恰在此时结束，后面仍按正常流程关闭流。
        return False
    return False


def iter_cancellable_stream(
    stream: Iterable[T],
    cancellation_signal: CancellationSignal | None,
) -> Iterator[T]:
    """迭代 SDK 流，并在取消或结束时主动关闭底层连接。

    Args:
        stream: Chat Completions SDK 返回的流对象。
        cancellation_signal: 可选 generation 或后台任务取消信号。

    Yields:
        底层流按原顺序产生的事件。
    """

    close_stream = getattr(stream, "close", None)
    close_lock = Lock()
    stream_closed = False
    reading = Event()

    def close_once(*, cancelled: bool = False) -> None:
        """保证取消回调与 finally 竞争时底层流只关闭一次。"""

        nonlocal stream_closed
        if not callable(close_stream):
            return
        with close_lock:
            if stream_closed:
                return
            if cancelled and reading.is_set() and _wake_http1_reader(stream):
                # 正在阻塞读取的线程会进入 finally，并负责唯一一次 close。
                # 这里抢先释放文件描述符可能让等待方收不到 shutdown 的唤醒。
                return
            try:
                close_stream()
            except Exception:
                # 取消回调失败后保留重试资格，finally 会再次尝试，但关闭异常不污染回复主链路。
                logger.warning("关闭底层 LLM 流失败", exc_info=True)
                return
            stream_closed = True

    unregister: Callable[[], None] = lambda: None
    register = getattr(cancellation_signal, "register", None)
    if callable(register) and callable(close_stream):
        unregister = register(lambda: close_once(cancelled=True))

    stream_iterator = iter(stream)
    try:
        while True:
            try:
                reading.set()
                if cancellation_signal is not None and cancellation_signal.is_set():
                    return
                item = next(stream_iterator)
            except StopIteration:
                return
            except Exception:
                # 主动关闭与阻塞读取存在竞态；已取消时，源流异常只是取消收尾的一部分。
                if cancellation_signal is not None and cancellation_signal.is_set():
                    return
                raise
            finally:
                reading.clear()

            if cancellation_signal is not None and cancellation_signal.is_set():
                return
            yield item
    finally:
        unregister()
        close_once()
