"""保留 Breeze Qwen3 主干的原始 Q8_0 码值，两条条件分支分别管理历史。"""

from __future__ import annotations

from pathlib import Path

import mlx.core as mx
import numpy as np

from .voice_transformer import VoiceTransformer


class BreezeBackbone:
    backend = "metal"

    def __init__(self, path: Path, n_ctx: int):
        self.n_ctx = n_ctx
        self.model = VoiceTransformer(path)
        self.reset()
        self._step = mx.compile(self._decode_one)

    def reserve(self, n_ctx):
        # 上限由 Breeze 配置和提示长度检查限定。只在生成时增加真正用到的 KV 页。
        self.n_ctx = max(n_ctx, self.n_ctx)

    def reset(self):
        self._cache = [None, None]
        self._positions = [0, 0]

    def close(self):
        self._step = None
        self.reset()
        self.model.close()

    def remove_sequence(self, sequence, start):
        if not 0 <= start <= self._positions[sequence]:
            raise ValueError("Breeze 前缀长度无效")
        self._positions[sequence] = start
        if not start:
            self._cache[sequence] = None
        else:
            self._cache[sequence] = [k[:, :, :start] for k in self._cache[sequence]]

    def _decode_one(self, x, offset, cache, mask):
        h, updated = self.model.forward(x, offset, cache, mask)
        return h, self.model.logits(h), updated

    def _advance(self, seq, position, data):
        n = data.shape[1]
        if position != self._positions[seq] or n < 1 or position + n > self.n_ctx:
            raise ValueError("Breeze 主干输入超出当前上下文")
        cache = self._cache[seq]
        if cache is not None and n == 1:
            capacity = cache[0].shape[2]
            if position == capacity:
                end = min((position // 128 + 1) * 128, self.n_ctx)
                pads = [(0, 0), (0, 0), (0, end - position), (0, 0)]
                cache = [mx.pad(k, pads) for k in cache]
            offset = mx.array(position)
            valid = mx.arange(cache[0].shape[2]) <= offset
            x = mx.array(data).astype(mx.float16)
            h, logits, cache = self._step(x, offset, cache, valid)
        else:
            if cache is not None:
                cache = [k[:, :, :position] for k in cache]
            for start in range(0, n, 256):
                x = mx.array(data[:, start : start + 256]).astype(mx.float16)
                h, cache = self.model.forward(x, position + start, cache)
                if start + 256 < n:
                    mx.eval(cache)
            logits = self.model.logits(h)
        mx.eval(h, logits, cache)
        self._cache[seq] = cache
        self._positions[seq] += n
        return np.asarray(h[0, 0], dtype=np.float32), np.asarray(logits[0])

    def decode(self, *, embeddings, positions, sequence_ids, output=True):
        # CFG 的两条指令可以不等长。序列之间不能补零并共用 RoPE 位置。
        rows = [
            self._advance(seq, pos, embeddings[i : i + 1])
            for i, (seq, pos) in enumerate(zip(sequence_ids, positions, strict=True))
        ]
        if not output:
            return {"hidden": None, "logits": None}
        hidden, logits = zip(*rows, strict=True)
        return {"hidden": np.stack(hidden), "logits": np.stack(logits)}
