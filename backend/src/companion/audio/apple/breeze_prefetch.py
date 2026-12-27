"""只在等待在线回复的间隙，让 StreamVox 自己的 Metal 线程分批读取下一句需要的权重。"""

from __future__ import annotations

from collections.abc import Callable
from mmap import PAGESIZE
from threading import Event
from time import perf_counter

from companion.observability.logging_config import get_backend_logger

logger = get_backend_logger(__name__)


def _read_batch(layers: tuple) -> None:
    import mlx.core as mx

    def pages(node):
        if isinstance(node, dict):
            node = node.values()
        elif isinstance(node, mx.array):
            if node.nbytes >= 128 * 1024:
                yield mx.sum(node.reshape(-1)[:: PAGESIZE // node.itemsize])
            return
        elif not isinstance(node, (list, tuple)):
            return
        for value in node:
            yield from pages(value)

    mx.eval(list(pages(layers)))


def _read_until(layers: tuple, stop: Event, cancelled: Callable[[], bool], deadline: float) -> None:
    # 本机直出或很快拿到答复时不做额外计算。每两层交还一次调度权。
    try:
        if stop.wait(0.08):
            return
        for offset in range(0, len(layers), 2):
            if stop.is_set() or cancelled() or perf_counter() >= deadline:
                return
            _read_batch(layers[offset : offset + 2])
    except (ImportError, RuntimeError, ValueError, TypeError, MemoryError) as exc:
        logger.debug("跳过语音合成预读 kind=%s", type(exc).__name__)


def schedule(runtime, cancelled: Callable[[], bool]) -> Event | None:
    """只识别随包 StreamVox 3.1.2 实时版的映射布局。缺少能力时照常合成。"""
    try:
        worker = runtime._apple_worker
        text = runtime._text_encoder.layers
        backbone = runtime._backbone_stage.model.layers
        if len(text) != 26 or len(backbone) != 28:
            return None
        # 只持有只读数组的引用，不打开新映射，不加载或解码另一份模型。
        layers = (*text, *backbone)
        stop = Event()
        worker.executor.submit(_read_until, layers, stop, cancelled, perf_counter() + 0.45)
        return stop
    except (AttributeError, TypeError, RuntimeError, ValueError, MemoryError):
        return None
