from types import SimpleNamespace
import numpy as np
import pytest


def test_native_prompt_matches_upstream_empty_context_and_preserves_forced_language():
    from companion.audio.qwen_asr_gguf.inference.native_prompt import prompt_parts

    left, right = prompt_parts(None, None, "")
    assert left == "<|im_start|>system\n<|im_end|>\n<|im_start|>user\n<|audio_start|>"
    assert right == "<|audio_end|><|im_end|>\n<|im_start|>assistant\n"
    left, right = prompt_parts("专有名词", "Chinese", "之前说过")
    assert "system\n专有名词<|im_end|>\n" in left
    assert right.endswith("assistant\nlanguage Chinese<asr_text>之前说过")
    assert prompt_parts(None, None, "稳定")[1].endswith("assistant\n<asr_text>稳定")


@pytest.mark.parametrize("label", ["Chinese", "None"])
def test_automatic_metadata_is_removed_in_lockstep_with_hotword_tokens(label):
    from companion.audio.qwen_asr_gguf.inference.native_prompt import strip_language

    r = SimpleNamespace(
        text=f"language {label}<asr_text>我",
        stable_tokens=[11, 12, 99, 22],
        topk_token_ids=[[1], [2], [3], [4]],
        topk_token_probs=[[0.1], [0.2], [0.3], [0.4]],
    )
    strip_language(r, 99)
    assert (r.text, r.stable_tokens, r.topk_token_ids, r.topk_token_probs) == ("我", [22], [[4]], [[0.4]])


def test_do_not_filter_real_words_or_cut_a_literal_tag():
    from companion.audio.qwen_asr_gguf.inference.native_prompt import strip_language

    for text in ("You are a helpful assistant.", "嗯。", "请加上 <asr_text> 标记。"):
        r = SimpleNamespace(text=text, stable_tokens=[23, 99, 34], topk_token_ids=[], topk_token_probs=[])
        strip_language(r, 99)
        assert r.text == text and r.stable_tokens == [23, 99, 34]


def test_low_level_check_does_not_discard_weak_speech_or_override_prompt():
    from companion.audio.qwen_asr_gguf.inference.native_prompt import transcribe_chunk

    x = np.full(2400, 1e-4, dtype=np.float32)
    calls = []

    def decode(language):
        calls.append(language)
        return SimpleNamespace(
            text="quiet." if language else "language English<asr_text>quiet.",
            stable_tokens=[1, 99, 4],
            topk_token_ids=[],
            topk_token_probs=[],
            t_prefill=1.0,
            t_generate=1.0,
            n_prefill=10,
            n_generate=3,
        )

    out = transcribe_chunk(decode, x, "English", 99, True)
    assert calls == [None, "English"] and out.text == "quiet." and out.n_generate == 6 and out.t_prefill == 2.0
    calls.clear()
    out = transcribe_chunk(decode, x, "English", 99, False)
    assert calls == ["English"]
    calls.clear()
    out = transcribe_chunk(decode, x * 1000, "English", 99, True)
    assert calls == ["English"]


def test_near_silence_uses_the_models_own_no_speech_output():
    from companion.audio.qwen_asr_gguf.inference.native_prompt import transcribe_chunk

    def decode(language):
        assert language is None
        return SimpleNamespace(
            text="language None<asr_text>", stable_tokens=[1, 2, 99], topk_token_ids=[], topk_token_probs=[]
        )

    out = transcribe_chunk(decode, np.full(2000, 1e-4), "Chinese", 99, True)
    assert out.text == "" and out.stable_tokens == []


def test_live_decoder_uses_native_window_and_restores_text_coordinates():
    from companion.audio.qwen_asr_gguf.inference.asr import QwenASREngine
    from companion.audio.qwen_asr_gguf.inference.schema import DecodeResult

    sample_lengths = []
    headers = []
    engine = QwenASREngine.__new__(QwenASREngine)

    def encode(x):
        sample_lengths.append(len(x))
        return np.zeros((5, 2), dtype=np.float32), 0

    def tokenize(s):
        headers.append(s)
        return [1]

    engine.model = SimpleNamespace(n_embd=2, tokenize=tokenize)
    engine.ID_IM_START = engine.ID_IM_END = engine.ID_AUDIO_START = engine.ID_AUDIO_END = 1
    engine.ID_ASR_TEXT = 2
    engine.embedding_table = np.eye(3, 2, dtype=np.float32)
    engine.encoder = SimpleNamespace(accepts_partial_window=True, encode=encode)
    engine.hotword_radar = engine.aligner = None
    engine.verbose = False
    engine._decode = lambda *a, **kw: DecodeResult(
        text="language Chinese<asr_text>你好", stable_tokens=[1, 2, 1]
    )
    result = engine.asr(np.ones(48000, dtype=np.float32), context="", language=None, chunk_size_sec=8.0)
    assert result.text == "你好" and sample_lengths == [48000]
    assert headers[0].endswith("user\n<|audio_start|>")
    assert headers[-1].endswith("assistant\n")
    engine.encoder.accepts_partial_window = False
    engine._decode = lambda *a, **kw: DecodeResult(text="通用")
    assert engine.asr(np.ones(48000), context="", language=None, chunk_size_sec=8.0).text == "通用"
    assert sample_lengths[-1] == 128000 and "helpful assistant" in headers[2]


@pytest.mark.parametrize("language", [None, "Chinese"])
def test_near_silence_across_a_boundary_does_not_force_language_or_lose_speech(language):
    from companion.audio.qwen_asr_gguf.inference.asr import QwenASREngine
    from companion.audio.qwen_asr_gguf.inference.schema import DecodeResult

    engine = QwenASREngine.__new__(QwenASREngine)
    headers, calls = [], []
    engine.model = SimpleNamespace(n_embd=2, tokenize=lambda s: headers.append(s) or [0])
    engine.embedding_table = np.eye(2, dtype=np.float32)
    engine.ID_ASR_TEXT = 99
    engine.encoder = SimpleNamespace(
        accepts_partial_window=True, encode=lambda x: (np.ones((2, 2), dtype=np.float32), 0.0)
    )
    engine.hotword_radar = engine.aligner = None
    engine.verbose = False
    heard = False

    def decode(embeddings, prefix, rollback, last, **kwargs):
        calls.append((last, headers[-1]))
        if headers[-1].endswith("assistant\n"):
            # Include the full metadata even when fewer than rollback tokens were generated.
            if not last:
                return DecodeResult(text="language", stable_tokens=[1])
            suffix = "哦" if heard else ""
            return DecodeResult(text="language None<asr_text>" + suffix, stable_tokens=[1, 99])
        return DecodeResult(text="哦" if heard and last else ("嗯。" if last else ""))

    engine._decode = decode
    quiet = np.zeros(12 * 16000 + 16, dtype=np.float32)

    def recognize():
        return engine.asr(quiet, context="", language=language, chunk_size_sec=12).text

    assert recognize() == ""
    assert len(calls) == 2 and all(last for last, _ in calls)
    calls.clear()
    heard = True
    quiet[:] = 2**-14
    assert recognize() == "哦"
    assert [last for last, _ in calls] == [True, False, True, True]
    assert calls[-1][1].endswith("<asr_text>")
    # The last 1 ms is silent, but combined audio still contains real speech.
    calls.clear()
    quiet[:16000] = 0.15
    assert recognize() == "哦"
    assert [last for last, _ in calls] == [False, True]


@pytest.mark.parametrize("stop", [151643, 151645])
def test_qwen_either_official_eos_stops_before_it_can_enter_history_or_hotwords(monkeypatch, stop):
    from companion.audio.qwen_asr_gguf.inference import asr

    engine = asr.QwenASREngine.__new__(asr.QwenASREngine)
    engine.ID_IM_END = 151645
    engine.model = SimpleNamespace(
        n_embd=2,
        eos_token=151645,
        tokenize=lambda value, **kwargs: [151643] if value == "<|endoftext|>" else [8, 9],
        token_to_bytes=lambda n: str(n).encode(),
    )
    engine._ctx_capacity = 1024
    engine._prefill_batch = None
    batch = SimpleNamespace(set_embd=lambda *args, **kwargs: None)
    monkeypatch.setattr(asr.llama, "LlamaBatch", lambda *a: batch)
    choices = iter([7, stop, 42, 151645])
    sampler = SimpleNamespace(sample=lambda _: next(choices))
    monkeypatch.setattr(asr.llama, "LlamaSampler", lambda: sampler)
    fed = []
    engine.ctx = SimpleNamespace(
        ptr=None,
        clear_kv_cache=lambda: None,
        decode=lambda _: None,
        decode_token=lambda n: fed.append(n) or 0,
        get_top_k_logits=lambda _: ([7], [0.7]),
    )
    engine.stop_tokens = asr.qwen_stop_tokens(engine.model, engine.ID_IM_END)
    assert set(engine.stop_tokens) == {151643, 151645}
    out = engine._decode(np.ones((2, 2), dtype="f"), "", 0, True, collect_top_k=1)
    assert out.text == "7" and out.stable_tokens == fed == [7]
    assert out.n_generate == 1 and out.topk_token_ids == [[7]]
    engine.model.tokenize = lambda *a, **kw: [19, 20]
    assert set(asr.qwen_stop_tokens(engine.model, engine.ID_IM_END)) == {151645}
