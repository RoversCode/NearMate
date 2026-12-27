"""持久化的单位是一张角色卡。建议、忽略记录和界面版本号仅在当前进程有效。"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from threading import RLock
from uuid import uuid4

from companion.personal_memory.care import eligible_event, invitation
from companion.personal_memory.dates import explicit_day
from companion.personal_memory.extraction import Batch, Proposal, Turn
from companion.personal_memory.learning import MemoryLearner, Timing
from companion.personal_memory.policy import (
    MemoryInputError,
    always_relevant,
    conflict_matcher,
    conflicts,
    eligible_text,
    ends_frame,
    extract_preference,
    frame_length,
    key,
    local_intent,
    no_ask,
    other_frame,
    reassigned,
    revises,
    validate_text,
)
from companion.personal_memory.recall import RecallIndex
from companion.personal_memory.records import (
    Details,
    MemoryUnavailable,
    Prior,
    RoleStore,
    Source,
    entry_dependents,
)
from companion.personal_memory.records import Document as _Document
from companion.personal_memory.records import Entry as _Entry
from companion.personal_memory.reminder_changes import Matcher, ReminderChanges
from companion.personal_memory.semantic import SemanticRecall
from companion.timed_reminders.service import TimedReminderService

_MAX_SUGGESTIONS = 6
_DEFAULT_TIMING = Timing()


class MemoryConflict(RuntimeError):
    """角色已切换或列表已更新，拒绝使用旧页面的决定。"""


def _id() -> str:
    return uuid4().hex


@dataclass(frozen=True)
class _Suggestion:
    id: str
    text: str
    created_at: str
    proposal: Proposal | None = None
    evidence_ids: tuple[str, ...] = ()
    session: str = ""


@dataclass
class _State:
    document: _Document
    revision: str = field(default_factory=_id)
    index_key: RecallIndex | None = None
    muted: set[str] = field(default_factory=set)
    quiet: bool = False
    suggestions: list[_Suggestion] = field(default_factory=list)
    dismissed_evidence: list[frozenset[str]] = field(default_factory=list)
    dismissed: list[str] = field(default_factory=list)

    def set_pending(self, rows: list[_Suggestion]) -> None:
        self.suggestions = rows[:_MAX_SUGGESTIONS]
        self.muted = {
            entry.id for s in self.suggestions if s.evidence_ids and (entry := self.replaced_by(s))
        }
        self.revision = _id()

    def replaced_by(self, suggestion: _Suggestion) -> _Entry | None:
        if suggestion.proposal and suggestion.proposal.target:
            return next((e for e in self.document.entries if e.id == suggestion.proposal.target), None)
        return self.opposite_entry(suggestion.text)

    def opposite_entry(self, text: str) -> _Entry | None:
        match = conflict_matcher(text)
        return next((e for e in self.document.entries if match(key(e.text))), None) if match else None


def _implicit(value: str) -> Details:
    return Details(kind="interaction", global_scope=True) if always_relevant(value) else Details()


class PersonalMemory:
    """主进程的唯一写入方，提交前再次核对用户看到的角色、版本和建议编号。"""

    def __init__(
        self,
        root: Path,
        *,
        extractor: Callable[[Batch], str] | None = None,
        active_card: Callable[[], str] | None = None,
        now: Callable[[], datetime] | None = None,
        timing: Timing = _DEFAULT_TIMING,
        reminders: TimedReminderService | None = None,
        match_reminder: Matcher | None = None,
    ):
        self.root = Path(root)
        self._store = RoleStore(self.root)
        self._lock = RLock()
        self._states: dict[str, _State] = {}
        self._semantic = SemanticRecall(self.root)
        self._now = now or (lambda: datetime.now().astimezone())
        self._active_card = ""
        self._current = active_card
        self._closed = False
        self._session_id = ""
        self._session_token = _id()
        self._frame_left = 0
        self.reminder_changes = (
            ReminderChanges(reminders, match_reminder, active_card, self._now)
            if reminders and match_reminder
            else None
        )
        self._learner = MemoryLearner(
            lock=self._lock,
            extractor=extractor,
            active=active_card,
            document=lambda card: self._states[card].document,
            publish=self._publish,
            day=lambda: self._now().date().isoformat(),
            timing=timing,
        )

    def close(self) -> None:
        with self._lock:
            self._closed = True
        if self.reminder_changes:
            self.reminder_changes.reset(close=True)
        self._learner.close()
        self._semantic.close()

    def _prepare(self, state: _State) -> tuple[str, ...]:
        if state.index_key is None:
            state.index_key = RecallIndex(state.document)
        self._semantic.prepare(state.index_key, state.index_key.texts)
        return state.index_key.texts

    def activate(self, card: str) -> None:
        with self._lock:
            if self._active_card != card:
                if self._active_card:
                    old = self._states[self._active_card]
                    old.suggestions.clear()
                    old.revision = _id()
                    old.index_key = None
                    old.muted.clear()
                self._frame_left = 0
                self._session_id = ""
                self._session_token = _id()
                self._load(card)
                self._active_card = card
                self._learner.activate(card)
                if self.reminder_changes:
                    self.reminder_changes.reset()

    def prewarm(self, card: str) -> None:
        with self._lock:
            self.activate(card)
            self._prepare(self._load(card))

    def record(
        self,
        card: str,
        session: str,
        uid: str,
        text: str,
        *,
        allow_answer: bool = True,
        allow_reminder_change: bool = True,
    ) -> None:
        """Called only after admission. Buffer user words, never a prompt or model response."""
        with self._lock:
            self.activate(card)
            state = self._states[card]
            if self._session_id != session:
                self._session_id = session
                self._session_token = _id()
                self._frame_left = 0
            if self._frame_left:
                if ends_frame(text) or (other_frame(text) and not frame_length(text)):
                    self._frame_left = 0
                elif self._frame_left > 0:
                    self._frame_left -= 1
                return
            quiet, framed = no_ask(text), other_frame(text)
            if quiet and not framed and not state.quiet:
                state.quiet = True
                state.revision = _id()
            if not state.document.suggestions_enabled:
                return
            changes = (
                self.reminder_changes
                if state.document.online_enabled and state.document.reminder_sync_enabled
                else None
            )
            other_subject = reassigned(text)
            if changes and (not allow_reminder_change or quiet or other_subject or framed):
                changes.reset()
                changes = None
            if other_subject:
                self._learner.retract_last(self._session_token)
                state.set_pending([s for s in state.suggestions if s.session != self._session_token])
                return
            revised = revises(text)
            if revised:
                remaining = [s for s in state.suggestions if s.session != self._session_token]
                if len(remaining) != len(state.suggestions):
                    state.set_pending(remaining)
            if framed:
                self._frame_left = frame_length(text) if not revised else 0
                if revised:
                    self._learner.invalidate()
                return
            if not eligible_text(text):
                if changes:
                    changes.end_context()
                return
            if changes:
                changes.record(card, self._session_token, uid, text, state.document)
            self.suggest(card, text, uid=uid, session=self._session_token)
            if state.document.online_enabled:
                turn = Turn(uid, self._session_token, text, self._now().date().isoformat())
                self._learner.add(card, turn, allow_answer=allow_answer)

    def settle(self, uid: str, text: str, outcome: str) -> None:
        with self._lock:
            if outcome != "completed" and self._active_card:
                state = self._states[self._active_card]
                keep = [s for s in state.suggestions if uid not in s.evidence_ids]
                if keep != state.suggestions:
                    state.set_pending(keep)
            self._learner.settle(uid, text, outcome)
            if self.reminder_changes:
                self.reminder_changes.settle(uid, outcome)

    def flush(self, card: str | None = None) -> bool:
        return self._learner.flush(card or self._active_card)

    def _publish(self, card: str, proposals: list[Proposal], fingerprint: str) -> Callable[[], None] | None:
        """Runs after the role and epoch have been checked, under the owner lock."""
        state = self._states[card]
        doc = state.document
        if not (doc.online_enabled and doc.suggestions_enabled):
            return
        if fingerprint:
            if not doc.consolidation_enabled or not doc.recall_enabled:
                return
            updated = doc.model_copy(
                update={"reviewed": fingerprint, "reviewed_on": self._now().date().isoformat()}
            )
            state.document = updated
        before = state.suggestions
        rows = list(before)
        for item in reversed(proposals):
            value_key = key(item.text)
            if value_key in state.dismissed or any(key(s.text) == value_key for s in rows):
                continue
            if any(
                key(e.text) == value_key and (e.id != item.target or e.details() == item.details)
                for e in doc.entries
            ):
                continue
            if item.target and not any(e.id == item.target for e in doc.entries):
                continue
            if item.source_ids and any(e.id in item.source_ids for e in doc.entries if e.source_ids):
                continue
            overlap = set(item.evidence_ids)
            if overlap and any(overlap <= ignored for ignored in state.dismissed_evidence):
                continue
            if (
                any(not s.proposal and overlap.intersection(s.evidence_ids) for s in rows)
                and not item.target
            ):
                # Keep the user's own wording for the direct preference already offered.
                continue
            if item.target:
                rows = [
                    s
                    for s in rows
                    if not (s.proposal and s.proposal.target == item.target)
                    and not (not s.proposal and overlap.intersection(s.evidence_ids))
                ]
            rows.insert(
                0,
                _Suggestion(
                    _id(), item.text, self._now().isoformat(), item, item.evidence_ids, item.session
                ),
            )
        if rows != before:
            state.set_pending(rows)
        if fingerprint:
            return lambda: self._store.mark_reviewed(doc, updated)
        return None

    def _load(self, card: str) -> _State:
        if not card.strip():
            raise MemoryInputError("没有可用的角色。")
        if card not in self._states:
            state = _State(self._store.load(card))
            self._states[card] = state
            self._prepare(state)
        return self._states[card]

    def _write(self, box: _Document) -> None:
        self._store.save(box)

    def _care_entry(self, state: _State, now: datetime) -> _Entry | None:
        doc = state.document
        if self._closed or state.quiet or not doc.proactive_enabled or state.suggestions or state.muted:
            return None
        if self._active_card and doc.card_id != self._active_card:
            return None
        learning = self._learner.status(doc.card_id)
        if learning["queued"] or learning["phase"] in {"working", "retry"}:
            return None
        return eligible_event(doc, now)

    def claim_care(self, card: str, revision: str) -> dict | None:
        """The chat renderer may claim at most one after focus and idle checks."""
        if self._current and self._current() != card:
            raise MemoryConflict
        with self._lock:
            state = self._load(card)
            if state.revision != revision:
                raise MemoryConflict
            now = self._now()
            entry = self._care_entry(state, now)
            if not entry:
                return None
            stamp = now.isoformat()
            rows = [
                e.model_copy(update={"contacted_at": stamp}) if e.id == entry.id else e
                for e in state.document.entries
            ]
            updated = state.document.model_copy(update={"last_care": stamp, "entries": rows})
            self._write(updated)
            state.document = updated
            state.revision = _id()
            return invitation(entry, now)

    def snapshot(self, card: str, *, pending_only: bool = False) -> dict:
        with self._lock:
            state = self._load(card)
            doc = state.document
            suggestions = []
            for row in state.suggestions:
                conflict = state.replaced_by(row)
                proposal = row.proposal
                suggestions.append(
                    {
                        "id": row.id,
                        "text": row.text,
                        "created_at": row.created_at,
                        "replaces": conflict.text if conflict else None,
                        "replaces_details": conflict.details().model_dump() if conflict else None,
                        "origin": ("reflection" if proposal.source_ids else "online")
                        if proposal
                        else "local",
                        "evidence": list(proposal.quotes) if proposal else [row.text],
                        "details": proposal.details.model_dump()
                        if proposal
                        else _implicit(row.text).model_dump(),
                        "operation": proposal.operation if proposal else ("correct" if conflict else "add"),
                        "avoid_asking": proposal.avoid_asking if proposal else False,
                    }
                )
            result = {
                "card_id": card,
                "revision": state.revision,
                "capacity": doc.capacity,
                "online_enabled": doc.online_enabled,
                "reminder_sync_enabled": doc.reminder_sync_enabled,
                "consolidation_enabled": doc.consolidation_enabled,
                "proactive_enabled": doc.proactive_enabled,
                "care_available": self._care_entry(state, self._now()) is not None,
                "care_paused": state.quiet,
                "model": doc.model,
                "learning": self._learner.status(card),
                "suggestions_enabled": doc.suggestions_enabled,
                "recall_enabled": doc.recall_enabled,
                "suggestions": suggestions,
            }
            if not pending_only:
                result["entries"] = [e.model_dump(mode="json") for e in doc.entries]
                result["semantic"] = self._semantic.status()
            return result

    def suggest(self, card: str, utterance: str, *, uid: str = "", session: str = "") -> None:
        text = extract_preference(utterance)
        if not text:
            return
        with self._lock:
            state = self._load(card)
            if not state.document.suggestions_enabled or key(text) in state.dismissed:
                return
            if any(key(e.text) == key(text) for e in (*state.document.entries, *state.suggestions)):
                return
            item = _Suggestion(
                _id(), text, self._now().isoformat(), evidence_ids=(uid,) if uid else (), session=session
            )
            others = [s for s in state.suggestions if not conflicts(text, s.text)]
            state.set_pending([item, *others])

    @property
    def topic_session(self) -> str:
        """Only the random current session token, no text or profile data."""
        return self._session_token

    def can_inherit(self, card: str, query: str, previous: str) -> bool:
        with self._lock:
            state = self._load(card)
            if not state.document.recall_enabled:
                return False
            index = state.index_key
        return index is None or not index.changes_subject(query, previous)

    def recall(self, card: str, query: str, *, source: str = "") -> list[str]:
        with self._lock:
            state = self._load(card)
            if not state.document.recall_enabled or not state.document.entries:
                return []
            self._prepare(state)
            index = state.index_key
            hidden = frozenset(state.muted)
        if index is None:
            return []
        result = index.select(self._semantic, query, self._now().date(), source=source, hidden=hidden)
        with self._lock:
            return result if state.index_key is index and not state.muted - hidden else []

    def change(
        self,
        card: str,
        revision: str,
        action: str,
        *,
        id: str | None = None,
        text: str | None = None,
        enabled: bool | None = None,
        details: dict | None = None,
    ) -> dict:
        with self._lock:
            state = self._load(card)
            if revision != state.revision:
                raise MemoryConflict
            if action in {"analyze", "consolidate"}:
                self.activate(card)
                if not (
                    self.flush(card)
                    if action == "analyze"
                    else self._learner.schedule_review(card, now=True)
                ):
                    raise MemoryInputError("暂时没有可整理的内容。归纳需要不同日期或会话的独立记录。")
            else:
                self._change(state, action, id, text, enabled, details)
            return self.snapshot(card)

    def _change(
        self,
        state: _State,
        action: str,
        item_id: str | None,
        text: str | None,
        enabled: bool | None,
        details: dict | None = None,
    ) -> None:
        doc = state.document
        entries = doc.entries
        pending = state.suggestions
        ignored = state.dismissed
        selected = next((s for s in pending if s.id == item_id), None)
        original = next((e for e in entries if e.id == item_id), None)
        if action in {"confirm", "dismiss"} and not selected:
            raise MemoryConflict
        if action in {"edit", "delete", "pin", "follow_up"} and not original:
            raise MemoryConflict
        if action == "semantic":
            if type(enabled) is not bool:
                raise MemoryInputError("请指定开关状态。")
            try:
                self._semantic.enable(enabled)
            except (ValueError, OSError) as exc:
                raise MemoryUnavailable from exc
            # 模型开关属于这台设备，记忆内容及回忆许可仍按角色分开。
            for current in self._states.values():
                current.revision, current.index_key = _id(), None
            self._prepare(state)
            return
        if details is not None or action in {
            "online",
            "reminder_sync",
            "proactive",
            "consolidation",
            "pin",
            "follow_up",
        }:
            doc = doc.model_copy(update={"version": 2})
        if action in {"pin", "follow_up"} and original:
            field_name = "pinned" if action == "pin" else action
            if type(enabled) is not bool or (
                action == "follow_up"
                and enabled
                and (
                    original.kind != "event"
                    or original.status not in {"planned", "ongoing"}
                    or original.avoid_asking
                )
            ):
                raise MemoryInputError("此记录没有可跟进的安排。")
            entries = [e.model_copy(update={field_name: enabled}) if e == original else e for e in entries]
        elif action in {"recall", "suggestions", "online", "reminder_sync", "consolidation", "proactive"}:
            if type(enabled) is not bool:
                raise MemoryInputError("请指定开关状态。")
            if action in {"suggestions", "online", "consolidation"} and not enabled:
                pending = []
            doc = doc.model_copy(update={action + "_enabled": enabled})
        elif action == "dismiss" and selected:
            pending = [s for s in pending if s.id != item_id]
            ignored = [*ignored, key(selected.text)][-100:]
        elif action == "delete" and original:
            removed = entry_dependents(entries, {original.id})
            entries = [e for e in entries if e.id not in removed]
        elif action == "clear":
            entries = []
            pending = []
            ignored = []
        elif action in {"add", "edit", "confirm", "remember"}:
            value = validate_text(text if text is not None else selected.text if selected else "")
            duplicate = next((e for e in entries if key(e.text) == key(value)), None)
            proposal = selected.proposal if selected else None
            replacing = state.replaced_by(selected) if selected else None
            if proposal and (
                proposal.target and not replacing or not set(proposal.source_ids) <= {e.id for e in entries}
            ):
                raise MemoryConflict
            if proposal:
                doc = doc.model_copy(update={"version": 2})
            conflict = state.opposite_entry(value)
            allowed_replace = selected is not None and conflict and replacing == conflict
            if conflict and conflict != original and not allowed_replace:
                raise MemoryInputError("已有相反的偏好，请在控制台编辑原有记忆。")
            if duplicate and (original or replacing) and duplicate.id != (original or replacing).id:
                raise MemoryInputError("已经有相同的记忆。")
            if not duplicate or original or (proposal and replacing == duplicate):
                existing = original or replacing or conflict
                if not existing and len(entries) >= doc.capacity:
                    raise MemoryInputError("记忆已满，请先在控制台删除不用的条目。")
                now = self._now().isoformat()
                source: Source = (
                    "confirmed" if action == "confirm" else "explicit" if action == "remember" else "manual"
                )
                metadata = (
                    Details.from_input(details)
                    if details is not None
                    else (
                        proposal.details
                        if proposal
                        else original.details()
                        if original
                        else _implicit(value)
                        if doc.version == 2
                        else Details()
                    )
                )
                if (
                    metadata.global_scope
                    and not always_relevant(value)
                    and not (original and original.global_scope and original.text == value)
                    and not (proposal and proposal.details.global_scope and proposal.text == value)
                ):
                    raise MemoryInputError("只有明确的全局称呼或表达方式才能每次使用。")
                history = ()
                if (
                    existing
                    and proposal
                    and proposal.operation == "transition"
                    and key(value) != key(existing.text)
                ):
                    history = (*existing.previous, Prior(text=existing.text, until=proposal.observed_on))[
                        -4:
                    ]
                elif existing and proposal:
                    history = existing.previous
                avoid = no_ask(value) or bool(proposal and proposal.avoid_asking)
                if avoid and metadata.follow_up:
                    metadata = metadata.model_copy(update={"follow_up": False})
                row = _Entry(
                    source_ids=proposal.source_ids if proposal else (),
                    previous=history,
                    observed_on=(proposal.observed_on if proposal else now[:10])
                    if doc.version == 2
                    else "",
                    session=(proposal.session if proposal else self._session_token)
                    if doc.version == 2
                    else "",
                    avoid_asking=avoid,
                    **metadata.model_dump(),
                    pinned=existing.pinned if existing else False,
                    contacted_at=existing.contacted_at if existing else "",
                    id=existing.id if existing else _id(),
                    text=value,
                    source=source,
                    created_at=existing.created_at if existing else now,
                    updated_at=now,
                )
                removed = entry_dependents(entries, {row.id})
                entries = [row, *[e for e in entries if e.id not in removed]]
            pending = [s for s in pending if s.id != item_id and key(s.text) != key(value)]
        else:
            raise MemoryInputError("未知的记忆操作。")
        if action in {"delete", "edit", "clear"}:
            pending = []  # A paraphrase may refer to a deleted fact even without an explicit link.
        else:
            valid_ids = {e.id for e in entries}
            pending = [
                s
                for s in pending
                if not s.proposal
                or (
                    (not s.proposal.target or s.proposal.target in valid_ids)
                    and set(s.proposal.source_ids) <= valid_ids
                )
            ]
        updated = doc.model_copy(update={"entries": entries})
        if updated != state.document:
            old = state.document
            self._write(updated)
            state.document = updated
            if (
                updated.version != old.version
                or entries != old.entries
                or updated.recall_enabled != old.recall_enabled
            ):
                state.index_key = None
                self._prepare(state)
        if self._active_card == doc.card_id:
            if action in {
                "delete",
                "clear",
                "edit",
                "online",
                "suggestions",
                "recall",
                "consolidation",
            }:
                self._learner.invalidate()
            elif action in {"add", "confirm", "remember"}:
                self._learner.invalidate(keep=True)
            if self.reminder_changes and action in {
                "reminder_sync",
                "online",
                "suggestions",
                "clear",
                "recall",
                "delete",
                "edit",
            }:
                self.reminder_changes.reset()
            self._learner.schedule_review(doc.card_id)
        if (action == "proactive" and enabled) or action == "clear":
            state.quiet = False
        if action == "dismiss" and selected and selected.evidence_ids:
            state.dismissed_evidence = [*state.dismissed_evidence, frozenset(selected.evidence_ids)][-100:]
        elif action == "clear":
            state.dismissed_evidence.clear()
        state.set_pending(pending)
        state.dismissed = ignored

    def execute(self, card: str, utterance: str) -> str:
        """写入或删除仅限明确指示。只返回不含私密原文的本地回执。"""
        intent = local_intent(utterance)
        manage = "请在控制台的设置里打开长期记忆，查看或修改这位角色的记忆。"
        if not intent:
            return manage
        action, text = intent
        if action == "reject":
            return "这次没有修改记忆。请只提供一条简短的非敏感偏好。"
        with self._lock:
            try:
                state = self._load(card)
                if action == "withdraw":
                    if card == self._active_card:
                        self._learner.invalidate()
                        if self.reminder_changes:
                            self.reminder_changes.reset()
                    state.set_pending(
                        [s for s in state.suggestions if s.session and s.session != self._session_token]
                    )
                    return "这段不会收进长期记忆，相关待确认建议已撤回。"
                if action == "remember":
                    # An explicit request is local, including unambiguous dates. Never invent an outcome.
                    today = self._now().date()
                    day = explicit_day(text, today)
                    details = None
                    if day and not always_relevant(text):
                        status = (
                            "planned"
                            if day > today or re.search(r"计划|准备|预约|要去|打算", text)
                            else "unknown"
                        )
                        if day <= today and re.search(r"完成了|结束了|拿到了|顺利通过|终于.{0,8}了", text):
                            status = "completed"
                        details = Details(
                            kind="event",
                            status=status,
                            event_date=day.isoformat(),
                            important=bool(re.search(r"很重要|意义很大|特别珍惜|值得纪念", text)),
                        ).model_dump()
                    self._change(state, "remember", None, text, None, details=details)
                    return "记住了，已存到这位角色的长期记忆里。"
                if action == "inspect":
                    return f"我已经保存了 {len(state.document.entries)} 条长期记忆。" + manage
                if action == "forget":
                    match = next((e for e in state.document.entries if key(e.text) == key(text)), None)
                    if match:
                        self._change(state, "delete", match.id, None, None)
                        return "已从长期记忆里忘掉这一条。"
                    return "没有找到完全匹配的记忆。" + manage
                return manage
            except MemoryInputError as exc:
                return f"没有保存。{exc}"
            except MemoryUnavailable:
                return "本地记忆暂时不可用，这次没有修改。"
