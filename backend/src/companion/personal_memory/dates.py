"""Calendar expressions shared by extraction and local recall, in the speaker's local time."""

from __future__ import annotations

import re
from datetime import date, timedelta

_PLAN = re.compile(
    r"(?:下|本|这|上)?(?:周|星期|礼拜)[一二三四五六日天]|明天|今天|后天|昨天|[0-9]{1,2}月[0-9]{1,2}[号日]"
)


def named_day(q: str, today: date) -> date | None:
    m = _PLAN.search(q)
    if not m:
        return None
    term = m[0]
    rel = {"今天": 0, "昨天": -1, "明天": 1, "后天": 2}
    if term in rel:
        return today + timedelta(days=rel[term])
    if "月" in term:
        month, day = map(int, re.findall(r"\d+", term))
        try:
            return today.replace(month=month, day=day)
        except ValueError:
            return None
    weekday = "一二三四五六日".index(term[-1].replace("天", "日"))
    shift = {"下": 7, "上": -7}.get(term[0], 0)
    return today + timedelta(days=shift + weekday - today.weekday())


_RELATIVE = re.compile(r"(?:下|本|这|上)(?:周|星期|礼拜)[一二三四五六日天]|明天|昨天|后天|今天")


def spoken_date(text: str, support: list[tuple[str, str]]) -> str | None:
    """Resolve one explicit expression, with its actual source day. Never guess on conflicting dates."""
    referred = set(_RELATIVE.findall(text))
    if len(referred) > 1:
        return None
    anchors = set()
    for phrase, day in support:
        for term in _RELATIVE.findall(phrase):
            if not referred or term in referred:
                result = named_day(term, date.fromisoformat(day))
                if result:
                    anchors.add(result.isoformat())
    if len(anchors) == 1:
        return anchors.pop()
    return None


_EXACT_DAY = re.compile(
    r"(?:\d{1,2}|[一二三四五六七八九十]{1,3})月(?:\d{1,2}|[一二三四五六七八九十廿]{1,3})[日号]"
    r"|(?:周|星期|礼拜)[一二三四五六日天]|今天|今[早晚晨夜]|昨天|昨[早晚夜]|明天|明[早晚]|前天|后天"
    r"|上周末[六日天]|当天|刚刚|刚才|刚[拿收得通到出]|[0-9]+[日号]"
)
_EVERY = re.compile(r"每个?(?:周|月|年|礼拜|星期)|每逢|逢周")


def evidence_day(text: str, support: list[tuple[str, str]], proposed: str | None) -> str | None:
    """Keep imprecise phrases in the sentence, never synthesize the first day of a month."""
    if not support or any(_EVERY.search(quote) for quote, _ in support):
        return None
    resolved = spoken_date(text, support)
    if resolved:
        return resolved
    return proposed if any(_EXACT_DAY.search(quote) for quote, _ in support) else None


def explicit_day(text: str, today: date) -> date | None:
    """Interpret an unambiguous day in an explicit local save. Avoid assuming a year at rollover."""
    if _EVERY.search(text):
        return None
    terms = _PLAN.findall(text)
    if len(terms) != 1:
        return None
    value = named_day(text, today)
    if not value:
        return None
    if "月" in terms[0]:
        year = re.search(r"(\d{4})年", text)
        try:
            if year:
                return value.replace(year=int(year[1]))
            if value < today and re.search(r"计划|将要|打算|要去|预约|明年", text):
                return value.replace(year=today.year + 1)
        except ValueError:
            return None
    if (
        terms[0].startswith(("周", "星期", "礼拜"))
        and value < today
        and re.search(r"打算|要去|计划|将", text)
    ):
        return value + timedelta(days=7)
    return value
