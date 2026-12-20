"""适配 StreamVox S2-Pro 的语义模型和九次残差码预测。"""

from __future__ import annotations

from pathlib import Path

import mlx.core as mx
import numpy as np

from .voice_transformer import S2_COUNT, S2_END_OF_TURN, S2_START, VoiceTransformer

# 只持久化可重新预填充的模型输入。KV 由当前运行时持有，避免把几百 MB 的
# 设备缓存写入角色配置，也不依赖某个版本的 llama.cpp 序列化格式。
_PREFIX = b"NM-S2-MX1\0"
_PAGE = 128


class _Slow:
    def __init__(self, runtime):
        self.tokenizer = runtime.tokenizer
        self.assets = runtime.assets
        self.num_codebooks = runtime.num_codebooks
        self.codebook_size = runtime.codebook_size
        self.scale = float(np.sqrt(self.num_codebooks + 1))
        self.n_embd = self.assets.text_embedding_dim
        self.n_ctx = runtime.config.n_ctx
        self.im_end_id = self.tokenizer.token_id("<|im_end|>")
        self.vocab_size = self.assets.text_embeddings.shape[0]
        if (
            self.tokenizer.semantic_begin_id != S2_START
            or self.tokenizer.semantic_end_id != S2_START + S2_COUNT - 1
            or self.im_end_id != S2_END_OF_TURN
            or self.num_codebooks != 10
            or self.codebook_size != S2_COUNT
        ):
            raise ValueError("S2 码本与 Metal 加速图不符")
        from streamvox.models.s2_pro.runtime import SlowRuntime

        # 与原实现共用文本与语音嵌入的叠加、掩码及缩放规则。
        self._embed = SlowRuntime.build_embeddings
        from streamvox.models.s2_pro.runtime import build_role_prefix_prompt

        # 固定的模拟码本覆盖文本与语音位置。量化与用户选择的角色及真实音频无关。
        codes = np.random.default_rng(142).integers(0, S2_COUNT, (10, 64))
        probe = build_role_prefix_prompt(
            self.tokenizer, self.num_codebooks, ["你好，今天外面有点冷，记得带上外套。"], [codes]
        )
        self._model = VoiceTransformer(
            Path(runtime.paths["slow_gguf"]), calibration=self._embed(self, probe.values)[None]
        )
        self._compiled = mx.compile(self._forward)
        self._scores = np.full(self.vocab_size, -np.inf, dtype=np.float32)
        self._prefix = self._prefix_cache = None
        self.clear()

    def clear(self):
        self._position = 0
        self._values = self._cache = None

    def shutdown(self):
        self.clear()
        self._compiled = self._prefix = self._prefix_cache = None
        self._model.close()

    def _forward(self, x, offset, cache, valid):
        h, cache = self._model.forward(x, offset, cache, valid)
        return h, self._model.logits(h), cache

    def _result(self, h, logits, cache):
        self._cache = cache
        mx.eval(h, logits, cache)
        scores = np.asarray(logits).reshape(-1)
        self._scores[S2_START : S2_START + S2_COUNT] = scores[:-1]
        self._scores[S2_END_OF_TURN] = scores[-1]
        return self._scores, h[0, 0]

    def prefill(self, values):
        self.clear()
        result = self.decode_values(values, 0)
        self._values = np.ascontiguousarray(values, dtype="<i4")
        return result

    def snapshot_state(self) -> bytes:
        if self._values is None:
            raise ValueError("S2 参考前缀尚未初始化")
        self._prefix = _PREFIX + self._values.tobytes()
        self._prefix_cache = self._cache
        return self._prefix

    def restore_state(self, state: bytes, positions: int):
        if (
            not 0 < positions < self.n_ctx
            or len(state) != len(_PREFIX) + (self.num_codebooks + 1) * positions * 4
            or not state.startswith(_PREFIX)
        ):
            raise ValueError("无效的 S2 参考音色前缀")
        if state != self._prefix:
            values = np.frombuffer(state, "<i4", offset=len(_PREFIX)).reshape(-1, positions)
            if (
                (values < 0).any()
                or (values[0] >= self.vocab_size).any()
                or (values[1:] >= self.codebook_size).any()
            ):
                raise ValueError("无效的 S2 参考音色标记")
            self.prefill(values)
            self.snapshot_state()
        self._position = positions
        self._cache = self._prefix_cache
        self._values = None

    def decode_values(self, values, start_position):
        n = values.shape[1]
        if start_position != self._position or n <= 0 or start_position + n > self.n_ctx:
            raise ValueError("S2 文本输入超出当前上下文")
        if self._cache is not None and self._cache[0].shape[2] != start_position:
            self._cache = [v[:, :, :start_position] for v in self._cache]
        # 把长参考音切为小段，限制中间激活值的峰值。所有位置连续，保留完整历史。
        for i in range(0, n, 256):
            emb = self._embed(self, values[:, i : i + 256])
            x = mx.array(emb[None]).astype(mx.float16)
            h, self._cache = self._model.forward(x, start_position + i, self._cache)
            if i + 256 < n:
                mx.eval(self._cache)
        self._position += n
        return self._result(h, self._model.logits(h), self._cache)

    def step(self, semantic_token, codes, position):
        if position != self._position or position >= self.n_ctx:
            raise ValueError("S2 语音输入超出当前上下文")
        values = np.concatenate([[semantic_token], codes])[:, None]
        x = mx.array(self._embed(self, values)[None]).astype(mx.float16)
        if position == self._cache[0].shape[2]:
            capacity = min((position // _PAGE + 1) * _PAGE, self.n_ctx)
            pads = [(0, 0), (0, 0), (0, capacity - position), (0, 0)]
            self._cache = [mx.pad(v, pads) for v in self._cache]
        offset = mx.array(position)
        valid = mx.arange(self._cache[0].shape[2]) <= offset
        self._position += 1
        return self._result(*self._compiled(x, offset, self._cache, valid))


def _sample(scores, uniform, temperature, top_p, top_k):
    """按 StreamVox 的顺序先截断 top-k、top-p，再按温度抽样。"""
    scores = scores.reshape(-1)
    if temperature <= 0:
        return mx.argmax(scores).astype(mx.int32)
    indices = mx.argsort(-scores)
    if top_k > 0:
        indices = indices[:top_k]
    ordered = scores[indices]
    if top_p < 1:
        probs = mx.softmax(ordered, precise=True)
        keep = mx.concatenate([mx.array([True]), mx.cumsum(probs[:-1]) <= top_p])
        ordered = mx.where(keep, ordered, -mx.inf)
    cumulative = mx.cumsum(mx.softmax(ordered / max(temperature, 1e-5), precise=True))
    index = mx.minimum(mx.sum(cumulative <= uniform * cumulative[-1]), cumulative.size - 1)
    return indices[index].astype(mx.int32)


class _Fast:
    def __init__(self, runtime):
        rng = np.random.default_rng(142)
        codes = rng.integers(0, S2_COUNT, (10, 64))
        hidden = rng.standard_normal((64, 1, runtime.assets.fast_embedding_dim)).astype("f") * 0.25
        probe = np.concatenate([hidden, runtime.assets.fast_embeddings[codes[:9].T]], axis=1)
        self._model = VoiceTransformer(Path(runtime.paths["fast_gguf"]), calibration=probe)
        self.n_embd = runtime.assets.fast_embedding_dim
        self._embedding = mx.array(runtime.assets.fast_embeddings).astype(mx.float16)
        mx.eval(self._embedding)
        self._compiled = self._params = None

    def clear(self):
        # 单帧内的 KV 是局部变量，下一帧从新的语义向量起步。
        pass

    def shutdown(self):
        self._compiled = self._embedding = None
        self._model.close()

    def _compile(self, temperature, top_p, top_k):
        def frame(hidden, first, uniforms):
            x = mx.concatenate([hidden, self._embedding[first]]).reshape(1, 2, -1)
            cache = None
            codes = [first[0]]
            for j in range(1, 10):
                h, cache = self._model.forward(x, 0 if j == 1 else j, cache)
                code = _sample(self._model.logits(h), uniforms[j - 1], temperature, top_p, top_k)
                codes.append(code)
                if j < 9:
                    x = self._embedding[code].reshape(1, 1, -1)
            return mx.stack(codes)

        return mx.compile(frame)

    def generate_codes(
        self, semantic_token, hidden_state, semantic_begin_id, num_codebooks, temperature, top_p, top_k, rng
    ):
        params = temperature, top_p, top_k
        if self._params != params:
            self._compiled = self._compile(*params)
            self._params = params
        first = max(0, min(S2_COUNT - 1, semantic_token - semantic_begin_id))
        hidden = mx.array(hidden_state).astype(mx.float16)
        # 保留同一个会话的随机数序列，避免为每层残差在 CPU 和 GPU 间同步。
        draws = rng.random(num_codebooks - 1).astype("f") if temperature > 0 else np.zeros(9, "f")
        values = self._compiled(hidden[None], mx.array([first], dtype=mx.int32), mx.array(draws))
        return np.asarray(values).astype(np.int64)


def create_models(runtime):
    slow = _Slow(runtime)
    try:
        return slow, _Fast(runtime)
    except Exception:
        slow.shutdown()
        raise
