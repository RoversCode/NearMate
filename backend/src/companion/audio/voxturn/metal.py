"""Apple Silicon。VoxTurn v1 中文分类头的独立 MLX 前向实现。"""

from mmap import PAGESIZE
from pathlib import Path

import companion.audio.apple  # noqa: F401 -- 独立评测也必须在第一次矩阵运算前选定与应用相同的精度。

# isort: split
import mlx.core as mx
import numpy as np
from mlx.nn import gelu, silu

from companion.audio.voxturn import weights
from companion.audio.voxturn.assets import inputs, mel_filters


def _open(path: Path, mapped: bool) -> dict:
    if mapped:
        # 复用语音 SDK 的写时复制映射和张量边界校验。旧版 Metal 不支持时 SDK 回到 mx.load。
        from streamvox.backends.apple.checkpoint import mapped_tensors

        return mapped_tensors(path)[0]
    return mx.load(str(path))


class MetalTurn:
    """将固定的 LoRA 合并到投影层，裁掉生成头，只保留选项打分。"""

    def __init__(
        self, d: Path, task: str = "eot", *, cache: bool = False, scratch: Path | None = None,
    ):
        # 每次仍完整校验四个源文件。离线评测默认走原始路径，不在输入目录写入文件。
        ids = inputs(d, task)
        self.mapped = False
        self.option = 0 if task == "eot" else -1
        dtype = mx.float16
        self.dtype = dtype
        self.filters = mx.array(mel_filters())
        self.hann = mx.array(np.hanning(401)[:-1].astype("float32"))
        self.taps = ids["positions"]
        pos = np.arange(13, dtype="float32")[:, None] * np.exp(-np.log(10000.0) * np.arange(448) / 447)
        self.pos = mx.array(np.hstack([np.sin(pos), np.cos(pos)]), dtype=dtype)
        # 只有合并后的 FP16 矩阵参与映射。把 FP32 分类头或标量混入分片会改变对齐和归约结果。
        if cache and self._restore(weights.verified_cache(d)):
            self._load_prompt(d, ids)
        else:
            state = _open(d / "q/model.safetensors", cache)
            add = _open(d / "vox/voxturn-v1.safetensors", cache)
            self.head = add.pop("head.weight")
            self.bias = add.pop("head.bias")
            vocab = state.pop("model.language_model.embed_tokens.weight")
            self.start = vocab[mx.array(ids["head"])].astype(dtype)[None, :, :]
            self.last = vocab[mx.array(ids["tail"])].astype(dtype)[None, :, :]
            mx.eval(self.start, self.last)
            del vocab
            self._merge(state, add)
            if cache:
                probe = memoryview(np.asarray(self.dec["layers.0.qkv"])).cast("B")[:256 * 1024]
                path = weights.publish(d, self._save, scratch=scratch, probe=probe)
                del probe
                if self._restore(path):
                    # 第一次转换的大临时张量不必保留到下一次开口。这里运行在独立进程中。
                    mx.clear_cache()
        mx.eval(self.start, self.last, self.pos, self.enc, self.dec, self.proj)

    def _load_prompt(self, directory: Path, ids: dict) -> None:
        """缓存命中时在只读 CPU 映射上选行，避免仅为提示词把整块 1.56 GB 文件提交给 Metal。"""
        from streamvox.assets.safetensors_io import load_safetensors

        source, _ = load_safetensors(directory / "q/model.safetensors", mmap=True)
        vocab = source["model.language_model.embed_tokens.weight"]

        # SDK 把 BF16 的原始位保存在 uint16 里。先取需要的行，再按原来的顺序转换精度。
        def rows(key: str):
            bits = mx.array(vocab[ids[key]])
            return bits.view(mx.bfloat16).astype(self.dtype)[None, :, :]

        self.start, self.last = rows("head"), rows("tail")
        extra, _ = load_safetensors(directory / "vox/voxturn-v1.safetensors", mmap=True)
        self.head, self.bias = mx.array(extra["head.weight"]), mx.array(extra["head.bias"])

    def _restore(self, path: Path | None) -> bool:
        if path is None:
            return False
        try:
            self.enc, self.dec, self.proj = weights.unpack(_open(path, True))
        except (OSError, ValueError, RuntimeError, MemoryError):
            return False
        self.mapped = True
        return True

    def _save(self, path: Path) -> None:
        mx.save_safetensors(
            str(path), weights.pack(self.enc, self.dec, self.proj), metadata={"format": "nearmate.voxturn.v1"}
        )

    def _merge(self, state, add):
        dtype = self.dtype
        self.enc = {}
        self.dec = {}
        self.proj = {}
        for key in list(state):
            x = state.pop(key)
            if key.startswith("model.audio_tower."):
                if "conv2d" in key and x.ndim == 4:
                    x = mx.transpose(x, (0, 2, 3, 1))
                self.enc[key[len("model.audio_tower.") :]] = x.astype(dtype)
            elif key.startswith("model.language_model."):
                short = key[len("model.language_model.") :]
                p = "llm.base_model.model." + short.removesuffix(".weight")
                if p + ".lora_A.default.weight" in add:
                    left = add.pop(p + ".lora_B.default.weight")
                    right = add.pop(p + ".lora_A.default.weight")
                    x = mx.addmm(x.astype(mx.float32), left, right, alpha=2)
                self.dec[short] = x.astype(dtype)
        for k in list(add):
            if not k.startswith("adapter."):
                raise ValueError("Unknown adapter parameter")
            self.proj[k[8:]] = add.pop(k).astype(dtype)
        for i in range(18):
            k = f"layers.{i}.self_attn."
            for suffix in [".weight", ".bias"]:
                self.enc[k + "qkv" + suffix] = mx.concatenate(
                    [self.enc.pop(k + part + "_proj" + suffix) for part in "qkv"]
                )
        # 逐层提交 LoRA 合并和投影拼接，避免保留全部 28 层的临时 FP32 张量。
        mx.eval(self.enc, self.proj)
        for i in range(28):
            k = f"layers.{i}."
            self.dec[k + "qkv"] = mx.concatenate(
                [self.dec.pop(k + "self_attn." + part + "_proj.weight") for part in "qkv"]
            )
            self.dec[k + "ff"] = mx.concatenate(
                [self.dec.pop(k + "mlp." + part + "_proj.weight") for part in ("gate", "up")]
            )
            mx.eval([value for key, value in self.dec.items() if key.startswith(k)])

    def prefetch(self) -> None:
        """停用一段时间后，只由 Metal 在大矩阵每页读一个数，不复制权重到 CPU。"""
        if self.mapped:
            mx.eval([
                mx.sum(w.reshape(-1)[:: PAGESIZE // w.itemsize])
                for group in (self.enc, self.proj, self.dec)
                for w in group.values()
                if w.nbytes >= 128 * 1024
            ])

    def encode(self, a):
        """8 秒单声道窗口转为 104 个音频向量。"""
        e = self.enc
        x = mx.array(np.pad(a, (200, 200), mode="reflect"))
        y = mx.fft.rfft(mx.as_strided(x, (800, 400), (160, 1)) * self.hann)
        mel = mx.log10(mx.maximum((mx.abs(y) ** 2) @ self.filters.T, 1e-10))
        f = ((mx.maximum(mel, mel.max() - 8) + 4) * 0.25).astype(self.dtype)
        x = f.reshape(8, 100, 128).transpose(0, 2, 1)[:, :, :, None]
        for i in range(1, 4):
            prefix = f"conv2d{i}."
            x = gelu(mx.conv2d(x, e[prefix + "weight"], stride=2, padding=1) + e[prefix + "bias"])
        x = mx.transpose(x, (0, 2, 3, 1)).reshape(8, 13, -1) @ e["conv_out.weight"].T
        x = (x + self.pos).reshape(1, 104, -1)

        def norm(x, p):
            return mx.fast.layer_norm(x, e[p + ".weight"], e[p + ".bias"], 1e-5)

        def dense(x, p):
            return mx.addmm(e[p + ".bias"], x, e[p + ".weight"].T)

        for i in range(18):
            k = f"layers.{i}."
            split = (
                dense(norm(x, k + "self_attn_layer_norm"), k + "self_attn.qkv")
                .reshape(1, 104, 3, 14, 64)
                .transpose(2, 0, 3, 1, 4)
            )
            h = (
                mx.fast.scaled_dot_product_attention(split[0], split[1], split[2], scale=1 / 8)
                .transpose(0, 2, 1, 3)
                .reshape(1, 104, -1)
            )
            x = x + dense(h, k + "self_attn.out_proj")
            x = x + dense(gelu(dense(norm(x, k + "final_layer_norm"), k + "fc1")), k + "fc2")
        x = norm(x, "ln_post")
        e = self.proj
        return dense(gelu(dense(x, "linear_1")), "linear_2")

    def predict(self, signal: np.ndarray) -> float:
        """对 128000 个 PCM16 采样点返回结束概率。"""
        inp = self.encode(signal.astype(np.float32) / 32768.0)
        x = mx.concatenate((self.start, inp, self.last), axis=1)
        weights = self.dec

        def norm(x, p):
            return mx.fast.rms_norm(x, weights[p + ".weight"], 1e-6)

        def rope(x):
            return mx.fast.rope(x, 128, traditional=False, base=1e6, scale=1.0, offset=0)

        for i in range(28):
            k = f"layers.{i}."
            h = norm(x, k + "input_layernorm") @ weights[k + "qkv"].T
            a = h.reshape(1, -1, 32, 128).transpose(0, 2, 1, 3)
            q = rope(norm(a[:, :16], k + "self_attn.q_norm"))
            key = rope(norm(a[:, 16:24], k + "self_attn.k_norm"))
            v = a[:, 24:]
            out = mx.fast.scaled_dot_product_attention(q, key, v, scale=128**-0.5, mask="causal")
            x = x + out.transpose(0, 2, 1, 3).reshape(1, -1, 2048) @ weights[k + "self_attn.o_proj.weight"].T
            if i == 27:
                x = x[:, self.taps, :]
            gate, up = mx.split(norm(x, k + "post_attention_layernorm") @ weights[k + "ff"].T, 2, axis=-1)
            x = x + (silu(gate) * up) @ weights[k + "mlp.down_proj.weight"].T
        z = norm(x, "norm").astype(mx.float32) @ self.head.T + self.bias
        return mx.softmax(z[0, :, 0])[self.option].item()
