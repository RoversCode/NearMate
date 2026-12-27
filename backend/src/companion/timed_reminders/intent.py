"""Local distinctions between rescheduling an event and commanding a reminder."""

from __future__ import annotations

import re
from datetime import datetime
from typing import TYPE_CHECKING

from companion.text.speech_variants import comparison_text

if TYPE_CHECKING:
    from companion.session.context import SessionMessage

CHANGE = re.compile(
    r"改(?:签|期|[到为在成]|时间|了|至)|调(?:整[到为至]|到|整成|至)|挪(?:到|至|了)|换(?:成|到)|变(?:成|到|更[为到])|"
    r"(?:要|会|得|将|再)?[晚早](?=[半一二三四五六七八九十\d].{0,3}(?:小时|分钟|刻钟))|推迟|延迟|延后|顺延|推后|推到|提前|提早|往[前后]|[前后]移|重新定|改约|现在(?:是|定在)|"
    r"不[是对].{0,16}(?:改|是|点)|[改定]在"
)
_VETO = re.compile(
    r"(?:不[用要必]|别|不准|无需|先不|暂不|不想).{0,7}(?:提醒|闹钟|同步|调|改|动)|(?:提醒|闹钟).{0,5}(?:不动|不变|不用|别|照旧|不改|保持|不调)"
)
_CANCEL = re.compile(
    r"取消|不[办去开]了|(?:时间|计划|安排|照旧).{0,3}(?:不变|没变|照旧|保持)|维持原|作废|算了|先别|不对[。！! ]*$|没改|说错了[。！! ]*$"
)
_UNCERTAIN = re.compile(
    r"假[设如]|如果|要是|万一|想把|想改|还没通知|上周|上星期|上个月|昨天|前天|可能|也许|大概|或许|没准|打算|不确定|还没定|考虑|暂定|好像|估计|希望|建议|计划把|能不能|"
    r"要不要|(?:跟|与|和)我(?:无关|没关系)|不关我的事|不是我的|我不参加|我(?:同事|朋友|同学|领导)的|[吗么？?]|改不改|能否|是否|据说|听说|[他她]说[他她]|[他她]的|[“”「」]|举例|比如|假装|翻译|台词"
)
_REQUEST = re.compile(r"提醒|闹[铃钟]|计时|倒数|喊我|叫我|通知我")
_EXPLICIT = re.compile(
    r"提醒|闹[铃钟]|设.{0,3}(?:定时|计时|倒数)|倒计时|计时器|[叫喊催]醒?(?:一?下|一声)?我|通知(?:一下)?我|到点.{0,3}说|叫我|"
    r"\b(?:remind me|alarm|timer|notify me|wake me)\b",
    re.IGNORECASE,
)
_REPORTED = re.compile(
    r"(?:刚|刚才|昨天|已|之前|他|她|又)提醒(?:过|了)?我|提醒我说|提醒过我|提醒我了|你提醒我的是|别再提醒|不[用要]提醒"
)
_BARE = re.compile(
    r"^(?:不对|啊|哦|等下|其实|哎|还是|再|那就|就|[ ，,。])*(?:改[成为到在]|推迟|延后|提前|换成|不对)"
)
_YES = re.compile(
    r"(?:好[的啊]?|可以|行|那就|请|帮我|麻烦你|好那就)?(?:确认)?(?:同步(?:调整|修改|改一下)?(?:一下)?(?:这[条个])?提醒|把提醒(?:也|一起)同步|确认调整提醒)(?:吧|一下|了)?"
)
_NO = re.compile(
    r"(?:(?:先|就)?(?:不用|不要|别|不)(?:同步|调整|改|动)(?:这[条个])?提醒|提醒(?:先)?(?:不用改|不用调|不变|别动|不改|保持原样)|保留原提醒)(?:吧|了)?"
)


def choice(text: str) -> bool | None:
    if len(text) > 35:
        return None
    line = re.sub(r"[\s，,。.!！]", "", comparison_text(text))
    if _YES.fullmatch(line):
        return True
    if _NO.fullmatch(line):
        return False
    return None


def can_create(text: str) -> bool:
    text = comparison_text(text)
    return bool(_EXPLICIT.search(text) and not _REPORTED.search(text) and not _VETO.search(text))


def creation_clarification(history: tuple[SessionMessage, ...], now: datetime) -> bool:
    """A reply can fill a missing slot of an explicit, recent request."""
    if len(history) < 2:
        return False
    user, question = history[-2:]
    if (
        user.role != "user"
        or question.role != "assistant"
        or not can_create(user.content)
        or len(question.content) > 180
        or question.created_at.tzinfo != now.tzinfo
    ):
        return False
    return 0 <= (now - question.created_at).total_seconds() < 180 and bool(
        re.search(
            r"几[点时分]|多久|多长时间|什么时候|哪[天个一]|提醒.{0,4}(?:什么|具体)",
            comparison_text(question.content),
        )
    )


def event_only(text: str, action: object) -> bool:
    """Never infer consent to mutate a reminder merely from a calendar change."""
    text = comparison_text(text)
    if action == "dismiss":
        return False
    if action == "cancel" and re.search(r"(?:不必|不用|不要|别)(?:再)?提醒", text):
        return False
    if re.fullmatch(r"(?:好[吧的啊]?|行|对|嗯+|收到|好的呀|可以)[\s!！。,.，]*", text.strip()):
        return True
    return bool(
        _VETO.search(text) or (revision(text) and (not _REQUEST.search(text) or _REPORTED.search(text)))
    )


def revision(text: str) -> bool:
    return bool(CHANGE.search(text) or _VETO.search(text) or _CANCEL.search(text))


def may_match(text: str) -> bool:
    return bool(
        CHANGE.search(text)
        and not _UNCERTAIN.search(text)
        and not _CANCEL.search(text)
        and not _REQUEST.search(text)
        and not _VETO.search(text)
    )


def continuation(text: str) -> bool:
    return bool(_BARE.search(text.strip()))
