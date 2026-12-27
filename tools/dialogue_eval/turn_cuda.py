"""Windows 评测专用。VoxTurn v1 使用单流 CUDA Graph，避免每帧调度大量小算子。"""

from pathlib import Path

import numpy as np
import torch as t
import torch.nn.functional as F
from companion.audio.voxturn.assets import inputs, mel_filters
from safetensors.torch import load_file


def _load(d: Path, task: str):
    ids = inputs(d, task)
    w = load_file(str(d / "q/model.safetensors"), device="cpu")
    l = load_file(str(d / "vox/voxturn-v1.safetensors"), device="cpu")
    dtype = t.float16
    emb = w.pop("model.language_model.embed_tokens.weight")
    start = emb[ids["head"]].to("cuda", dtype)[None]
    end = emb[ids["tail"]].to("cuda", dtype)[None]
    pos = ids["positions"]
    del emb
    enc, dec = {}, {}
    for key, val in w.items():
        if key.startswith("model.audio_tower."):
            enc[key[18:]] = val.to("cuda", dtype)
        elif key.startswith("model.language_model."):
            key = key[21:]
            ln = "llm.base_model.model." + key[:-7]
            if ln + ".lora_A.default.weight" in l:
                A = l.pop(ln + ".lora_A.default.weight").cuda()
                B = l.pop(ln + ".lora_B.default.weight").cuda()
                val = t.addmm(val.cuda().float(), B, A, alpha=2)
            dec[key] = val.to("cuda", dtype)
    for key in list(l):
        if key.startswith("adapter."):
            enc[key] = l.pop(key).to("cuda", dtype)
    if set(l) != {"head.weight", "head.bias"}:
        raise ValueError("Unknown adapter parameter")
    output = l["head.weight"].cuda().T
    bias = l["head.bias"].cuda()
    for i in range(18):
        k = f"layers.{i}.self_attn."
        for suffix in (".weight", ".bias"):
            enc[k + "proj" + suffix] = t.cat([enc.pop(k + part + "_proj" + suffix) for part in "qkv"])
    for i in range(28):
        k = f"layers.{i}."
        dec[k + "qkv"] = t.cat([dec.pop(k + "self_attn." + part + "_proj.weight") for part in "qkv"])
        dec[k + "ff"] = t.cat([dec.pop(k + "mlp." + part + "_proj.weight") for part in ("gate", "up")])
    idx = t.arange(13)[:, None] * t.exp(-np.log(10000) * t.arange(448).float() / 447)
    apos = t.cat([idx.sin(), idx.cos()], 1).cuda().to(dtype)
    idx = t.arange(104 + start.shape[1] + end.shape[1])[:, None] * (1e6 ** (-t.arange(64).float() / 64))
    cos = idx.cos().repeat(1, 2).to("cuda", dtype)
    sin = idx.sin().repeat(1, 2).to("cuda", dtype)
    filters = t.tensor(mel_filters(), device="cuda")
    window = t.hann_window(400, device="cuda")

    def dense(x, p):
        return F.linear(x, enc[p + ".weight"], enc[p + ".bias"])

    def norm(x, p):
        return F.layer_norm(x, (896,), enc[p + ".weight"], enc[p + ".bias"])

    def rnorm(x, p):
        # 半精度平方会溢出，归一化和方差必须在 FP32 中计算。
        return (x.float() * t.rsqrt(x.float().square().mean(-1, keepdim=True) + 1e-6)).to(dtype) * dec[
            p + ".weight"
        ]

    def rot(x):
        a, b = x.chunk(2, dim=-1)
        return x * cos + t.cat((-b, a), -1) * sin

    def run(z):
        y = t.stft(z / 32768.0, 400, 160, window=window, return_complex=True).abs().square()[:, :-1]
        h = t.log10((filters @ y).clamp(min=1e-10))
        h = (t.maximum(h, h.max() - 8) + 4) / 4
        x = h.to(dtype).reshape(128, 8, 100).permute(1, 0, 2).unsqueeze(1)
        for i in range(1, 4):
            p = f"conv2d{i}."
            x = F.gelu(F.conv2d(x, enc[p + "weight"], enc[p + "bias"], stride=2, padding=1))
        x = F.linear(x.permute(0, 3, 1, 2).reshape(8, 13, -1), enc["conv_out.weight"])
        x = (x + apos).reshape(1, 104, -1)
        for i in range(18):
            k = f"layers.{i}."
            q, k1, v = (
                dense(norm(x, k + "self_attn_layer_norm"), k + "self_attn.proj")
                .view(1, 104, 3, 14, 64)
                .permute(2, 0, 3, 1, 4)
            )
            out = F.scaled_dot_product_attention(q, k1, v)
            x = x + dense(out.transpose(1, 2).reshape(1, 104, -1), k + "self_attn.out_proj")
            x = x + dense(F.gelu(dense(norm(x, k + "final_layer_norm"), k + "fc1")), k + "fc2")
        x = dense(F.gelu(dense(norm(x, "ln_post"), "adapter.linear_1")), "adapter.linear_2")
        x = t.cat([start, x, end], dim=1)
        for i in range(28):
            k = f"layers.{i}."
            h = F.linear(rnorm(x, k + "input_layernorm"), dec[k + "qkv"]).view(1, -1, 32, 128).transpose(1, 2)
            q = rot(rnorm(h[:, :16], k + "self_attn.q_norm"))
            a = rot(rnorm(h[:, 16:24], k + "self_attn.k_norm"))
            v = h[:, 24:]
            y = F.scaled_dot_product_attention(
                q, a.repeat_interleave(2, dim=1), v.repeat_interleave(2, dim=1), is_causal=True
            )
            x = x + F.linear(y.transpose(1, 2).reshape(1, -1, 2048), dec[k + "self_attn.o_proj.weight"])
            if i == 27:
                x = x[:, pos[0] : pos[-1] + 1 : pos[1] - pos[0], :]
            g, u = F.linear(rnorm(x, k + "post_attention_layernorm"), dec[k + "ff"]).chunk(2, dim=-1)
            x = x + F.linear(F.silu(g) * u, dec[k + "mlp.down_proj.weight"])
        return (rnorm(x, "norm").float() @ output + bias)[0, :, 0].softmax(-1)[0 if task == "eot" else -1]

    return run


class CudaTurn:
    @t.inference_mode()
    def __init__(self, root: Path, task: str = "eot"):
        self._run = _load(root, task)
        self._signal = t.zeros(128000, device="cuda", dtype=t.int16)
        stream = t.cuda.Stream()
        stream.wait_stream(t.cuda.current_stream())
        with t.cuda.stream(stream):
            for _ in range(5):
                self._run(self._signal)
        t.cuda.synchronize()
        self._graph = t.cuda.CUDAGraph()
        with t.cuda.graph(self._graph):
            self._result = self._run(self._signal)

    @t.inference_mode()
    def predict(self, signal: np.ndarray) -> float:
        self._signal.copy_(t.from_numpy(signal))
        self._graph.replay()
        return self._result.item()
