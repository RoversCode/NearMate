"""在主进程冻结回忆，把用户明确发出的记忆指令留在本机。"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from time import monotonic

from companion.character_cards.models import CharacterCardStoreError
from companion.personal_memory.policy import eligible_text, local_intent
from companion.personal_memory.recall import impersonal, inherits
from companion.personal_memory.service import (
    MemoryInputError,
    MemoryUnavailable,
    PersonalMemory,
)
from companion.realtime.assistant_events import AssistantRequest


def _ordinary(request: AssistantRequest) -> bool:
    return (
        request.source in {"text_input", "final_asr"}
        and request.history_policy == "stable_dialogue"
        and not request.direct_output_text
        and not request.foreground_context.get("speech_resume")
        and not request.foreground_context.get("speech_resume_only")
        and not request.foreground_context.get("short_reply_only")
    )


def _card(request: AssistantRequest) -> str:
    return getattr(getattr(request.character_card, "meta", None), "card_id", "")


def _has_materials(request: AssistantRequest) -> bool:
    context = request.foreground_context
    # The real preparer allocates an ID, an empty summary, and a visual wrapper even
    # for ordinary text/ASR. The wrapper's limitations can merely report no screenshot.
    if context.get("has_base_material_inputs") or context.get("has_material_inputs"):
        return True
    active = context.get("active_turn_material_context")
    if active is not None and (
        not isinstance(active, dict) or active.get("attachments") != [] or active.get("preflight_failures")
    ):
        return True
    if request.turn_material_context_id and (
        not active or active.get("context_id") != request.turn_material_context_id
    ):
        return True
    summary = context.get("turn_material_summary")
    if summary is not None and (
        not isinstance(summary, dict)
        or summary.get("attachment_count") != 0
        or summary.get("items")
        or summary.get("shown_count")
        or summary.get("omitted_count")
    ):
        return True
    visual = request.frozen_visual_input
    if visual is None:
        return False
    if getattr(visual, "image_materials", True) or any(
        getattr(image, "source", "") != "desktop" for image in getattr(visual, "images", ())
    ):
        return True
    # Desktop may attach a passive screenshot on every utterance. Only independent user
    # words qualify, never the screen, the title, assistant interpretation or a reference to it.
    return bool(
        visual.images
        and re.search(
            r"屏幕|截图|屏上|屏里|这张图|这个窗口|当前窗口|这页|这行|这个界面|这里显示|画面|图里|图上|"
            r"电脑上|这个页面|当前页面|桌面|screenshot|on (?:the|my) screen",
            request.user_text,
            re.IGNORECASE,
        )
    )


_UNAVAILABLE = (MemoryUnavailable, MemoryInputError, OSError, CharacterCardStoreError)


class MemoryConversation:
    """只让已确认的相关条目进入普通用户轮，建议只接收已入队的用户正文。"""

    def __init__(self, memory: PersonalMemory, active_card_id: Callable[[], str]):
        self.memory = memory
        self._active_card_id = active_card_id
        # 只有所属媒体会话的 Bridge 消费线程执行，短期保存幂等回执。
        self._receipts: dict[str, str] = {}
        self._linked = ""
        self._topic: tuple[str, str, str, float, str] | None = None

    def prepare(self, request: AssistantRequest) -> AssistantRequest:
        if not _ordinary(request):
            return request
        context = request.foreground_context
        changes = self.memory.reminder_changes
        decision_id = changes.bind_choice(request.user_text) if changes else ""
        if decision_id and not _has_materials(request):
            return replace(
                request,
                foreground_context={
                    **context,
                    "personal_memory_command": True,
                    "reminder_adjustment_id": decision_id,
                },
            )
        if local_intent(request.user_text):
            return replace(request, foreground_context={**context, "personal_memory_command": True})
        try:
            self._linked = ""
            query = request.user_text
            topic = self._topic
            if (
                topic
                and topic[0] == _card(request)
                and topic[1] == request.interaction_session_id
                and monotonic() - topic[3] < 180
                and topic[4] == self.memory.topic_session
                and inherits(query)
                and not _has_materials(request)
                and self.memory.can_inherit(_card(request), query, topic[2])
            ):
                self._linked = request.request_id
                query = topic[2] + "\n" + query
            recalled = self.memory.recall(_card(request), query, source=request.source)
        except _UNAVAILABLE:
            return request
        if not recalled:
            return request
        return replace(request, foreground_context={**context, "personal_memories": recalled})

    def register(self, request: AssistantRequest) -> None:
        if not _ordinary(request):
            return
        if _has_materials(request) or request.foreground_context.get("personal_memory_command"):
            self._topic = None
            if self.memory.reminder_changes:
                self.memory.reminder_changes.end_context()
            return
        try:
            user = request.user_text
            self.memory.record(
                _card(request),
                request.interaction_session_id or request.source_session_id,
                request.request_id,
                request.user_text,
                allow_answer=not bool(getattr(request.frozen_visual_input, "images", ())),
                allow_reminder_change=not request.foreground_context.get("revises_pending_voice", False),
            )
            if not eligible_text(user) or impersonal(user):
                self._topic = None
            elif self._linked != request.request_id or not self._topic:
                self._topic = (
                    _card(request),
                    request.interaction_session_id,
                    user[:180],
                    monotonic(),
                    self.memory.topic_session,
                )
        except _UNAVAILABLE:
            # 可选的记忆功能不可用时普通对话仍需完成。
            return

    def execute(self, request: AssistantRequest) -> str:
        if request.request_id in self._receipts:
            return self._receipts[request.request_id]
        if not _ordinary(request) or not request.foreground_context.get("personal_memory_command"):
            return "这次没有修改长期记忆。"
        try:
            card = _card(request)
            if not card or self._active_card_id() != card:
                return "角色已变化，这次没有修改长期记忆。"
            if _has_materials(request):
                return "请单独发送一条记忆指令，这次没有保存附件或文字。"
            adjustment_id = request.foreground_context.get("reminder_adjustment_id")
            if adjustment_id and self.memory.reminder_changes:
                reply = self.memory.reminder_changes.decide(adjustment_id, request.user_text)
            else:
                reply = self.memory.execute(card, request.user_text)
        except _UNAVAILABLE:
            return "本地记忆暂时不可用，这次没有修改。"
        if len(self._receipts) >= 128:
            self._receipts.pop(next(iter(self._receipts)))
        self._receipts[request.request_id] = reply
        return reply
