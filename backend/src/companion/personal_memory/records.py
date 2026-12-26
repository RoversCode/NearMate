"""Confirmed memories and their on-device representation. A suggestion never enters this schema."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from companion.personal_memory.policy import MAX_LENGTH, MemoryInputError, validate_text

CAPACITY = 100
EXTENDED_CAPACITY = 500
Source = Literal["manual", "explicit", "confirmed"]
Kind = Literal["profile", "event", "interaction"]
EventStatus = Literal["active", "planned", "ongoing", "completed", "cancelled", "unknown"]


class MemoryUnavailable(RuntimeError):
    """The local role cannot be opened or updated."""


class Details(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    kind: Kind = "profile"
    topic: str = Field(default="", max_length=48)
    scope: str = Field(default="", max_length=64)
    status: EventStatus = "active"
    event_date: str | None = None
    important: bool = False
    global_scope: bool = False
    follow_up: bool = False

    @field_validator("topic", "scope")
    @classmethod
    def check_note(cls, value: str) -> str:
        return validate_text(value) if value.strip() else ""

    @field_validator("event_date")
    @classmethod
    def check_date(cls, value: str | None) -> str | None:
        if value is not None and date.fromisoformat(value).isoformat() != value:
            raise ValueError("invalid date")
        return value

    @model_validator(mode="after")
    def check_state(self) -> Self:
        if self.kind != "event" and (self.event_date or self.status != "active"):
            raise ValueError("only events can have a date and progress")
        if self.follow_up and (self.kind != "event" or self.status not in ("planned", "ongoing")):
            raise ValueError("only open plans can be followed up")
        if self.global_scope and (self.scope or self.kind != "interaction"):
            raise ValueError("only unconditional interactions can be global")
        return self

    @classmethod
    def from_input(cls, raw: dict) -> Self:
        try:
            return cls.model_validate(raw)
        except ValidationError:
            raise MemoryInputError("请检查类别、适用场景、日期和跟进条件，勿包含隐私或操作授权。") from None


class Prior(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    text: str
    until: str


class Entry(Details):
    id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=MAX_LENGTH)
    source: Source
    created_at: str
    updated_at: str
    pinned: bool = False
    # Only approved descriptive history. Wrong statements use correction, never transition.
    previous: tuple[Prior, ...] = ()
    source_ids: tuple[str, ...] = ()
    observed_on: str = ""
    session: str = ""
    contacted_at: str = ""
    # A scope for conversation boundaries, never an authorization flag.
    avoid_asking: bool = False

    @field_validator("created_at", "updated_at", "contacted_at")
    @classmethod
    def check_time(cls, value: str) -> str:
        if value:
            datetime.fromisoformat(value)
        return value

    @field_validator("observed_on")
    @classmethod
    def check_day(cls, value: str) -> str:
        if value:
            date.fromisoformat(value)
        return value

    def details(self) -> Details:
        return Details(**{k: getattr(self, k) for k in Details.model_fields})


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    version: Literal[1, 2] = 1
    card_id: str
    suggestions_enabled: bool = True
    recall_enabled: bool = True
    online_enabled: bool = False
    # Preserve the v2 JSON representation for existing roles and review compare-and-swap.
    reminder_sync_enabled: bool = Field(default=True, exclude_if=bool)
    consolidation_enabled: bool = True
    proactive_enabled: bool = False
    model: Literal["flash"] = "flash"
    last_care: str = ""
    reviewed: str = ""
    reviewed_on: str = ""
    entries: list[Entry] = Field(default_factory=list, max_length=EXTENDED_CAPACITY)

    @field_validator("model", mode="before")
    @classmethod
    def use_flash(cls, value: object) -> object:
        # Read earlier development profiles without changing or sending their entries.
        return "flash" if value == "pro" else value

    @property
    def capacity(self) -> int:
        return EXTENDED_CAPACITY if self.version == 2 else CAPACITY


def entry_dependents(entries: list[Entry], removed: set[str]) -> set[str]:
    """Transitive closure also covers previous versions of the schema."""
    result = set(removed)
    while True:
        more = {e.id for e in entries if e.source_ids and result.intersection(e.source_ids)}
        if more <= result:
            return result
        result.update(more)


class RoleStore:
    """One file per role. Stay compatible with plain v1 until structured features are used.

    A new SQLite database is published by atomic replace only after the full transaction.
    Once published it always wins over a leftover v1 file, even on corruption.
    """

    def __init__(self, root: Path):
        self.root = root

    def paths(self, card: str) -> tuple[Path, Path]:
        stem = hashlib.sha256(card.encode()).hexdigest()
        return self.root / (stem + ".json"), self.root / (stem + ".sqlite3")

    def _check(self, legacy: Path, db: Path) -> None:
        if self.root.is_symlink() or legacy.is_symlink() or db.is_symlink():
            raise MemoryUnavailable

    def load(self, card: str) -> Document:
        legacy, db = self.paths(card)
        try:
            self._check(legacy, db)
            if db.exists():
                with closing(
                    sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
                ) as con:
                    con.execute("PRAGMA trusted_schema=OFF")
                    con.execute("BEGIN")
                    if con.execute("PRAGMA user_version").fetchone()[0] != 2:
                        raise MemoryUnavailable
                    meta = con.execute("SELECT data FROM settings WHERE id=1").fetchone()
                    if not meta:
                        raise MemoryUnavailable
                    doc = Document.model_validate_json(meta[0])
                    if doc.version != 2 or doc.entries:
                        raise MemoryUnavailable
                    entries = []
                    for ident, data in con.execute("SELECT id,data FROM memories ORDER BY position"):
                        row = Entry.model_validate_json(data)
                        if row.id != ident:
                            raise MemoryUnavailable
                        entries.append(row)
                    links = set(con.execute("SELECT child, parent FROM evidence"))
                    if links != {(e.id, ref) for e in entries for ref in e.source_ids}:
                        raise MemoryUnavailable
                    doc = doc.model_copy(update={"entries": entries})
            elif legacy.exists():
                doc = Document.model_validate_json(legacy.read_bytes())
                if doc.version != 1 or doc.online_enabled or doc.proactive_enabled:
                    raise MemoryUnavailable
            else:
                return Document(card_id=card)
            ids = {e.id for e in doc.entries}
            if doc.card_id != card or len(ids) != len(doc.entries) or len(ids) > doc.capacity:
                raise MemoryUnavailable
            for row in doc.entries:
                validate_text(row.text)
                for prior in row.previous:
                    validate_text(prior.text)
                if not set(row.source_ids) <= ids - {row.id}:
                    raise MemoryUnavailable
            return doc
        except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
            raise MemoryUnavailable from exc

    def save(self, doc: Document) -> None:
        legacy, db = self.paths(doc.card_id)
        try:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._check(legacy, db)
            if db.exists():
                if doc.version == 1:
                    raise MemoryUnavailable
                self._commit(db, doc, create=False)
                legacy.unlink(missing_ok=True)
                return
            with tempfile.TemporaryDirectory(dir=self.root) as temporary:
                new = Path(temporary) / "data"
                if doc.version == 2:
                    self._commit(new, doc, create=True)
                    os.replace(new, db)
                    try:
                        legacy.unlink(missing_ok=True)
                    except OSError:
                        # The caller sees either the original document or the committed migration.
                        db.unlink()
                        raise
                else:
                    # v1 readers reject unknown fields, even when they have default values.
                    raw = doc.model_dump(
                        include={"version", "card_id", "suggestions_enabled", "recall_enabled"}
                    )
                    keys = {"id", "text", "source", "created_at", "updated_at"}
                    raw["entries"] = [r.model_dump(include=keys) for r in doc.entries]
                    with new.open("x", encoding="utf-8") as out:
                        os.chmod(new, 0o600)
                        json.dump(raw, out, ensure_ascii=False, indent=2)
                        out.flush()
                        os.fsync(out.fileno())
                    os.replace(new, legacy)
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise MemoryUnavailable from exc

    def mark_reviewed(self, before: Document, after: Document) -> None:
        """Persist a successful review without rewriting the collection or blocking conversations.

        Compare the full old settings before writing. A concurrent edit saves its own newer
        document and therefore always wins. Losing this scheduling hint is harmless.
        """
        legacy, db = self.paths(before.card_id)
        try:
            self._check(legacy, db)
            with (
                closing(sqlite3.connect(db.resolve().as_uri() + "?mode=rw", uri=True, timeout=0.3)) as con,
                con,
            ):
                con.execute("PRAGMA trusted_schema=OFF")
                con.execute(
                    "UPDATE settings SET data=? WHERE id=1 AND data=?",
                    (
                        after.model_dump_json(exclude={"entries"}),
                        before.model_dump_json(exclude={"entries"}),
                    ),
                )
        except (sqlite3.Error, OSError, MemoryUnavailable):
            # Never re-run the paid extraction because a scheduling timestamp could not be saved.
            return

    @staticmethod
    def _commit(path: Path, doc: Document, *, create: bool) -> None:
        with closing(sqlite3.connect(path, timeout=2)) as con, con:
            if create:
                os.chmod(path, 0o600)
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            con.execute("PRAGMA secure_delete=ON")
            con.execute("BEGIN IMMEDIATE")
            if create:
                con.execute("PRAGMA user_version=2")
                con.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)")
                con.execute(
                    "CREATE TABLE memories(id TEXT PRIMARY KEY, position INTEGER UNIQUE, data TEXT NOT NULL)"
                )
                con.execute(
                    "CREATE TABLE evidence(child TEXT REFERENCES memories(id), parent TEXT REFERENCES memories(id), PRIMARY KEY(child,parent))"
                )
                con.execute("CREATE INDEX derived ON evidence(parent)")
            else:
                if con.execute("PRAGMA user_version").fetchone()[0] != 2:
                    raise MemoryUnavailable
                con.execute("DELETE FROM evidence")
                con.execute("DELETE FROM memories")
            con.execute(
                "INSERT OR REPLACE INTO settings VALUES(1, ?)", (doc.model_dump_json(exclude={"entries"}),)
            )
            con.executemany(
                "INSERT INTO memories VALUES(?,?,?)",
                ((e.id, n, e.model_dump_json()) for n, e in enumerate(doc.entries)),
            )
            con.executemany(
                "INSERT INTO evidence VALUES(?,?)",
                ((e.id, ref) for e in doc.entries for ref in e.source_ids),
            )
