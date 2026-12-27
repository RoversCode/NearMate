"""让已经失效的识别在原生调用之间让出执行线程，不并发访问同一个解码器。"""

from contextvars import ContextVar
from threading import Event


class SupersededRecognition(Exception):
    """字幕已被正式识别取代，或原来的输入轨道已经关闭。"""


# 每个调度器为当前快照绑定独立信号。asyncio.to_thread 会将其传到原生推理入口。
# 离线识别、其它房间以及下一次识别都不受这个信号影响。
cancel_recognition: ContextVar[Event | None] = ContextVar("cancel_recognition", default=None)


def check_recognition() -> None:
    signal = cancel_recognition.get()
    if signal is not None and signal.is_set():
        raise SupersededRecognition
