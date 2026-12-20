"""用 MLX 在 Metal 上执行 NearMate 固定的 Qwen3-ASR 0.6B 两张 FP16 图。"""

from __future__ import annotations

from pathlib import Path

import mlx.core as mx
import numpy as np
from mlx import nn

from companion.audio.apple.weights import read_weights
from companion.audio.qwen_asr_gguf.inference.encoder import (
    get_feat_extract_output_lengths,
)

_FRONTEND = "1af3fe7e8d69975fa2beaf5cdc7b14d591720c49e7e0424abe6491a0be0aa95d"
_BACKEND = "6bee792118366d9ce568befc1c6bb0e5439648be173e68259166dac700e856d9"


class AppleQwenEncoder:
    """保留原始卷积、18 层全注意力、归一化精度、GELU 和有效帧裁剪。"""

    def __init__(self, frontend: str, backend: str):
        if not mx.metal.is_available():
            raise RuntimeError("Metal 设备不可用")
        mx.set_cache_limit(64 * 1024 * 1024)
        front, projections = read_weights(Path(frontend), _FRONTEND)
        self.conv = [
            (front[f"conv2d{i}.weight"].transpose(0, 2, 3, 1), front[f"conv2d{i}.bias"])
            for i in range(1, 4)
        ]
        self.projection = front[projections[0]]
        self.position = front["unsqueeze_1"]
        self.weights, keys = read_weights(Path(backend), _BACKEND)
        if len(keys) != 18 * 6 + 2:
            raise ValueError("ASR 注意力权重数量不符")
        # 原图的矩阵初始化器按拓扑顺序排列，每层分别是 K、Q、V、输出、两层全连接。
        self.matrices = [self.weights[name] for name in keys]
        mx.eval(self.conv, self.weights)
        self._front = mx.compile(self._frontend)
        self._back = mx.compile(self._backend)

    def close(self) -> None:
        """断开编译函数对实例的引用，让切换模型和 CPU 回退即时释放权重。"""
        self._front = self._back = None
        self.position = self.projection = None
        self.conv.clear()
        self.matrices.clear()
        self.weights.clear()
        mx.clear_cache()

    def _frontend(self, mel):
        # 一次执行一批独立 1 秒块，卷积不会跨越原模型的块边界。
        x = mel[..., None]
        for kernel, bias in self.conv:
            x = nn.gelu(mx.conv2d(x, kernel, stride=2, padding=1) + bias)
        x = x.transpose(0, 2, 3, 1).reshape(x.shape[0], 13, -1)
        return x @ self.projection + self.position

    def _norm(self, x, name):
        return mx.fast.layer_norm(
            x.astype(mx.float32),
            self.weights[name + ".weight"],
            self.weights[name + ".bias"],
            1e-5,
        ).astype(mx.float16)

    def _backend(self, x):
        length = x.shape[1]
        for index in range(18):
            prefix = f"layers.{index}."
            k, q, v, out, up, down = self.matrices[index * 6 : index * 6 + 6]
            attn = prefix + "self_attn."
            normalized = self._norm(x, prefix + "self_attn_layer_norm")
            heads = [
                (normalized @ weight + self.weights[attn + name + "_proj.bias"])
                .reshape(1, length, 14, 64)
                .transpose(0, 2, 1, 3)
                for name, weight in (("q", q), ("k", k), ("v", v))
            ]
            # 输入已经裁剪到真实帧数，原图的加性 mask 在这里全为零。
            y = mx.fast.scaled_dot_product_attention(*heads, scale=0.125)
            y = y.transpose(0, 2, 1, 3).reshape(1, length, 896)
            x = x + (y @ out + self.weights[attn + "out_proj.bias"])
            y = self._norm(x, prefix + "final_layer_norm")
            y = nn.gelu(y @ up + self.weights[prefix + "fc1.bias"])
            x = x + (y @ down + self.weights[prefix + "fc2.bias"])
        x = self._norm(x, "ln_post")
        x = nn.gelu(x @ self.matrices[-2] + self.weights["proj1.bias"])
        return x @ self.matrices[-1] + self.weights["proj2.bias"]

    def encode(self, mel: np.ndarray) -> np.ndarray:
        frames = mel.shape[1]
        padded = np.pad(mel, ((0, 0), (0, -frames % 100)))
        chunks = padded.reshape(128, -1, 100).transpose(1, 0, 2)
        # 长录音分批释放卷积中间结果，注意力仍然覆盖调用方传入的完整序列。
        blocks = []
        for offset in range(0, len(chunks), 8):
            features = self._front(mx.array(chunks[offset : offset + 8]))
            mx.eval(features)
            blocks.append(features)
        encoded = mx.concatenate(blocks, axis=0).reshape(1, -1, 896)
        result = self._back(encoded[:, : get_feat_extract_output_lengths(frames)])
        return np.asarray(result)[0]
