"""在分派有副作用的语音工具之前向音频主进程确认输入已经稳定。"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from queue import Empty, Queue
from threading import Event, Lock
from typing import TYPE_CHECKING
from uuid import uuid4

from companion.realtime.assistant_events import (
    RuntimeEvent,
    VoiceActionDecisionCommand,
    VoiceActionResult,
)

if TYPE_CHECKING:
    from companion.llm.foreground_models import ForegroundToolCall

# 默认保护未知工具。终止正在运行的任务无需等待改口窗口，原有授权检查不变。
_IMMEDIATE = frozenset(
    {
        "weather_overview",
        "weather_forecast",
        "weather_air_quality",
        "weather_air_quality_forecast",
        "weather_alerts",
        "weather_sunrise_sunset",
        "lookup_current_fact",
        "analyze_deeply",
        "recall_task_memory",
        "load_recent_image_for_foreground",
        "cancel_activity",
    }
)
VOICE_ACTION_CHECK = "assistant.voice_action_check"
MEMORY_ACTION_CHECK = "assistant.personal_memory_check"


def requires_voice_release(calls: Sequence[ForegroundToolCall]) -> bool:
    """混合批次按整批判断，不能先执行其中的一笔写入。"""
    return any(call.name not in _IMMEDIATE for call in calls)


class VoiceActionBroker:
    """只阻塞本轮语音的工具准备。IPC 主循环和音频线程继续收发，迟到回执作废。"""

    def __init__(self, *, emit_event: Callable[[RuntimeEvent], None], timeout_seconds: float = 20.0):
        self._emit_event = emit_event
        self._timeout = timeout_seconds
        self._pending: dict[str, tuple[str, str, Queue[VoiceActionDecisionCommand]]] = {}
        self._lock = Lock()

    def apply_decision(self, command: VoiceActionDecisionCommand) -> None:
        with self._lock:
            pending = self._pending.get(command.check_id)
            if pending is None or pending[:2] != (command.request_id, command.generation_id):
                return
            self._pending.pop(command.check_id)
            pending[2].put_nowait(command)

    def authorize(self, *, request_id: str, generation_id: str, cancellation_event: Event | None) -> str:
        result, _ = self._check(VOICE_ACTION_CHECK, request_id, generation_id, cancellation_event)
        return result

    def memory_reply(self, *, request_id: str, generation_id: str, cancellation_event: Event | None) -> str:
        result, text = self._check(MEMORY_ACTION_CHECK, request_id, generation_id, cancellation_event)
        if result == "allow" and text:
            return text
        if result == "superseded":
            return ""
        if result == "stopped":
            return "好，这次没有修改长期记忆。"
        return "没能确认记忆是否更新，请在控制台查看。"

    def _check(
        self, kind: str, request_id: str, generation_id: str, cancellation_event: Event | None
    ) -> tuple[VoiceActionResult, str]:
        deadline = time.monotonic() + self._timeout
        cancelled = cancellation_event if cancellation_event is not None else Event()
        while not cancelled.is_set():
            if time.monotonic() >= deadline:
                return "unavailable", ""
            check_id = uuid4().hex
            reply: Queue[VoiceActionDecisionCommand] = Queue()
            with self._lock:
                self._pending[check_id] = (request_id, generation_id, reply)
            try:
                self._emit_event(
                    RuntimeEvent(
                        type=kind,
                        source="assistant_runtime",
                        payload={
                            "request_id": request_id,
                            "generation_id": generation_id,
                            "check_id": check_id,
                        },
                        produced_at=time.monotonic(),
                    )
                )
                # 只在主进程明确回报输入仍在变化时重查。丢失回执不能猜测操作已获准。
                reply_deadline = min(deadline, time.monotonic() + 2.0)
                while not cancelled.is_set():
                    left = reply_deadline - time.monotonic()
                    if left <= 0:
                        return "unavailable", ""
                    try:
                        decision = reply.get(timeout=min(left, 0.05))
                        break
                    except Empty:
                        continue
                else:
                    return "superseded", ""
            finally:
                with self._lock:
                    self._pending.pop(check_id, None)
            if decision.result != "wait":
                return (decision.result, decision.local_reply) if not cancelled.is_set() else ("superseded", "")
            cancelled.wait(min(0.8, max(0.05, decision.retry_after)))
        return "superseded", ""
