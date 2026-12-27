"""Check the model's proposed local time against the actual words of a reschedule."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta

from companion.personal_memory.dates import named_day
from companion.text.speech_variants import comparison_text
from companion.timed_reminders.intent import CHANGE

_NUM = r"[0-9零〇一二两三四五六七八九十]{1,3}"
_CLOCK = re.compile(
    rf"(?P<period>凌晨|早上|早晨|清晨|今早|明早|上午|中午|下午|傍晚|今晚|明晚|晚上|夜里|晚)?\s*"
    rf"(?P<hour>{_NUM})(?:点钟?|时(?!间)|:)(?P<minute>半|一刻|三刻|{_NUM})?分?"
)
_DURATION = re.compile(rf"(半|{_NUM})(?:个)?(小时|钟头|分钟|刻钟|天)")
_DAY = re.compile(
    r"(?:下|本|这)?(?:周|星期|礼拜)[一二三四五六日天]|明天|今天|后天|[0-9]{1,2}月[0-9]{1,2}[号日]"
)
_DIGITS = str.maketrans("零〇一二两三四五六七八九", "001223456789")


def _number(token: str) -> int:
    digits = token.translate(_DIGITS)
    if "十" not in digits:
        return int(digits)
    tens, units = digits.split("十")
    return 10 * int(tens or "1") + int(units or "0")


def _normalized(text: str) -> str:
    return unicodedata.normalize("NFKC", comparison_text(text)).replace(" ", "")


def has_new_time(text: str) -> bool:
    text = _normalized(text)
    change = CHANGE.search(text)
    suffix = text[change.start() :] if change else text
    return bool(_CLOCK.search(suffix) or _DURATION.search(suffix) or _DAY.search(suffix))


def time_reply(text: str) -> bool:
    """An immediately adjacent, standalone clock may complete a previous announcement."""
    value = _normalized(text).strip("。.!！")
    value = re.sub(r"^(?:嗯|不对|不是|哎|对|是|那就|就|改[在到成为]|定在|[,，])+", "", value)
    value = re.sub(r"(?:了|吧|整)$", "", value)
    day = _DAY.match(value)
    if day:
        value = value[day.end() :]
    return bool(_CLOCK.fullmatch(value))


def _clock(match: re.Match, base: datetime) -> tuple[int, int]:
    hour = _number(match["hour"])
    minute = match["minute"]
    special = {"半": 30, "一刻": 15, "三刻": 45}
    minute = special[minute] if minute in special else _number(minute or "0")
    period = match["period"]
    if (
        period in {"下午", "晚上", "傍晚", "今晚", "明晚", "夜里", "晚"}
        and hour < 12
        or period == "中午"
        and hour < 6
    ):
        hour += 12
    elif period == "凌晨" and hour == 12:
        hour = 0
    elif not period and 0 < hour < 12 and base.hour >= 12 and ":" not in match[0]:
        # “下午五点改到六点”沿用原来的时段。
        hour += 12
    return hour, minute


def _date(text: str, base: datetime, now: datetime):
    text = re.sub("今[晚早]", "今天", re.sub("明[晚早]", "明天", text))
    terms = _DAY.findall(text)
    if not terms:
        return base.date()
    day = named_day(terms[-1], now.date())
    if day and day < now.date() and terms[-1].startswith(("周", "星期", "礼拜")):
        day += timedelta(days=7)
    return day


def original_time(old: str, trigger: datetime, now: datetime) -> datetime | None:
    """For an unlinked alarm only accept a time explicitly present in the source."""
    token = _normalized(old)
    clocks = list(_CLOCK.finditer(token))
    if len(clocks) != 1:
        return None
    hour, minute = _clock(clocks[0], trigger)
    day = _date(token, trigger, now)
    if not day:
        return None
    event = trigger.replace(
        year=day.year, month=day.month, day=day.day, hour=hour, minute=minute, second=0, microsecond=0
    )
    return event if event >= trigger else None


def matches_origin(text: str, event: datetime, now: datetime) -> bool:
    """Time qualifiers before the change describe the original event."""
    text = _normalized(text)
    change = CHANGE.search(text)
    if not change:
        return False
    origin = text[: change.start()]
    if _date(origin, event, now) != event.date():
        return False
    clocks = list(_CLOCK.finditer(origin))
    return not clocks or _clock(clocks[-1], event) == (event.hour, event.minute)


def supports_change(*, text: str, when: str, event: datetime, target: datetime, now: datetime) -> bool:
    """A quote must support both the new day and clock, or an explicit relative change."""
    if (
        not when.strip()
        or when not in text
        or target.tzinfo is None
        or target.utcoffset() != now.utcoffset()
    ):
        return False
    if target.microsecond or target.second:
        return False
    phrase = _normalized(when)
    sentence = _normalized(text)
    change = CHANGE.search(sentence)
    if not change:
        return False
    if not matches_origin(text, event, now):
        return False
    clocks = list(_CLOCK.finditer(phrase))
    if clocks:
        # A quote of “六点” also covers “六点钟”. Use the actual final period and
        # require both number tokens so “六点” cannot stand in for “十六点” or “六点半”.
        last = list(_CLOCK.finditer(sentence))[-1]
        if last["hour"] != clocks[-1]["hour"] or last["minute"] != clocks[-1]["minute"]:
            return False
        return (target.hour, target.minute) == _clock(last, event) and _date(
            sentence, event, now
        ) == target.date()
    durations = _DURATION.findall(phrase)
    if durations:
        if _CLOCK.search(sentence[change.end() :]):
            return False
        minutes = 0
        for count, unit in durations:
            multiplier = {"小时": 60, "钟头": 60, "分钟": 1, "刻钟": 15, "天": 1440}[unit]
            minutes += multiplier * (0.5 if count == "半" else _number(count))
        earlier = bool(re.search(r"提前|提早|往前|前移|早(?=[半一二三四五六七八九十\d])", sentence))
        later = bool(re.search(r"推迟|延迟|延后|顺延|推后|晚了?|往后|后移", sentence))
        return earlier != later and target == event + timedelta(minutes=-minutes if earlier else minutes)
    return bool(
        _DAY.search(phrase)
        and not _CLOCK.search(sentence)
        and _date(phrase, event, now) == target.date()
        and target.time() == event.time()
    )
