"""Playback timing adaptation never retains speech or makes cross-role predictions."""

from companion.audio.apple.pace import Pace, spoken_budget


def test_duration_estimates_do_not_count_gestures_or_speaker_tokens():
    text = "我收到那封信了。"
    assert spoken_budget("[whisper]" + text) == spoken_budget(text)
    assert spoken_budget("<|speaker:2|>[laughter]" + text) == spoken_budget(text)
    assert spoken_budget("我收到，那封，信了。") > spoken_budget(text)
    assert spoken_budget("A-105 要在 18:20 发车。") > spoken_budget("A 要在晚上发车。")
    assert 1200 < spoken_budget("Let's open the window.") < 3000


def test_pace_adapts_after_successful_turns_and_bounds_history():
    estimate = spoken_budget("请听一下这段录音。")
    cold = Pace()
    fast = slow = cold
    for _ in range(13):
        fast = fast.observe(estimate, estimate * 0.8)
        slow = slow.observe(estimate, estimate * 1.25)
    assert fast.budget(estimate) < cold.budget(estimate) < slow.budget(estimate)
    assert len(slow.ratios) == 9 and cold.ratios == ()
    assert slow.observe(estimate, 12) is slow
    assert slow.observe(estimate, estimate * 5) is slow
    assert slow.observe(660, 1800) is slow
    assert slow.budget(999999) <= 120000


def test_playback_credit_requires_sufficient_audio_for_slow_native_packets():
    from companion.audio.providers.tts_provider import _MacPlaybackStart

    kw = dict(
        text_length=30,
        startup_ms=161.0,
        first_ms=46.0,
        initial_rtf=2.1,
        previous_rtf=2.0,
        estimated_ms=7000.0,
        previous_deficit_ms=3300.0,
    )
    policy = _MacPlaybackStart(model="s2-pro-4b-gguf", **kw)
    assert policy.needs_buffer()
    assert policy.must_hold(120.0)
    assert not policy.must_hold(8500.0)
    assert not _MacPlaybackStart(model="moss-tts-nano-onnx", **kw).must_hold(500.0)


def test_breeze_can_start_earlier_only_after_three_steady_packets():
    from dataclasses import replace
    from companion.audio.providers.tts_provider import _MacPlaybackStart

    policy = _MacPlaybackStart(
        model="breeze-tts-2-gguf",
        text_length=18,
        first_ms=80.0,
        initial_rtf=0.93,
        previous_rtf=0.97,
        startup_ms=122.0,
        previous_deficit_ms=0.0,
        estimated_ms=4850.0,
    )
    assert policy.needs_buffer()
    assert not policy.ready(2, 75.0, 160.0, 80.0, peak_interval=0.94)
    assert policy.ready(3, 153.0, 240.0, 80.0, peak_interval=0.962)
    # The same cumulative arrival times can conceal one slow interval.
    assert not policy.ready(3, 153.0, 240.0, 80.0, peak_interval=1.09)
    assert not policy.ready(3, 153.0, 240.0, 80.0)
    for slow in (
        replace(policy, estimated_ms=17000.0),
        replace(policy, previous_rtf=1.1),
        replace(policy, previous_deficit_ms=45.0),
        replace(policy, previous_deficit_ms=None),
        replace(policy, initial_rtf=1.04),
        replace(policy, previous_rtf=0.0),
    ):
        assert not slow.ready(3, 153.0, 240.0, 80.0, peak_interval=0.962)


def test_recent_pacing_requires_successive_complete_turns_and_expires():
    current = Pace().observe(2000, 2300)
    assert not current.steady
    one = current.record_delivery(0.97, 2.0)
    assert not one.steady
    two = one.record_delivery(0.98, 1.0)
    assert two.steady
    assert two.after_pause(7.0).steady
    assert not two.after_pause(20.0).steady
    assert two.after_pause(20.0).ratios == current.ratios
    for rtf, late in [(1.1, 0.0), (0.90, 86.0), (0.0, None), (0.80, None)]:
        assert not two.record_delivery(rtf, late).steady
    spike = two.record_delivery(1.3, 122.0)
    for _ in range(2):
        spike = spike.record_delivery(0.97, 2.0)
        assert not spike.steady
    assert spike.record_delivery(0.96, 0.0).steady


def test_breeze_near_realtime_reserve_needs_current_and_prior_consistency():
    from dataclasses import replace
    from companion.audio.providers.tts_provider import _MacPlaybackStart

    p = _MacPlaybackStart(
        model="breeze-tts-2-gguf",
        text_length=15,
        first_ms=80,
        initial_rtf=0.95,
        previous_rtf=0.98,
        previous_deficit_ms=3.0,
        startup_ms=121.0,
        estimated_ms=5100.0,
        stable_history=True,
    )
    # Two fresh intervals and three buffered frames.
    assert p.ready(3, 157.0, 240.0, 80.0, peak_interval=0.99)
    assert not p.ready(2, 78.0, 160.0, 80.0, peak_interval=0.98)
    for opt in [
        dict(stable_history=False),
        dict(initial_rtf=1.25),
        dict(estimated_ms=13500.0),
        dict(startup_ms=600.0),
        dict(previous_deficit_ms=28.0),
    ]:
        assert not replace(p, **opt).ready(3, 157.0, 240.0, 80.0, peak_interval=0.99)
    assert not p.ready(3, 157.0, 240.0, 80.0, peak_interval=1.1)
    assert not p.ready(3, 165.0, 240.0, 80.0, peak_interval=1.04)


def test_irregular_readings_allow_more_time_without_changing_the_text():
    from companion.audio.apple.pace import pause_allowance

    plain = pause_allowance("我会记得的。", 2400.0)
    assert 0 < plain < pause_allowance("我会，记得。等一等！", 2400.0)
    assert plain < pause_allowance("文件编号 A-150。", 2400.0)
    assert plain < pause_allowance("请检查 USB 端口。", 2400.0)
    assert pause_allowance("[whisper]我会记得的。", 2400.0) == plain
    assert pause_allowance("我说，" * 100, 999999.0) < 3300.0
    assert pause_allowance("", 0.0) == 0.0


def test_reserve_applies_only_when_current_or_recent_generation_is_slow():
    from dataclasses import replace
    from companion.audio.providers.tts_provider import _MacPlaybackStart

    p = _MacPlaybackStart(
        model="s2-pro-4b-gguf",
        text_length=17,
        first_ms=46.0,
        initial_rtf=2.0,
        previous_rtf=1.80,
        startup_ms=130.0,
        estimated_ms=5200.0,
    )
    protected = replace(p, pause_allowance_ms=1160.0)
    assert p.ready(18, 5508.0, 2800.0, 184.0)
    assert not protected.ready(18, 5508.0, 2800.0, 184.0)
    assert protected.ready(24, 7308.0, 3700.0, 184.0)
    cold = replace(p, previous_rtf=0.7)
    assert cold.ready(4, 210.0, 330.0, 184.0) == replace(cold, pause_allowance_ms=1100.0).ready(
        4, 210.0, 330.0, 184.0
    )


def test_breeze_keeps_room_for_switching_languages_numbers_and_spelled_names():
    from companion.audio.apple.pace import pause_allowance

    def reserve(text, predicted, model=True):
        return pause_allowance(text, 4100.0, expressive=model, predicted_ms=predicted)

    phrase = "刚才还在下雨，怎么一下子就放晴了？"
    # An estimated duration based on preceding short English utterances can
    # understate the first utterance after switching to Mandarin.
    short = reserve(phrase, 3400)
    slow = reserve(phrase, 4800)
    assert slow < short <= slow + 480
    assert reserve("[tone]" + phrase, 3400) == short
    assert reserve("Will you be home?", 3400) == reserve("Will you be home?", 4800)
    assert reserve("明天一起去。", 3400, False) == reserve("明天一起去。", 4800, False)
    assert reserve("在 macOS 打开 StreamVox。", 4500) > reserve("在家里打开电脑。", 4500)
    assert reserve("时间是 09:45。", 4500) > reserve("时间是上午。", 4500)
    assert reserve("请念出 " + "9" * 100, 4500) < 5000


def test_breeze_limits_keep_a_slow_english_sentence_out_of_fast_speech_history():
    pace = Pace()
    for _ in range(4):
        pace = pace.observe(3500, 1850).record_delivery(1.42, 500)
    fast = pace.budget(3500)
    assert fast < 2600
    en = pace.breeze_limits("Could you close the window?", 3500)
    assert en[0] > 3500 and en[1] is None
    assert pace.breeze_limits("[whisper]Could you close the window?", 3500) == en
    assert pace.breeze_limits("Hold on, is it Friday?", 3500)[0] > en[0]
    assert pace.breeze_limits("走到路口，向左转。", 3500)[0] > 3500
    slow = pace.observe(3500, 5000)
    assert slow.breeze_limits("再试一下 SDK。", 3500)[0] >= 5000
    assert pace.breeze_limits("新的一天。", 0) == (0.0, None)
    assert pace.breeze_limits("第一章。", 14000)[1] is not None
    assert pace.after_pause(20).breeze_limits("第一章。", 14000)[1] is None
    assert slow.breeze_limits("第一章。", 14000)[1] is None


def test_breeze_slow_reserve_only_reduces_after_a_stable_run_and_cannot_shorten_s2():
    from dataclasses import replace
    from companion.audio.providers.tts_provider import _MacPlaybackStart

    p = _MacPlaybackStart(
        model="breeze-tts-2-gguf",
        text_length=60,
        first_ms=80,
        initial_rtf=1.4,
        previous_rtf=1.42,
        startup_ms=200,
        estimated_ms=20_000,
        pause_allowance_ms=4_000,
    )

    def ready(plan, peak=1.5):
        return plan.ready(86, 1.4 * (6880 - 80), 6880, 80, peak_interval=peak)

    assert not ready(p)
    smaller = replace(p, breeze_limits=(0.0, 20_500.0))
    assert ready(smaller)
    assert not ready(smaller, 1.95)
    assert not ready(smaller, None)
    assert not ready(replace(smaller, previous_rtf=1.95))
    assert not ready(replace(smaller, model="s2-pro-4b-gguf", first_ms=46.4))
    short = replace(p, estimated_ms=2500, pause_allowance_ms=500)
    assert short.ready(15, 1568, 1200, 80, peak_interval=1.5)
    protected = replace(short, breeze_limits=(4200.0, None))
    assert not protected.ready(15, 1568, 1200, 80, peak_interval=1.5)
    assert protected.ready(15, 810, 1200, 80, peak_interval=0.81)
