"""共享一条固定推理线程，避免反复编译图和跨线程使用 Metal 流。"""

from __future__ import annotations

import mmap
from pathlib import Path

import numpy as np

from .breeze_backbone import BreezeBackbone
from .breeze_codec import BreezeCodec
from .breeze_depth import BreezeDepth
from .breeze_text import BreezeTextEncoder
from .inference_thread import InferenceThread
from .model_files import sha256_file
from .weights import _fields, _tensor

_EMBEDDING = "d91bebf38d6958ad862d1dcd40c5d2accbb022ad7518503e96f43cf04c06305f"


class BreezeAudioEmbedding:
    """从 16 张 FP32 码表按需查行，无需把 256 MiB 的只读表复制进 ONNX Runtime。"""

    def __init__(self, path):
        if sha256_file(path) != _EMBEDDING:
            raise ValueError("Breeze 语音嵌入版本不匹配")
        with path.open("rb") as file:
            data = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
        graph = next(z for z in _fields(data, 0, len(data)) if z[:2] == (7, 2))
        entry = next(z for z in _fields(data, *graph[2:]) if z[:2] == (5, 2))
        name, self._table = _tensor(data, *entry[2:])
        if name != "embedding.embed_audio_tokens.weight" or self._table.shape != (32816, 2048):
            raise ValueError("Breeze 语音嵌入形状不符")
        self._offsets = np.arange(16, dtype=np.int64) * 2051

    def run(self, feeds):
        codes = np.asarray(feeds["codes"], dtype=np.int64)
        if codes.shape[-1] != 16 or np.any(codes < 0) or np.any(codes >= 2051):
            raise ValueError("Breeze 语音码超出码表")
        # 固定迭代 16 层，长参考音也不用创建 (帧数, 16, 2048) 的中间结果。
        result = self._table[codes[..., 0]]
        for i in range(1, 16):
            result += self._table[codes[..., i] + self._offsets[i]]
        return {"embeddings": result}

    def close(self):
        self._table = None


class _Graph:
    def __init__(self, worker, graph):
        self.worker = worker
        self.graph = graph

    def run(self, feeds):
        return self.worker.call(self.graph.run, feeds)

    def close(self):
        self.worker.call(self.graph.close)


class _Depth(_Graph):
    def reset(self):
        # MLX 深度图的所有历史均局限于单次 frame 调用。
        pass

    def frame(self, *args):
        return self.worker.call(self.graph.frame, *args)


class _Backbone(_Graph):
    backend = "metal"

    @property
    def n_ctx(self):
        return self.graph.n_ctx

    def reserve(self, n_ctx):
        self.worker.call(self.graph.reserve, n_ctx)

    def reset(self):
        self.worker.call(self.graph.reset)

    def remove_sequence(self, sequence, start):
        self.worker.call(self.graph.remove_sequence, sequence, start)

    def decode(self, **kwargs):
        return self.worker.call(self.graph.decode, **kwargs)


def load_apple_graphs(ckpt: Path, n_ctx: int):
    worker = InferenceThread("breeze")

    def create():
        embedding = BreezeAudioEmbedding(ckpt / "audio_embedding.onnx")
        text = BreezeTextEncoder(ckpt / "text_encoder.onnx")
        backbone = BreezeBackbone(ckpt / "backbone.gguf", n_ctx)
        decoder = BreezeCodec(ckpt / "decoder_step.onnx")
        depth = BreezeDepth(ckpt / "depth.gguf")
        return (
            worker,
            _Graph(worker, text),
            _Graph(worker, decoder),
            _Depth(worker, depth),
            _Backbone(worker, backbone),
            embedding,
        )

    try:
        return worker.call(create)
    except Exception:
        worker.close()
        raise
