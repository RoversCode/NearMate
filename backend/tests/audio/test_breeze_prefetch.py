"""模拟在线首 token 的等待窗口，不加载真实引擎或发送网络请求。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Event, RLock, current_thread
from types import SimpleNamespace

import pytest
from companion.audio.providers import tts_provider
from companion.audio.streamvox_models import BREEZE_REALTIME
from companion.realtime.assistant_events import AssistantRequest
from companion.realtime.assistant_output_lanes import AssistantOutputLanes

from backend.tests.core.test_assistant_tts_normalization_integration import (
    NumericAgent,
    RecordingTtsProvider,
)


@pytest.fixture
def voice(monkeypatch):
    monkeypatch.setattr(tts_provider.sys, "platform", "darwin")
    with ThreadPoolExecutor(max_workers=1) as pool:
        rt = SimpleNamespace(
            _apple_worker=SimpleNamespace(executor=pool),
            _text_encoder=SimpleNamespace(layers=list(range(26))),
            _backbone_stage=SimpleNamespace(model=SimpleNamespace(layers=list(range(26, 54)))),
        )
        provider = object.__new__(tts_provider.StreamVoxTtsProvider)
        provider.config = SimpleNamespace(model=BREEZE_REALTIME)
        provider._engine = SimpleNamespace(runtime=rt)
        provider._engine_lock = RLock()
        provider._next_hint_at = 0.0
        provider._hint_stop = None
        yield provider, pool


def test_fast_answer_skips_all_speculative_work_and_cannot_queue_hint_twice(voice, monkeypatch):
    from companion.audio.apple import breeze_prefetch

    provider, pool = voice
    seen = []
    monkeypatch.setattr(breeze_prefetch, "_read_batch", lambda a: seen.append(a))
    stop = provider.anticipate_reply(lambda: False)
    assert stop is not None
    assert provider.anticipate_reply(lambda: False) is None
    stop.set()
    pool.submit(lambda: None).result(1)
    assert not seen


def test_prefetch_is_cancelled_between_small_batches_on_existing_worker(voice, monkeypatch):
    from companion.audio.apple import breeze_prefetch

    provider, pool = voice
    first, resume = Event(), Event()
    seen, threads = [], []

    def read(layers):
        seen.extend(layers)
        threads.append(current_thread())
        first.set()
        resume.wait(2)

    monkeypatch.setattr(breeze_prefetch, "_read_batch", read)
    try:
        stop = provider.anticipate_reply(lambda: False)
        assert first.wait(1)
        stop.set()
    finally:
        resume.set()
    assert pool.submit(current_thread).result(1) is threads[0]
    assert 0 < len(seen) <= 4 and seen == list(range(len(seen))) and len(threads) == 1


def test_optional_hint_is_skipped_for_unavailable_busy_or_changed_engines(voice):
    provider, pool = voice
    assert provider.anticipate_reply(lambda: True) is None
    ready, release = Event(), Event()

    def occupy():
        with provider._engine_lock:
            ready.set()
            release.wait(2)

    task = pool.submit(occupy)
    try:
        assert ready.wait(1)
        assert provider.anticipate_reply(lambda: False) is None
        assert not task.done()
    finally:
        release.set()
    task.result(1)
    provider.config.model = "voxcpm2-gguf"
    assert provider.anticipate_reply(lambda: False) is None
    provider.config.model = BREEZE_REALTIME
    provider._engine.runtime = object()
    assert provider.anticipate_reply(lambda: False) is None


@pytest.mark.parametrize("source", ["final_asr", "system_notice", "text_input"])
def test_only_accepted_voice_requests_prepare_and_release_on_first_event(source):
    stop = Event()
    states = []
    provider = RecordingTtsProvider(BREEZE_REALTIME)
    provider.anticipate_reply = lambda cancelled: states.append(("start", cancelled())) or stop

    class Agent(NumericAgent):
        def stream_user_text(self, text, **kwargs):
            for part in super().stream_user_text(text, **kwargs):
                states.append(("chunk", stop.is_set()))
                yield part

    runner = AssistantOutputLanes(agent=Agent(), tts_provider=provider, now=lambda: 1.0)
    request = AssistantRequest(
        request_id="synthetic",
        source_session_id="s",
        interaction_session_id="i",
        character_card=None,
        user_call_name="用户",
        user_self_intro="",
        user_extra_notes="",
        user_text="介绍一下",
        source=source,
        source_turn_id="test" if source == "final_asr" else None,
        requested_at=1.0,
    )
    runner._supervisor.start_generation(request)
    runner._run_llm_generation(runner._request_queue.get_nowait().context)
    if source == "final_asr":
        assert states[:3] == [("start", False), ("chunk", False), ("chunk", True)] and stop.is_set()
    else:
        assert all(name == "chunk" and not ready for name, ready in states)
