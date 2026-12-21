from pathlib import Path
import runpy

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3] / "tools/apple_eval"


def test_asr_policy_keeps_recorded_silence_and_rejects_wrong_padding():
    trim = runpy.run_path(str(ROOT / "paired_asr.py"))["valid_tail"]
    source = np.zeros(16000, dtype="f")
    source[0] = 1
    a = trim(source, 4000)
    assert np.shares_memory(source, a)
    assert len(a) == 4000 and a[-1] == 0
    # The last, possibly sub-hop chunk always covers at least one mel frame.
    assert len(trim(source, 12)) == 160
    assert len(trim(source, len(source))) == len(source)
    source[-1] = -1
    for n in [0, 40, len(source) + 1]:
        with pytest.raises(ValueError):
            trim(source, n)


def test_asr_sample_is_balanced_by_speaker_and_never_uses_another_window():
    select = runpy.run_path(str(ROOT / "asr_original.py"))["subset"]
    rows = [dict(role=r, ix=i, audio_s=seconds) for r in ("a", "b") for i, seconds in enumerate((14, 3, 1, 5))]
    a = select(list(reversed(rows)), 2)
    assert a == select(rows, 2)
    assert len(a) == 4 and all(z["audio_s"] <= 12 for z in a)
    assert {r: sum(z["role"] == r for z in a) for r in ("a", "b")} == {"a": 2, "b": 2}
    with pytest.raises(ValueError):
        select(rows, 4)


def test_language_diagnostic_uses_script_class_without_passing_target_words():
    select = runpy.run_path(str(ROOT / "transcribe.py"))["selected"]
    assert select("今天 20:00 开始。", "Chinese")
    assert select("用 StreamVox 朗读。", "Chinese")
    assert select("Open the file.", "English")
    assert not select("Open the file.", "Chinese")
    assert not select("用 StreamVox 朗读。", "English")
    assert not select("12:01", "Chinese")
    assert select("12:01", None)


def test_prefix_diagnostic_tracks_correct_letters_as_well_as_errors():
    score = runpy.run_path(str(ROOT / "stress_asr.py"))["prefix_counts"]
    assert score("今天是星期五", "今天") == (0, 2)
    assert score("longsilence", "") == (0, 0)
    assert score("longsilence", "lonX") == (1, 3)
    assert score("啊", "啊啊啊") == (2, 1)
    assert score("abc", "zzz") == (3, 0)
    assert score("abc", "ac") == (1, 2)


def test_window_controls_include_recorded_silence_and_use_consistent_units():
    cases = runpy.run_path(str(ROOT / "stress_asr.py"))["cases"]
    samples = np.zeros(40_000, dtype=np.float32)
    samples[500:29_000] = 0.5
    panels = {k: (x, limit) for k, x, limit in cases(samples)}
    assert len(panels["partial-470"][0]) == 7520
    assert panels["partial-470"][1] == 8
    np.testing.assert_allclose(panels["quiet"][0], samples * 0.01)
    assert panels["quiet"][1] == 12
    expected = np.pad(samples, (8000, 16000))
    np.testing.assert_array_equal(panels["silence"][0], expected)
    assert not any(k.startswith("partial") for k, _, _ in cases(samples[:1000]))


def test_dynamic_native_encoder_does_not_change_the_universal_audio_window():
    from companion.audio.qwen_asr_gguf.inference.encoder import QwenAudioEncoder, encoder_window

    encoder = object.__new__(QwenAudioEncoder)
    source = np.ones(800, dtype="f")
    source[200:] = 0
    for encoder._mlx_only, encoder._apple in ((False, None), (False, object()), (True, None)):
        fixed = encoder_window(encoder, source, 1200)
        assert len(fixed) == 1200 and np.array_equal(fixed[:800], source)
    encoder._mlx_only = True
    encoder._apple = object()
    real = np.pad(source, (0, 32400))
    assert encoder_window(encoder, real, 192000) is real
    short = encoder_window(encoder, source[:91], 1200)
    assert len(short) == 1200
    short = encoder_window(encoder, source[:91], 192000)
    assert len(short) == 32000 and short.dtype == source.dtype
    np.testing.assert_array_equal(short[:91], source[:91])
    np.testing.assert_array_equal(short[91:], 0)
    # Adapters that do not advertise support retain fixed input shapes.
    assert len(encoder_window(object(), source, 1200)) == 1200
    assert encoder_window(encoder, source, 800) is source


def test_dynamic_asr_shape_audit_exercises_each_length_up_to_the_final_window():
    widths = runpy.run_path(str(ROOT / "asr_shapes.py"))["widths"]()
    assert widths == sorted(set(widths))
    assert widths[:100] == list(range(1, 101))
    assert widths[-1] == 1200
    compressed = {13 * (n // 100) + (n % 100 + 7) // 8 for n in widths}
    assert compressed == set(range(1, 157))


def test_templates_distinguish_forced_language_and_single_frame():
    module = runpy.run_path(str(ROOT / "stress_asr.py"))
    prompt = module["prompt_parts"]
    left, right = prompt("", None)
    assert left.endswith("<|im_end|>\n<|im_start|>user\n<|audio_start|>")
    assert "helpful" not in left
    assert right == "<|audio_end|><|im_end|>\n<|im_start|>assistant\n"
    assert prompt("声纹", "Chinese")[0].startswith("<|im_start|>system\n声纹")
    assert prompt("", "Chinese")[1].endswith("language Chinese<asr_text>")
    assert module["clean_tag"]("language Chinese<asr_text>你好") == "你好"
    assert module["clean_tag"]("language None<asr_text>") == ""
    assert module["clean_tag"]("I said language") == "I said language"
    assert module["clean_tag"]("We said <asr_text> please") == "We said <asr_text> please"


def test_timing_wrapper_keeps_reference_window_fixed_until_explicit_runtime_trial():
    from types import SimpleNamespace

    factory = runpy.run_path(str(ROOT / "paired_asr.py"))["TimedEncoder"]
    model = SimpleNamespace(accepts_partial_window=True)
    assert not factory(model).accepts_partial_window
    assert factory(model, runtime=True).accepts_partial_window
    model.accepts_partial_window = False
    with pytest.raises(ValueError, match="native"):
        factory(model, runtime=True)


def test_boundary_cases_preserve_every_real_sample_and_recorded_silence():
    boundary = runpy.run_path(str(ROOT / "stress_asr.py"))["boundary_cases"]
    x = np.zeros(41161, dtype=np.float32)
    x[810:-123] = np.linspace(-0.5, 0.6, len(x) - 933)
    rows = {tag: arr for tag, arr, seconds in boundary(x) if seconds == 12}
    assert len(rows) == 4
    n = 12 * 16_000
    np.testing.assert_array_equal(rows["after-silence"], np.pad(x, (n, 0)))
    np.testing.assert_array_equal(rows["last-ms"], np.pad(x, (n - len(x), 16)))
    np.testing.assert_array_equal(rows["center-split"], np.pad(x, (n - len(x) // 2, 0)))
    assert np.max(abs(rows["weak-split"])) == pytest.approx(2**-11)
    np.testing.assert_allclose(rows["weak-split"] * (0.6 * 2048), rows["center-split"], atol=1e-7)
    for invalid in (np.zeros(128), np.full(192001, 0.5), np.full(1000, np.nan)):
        with pytest.raises(ValueError):
            list(boundary(invalid))


def test_matched_asr_reference_uses_the_same_upstream_context():
    helper = runpy.run_path(str(ROOT / "asr_original.py"))["application_prompt"]

    def tk(text, **kwargs):
        return list(text.encode())

    before, after = helper(tk, "asr-balanced")
    assert bytes(before).decode() == "<|im_start|>system\n<|im_end|>\n<|im_start|>user\n<|audio_start|>"
    assert bytes(after).decode() == "<|audio_end|><|im_end|>\n<|im_start|>assistant\nlanguage Chinese<asr_text>"
    assert bytes(helper(tk, "asr-librispeech")[1]).decode().endswith("assistant\n")
    with pytest.raises(ValueError):
        helper(tk, "other")


def test_tts_study_reader_does_not_silently_mix_end_conditions():
    from types import SimpleNamespace

    policy = runpy.run_path(str(ROOT / "transcribe.py"))["reader_stops"]
    engine = SimpleNamespace(
        model=SimpleNamespace(eos_token=151645), ID_IM_END=151645, stop_tokens=frozenset((151643, 151645))
    )
    assert policy(engine, "study") == {151645}
    assert policy(engine, "upstream") == {151643, 151645}
    assert engine.stop_tokens == {151643, 151645}
    with pytest.raises(ValueError):
        policy(engine, "unknown")
