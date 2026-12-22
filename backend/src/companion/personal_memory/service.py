"""持久化的单位是一张角色卡。建议、忽略记录和界面版本号仅在当前进程有效。"""

from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from companion.personal_memory.policy import (
    MAX_LENGTH,
    MemoryInputError,
    command,
    conflicts,
    extract_preference,
    key,
    make_relevance_scorer,
    validate_text,
)

CAPACITY = 100
_MAX_SUGGESTIONS = 6
Source = Literal["manual", "explicit", "confirmed"]


class MemoryConflict(RuntimeError):
    """角色已切换或列表已更新，拒绝使用旧页面的决定。"""


class MemoryUnavailable(RuntimeError):
    """文件无法读取或替换时，原有记录保持不变。"""


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    text: str = Field(min_length=1, max_length=MAX_LENGTH)
    source: Source
    created_at: str
    updated_at: str


class _Document(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    version: Literal[1] = 1
    card_id: str
    suggestions_enabled: bool = True
    recall_enabled: bool = True
    entries: list[_Entry] = Field(default_factory=list, max_length=CAPACITY)


def _id() -> str:
    return uuid4().hex


@dataclass(frozen=True)
class _Suggestion:
    id: str
    text: str
    created_at: str


@dataclass
class _State:
    document: _Document
    revision: str = field(default_factory=_id)
    suggestions: list[_Suggestion] = field(default_factory=list)
    dismissed: list[str] = field(default_factory=list)

    def opposite_entry(self, text: str) -> _Entry | None:
        return next((e for e in self.document.entries if conflicts(text, e.text)), None)


class PersonalMemory:
    """主进程的唯一写入方，提交前再次核对用户看到的角色、版本和建议编号。"""

    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = RLock()
        self._states: dict[str, _State] = {}

    def _path(self, card: str) -> Path:
        return self.root / (hashlib.sha256(card.encode()).hexdigest() + ".json")

    def _load(self, card: str) -> _State:
        if not card.strip():
            raise MemoryInputError("没有可用的角色。")
        if card in self._states:
            return self._states[card]
        path = self._path(card)
        try:
            if path.is_symlink() or self.root.is_symlink():
                raise MemoryUnavailable
            raw = path.read_bytes()
            box = _Document.model_validate_json(raw)
            if box.card_id != card or len({e.id for e in box.entries}) != len(box.entries):
                raise MemoryUnavailable
            for entry in box.entries:
                validate_text(entry.text)
        except FileNotFoundError:
            box = _Document(card_id=card)
        except (ValidationError, OSError, MemoryInputError) as exc:
            raise MemoryUnavailable from exc
        state = _State(box)
        self._states[card] = state
        return state

    def _write(self, box: _Document) -> None:
        path = self._path(box.card_id)
        temporary = None
        try:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            if self.root.is_symlink() or path.is_symlink():
                raise MemoryUnavailable
            with tempfile.NamedTemporaryFile(dir=self.root, mode="wb", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(box.model_dump_json(indent=2).encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except OSError as exc:
            raise MemoryUnavailable from exc
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def snapshot(self, card: str, *, pending_only: bool = False) -> dict:
        with self._lock:
            state = self._load(card)
            doc = state.document
            suggestions = []
            for row in state.suggestions:
                conflict = state.opposite_entry(row.text)
                suggestions.append(
                    {
                        "id": row.id,
                        "text": row.text,
                        "created_at": row.created_at,
                        "replaces": conflict.text if conflict else None,
                    }
                )
            result = {
                "card_id": card,
                "revision": state.revision,
                "capacity": CAPACITY,
                "suggestions_enabled": doc.suggestions_enabled,
                "recall_enabled": doc.recall_enabled,
                "suggestions": suggestions,
            }
            if not pending_only:
                result["entries"] = [e.model_dump() for e in doc.entries]
            return result

    def suggest(self, card: str, utterance: str) -> None:
        text = extract_preference(utterance)
        if not text:
            return
        with self._lock:
            state = self._load(card)
            if not state.document.suggestions_enabled or key(text) in state.dismissed:
                return
            if any(key(e.text) == key(text) for e in (*state.document.entries, *state.suggestions)):
                return
            item = _Suggestion(_id(), text, datetime.now(UTC).isoformat())
            others = [s for s in state.suggestions if not conflicts(text, s.text)]
            state.suggestions = [item, *others][:_MAX_SUGGESTIONS]
            state.revision = _id()

    def recall(self, card: str, query: str) -> list[str]:
        with self._lock:
            doc = self._load(card).document
            if not doc.recall_enabled or not doc.entries:
                return []
        # _Document 只用新副本替换，检索期间可以释放写锁。
        relevance = make_relevance_scorer(query)
        rows = [(relevance(e.text), e.text) for e in doc.entries]
        result = []
        remaining = 480
        for score, text in sorted(rows, key=lambda row: row[0], reverse=True):
            if not score or len(result) >= 6:
                break
            if len(text) <= remaining:
                result.append(text)
                remaining -= len(text)
        return result

    def change(
        self,
        card: str,
        revision: str,
        action: str,
        *,
        id: str | None = None,
        text: str | None = None,
        enabled: bool | None = None,
    ) -> dict:
        with self._lock:
            state = self._load(card)
            if revision != state.revision:
                raise MemoryConflict
            self._change(state, action, id, text, enabled)
            return self.snapshot(card)

    def _change(
        self, state: _State, action: str, item_id: str | None, text: str | None, enabled: bool | None
    ) -> None:
        doc = state.document
        entries = doc.entries
        pending = state.suggestions
        ignored = state.dismissed
        selected = next((s for s in pending if s.id == item_id), None)
        original = next((e for e in entries if e.id == item_id), None)
        if action in {"confirm", "dismiss"} and not selected:
            raise MemoryConflict
        if action in {"edit", "delete"} and not original:
            raise MemoryConflict
        if action in {"recall", "suggestions"}:
            if type(enabled) is not bool:
                raise MemoryInputError("请指定开关状态。")
            if action == "suggestions" and not enabled:
                pending = []
            doc = doc.model_copy(update={action + "_enabled": enabled})
        elif action == "dismiss" and selected:
            pending = [s for s in pending if s.id != item_id]
            ignored = [*ignored, key(selected.text)][-100:]
        elif action == "delete" and original:
            entries = [e for e in entries if e.id != item_id]
        elif action == "clear":
            entries = []
            pending = []
            ignored = []
        elif action in {"add", "edit", "confirm", "remember"}:
            value = validate_text(text if text is not None else selected.text if selected else "")
            duplicate = next((e for e in entries if key(e.text) == key(value)), None)
            conflict = state.opposite_entry(value)
            allowed_replace = (
                selected is not None and conflict and state.opposite_entry(selected.text) == conflict
            )
            if conflict and conflict != original and not allowed_replace:
                raise MemoryInputError("已有相反的偏好，请在控制台编辑原有记忆。")
            if duplicate and original and duplicate.id != original.id:
                raise MemoryInputError("已经有相同的记忆。")
            if not duplicate or original:
                existing = original or conflict
                if not existing and len(entries) >= CAPACITY:
                    raise MemoryInputError("记忆已满，请先在控制台删除不用的条目。")
                now = datetime.now(UTC).isoformat()
                source: Source = (
                    "confirmed" if action == "confirm" else "explicit" if action == "remember" else "manual"
                )
                row = _Entry(
                    id=existing.id if existing else _id(),
                    text=value,
                    source=source,
                    created_at=existing.created_at if existing else now,
                    updated_at=now,
                )
                entries = [row, *[e for e in entries if e.id != row.id]]
            pending = [s for s in pending if s.id != item_id and key(s.text) != key(value)]
        else:
            raise MemoryInputError("未知的记忆操作。")
        updated = doc.model_copy(update={"entries": entries})
        if updated != state.document:
            self._write(updated)
        state.document = updated
        state.suggestions = pending
        state.dismissed = ignored
        state.revision = _id()

    def execute(self, card: str, utterance: str) -> str:
        """写入或删除仅限明确指示。只返回不含私密原文的本地回执。"""
        intent = command(utterance)
        manage = "请在控制台的设置里打开长期记忆，查看或修改这位角色的记忆。"
        if not intent:
            return manage
        action, text = intent
        if action == "reject":
            return "这次没有修改记忆。请只提供一条简短的非敏感偏好。"
        with self._lock:
            try:
                state = self._load(card)
                if action == "remember":
                    self._change(state, "remember", None, text, None)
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
