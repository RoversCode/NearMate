"""按对话长度分配 llama.cpp KV 缓存，保留模型原有的上下文上限。"""

from __future__ import annotations

import ctypes


class StreamingContext:
    """S2-Pro、VoxCPM2 和 Qwen3-TTS 的单序列 embedding 上下文。

    llama.cpp b8683 的原生状态可以恢复到更大的缓存。增长时直接传递原始字节，
    无需重新推理已有音频，也不修改精度、位置编码或采样器。上层引擎串行使用它。
    """

    def __init__(self, api, model, *, n_ctx, n_batch=2048, **options):
        self._api = api
        self.model = model
        self._limit = n_ctx
        self._batch = n_batch
        self._options = options
        self.capacity = min(512, n_ctx)
        self._context = self._create(self.capacity)
        native = api.llama
        pointer = ctypes.c_void_p
        self._size = native.llama_state_get_size
        self._size.argtypes = [pointer]
        self._size.restype = ctypes.c_size_t
        self._read = native.llama_state_get_data
        self._write = native.llama_state_set_data
        for fn in (self._read, self._write):
            fn.argtypes = [pointer, pointer, ctypes.c_size_t]
            fn.restype = ctypes.c_size_t

    def _create(self, capacity):
        return self._api.LlamaContext(
            self.model, n_ctx=capacity, n_batch=min(self._batch, capacity), **self._options
        )

    def __getattr__(self, name):
        return getattr(self._context, name)

    def _snapshot(self):
        size = self._size(self._context.ptr)
        if size <= 0:
            raise RuntimeError("llama.cpp 无法确定缓存大小")
        buffer = ctypes.create_string_buffer(size)
        written = self._read(self._context.ptr, buffer, size)
        if not 0 < written <= size:
            raise RuntimeError("llama.cpp 导出缓存失败")
        return buffer, written

    def get_state(self) -> bytes:
        buffer, size = self._snapshot()
        # 避免把几十 MiB 的角色前缀展开为 Python 整数列表。
        return ctypes.string_at(buffer, size)

    def _restore(self, context, data, size):
        restored = self._write(context.ptr, data, size)
        if restored != size:
            raise RuntimeError(f"llama.cpp 只恢复了 {restored}/{size} 字节")

    def set_state(self, state: bytes, positions: int | None = None):
        if not state:
            self.clear_kv_cache()
            return
        # 旧调用方没有位置提示时按原窗口恢复，不猜测序列化格式。
        self.reserve(self._limit if positions is None else positions, preserve=False)
        self._restore(self._context, ctypes.c_char_p(state), len(state))

    def reserve(self, positions: int, *, preserve: bool = True) -> None:
        if positions <= self.capacity:
            return
        if positions > self._limit:
            raise ValueError("超出语音模型上下文长度")
        capacity = min(self._limit, 1 << (positions - 1).bit_length())
        next_context = self._create(capacity)
        if preserve:
            self._restore(next_context, *self._snapshot())
        self._context = next_context
        self.capacity = capacity

    def decode(self, batch):
        # 三个 SDK 适配器只提交单序列的连续位置。mRoPE 第一轴同样是绝对位置。
        start = int(batch.pos[0])
        self.reserve(start + int(batch.n_tokens), preserve=start > 0)
        return self._context.decode(batch)

    def clear_kv_cache(self):
        # 长段结束后归还大块 KV。普通连续对话复用现有分配。
        if self.capacity > 1024:
            self._context = self._create(512)
            self.capacity = 512
        else:
            self._context.clear_kv_cache()
