"""面向固定 multilingual-e5-small 权重的 Apple Silicon 编码器。"""

from __future__ import annotations

import mmap
from pathlib import Path

import mlx.core as mx
import numpy as np
from mlx.nn import gelu
from streamvox.backends.apple.weights import _fields, _tensor


def _norm(x, weights, prefix):
    return mx.fast.layer_norm(x, weights[prefix + ".weight"], weights[prefix + ".bias"], eps=1e-12)


def _linear(x, weights, prefix):
    return mx.addmm(weights[prefix + ".bias"], x, weights[prefix + ".weight"])


def _weights(path: Path):
    """读取已核验的 O4 图。仅按索引取词表行，避免在 GPU 上常驻 192 MB 词表。"""
    with path.open("rb") as handle:
        # NumPy 视图持有映射，最后一个视图销毁时映射随之释放。
        data = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
    graph = next((a, b) for tag, wire, a, b in _fields(data, 0, len(data)) if (tag, wire) == (7, 2))
    tensors = {}
    for tag, wire, start, end in _fields(data, *graph):
        if (tag, wire) == (5, 2):
            tensor = _tensor(data, start, end)
            if tensor is not None:
                name, values = tensor
                tensors[name] = values
    words = tensors.pop("embeddings.word_embeddings.weight")
    if words.shape != (250037, 384) or words.dtype != np.float16:
        raise ValueError("E5 分词表与已验证模型不符")
    return words, {name: mx.array(tensor) for name, tensor in tensors.items()}


class MetalEncoder:
    def __init__(self, path: Path):
        self.words, layers = _weights(path)
        self.embedding = {
            k.removeprefix("embeddings."): v for k, v in layers.items() if k.startswith("embeddings.")
        }
        # 固定导出图已将各层的 Q/K/V 合并。其余三个投影按图中的顺序出现。
        projections = [v for k, v in layers.items() if k.startswith("onnx::MatMul_")]
        if len(projections) != 36:
            raise ValueError("E5 投影数量异常")
        self.blocks = []
        for i in range(12):
            prefix = f"encoder.layer.{i}."
            block = {k.removeprefix(prefix): v for k, v in layers.items() if k.startswith(prefix)}
            block["qkv.weight"] = layers[f"Attention_{i}_qkv_weight"]
            block["qkv.bias"] = layers[f"Attention_{i}_qkv_bias"]
            for j, name in enumerate(("attention.output", "intermediate", "output")):
                block[f"{name}.dense.weight"] = projections[3 * i + j]
            # 仅在预热时排布一次。短句沿用与原始投影相同的 Metal 矩阵向量路径。
            for name, value in block.items():
                if value.ndim == 2:
                    block[name] = mx.contiguous(value.T).T
            self.blocks.append(block)
        mx.eval(self.embedding, self.blocks)

    def _forward(self, x, mask):
        b, length, _ = x.shape
        w = self.embedding
        x = x + w["position_embeddings.weight"][:length] + w["token_type_embeddings.weight"][0]
        x = _norm(x, w, "LayerNorm")
        bias = mx.where(mask[:, None, None, :], 0.0, -1e4).astype(x.dtype)
        for layer in self.blocks:
            qkv = _linear(x, layer, "qkv").reshape(b, length, 3, 12, 32).transpose(2, 0, 3, 1, 4)
            out = mx.fast.scaled_dot_product_attention(qkv[0], qkv[1], qkv[2], scale=32**-0.5, mask=bias)
            y = out.transpose(0, 2, 1, 3).reshape(b, length, 384)
            x = _norm(x + _linear(y, layer, "attention.output.dense"), layer, "attention.output.LayerNorm")
            ff = gelu(_linear(x, layer, "intermediate.dense"))
            x = _norm(x + _linear(ff, layer, "output.dense"), layer, "output.LayerNorm")
        pooled = (x.astype(mx.float32) * mask[:, :, None]).sum(axis=1)
        return pooled / mx.linalg.norm(pooled, axis=1, keepdims=True)

    def encode(self, ids, mask):
        x = mx.array(self.words[ids])
        result = np.asarray(self._forward(x, mx.array(mask, dtype=mx.bool_)))
        if not np.isfinite(result).all():
            raise ValueError("记忆向量无效")
        return result.copy()
