"""A single, quiet invitation in the focused desktop chat. No delivery or tool capability."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from companion.personal_memory.policy import eligible_text, no_ask, tokens
from companion.personal_memory.records import Document, Entry


def _recent(timestamp: str, now: datetime) -> bool:
    if not timestamp:
        return False
    try:
        at = datetime.fromisoformat(timestamp)
        return now.timestamp() - at.timestamp() < timedelta(days=1).total_seconds()
    except (ValueError, OverflowError, OSError):
        return True


def _vetoed(row: Entry, boundaries: list[Entry]) -> bool:
    terms = tokens(row.text + " " + row.topic)
    for boundary in boundaries:
        # With no usable topic prefer staying silent to guessing which event was meant.
        if not boundary.topic and not boundary.scope:
            return True
        if terms.intersection(tokens(boundary.text + " " + boundary.topic + " " + boundary.scope)):
            return True
    return False


def eligible_event(doc: Document, now: datetime) -> Entry | None:
    if not (doc.proactive_enabled and doc.recall_enabled and 9 <= now.hour < 21):
        return None
    if _recent(doc.last_care, now):
        return None
    limits = [e for e in doc.entries if e.avoid_asking or no_ask(e.text)]
    choices = []
    for row in doc.entries:
        if (
            row.kind != "event"
            or not row.follow_up
            or row.contacted_at
            or row.avoid_asking
            or row.status not in {"planned", "ongoing"}
            or not eligible_text(row.text)
            or (row.topic and not eligible_text(row.topic))
            or _vetoed(row, limits)
        ):
            continue
        age = (now.date() - date.fromisoformat(row.updated_at[:10])).days
        if age <= 0:
            continue
        if row.event_date:
            day = (now.date() - date.fromisoformat(row.event_date)).days
            if not -1 <= day <= 7:
                continue
            score = abs(day)
        elif row.status == "ongoing" and 2 <= age <= 14:
            score = age
        else:
            continue
        choices.append((score, not row.important, not row.pinned, row))
    return min(choices, key=lambda item: item[:3])[3] if choices else None


def invitation(row: Entry, now: datetime) -> dict:
    # Show a short approved topic only. Never synthesize a result or repeat the full event.
    topic = row.topic or "上次提到的那件事"
    if row.event_date and row.event_date > now.date().isoformat():
        question = f"明天的「{topic}」，想一起准备一下吗？"
    else:
        question = f"上次聊到「{topic}」，最近怎么样了？"
    return {"id": row.id, "question": question, "topic": topic}
