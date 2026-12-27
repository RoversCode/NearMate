"""按真实 32 ms 帧驱动判断，覆盖迟到、复查失败和用户补说时的撤销路径。"""

from types import SimpleNamespace

import pytest
from companion.realtime.asr_scheduler import EndpointEouResult

from backend.tests.core.test_realtime_voice_overlap import VoiceSession


def session(*scores, playing=False):
    s = VoiceSession(playing=playing)
    s.checks = []

    def decide(pcm):
        s.checks.append(len(pcm))
        score = scores[len(s.checks) - 1]
        if isinstance(score, Exception):
            raise score
        return SimpleNamespace(is_turn_finished=score >= 0.70, probability=score)

    s.worker.smart_turn_provider.decide_turn_end = decide
    return s


def eou(s, probability, text="请推荐三本书"):
    fields = s.endpoints.pop().copy()
    fields.pop("pcm16")
    row = EndpointEouResult(**fields, text=text, eou_probability=probability)
    s.worker.asr_scheduler.drain_completed_endpoint_eou = lambda: [row]
    s.worker._drain_endpoint_eou_results()


async def test_borderline_finish_grants_time_to_correct_and_preserves_full_audio():
    s = session(0.78, 0.98)
    await s.frames(32)
    await s.frames(15, speech=False)
    assert not s.finals
    await s.frames(18)
    await s.finish("明天八点，不对，改成九点。")
    assert s.requests == ["明天八点，不对，改成九点。"]
    assert len(s.checks) == 2 and s.checks[1] > s.checks[0]


async def test_borderline_grace_is_bounded():
    s = session(0.75)
    await s.frames(25)
    await s.frames(18, speech=False)
    assert not s.finals
    await s.frames(1, speech=False)
    assert len(s.finals) == 1


@pytest.mark.parametrize("p,playing", [(0.91, False), (0.73, True)])
async def test_decisive_speech_and_overlaps_keep_original_latency(p, playing):
    s = session(p, playing=playing)
    await s.frames(30)
    await s.frames(14, speech=False)
    assert len(s.finals) == 1


async def test_one_acoustic_recheck_reuses_only_the_matching_endpoint():
    s = session(0.25, 0.89)
    await s.frames(35)
    await s.frames(7, speech=False)
    eou(s, 0.73)
    await s.frames(18, speech=False)
    assert len(s.checks) == 1 and not s.requests
    await s.frames(1, speech=False)
    assert len(s.checks) == 2 and not s.requests
    await s.frames(7, speech=False)
    assert s.requests == ["请推荐三本书"]
    assert not s.finals and not s.endpoints
    assert s.checks[1] - s.checks[0] == 19 * s.worker.vad_window_bytes


@pytest.mark.parametrize("frame_count", [12, 19, 23])
async def test_resuming_speech_discards_both_recheck_and_cached_asr(frame_count):
    s = session(0.17, 0.91, 0.91)
    await s.frames(32)
    await s.frames(7, speech=False)
    eou(s, 0.52, "不要提交这一句")
    await s.frames(frame_count, speech=False)
    await s.frames(25)
    await s.finish("我还要补充一下，不要执行。")
    assert s.requests == ["我还要补充一下，不要执行。"]


@pytest.mark.parametrize("last", [0.11, RuntimeError("unavailable")])
async def test_second_look_failure_or_hold_never_shortens_the_fallback(last):
    s = session(0.26, last)
    await s.frames(25)
    await s.frames(7, speech=False)
    eou(s, 0.4)
    await s.frames(140, speech=False)
    assert len(s.checks) == 2 and not s.requests and not s.finals
    await s.frames(1, speech=False)
    assert len(s.finals) == 1


@pytest.mark.parametrize(
    "p,text,playing", [(0.01, "帮我发给", False), (0.5, "", False), (0.5, "请打开日历", True)]
)
async def test_no_recheck_for_strongly_unfinished_missing_text_or_overlap(p, text, playing):
    s = session(0.22, 0.97, playing=playing)
    await s.frames(27)
    await s.frames(7, speech=False)
    eou(s, p, text)
    await s.frames(48, speech=False)
    assert not s.requests and len(s.checks) == 1 and not s.finals


async def test_slow_text_results_do_not_override_new_speech():
    s = session(0.2, 0.95)
    await s.frames(30)
    await s.frames(7 + 20, speech=False)
    await s.frames(12)
    eou(s, 0.65, "第一段")
    await s.frames(20)
    await s.finish("我想一起说完。")
    assert s.requests == ["我想一起说完。"]
