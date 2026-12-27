"""One in-memory, bounded work queue. No SDK call or model serialization on a voice thread."""

from __future__ import annotations

import hashlib
import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from threading import Condition, RLock, Thread
from time import monotonic

from companion.personal_memory.extraction import Batch, Proposal, Turn, parse_answer
from companion.personal_memory.policy import (
    eligible_text,
    make_relevance_scorer,
    other_frame,
    revises,
)
from companion.personal_memory.records import Document, Entry


@dataclass(frozen=True)
class Timing:
    quiet_s: float = 75.0
    short_s: float = 6.0
    retry_s: float = 45.0
    review_s: float = 180.0


@dataclass(frozen=True)
class Work:
    batch: Batch
    card: str
    epoch: int
    count: int
    fingerprint: str = ""


@dataclass
class Pending:
    turn: Turn
    added: float
    done: bool = False
    allow_answer: bool = True


_TOPIC_BREAK = re.compile(
    r"^(?:换个话题|对了[，,]|另外一件事|还有件事|说回|先不聊|不说这个|话说回来|by the way)", re.IGNORECASE
)
_UNFINISHED = re.compile(
    r"等(?:一)?下|等等|我还没说完|我想想|先别急|还没讲完|先别说|我捋一下|我再确认一下|\.{3}|…"
)
_TRIVIAL = re.compile(
    r"^(?:(?:好[的啊吧]?|嗯+|哦+|啊+|哈+|行|对|谢谢|你好|再见|收到|知道了|hi|ok|okay|bye)[，。！! ,.]*)+$",
    re.IGNORECASE,
)


def _context(text: str) -> str:
    # Only a short assistant question can disambiguate e.g. “the second one”.
    if len(text) > 220 or not eligible_text(text) or other_frame(text):
        return ""
    return text.strip() if re.search(r"[？?]|吗[。！]?$|还是", text) else ""


def reflection_inputs(doc: Document) -> tuple[tuple[Turn, ...], str]:
    if not (
        doc.online_enabled and doc.consolidation_enabled and doc.suggestions_enabled and doc.recall_enabled
    ):
        return (), ""
    rows = [
        e
        for e in doc.entries
        if not e.source_ids
        and not e.avoid_asking
        and e.kind != "interaction"
        and e.status not in {"unknown", "cancelled", "planned"}
        and eligible_text(e.text)
    ][:36]
    turns = tuple(Turn(e.id, e.session, e.text, e.observed_on or e.created_at[:10]) for e in reversed(rows))
    if len({t.day for t in turns}) < 2 and len({t.session for t in turns if t.session}) < 2:
        return (), ""
    fingerprint = hashlib.sha256("\n".join(f"{e.id} {e.updated_at}" for e in rows).encode()).hexdigest()
    return turns, fingerprint


_CITY = re.compile(r"搬[到家去]|常住|住在|定居|现居|现在住|居住|老家")
_NAME = re.compile(r"叫我|称呼|我叫|名字|昵称|小名|外号")


def relevant_prior(doc: Document, turns: tuple[Turn, ...]) -> tuple[Entry, ...]:
    if not doc.recall_enabled or not doc.entries:
        return ()
    joined = " ".join(t.user for t in turns)
    scorer = make_relevance_scorer(joined)
    slots = tuple(p for p in (_CITY, _NAME) if p.search(joined))

    def score(e: Entry) -> int:
        phrase = e.text + " " + e.topic + " " + e.scope
        return scorer(phrase) + 8 * int(any(p.search(phrase) for p in slots))

    ranked = sorted(
        (
            e
            for e in doc.entries
            if not e.source_ids
            and eligible_text(e.text)
            and all(not s or eligible_text(s) for s in (e.scope, e.topic))
        ),
        key=score,
        reverse=True,
    )
    return tuple(e for e in ranked if score(e) > 0)[:8]


class MemoryLearner:
    """Shares the owner's short critical sections. Published results must match the actor and consent epoch."""

    def __init__(
        self,
        *,
        lock: RLock,
        extractor: Callable[[Batch], str] | None,
        document: Callable[[str], Document],
        publish: Callable[[str, list[Proposal], str], Callable[[], None] | None],
        day: Callable[[], str],
        active: Callable[[], str] | None,
        timing: Timing,
    ):
        self._cv = Condition(lock)
        self._extract = extractor
        self._document = document
        self._publish = publish
        self._active = active
        self._day = day
        self._timing = timing
        self._thread: Thread | None = None
        self._closed = False
        self._generation = 0
        self._in_flight: Work | None = None
        self._card = ""
        self._requests = 0
        self._last_status = ""
        self._queue: list[Pending] = []
        self._seen: deque[str] = deque(maxlen=256)
        self._tail: tuple[Turn, ...] = ()
        self._review_at: float | None = None
        self._forced_uid = ""
        self._manual_review = False
        self._last_input = 0.0
        self._failures = 0
        self._retry_at = 0.0
        self._skipped = 0

    def _notify(self) -> None:
        if self._extract and self._thread is None and not self._closed:
            self._thread = Thread(target=self._run, name="personal-memory-online", daemon=True)
            self._thread.start()
        self._cv.notify_all()

    def activate(self, card: str) -> None:
        with self._cv:
            if self._card == card or self._closed:
                return
            self.invalidate()
            self._card = card
            self._seen.clear()
            self._requests = self._skipped = 0
            self._last_status = ""
            self.schedule_review(card)

    def invalidate(self, *, keep: bool = False) -> None:
        with self._cv:
            self._generation += 1
            self._failures = 0
            self._forced_uid = ""
            self._manual_review = False
            self._retry_at = 0.0
            self._review_at = None
            if not keep:
                self._queue.clear()
                self._tail = ()
            self._cv.notify_all()

    def close(self) -> None:
        with self._cv:
            self._closed = True
            self.invalidate()

    def status(self, card: str) -> dict:
        with self._cv:
            active = card == self._card and not self._closed
            phase = "idle"
            if self._closed or not self._extract:
                phase = "unavailable"
            elif active:
                if self._in_flight and self._in_flight.epoch == self._generation:
                    phase = "working"
                elif self._failures >= 2:
                    phase = "error"
                elif self._retry_at:
                    phase = "retry"
                elif self._queue:
                    phase = "waiting"
            return {
                "phase": phase,
                "queued": len(self._queue) if active else 0,
                "requests": self._requests if active else 0,
                "review_pending": active and self._review_at is not None and self._failures < 2,
                "skipped": self._skipped if active else 0,
                "last": self._last_status if active else "",
            }

    def schedule_review(self, card: str, *, now: bool = False) -> bool:
        with self._cv:
            if self._closed or card != self._card or not self._extract:
                return False
            doc = self._document(card)
            if not (
                doc.online_enabled
                and doc.suggestions_enabled
                and doc.recall_enabled
                and doc.consolidation_enabled
            ):
                self._review_at = None
                return False
            if len(doc.entries) < 2 or (not now and doc.reviewed_on == self._day()):
                return False
            if now:
                turns, _ = reflection_inputs(doc)
                if not turns:
                    return False
                self._manual_review = True
                self._failures = 0
                self._retry_at = 0.0
            self._review_at = monotonic() + (0 if now else self._timing.review_s)
            self._notify()
            return True

    def add(self, card: str, t: Turn, *, allow_answer: bool = True) -> None:
        with self._cv:
            if self._closed or not self._extract or self._card != card or t.uid in self._seen:
                return
            doc = self._document(card)
            if not (doc.online_enabled and doc.suggestions_enabled):
                return
            self._seen.append(t.uid)
            now = monotonic()
            if revises(t.user):
                self.invalidate(keep=True)
            if len(self._queue) >= 48:
                self.invalidate(keep=True)
                self._queue = self._queue[-36:]
                self._tail = ()
                self._skipped += 12
            self._queue.append(Pending(t, now, allow_answer=allow_answer))
            self._last_input = now
            if self._failures >= 2 and now > self._retry_at:
                self._failures = 0
            self._notify()

    def retract_last(self, session: str) -> None:
        with self._cv:
            self.invalidate(keep=True)
            if self._queue and self._queue[-1].turn.session == session:
                self._queue.pop()
            self._tail = ()
            self._cv.notify_all()

    def settle(self, uid: str, assistant: str, outcome: str) -> None:
        with self._cv:
            for i, item in enumerate(self._queue):
                if item.turn.uid != uid or item.done:
                    continue
                if outcome != "completed":
                    self._queue.pop(i)
                else:
                    item.done = True
                    item.turn = replace(
                        item.turn, assistant=_context(assistant) if item.allow_answer else ""
                    )
                self._last_input = monotonic()
                self._cv.notify_all()
                return

    def flush(self, card: str) -> bool:
        with self._cv:
            if self._closed or card != self._card or not self._queue or not self._extract:
                return False
            self._forced_uid = self._queue[-1].turn.uid
            self._failures = 0
            self._retry_at = 0.0
            self._notify()
            return True

    def _due(self, now: float) -> tuple[Work | None, float | None]:
        """Pick a settled prefix. The rest stays live until a subsequent pass."""
        if self._failures >= 2:
            return None, None
        if now < self._retry_at:
            return None, self._retry_at - now
        doc = self._document(self._card)
        if not doc.online_enabled or not doc.suggestions_enabled:
            return None, None
        # Missing terminal events must never leave the worker wedged.
        if any(not x.done for x in self._queue):
            self._queue = [x for x in self._queue if x.done or now - x.added < 180]
            if any(not x.done for x in self._queue):
                return None, 5.0
        if self._queue:
            first = self._queue[0].turn
            seq = []
            chars = 0
            boundary = False
            for item in self._queue:
                u = item.turn
                length = len(u.user) + len(u.assistant)
                if seq and (
                    u.session != first.session
                    or len(seq) >= 12
                    or chars + length > 2600
                    or (len(seq) >= 2 and _TOPIC_BREAK.search(u.user))
                ):
                    boundary = True
                    break
                seq.append(u)
                chars += length
            hard = len(seq) >= 12 or chars >= 2600 or len(self._queue) > 12
            near = len(seq) >= 6 or chars >= 1300 or boundary
            wait = (
                self._timing.short_s
                if near and not _UNFINISHED.search(seq[-1].user)
                else self._timing.quiet_s
            )
            if (
                not hard
                and not any(x.turn.uid == self._forced_uid for x in self._queue)
                and now - self._last_input < wait
            ):
                return None, wait - (now - self._last_input)
            prev = tuple(t for t in self._tail if t.session == first.session)
            if not prev and all(_TRIVIAL.fullmatch(t.user) for t in seq):
                del self._queue[: len(seq)]
                if not self._queue:
                    self._forced_uid = ""
                return None, 0.01
            turns = prev + tuple(seq)
            return Work(
                Batch(doc.model, "extract", len(prev) + 1, (), turns),
                self._card,
                self._generation,
                len(seq),
            ), None
        if self._review_at is not None:
            due = (
                self._review_at
                if self._manual_review
                else max(self._review_at, self._last_input + self._timing.review_s)
            )
            if due > now:
                return None, due - now
            turns, signature = reflection_inputs(doc)
            if not turns or (
                not self._manual_review and (doc.reviewed == signature or doc.reviewed_on == self._day())
            ):
                self._review_at = None
                return None, None
            return Work(
                Batch(doc.model, "reflect", 1, (), turns), self._card, self._generation, 0, signature
            ), None
        return None, None

    def _valid(self, w: Work) -> bool:
        return not self._closed and w.card == self._card and w.epoch == self._generation

    def _run(self) -> None:
        while True:
            with self._cv:
                if self._closed:
                    return
                work, delay = self._due(monotonic())
                if work is None:
                    self._cv.wait(timeout=delay)
                    continue
                self._in_flight = work
                doc = self._document(work.card)
            try:
                batch = work.batch
                if batch.mode == "extract":
                    batch = replace(batch, prior=relevant_prior(doc, batch.turns))
                if self._active and self._active() != work.card:
                    with self._cv:
                        if self._valid(work):
                            self.invalidate()
                    continue
                with self._cv:
                    if not self._valid(work):
                        continue
                    self._requests += 1
                raw = self._extract(batch)
                proposals = parse_answer(batch, raw)
                same_card = not self._active or self._active() == work.card
                with self._cv:
                    if not self._valid(work):
                        continue
                    if not same_card:
                        self.invalidate()
                        continue
                    persist = self._publish(work.card, proposals, work.fingerprint)
                    if work.count:
                        del self._queue[: work.count]
                        self._tail = batch.turns[-2:]
                        if not self._queue:
                            self._forced_uid = ""
                    else:
                        self._manual_review = False
                        self._review_at = None
                    self._failures = 0
                    self._retry_at = 0
                    self._last_status = batch.mode
                    if work.count and not self._queue and self._review_at is None:
                        self.schedule_review(work.card)
                if persist:
                    persist()
            except Exception:  # noqa: BLE001 - never leak an SDK payload or terminate the worker.
                # Do not log credentials, model payloads, or text embedded in provider errors.
                with self._cv:
                    if self._valid(work):
                        self._failures += 1
                        self._retry_at = monotonic() + self._timing.retry_s * (
                            1 if self._failures == 1 else 5
                        )
                        self._last_status = "failed"
            finally:
                with self._cv:
                    self._in_flight = None
                    self._cv.notify_all()
