"""运行态基准的资源口径，避免把文件回收或系统交换误算成进程节省。"""

import ctypes
import json
import sys
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Darwin VM counters")


def test_darwin_vm_snapshot_records_wired_and_swap_counters():
    from tools.apple_eval.runtime_contention import MachineMemory, VirtualMemory

    # mach/vm_statistics.h 的 REV1 布局。CPU、GPU 都可能使用的 wired 单列。
    assert ctypes.sizeof(VirtualMemory) == 38 * 4
    assert VirtualMemory.wire_count.offset == 3 * 4
    assert VirtualMemory.swapins.offset == 28 * 4
    assert VirtualMemory.compressor_page_count.offset == 32 * 4
    host = MachineMemory()
    try:
        sample = host.snapshot()
        assert 0 < sample["system_wired_mib"] < sample["system_used_mib"]
        assert sample["system_swapins"] >= 0 and sample["system_swapouts"] >= 0
    finally:
        host.close()


def test_io_is_counted_only_during_trials_and_wired_is_a_separate_system_delta():
    from tools.apple_eval.runtime_contention import summarize

    def sample(t, phase, wired, reads, swap):
        return {
            "t": t,
            "phase": phase,
            "group_mib": 700,
            "backend_cpu_s": t / 10,
            "group_cpu_s": t / 5,
            "backend_wakeups": t * 2,
            "group_wakeups": t * 3,
            "group_reads_mib": reads,
            "backend_read_mib": reads / 2,
            "pressure": 1,
            "system_wired_mib": wired,
            "system_used_mib": wired + 500,
            "system_swapins": swap,
            "system_swapouts": 2 * swap,
        }

    data = [
        sample(0, "startup", 2000, 0, 50),
        sample(1, "idle", 2600, 200, 100),
        sample(2, "voice-0", 2700, 204, 102),
        sample(3, "voice-0", 2700, 314, 112),
        sample(4, "gap-1", 2400, 339, 119),
        sample(5, "voice-1", 2800, 368, 121),
        sample(6, "voice-1", 2600, 370, 126),
    ]
    rows = [
        {
            "correct": True,
            "turn": {"model": "voxturn"},
            "phase": "ready",
            "llm_ms": 100,
            "audio_ms": 550,
        }
    ] * 2
    metrics = summarize(data, rows)
    assert metrics["voice_group_reads_mib"] == 112
    assert metrics["voice_backend_reads_mib"] == 56
    assert metrics["voice_system_swapins"] == 15
    assert metrics["voice_system_swapouts"] == 30
    assert metrics["idle_group_mib"] == 700
    assert metrics["idle_system_wired_delta_mib"] == 600
    assert metrics["peak_system_wired_delta_mib"] == 800
    assert metrics["idle_system_used_delta_mib"] == 600


def test_voices_pair_with_builds_and_report_only_observed_playback():
    from tools.apple_eval.runtime_contention import VOICE, session_metrics, voice_plan

    moss = "moss-tts-nano-onnx"
    assert voice_plan(2, None) == [VOICE, VOICE]
    assert voice_plan(2, [moss]) == [moss, moss]
    assert voice_plan(3, [moss, VOICE, moss]) == [moss, VOICE, moss]
    with pytest.raises(ValueError):
        voice_plan(3, [moss, VOICE])
    with pytest.raises(ValueError):
        voice_plan(1, ["../path"])
    observed = {
        "rtf": 0.56,
        "onset_ms": 65,
        "interruptions": 0,
        "samples": 4,
        "supported": True,
    }
    catalog = [
        {"model_id": VOICE, "realtime": {"source": "reference", "rtf": 0.42}},
        {
            "model_id": moss,
            "realtime": {"source": "session", "device": "omit", **observed},
        },
    ]
    assert session_metrics(catalog, VOICE) is None
    assert session_metrics(catalog, moss) == observed
    with pytest.raises(ValueError):
        session_metrics([], moss)


def test_no_acoustic_result_is_counted_separately_from_smart_turn():
    from tools.apple_eval.runtime_contention import acoustic_counts

    rows = [{"turn": {"model": m}} for m in ("voxturn", "smart_turn", "voxturn")] + [
        {"turn": None}
    ]
    assert acoustic_counts(rows) == {
        "voxturn": 2,
        "smart_turn": 1,
        "no_acoustic_result": 1,
    }


@pytest.mark.asyncio
async def test_desktop_simulation_replies_to_this_turn_only_without_reading_the_display():
    from tools.apple_eval.runtime_contention import collect_reply

    request = {
        "request_id": "capture-one",
        "turn_id": "turn-one",
        "reason": "voice_turn_started",
        "created_at": "2026-12-27T15:00:00+08:00",
        "session_id": "discard",
    }
    events = [
        json.dumps({"type": kind, "payload": payload})
        for kind, payload in (
            ("environment.snapshot_requested", request),
            ("user.final_transcript", {"text": "测试"}),
            ("assistant.audio_finished", {}),
        )
    ]
    api = Mock(post=AsyncMock(return_value=Mock()))
    result, ack = await collect_reply(Mock(recv=AsyncMock(side_effect=events)), api)
    assert result["user.final_transcript"] == {"text": "测试"}
    assert ack > 0
    api.post.assert_awaited_once()
    args, kwargs = api.post.await_args
    assert args == ("environment/current",) and kwargs.keys() == {"data"}
    assert kwargs["data"].keys() == {"metadata"}
    assert json.loads(kwargs["data"]["metadata"]) == {
        "request_id": "capture-one",
        "turn_id": "turn-one",
        "reason": "voice_turn_started",
        "captured_at": request["created_at"],
        "capture_error": "synthetic_no_display",
    }
    assert (await collect_reply(Mock(recv=AsyncMock(side_effect=events)), None))[
        1
    ] is None
    with pytest.raises(RuntimeError, match="回传"):
        await collect_reply(Mock(recv=AsyncMock(side_effect=events[1:])), api)
    with pytest.raises(RuntimeError, match="回传"):
        await collect_reply(Mock(recv=AsyncMock(side_effect=[events[0], *events])), api)


def test_batch_summary_uses_every_trial_groups_by_build_and_voice_and_detects_mismatched_audio():
    from tools.apple_eval.runtime_summary import combine

    def sample(duration, latency, *, voice="breeze", build="1", digest="a"):
        return {
            "summary": {
                "version": build,
                "tts": voice,
                "input_sha256": digest,
                "delay_ms": 500,
                "memory_entries": 1,
                "target": "voxturn",
                "first_chunks_ms": [100],
                "idle_group_mib": 1220,
                "peak_group_mib": 1300,
                "late_replies_drained": 0,
                "stale_frame_reports": 0,
                "playout": None,
            },
            "turns": [
                {
                    "trial": 0,
                    "gap_s": 0,
                    "turn": None,
                    "phase": "ready",
                    "correct": True,
                    "active": "voxturn",
                    "audio_ms": latency,
                    "llm_ms": 500,
                }
            ],
            "resources": [
                {
                    "t": n * duration,
                    "phase": "voice-0",
                    "pressure": 1,
                    "group_mib": 1400 + 20 * n,
                    "group_reads_mib": 40 * n,
                    "backend_read_mib": 10 * n,
                    "group_cpu_s": 0.6 * n,
                    "backend_cpu_s": 0.3 * n,
                    "backend_wakeups": 8 * n,
                    "group_wakeups": 10 * n,
                }
                for n in (0, 1)
            ],
        }

    fast = sample(1, 1000)
    slow = sample(3, 5000)
    result = combine(
        [fast, sample(2, 1300, voice="moss"), slow, sample(4, 1600, build="2")]
    )
    assert len(result["groups"]) == 3
    pair = result["groups"][0]
    assert pair["turns"] == pair["no_acoustic_result"] == 2
    assert pair["audio_ms_p50_p95_max"] == [3000, 4800, 5000]
    assert pair["voice_group_cpu_pct"] == 30
    assert pair["voice_group_wakeups_s"] == 5
    assert pair["reads_mib_per_turn"] == 40
    assert result["runs"][0]["turns"][0]["median_group_mib"] == 1410
    # 旧记录可能缺少整机计数，不能把“没有采到”补成零。
    assert "system_swapins" not in result["runs"][0]["turns"][0]["delta"]
    for n, point in enumerate(fast["resources"]):
        point.update(system_swapins=400 + n * 3, system_swapouts=620 + n * 5)
    delta = combine([fast])["runs"][0]["turns"][0]["delta"]
    assert delta["system_swapins"] == 3
    assert delta["system_swapouts"] == 5
    with pytest.raises(ValueError, match="输入"):
        combine([fast, sample(3, 1200, digest="b")])
    desktop = sample(1, 1000)
    desktop["summary"]["mock_desktop"] = True
    with pytest.raises(ValueError, match="输入"):
        combine([fast, desktop])
    receiver = sample(1, 1000)
    receiver["summary"]["electron"] = True
    receiver["turns"][0].update(electron_ms=1073, playback_loss=1)
    with pytest.raises(ValueError, match="输入"):
        combine([fast, receiver])
    stage = sample(1, 1000)
    stage["summary"].update(electron=True, avatar=True)
    stage["turns"][0].update(electron_ms=1073, playback_loss=0)
    with pytest.raises(ValueError, match="输入"):
        combine([receiver, stage])
    with pytest.raises(ValueError, match="模型"):
        combine([stage])
    stage["turns"][0]["stage"] = {
        "frames": 120,
        "lip_frames": 20,
        "elapsed_ms": 1000,
        "max_gap_ms": 27,
        "over_50_ms": 0,
        "over_100_ms": 0,
    }
    slower = deepcopy(stage)
    slower["turns"][0]["stage"].update(
        frames=225, elapsed_ms=2000, max_gap_ms=110, over_50_ms=2, over_100_ms=1
    )
    slower["turns"][0]["receiver"] = {"cpu_s": 0.5, "elapsed_s": 2}
    checked = combine([stage, slower])["groups"][0]
    assert checked["receiver_cpu_pct"] == 25 and checked["receiver_cpu_samples"] == 1
    assert checked["stage"] == {
        "updates_s": 115.0,
        "frames": 345,
        "moving_mouth_turns": 2,
        "max_gap_ms": 110,
        "over_50_ms": 2,
        "over_100_ms": 1,
    }
    observed = combine([receiver])["groups"][0]
    assert observed["electron_ms_p50_p95_max"] == [1073, 1073, 1073]
    assert observed["playback_loss"] == 1
    assert "electron_ms_p50_p95_max" not in pair
    receiver["summary"]["playout"] = {"samples": 1, "interruptions": 1}
    receiver["summary"]["playout_windows"] = [
        {"stop": 1, "metrics": receiver["summary"]["playout"]}
    ]
    assert combine([receiver])["groups"][0]["playout_samples"] == 1
    slow["summary"]["first_chunks_ms"] = []
    with pytest.raises(ValueError, match="首包"):
        combine([slow])


def test_desktop_playback_uses_the_same_end_of_speech_and_rejects_clock_changes():
    from tools.apple_eval.desktop_playback import playback_measurement

    def capture(*, at=11050.0, drift=0.0001):
        return playback_measurement(
            {"time": at, "packetsLost": 2},
            offset_before=8.0,
            offset_after=8.0 + drift,
            speech_end=1.0,
            request=2.1,
        )

    measured = capture()
    assert abs(measured["electron_ms"] - 2050.0) < 0.2
    assert measured["playback_loss"] == 2
    for invalid in (None, 8700, 10000, float("nan")):
        with pytest.raises(RuntimeError, match="音频"):
            capture(at=invalid)
    with pytest.raises(RuntimeError, match="时钟"):
        capture(drift=0.2)


def test_playback_windows_cover_early_stalls_once_without_recounting_the_last_twelve():
    from tools.apple_eval.runtime_contention import playout_checkpoints
    from tools.apple_eval.runtime_summary import playout_metrics

    assert playout_checkpoints(8) == [8]
    assert playout_checkpoints(24) == [12, 24]
    assert playout_checkpoints(25) == [1, 13, 25]
    prefix = {"samples": 12, "interruptions": 1}
    tail = {"samples": 12, "interruptions": 0}
    run = {
        "turns": 24,
        "playout": tail,
        "playout_windows": [
            {"stop": 12, "metrics": prefix},
            {"stop": 24, "metrics": tail},
        ],
    }
    assert playout_metrics(run) == [prefix, tail]
    assert playout_metrics({"playout": tail}) == [tail]
    # 单轮不满足展示门槛，不能把参考值或后面的窗口重复算给它。
    run["playout_windows"][0]["metrics"] = None
    assert playout_metrics(run) == [tail]
    run["playout_windows"][1]["stop"] = 23
    with pytest.raises(ValueError, match="窗口"):
        playout_metrics(run)


def test_clock_calibration_uses_monotonic_bounds_and_keeps_a_slow_local_reply():
    from tools.apple_eval.desktop_playback import clock_bounds, playback_measurement

    # 主线程被抢占造成了一个慢通信样本。另两次交换仍可将偏移界定在毫秒以内。
    before, after = clock_bounds(
        [
            (1020.000, 20000, 1020.5),
            (1020.9998, 21000, 1021.0008),
            (1061.9996, 62000, 1062.0003),
        ]
    )
    assert before <= -1000 <= after and after - before < 0.001
    result = playback_measurement(
        {"time": 60200, "packetsLost": 0},
        offset_before=before,
        offset_after=after,
        speech_end=1024,
        request=1028,
    )
    assert abs(result["electron_ms"] - 36200) <= 0.5
    with pytest.raises(RuntimeError, match="时钟"):
        clock_bounds([(1001, 1000, 1001.0002), (1012, 10000, 1012.0003)])


@pytest.mark.asyncio
async def test_unreliable_desktop_time_does_not_erase_native_measurements(tmp_path):
    from tools.apple_eval.runtime_contention import record_trial

    receiver = Mock(measure=AsyncMock(side_effect=RuntimeError("clock unavailable")))
    row = {"trial": 0, "audio_ms": 38010.1}
    journal = tmp_path / "test.jsonl"
    with journal.open("x", encoding="utf-8") as output:
        with pytest.raises(RuntimeError, match="clock unavailable"):
            await record_trial(row, output, receiver, 1, 5)
        assert json.loads(journal.read_text()) == row
        assert "electron_ms" not in row


def test_measurement_keeps_only_asr_queue_timings_for_both_log_formats():
    from tools.apple_eval.runtime_contention import recognition_waits

    log = """
    ASR 开始 kind=partial turn_id=private byte_count=22528 queue_wait_ms=1.4
    ASR 完成 kind=partial turn_id=private duration_ms=96 text_length=1
    ASR 开始 kind=endpoint_eou turn_id=private byte_count=12500 queue_wait_ms=8.9
    其他任务 queue_wait_ms=1399
    跑一次final ASR任务 turn_id=private byte_count=9880 queue_wait_ms=75.6
    跑一次endpoint EOU任务 turn_id=private byte_count=9000 queue_wait_ms=46.2
    """
    assert recognition_waits(log) == {
        "partial": [1.4],
        "endpoint_eou": [8.9, 46.2],
        "final": [75.6],
    }


def test_stage_gaps_include_stalls_at_both_edges_and_keep_silent_mouth_visible():
    from tools.apple_eval.desktop_playback import stage_measurement

    data = {
        "ticks": [65, 81, 97, 113, 129, 145],
        "elapsed": 260,
        "lipFrames": 0,
        "canvas": [960, 960],
        "fromIdleLimit": True,
    }
    measured = stage_measurement(data)
    assert measured["frames"] == 6 and measured["lip_frames"] == 0
    assert measured["elapsed_ms"] == 260 and measured["canvas"] == [960, 960]
    assert measured["from_idle_limit"] is True
    assert measured["updates_s"] == 23.1
    assert measured["over_50_ms"] == 2
    assert measured["over_100_ms"] == 1
    assert measured["max_gap_ms"] == 115
    assert measured["interval_p95_ms"] == 16
    assert "ticks" not in measured
    for ticks in ([], [8], [18, 7], [4, 261], [0, float("nan")]):
        with pytest.raises(RuntimeError, match="模型"):
            stage_measurement({**data, "ticks": ticks})
    with pytest.raises(RuntimeError, match="模型"):
        stage_measurement({**data, "lipFrames": 7})


def test_receiver_cpu_accounts_for_app_and_helpers_only_if_the_same_ones_stayed():
    from tools.apple_eval.desktop_playback import receiver_cpu

    before = (30.5, {1: 12, 2: 30})
    after = (32.5, {1: 12.25, 2: 30.5})
    assert receiver_cpu(before, after) == {"cpu_s": 0.75, "elapsed_s": 2}
    assert receiver_cpu(before, (32.5, {1: 12.2, 3: 39})) is None
    assert receiver_cpu(before, (32.5, {1: 11, 2: 32})) is None
    assert receiver_cpu(before, before) is None
    assert receiver_cpu(None, after) is None
