"""保持语音模型的编译、首轮预填充和后续推理使用同一条线程的 Metal 流。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import ParamSpec, TypeVar

_Args = ParamSpec("_Args")
_Result = TypeVar("_Result")


class InferenceThread:
    def __init__(self, model: str):
        self._owner = None
        self._pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix=f"mlx-{model}", initializer=self._setup
        )

    def _setup(self) -> None:
        self._owner = threading.current_thread()

    @property
    def is_owner(self) -> bool:
        return self._owner is threading.current_thread()

    def call(self, fn: Callable[_Args, _Result], *args: _Args.args, **kwargs: _Args.kwargs) -> _Result:
        if self.is_owner:
            return fn(*args, **kwargs)
        return self._pool.submit(fn, *args, **kwargs).result()

    def close(self) -> None:
        self._pool.shutdown(wait=not self.is_owner)
