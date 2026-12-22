"""在主进程冻结回忆，把用户明确发出的记忆指令留在本机。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from companion.character_cards.models import CharacterCardStoreError
from companion.personal_memory.policy import command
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
    return bool(context.get("has_base_material_inputs") or context.get("has_material_inputs"))


_UNAVAILABLE = (MemoryUnavailable, MemoryInputError, OSError, CharacterCardStoreError)


class MemoryConversation:
    """只让已确认的相关条目进入普通用户轮，建议只接收已入队的用户正文。"""

    def __init__(self, memory: PersonalMemory, active_card_id: Callable[[], str]):
        self.memory = memory
        self._active_card_id = active_card_id
        # 只有所属媒体会话的 Bridge 消费线程执行，短期保存幂等回执。
        self._receipts: dict[str, str] = {}

    def prepare(self, request: AssistantRequest) -> AssistantRequest:
        if not _ordinary(request):
            return request
        context = request.foreground_context
        if command(request.user_text):
            return replace(request, foreground_context={**context, "personal_memory_command": True})
        try:
            recalled = self.memory.recall(_card(request), request.user_text)
        except _UNAVAILABLE:
            return request
        if not recalled:
            return request
        return replace(request, foreground_context={**context, "personal_memories": recalled})

    def register(self, request: AssistantRequest) -> None:
        if (
            not _ordinary(request)
            or _has_materials(request)
            or request.foreground_context.get("personal_memory_command")
        ):
            return
        try:
            self.memory.suggest(_card(request), request.user_text)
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
            reply = self.memory.execute(card, request.user_text)
        except _UNAVAILABLE:
            return "本地记忆暂时不可用，这次没有修改。"
        if len(self._receipts) >= 128:
            self._receipts.pop(next(iter(self._receipts)))
        self._receipts[request.request_id] = reply
        return reply
