"""本机多语言 E5。只生成向量，绝不向外发送对话或记忆。"""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np


def mean_pool(hidden: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """平均池化后再做 L2 归一化，分母中的有效长度可约掉。"""
    total = (hidden * mask[:, :, None].astype(np.float32)).sum(axis=1, dtype=np.float32)
    norm = np.linalg.norm(total, axis=1, keepdims=True)
    if not np.isfinite(norm).all() or np.any(norm <= 1e-8):
        raise ValueError("记忆向量无效")
    return total / norm


class E5Encoder:
    """单工作线程持有推理会话。上层仅传入已经完整校验的文件目录。"""

    def __init__(self, directory: Path, backend: str):
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        self.backend = backend
        if backend == "mlx":
            from companion.personal_memory.e5_metal import MetalEncoder

            self.metal = MetalEncoder(directory / "onnx" / "model_O4.onnx")
            return
        if backend not in {"cuda", "int8"}:
            raise ValueError("未支持的语义检索设备")

        if backend == "cuda":
            from streamvox_runtime import initialize_nvidia_runtime

            initialize_nvidia_runtime(consumer="onnx_cuda", required=True)

        import onnxruntime as ort

        options = ort.SessionOptions()
        # 避免小核机器与实时识别抢占全部核心。大核数的通用版最多使用四线程。
        options.intra_op_num_threads = 4 if backend == "int8" and (os.cpu_count() or 0) >= 16 else 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        if backend == "cuda":
            provider = "CUDAExecutionProvider"
            filename = "model_O4.onnx"
            if provider not in ort.get_available_providers():
                raise RuntimeError("未安装 CUDA 推理后端")
        else:
            provider = "CPUExecutionProvider"
            filename = "model_qint8_avx512_vnni.onnx"
        self.session = ort.InferenceSession(str(directory / "onnx" / filename), options, providers=[provider])
        self.session.disable_fallback()
        if self.session.get_providers()[0] != provider:
            raise RuntimeError("语义检索设备未能启动")

    def encode(self, texts: list[str], *, query: bool) -> np.ndarray:
        if not texts:
            return np.empty((0, 384), dtype=np.float32)
        prefix = "query: " if query else "passage: "
        items = self.tokenizer.encode_batch([prefix + t for t in texts])
        ids = np.array([item.ids for item in items], dtype=np.int64)
        mask = np.array([item.attention_mask for item in items], dtype=np.int64)
        if self.backend == "mlx":
            return self.metal.encode(ids, mask)
        hidden = self.session.run(
            ["last_hidden_state"],
            {
                "input_ids": ids,
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(ids),
            },
        )[0]
        return mean_pool(hidden, mask)
