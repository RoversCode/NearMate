"""只在当前媒体会话内保留一次被打断的普通回答，不保存音频。"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from threading import Lock

from companion.realtime.assistant_events import (
    AssistantRequest,
    CancelCurrentGenerationCommand,
    RuntimeEvent,
)

_MAX_TEXT = 16384
_KEEP_SECONDS = 600.0
# 发布端看不到扬声器时钟。把末尾约四分之一秒留作接收端缓冲，宁可重复半句。
_PLAYOUT_MARGIN = 0.25
_LISTENING_VARIANTS = str.maketrans("聽錄頻語試質這聲願請給嗎", "听录频语试质这声愿请给吗")
_LISTENING_CONTEXT = re.compile(
    r"录音|音频|语音消息|试听|音效|配音|音质|伴奏|这段声音|这首歌|"
    r"(?:要|愿意|可以|请你?|先|想|试着|来)听(?:听|一听|一遍|一段|吗|么)|"
    r"听一下|听听看|给你听|听不听|audio clip|recording|listen to",
    re.IGNORECASE,
)
_RESUME = re.compile(
    r"(?:请|麻烦)?你?(?:(?:刚才|刚刚)(?:讲到哪了|没[说讲]完))?"
    r"(?:从刚才(?:停下?|中断|被?打断)的地方)?"
    r"(?:接着|继续)(?:刚才|刚刚|之前)?(?:继续)?"
    r"(?:[说讲念读]|往下[说讲]|那一?句话?|的话[说讲]|没[说讲]完的(?:内容|话|说|讲)?)?(?:下去|吧|啊|呀)?"
    r"|(?:请你?)?把刚才没[说讲]完的[说讲]完"
    r"|(?:please)?(?:continue(?:speaking|talking)?|goon|keepspeaking|keeptalking|resumespeaking)(?:please)?"
)


def _words(text: str) -> str:
    return re.sub(r"[\s,，。.!！?？、~…]+", "", unicodedata.normalize("NFKC", text).casefold())


def is_resume_phrase(text: str) -> bool:
    return bool(_RESUME.fullmatch(_words(text)))


def _scope(request: AssistantRequest) -> tuple[str, str]:
    meta = getattr(request.character_card, "meta", None)
    return request.interaction_session_id, getattr(meta, "card_id", "")


@dataclass
class _Speech:
    scope: tuple[str, str]
    topic: str
    generation: str = ""
    text: str = ""
    body_start: int = 0
    complete: bool = False
    starts: list[tuple[float, int]] = field(default_factory=list)
    has_playable_media: bool = False


@dataclass(frozen=True)
class _Paused:
    origin: str
    scope: tuple[str, str]
    topic: str
    heard: str
    remaining: str
    complete: bool
    expires: float


class SpeechResumeBuffer:
    """连接控制、音频和提交线程。文本生成完成不能证明用户已经听完。"""

    def __init__(self, *, now: Callable[[], float] = time.monotonic):
        self._now = now
        self._lock = Lock()
        self._speech: dict[str, _Speech] = {}
        self._paused: _Paused | None = None

    def _available(self) -> _Paused | None:
        if self._paused is not None and self._now() >= self._paused.expires:
            self._paused = None
        return self._paused

    def can_resume(self) -> bool:
        with self._lock:
            return self._available() is not None

    def prepare(self, request: AssistantRequest) -> AssistantRequest:
        """显式要求续说时冻结剩余原文。只有提交成功才消耗这次机会。"""
        if request.source not in {"text_input", "final_asr"} or request.direct_output_text:
            return request
        context = request.foreground_context
        resume_only = context.get("speech_resume_only") is True
        if not resume_only and (
            not is_resume_phrase(request.user_text)
            or context.get("has_base_material_inputs")
            or context.get("has_material_inputs")
        ):
            return request
        with self._lock:
            paused = self._available()
            if paused is None or paused.scope != _scope(request):
                if not resume_only and _words(request.user_text) in {"继续", "continue", "接着", "goon"}:
                    return request
                return replace(request, direct_output_text="我这边没有可以接着说的内容了。")
            # 生成完毕时固定使用原文。流式回答未结束时，只准开一轮无工具的文字续写。
            resume = {"origin": paused.origin, "topic": paused.topic}
            if not paused.complete:
                resume.update(heard=paused.heard, remaining=paused.remaining)
            return replace(
                request,
                foreground_context={**context, "speech_resume": resume},
                direct_output_text=paused.remaining if paused.complete else None,
            )

    def register(self, request: AssistantRequest) -> None:
        if request.source not in {"text_input", "final_asr"}:
            return
        scope = _scope(request)
        resume = request.foreground_context.get("speech_resume")
        with self._lock:
            if self._paused and (
                self._paused.scope != scope or (resume and resume["origin"] == self._paused.origin)
            ):
                self._paused = None
            if not all(scope) or request.history_policy != "stable_dialogue":
                return
            if (request.direct_output_text and not resume) or request.foreground_context.get(
                "personal_memory_command"
            ):
                return
            while len(self._speech) >= 4:
                self._speech.pop(next(iter(self._speech)))
            topic = resume["topic"] if resume else request.user_text
            context = request.foreground_context
            material = context.get("active_turn_material_context")
            files = material.get("attachments") if isinstance(material, dict) else None
            if isinstance(files, list):
                playable = any(
                    isinstance(f, dict) and f.get("media_class") in ("audio", "video") for f in files
                )
            else:
                # 只有材料存在标记、无法判断类型时，保留可能的听取请求。
                playable = bool(context.get("has_base_material_inputs") or context.get("has_material_inputs"))
            self._speech[request.request_id] = _Speech(scope, topic[:512], has_playable_media=playable)

    def expects_listening(self, identity: tuple[str, str | None]) -> bool:
        """只读当前回复的原问题和附近文字。不跨轮检索，也不消费续说位置。"""
        request_id, generation = identity
        with self._lock:
            item = self._speech.get(request_id)
            if item is None or (generation and item.generation and generation != item.generation):
                return False
            if item.has_playable_media:
                return True
            # 生成和下行都可能领先于扬声器。用已到播放时间的句段，不提前采信排队的邀请。
            now = self._now()
            position, end = 0, len(item.text)
            for start, offset in reversed(item.starts):
                if start + _PLAYOUT_MARGIN <= now:
                    position = offset
                    break
                end = offset
            nearby = item.text[max(0, position - 120) : min(end, position + 160)]
            topic = item.topic
        return any(_LISTENING_CONTEXT.search(s.translate(_LISTENING_VARIANTS)) for s in (topic, nearby))

    def _matching(self, event: RuntimeEvent) -> _Speech | None:
        generation = event.payload.get("generation_id")
        item = self._speech.get(event.payload.get("request_id"))
        if item is None or not generation or event.retired_runtime_event:
            return None
        if item.generation and item.generation != generation:
            return None
        item.generation = generation
        return item

    def observe(self, event: RuntimeEvent) -> None:
        if event.type not in {"assistant.text_chunk", "assistant.text_segment_final", "assistant.text_final"}:
            return
        with self._lock:
            item = self._matching(event)
            if item is None or item.complete:
                return
            if event.type == "assistant.text_chunk":
                piece = event.payload.get("text")
                if isinstance(piece, str):
                    if len(item.text) + len(piece) > _MAX_TEXT:
                        self._speech.pop(event.payload["request_id"])
                        return
                    item.text += piece
                    if event.payload.get("tts_delivery") == "immediate":
                        item.body_start = len(item.text)
            elif event.type == "assistant.text_segment_final":
                # 过渡话与接单确认不属于工具完成后的正文。
                item.body_start = len(item.text)
            else:
                item.complete = True

    def publishing(self, event: RuntimeEvent, *, starts_at: float) -> None:
        offset = event.payload.get("speech_offset")
        if type(offset) is not int or offset < 0:
            return
        with self._lock:
            item = self._matching(event)
            if item is None or offset >= len(item.text):
                return
            if not item.starts or item.starts[-1][1] < offset:
                item.starts.append((starts_at, offset))

    def interrupt(self, command: CancelCurrentGenerationCommand) -> None:
        if command.reason not in {"barge_in", "followup_toggle"} or not command.request_id:
            return
        with self._lock:
            item = self._speech.get(command.request_id)
            if item is None or (command.generation_id and command.generation_id != item.generation):
                return
            self._speech.pop(command.request_id)
            if not item.starts:
                return
            offset = item.body_start
            for start, position in item.starts:
                if start + _PLAYOUT_MARGIN <= command.issued_at:
                    offset = max(offset, position)
            remaining = item.text[offset:].strip()
            if remaining:
                self._paused = _Paused(
                    command.request_id,
                    item.scope,
                    item.topic,
                    item.text[item.body_start : offset][-640:],
                    remaining,
                    item.complete,
                    self._now() + _KEEP_SECONDS,
                )

    def finished(self, request_id: str) -> None:
        with self._lock:
            self._speech.pop(request_id, None)
