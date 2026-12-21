"""Trace and replay controls for the fixed recognizer."""

import hashlib
import runpy
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parents[3] / "tools/apple_eval/asr_service.py"


def specimen(n=10):
    return [dict(key=hashlib.sha256(str(i).encode()).hexdigest(), output=str(i)) for i in range(n)]


def test_asr_service_uses_a_warmup_and_repeats_held_requests_without_inflating_the_hot_count():
    schedule = runpy.run_path(str(MODULE))["schedule"]
    data = specimen()
    calls = schedule(data, 3)
    assert calls == schedule(data, 3)
    assert len(calls) == 14
    assert calls[0] == calls[1] and calls[1:4] == calls[-3:]
    assert set(s["key"] for s in calls[1:11]) == set(s["key"] for s in data)
    assert data == specimen()
    for args in ((data + data, 2), (data, -1), (data, 12), ([], 0)):
        with pytest.raises(ValueError):
            schedule(*args)


def test_repeat_probe_differentiates_changed_transcription_from_wrong_recording():
    probe = runpy.run_path(str(MODULE))["probe"]
    original = specimen(4)
    changed = specimen(4)
    changed[-1]["output"] = "some other answer"
    assert probe(original, changed) == dict(n=4, matched=3, changed=1)
    with pytest.raises(ValueError):
        probe(original, changed[1:])
    with pytest.raises(ValueError):
        probe(original, changed[::-1])


def test_measurement_trace_can_be_reviewed_without_transcripts_or_source_paths():
    annotate = runpy.run_path(str(MODULE))["annotate"]
    source = [dict(r, text="private", source="private.wav") for r in specimen(3)]
    calls = [source[0], *source, *source[:2]]
    results = [dict(key=r["key"], output=r["output"], elapsed_s=0.5) for r in calls]
    results[-1]["output"] = "changed"
    trace = annotate(calls, results, 3)
    assert [r["part"] for r in trace] == ["cold", "hot", "hot", "hot", "repeat", "repeat"]
    assert [r["match"] for r in trace] == [True] * 5 + [False]
    assert all("text" not in r and "source" not in r for r in trace)
    assert "match" not in results[-1]
    with pytest.raises(ValueError):
        annotate(calls, results[:-1], 3)
    with pytest.raises(ValueError):
        annotate(calls, results[::-1], 3)
