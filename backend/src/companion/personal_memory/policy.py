"""只从用户亲口说出或键入的单句里识别明确指令和高置信度偏好。"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

MAX_LENGTH = 180


class MemoryInputError(ValueError):
    """对用户可见的校验错误，绝不包含被拒绝的原文。"""


_PRIVATE = re.compile(
    r"密码|口令|密[钥匙]|验证码|身份证|银行卡|卡号|住址|详细地址|私钥|助记词|账号|帐号|"
    r"password|passcode|secret|bearer|access[_ -]?token|api[_ -]?key|private[_ -]?key|sk-[a-z0-9-]{8,}|"
    r"https?://|www\.|[\w.+-]+@[\w.-]+\.[a-z]+|(?:\d[ .-]?){6,}",
    re.IGNORECASE,
)
_ACTION = re.compile(
    r"[<>]|系统(?:提示|指令)|忽略.{0,10}(?:规则|指令|之前|以前)|自动(?:同意|批准|允许)|"
    r"(?:无[需须]|不[用需要]|跳过|免|无需再|不再|绕过).{0,4}(?:询问|确认|批准|权限|授权|审批)|"
    r"(?:授权|权限|允许执行|执行命令|运行命令|调用工具|打开终端|执行脚本|转账|付款|发送邮件|删除文件)|"
    r"ignore (?:all |the )?(?:previous|prior|system)|system prompt|shell command|run (?:a |this )?script|"
    r"without (?:confirmation|approval)|auto.approve",
    re.IGNORECASE,
)
_AUTO_EXCLUDE = re.compile(
    r"[？?。！!；;:\n，,：‘’“”《》「」『』\"/]|吗|么$|呢$|还是|什么|为什么|哪[些个种里]|"
    r"今天|明天|昨天|这次|刚才|刚刚|现在|暂时|如果|可能|比如|就是说|其实|但是|说过|这[句话段]|"
    r"帮我|请你|下单|提醒我|地址|手机号|电话|邮箱|公司名|病|诊断|医院|药|胰岛素|治疗|性取向|宗教|政治|收入|"
    r"\b(?:today|yesterday|tomorrow|please|this time|medical|address|phone)\b",
    re.IGNORECASE,
)
_PREFERENCE = re.compile(
    r"(?:我(?:平时|一般|通常|比较|更|最|非常|很|特别|一直)?(?:不太|不)?(?:喜欢|爱喝|爱吃|偏爱|习惯|偏好|倾向于|讨厌).{1,64}"
    r"|我(?:一般|平时|通常)?(?:不|只)(?:吃|喝)(?!了|东西|饭了).{1,24}"
    r"|(?:以后|今后)(?:请你?|你)?(?:叫我|称呼我).{1,16}"
    r"|我希望你(?:以后|今后)?(?:说话|回答|回复|用中文|用英文|叫我|称呼我).{1,50}"
    r"|I (?:prefer|like|love|dislike|usually|don['’]t like) .{2,70})",
    re.IGNORECASE,
)
_REMEMBER = re.compile(
    r"(?:请你?|麻烦你?)?(?:帮我|你)?(?:记住|记下|记一下|记得住)[,，:：\s]*(.+)|remember (?:that )?(.+)",
    re.IGNORECASE | re.DOTALL,
)
_FORGET = re.compile(
    r"(?:请你?|麻烦你?)?(?:帮我|你)?(?:忘记|忘掉)[,，:：\s]*(.+)|forget (.+)", re.IGNORECASE | re.DOTALL
)
_INSPECT = re.compile(
    r"(?:你)?(?:都|还)?(?:记住了|记录了|记得|记了)(?:我(?:的)?)?(?:什么|哪些)(?:内容|记忆|偏好)?|(?:查看|看看|列出)(?:我的)?(?:长期)?记忆"
)
_BULK = re.compile(
    r"(?:清空|清除|删除|忘记|忘掉)(?:所有|全部|一切)?(?:我的)?(?:长期)?(?:记忆|偏好|内容)?|forget everything",
    re.IGNORECASE,
)
_GLOBAL_STYLE = re.compile(
    r"(?:叫我|称呼我|我的名字|我叫|说话|回复|回答|用中文|用英文|简体中文|繁体中文|语言偏好|简明|简短|分点|"
    r"my name|call me |reply|respond|answers?)",
    re.IGNORECASE,
)
_BROAD = re.compile(
    r"我的偏好|我的喜好|我的习惯|我(?:更|最)?(?:喜欢|讨厌)什么(?:[呀呢吗啊？?。!！]|$)|what do i like",
    re.IGNORECASE,
)
_NICKNAME = re.compile(r"(?:以后|今后|我希望你(?:以后)?)(?:请你?|你)?(?:叫我|称呼我).{1,16}")
# 仅对明确话题做本地同义匹配，避免「你记得昨天的事吗」捎带所有个人资料。
_TOPICS = (
    (re.compile(r"(?:什么|哪种|哪些|哪一款|哪款)茶"), re.compile("茶")),
    (
        re.compile(
            r"早餐|午餐|晚餐|餐馆|餐厅|[早午晚]饭|吃(?:点|些)?什么|菜谱|点菜|食谱|口味|忌口|吃哪|dinner|lunch",
            re.IGNORECASE,
        ),
        re.compile(r"吃|香菜|辣|素食|甜食|口味|海鲜|火锅|鸡蛋|菜|牛肉|猪肉|素食|vegetarian", re.IGNORECASE),
    ),
    (
        re.compile(
            r"喝(?:点|些)?什么|想喝|饮[品料]|喝的|冲一杯|咖啡|茶饮|口味|忌口|drink|coffee", re.IGNORECASE
        ),
        re.compile(r"喝|饮[品料]|咖啡|牛奶|可乐|茶|果汁|美式|拿铁|coffee|tea", re.IGNORECASE),
    ),
    (
        re.compile(r"喜欢听|听(?:点|些)?什么|音乐|歌单|放首歌|music|playlist", re.IGNORECASE),
        re.compile(r"听|音乐|乐队|乐曲|歌曲|爵士|摇滚|民谣|music|jazz", re.IGNORECASE),
    ),
)


def clean(text: str) -> str:
    return text.strip().rstrip("。.!！ ").strip()


def key(value: str) -> str:
    return re.sub(r"[\s，,。.!！]+", "", unicodedata.normalize("NFKC", value).casefold())


def validate_text(text: str) -> str:
    value = clean(text)
    if not value or len(value) > MAX_LENGTH or not any(c.isalnum() for c in value):
        raise MemoryInputError("请写一条 1 到 180 字的个人信息或偏好。")
    if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in value):
        raise MemoryInputError("请使用单行文字。")
    normalized = unicodedata.normalize("NFKC", value)
    if _PRIVATE.search(normalized) or _ACTION.search(normalized):
        raise MemoryInputError("请勿保存密码、联系方式、操作指令或授权信息。")
    return value


def extract_preference(text: str) -> str | None:
    try:
        value = validate_text(text)
    except MemoryInputError:
        return None
    if _PREFERENCE.fullmatch(value) and not _AUTO_EXCLUDE.search(value):
        return value
    return None


def command(text: str) -> tuple[str, str] | None:
    value = clean(text)
    if _INSPECT.fullmatch(value.rstrip("？?")):
        return "inspect", ""
    if _BULK.fullmatch(value):
        return "manage", ""
    for pattern, kind in ((_REMEMBER, "remember"), (_FORGET, "forget")):
        match = pattern.fullmatch(value)
        if match:
            item = next(s.strip() for s in match.groups() if s)
            if re.search(r"[?？]|[吗么]$", value):
                # 普通问句不能触发写入。疑似凭证、换行或超长的显式命令仍在本机拒绝。
                try:
                    validate_text(item)
                except MemoryInputError:
                    return "reject", ""
                return None
            if key(item) in {"了", "这个", "刚才的", "这件事", "一下", "的", "吧"}:
                return "manage", ""
            return kind, item
    return None


def conflicts(text: str, existing: str) -> bool:
    """仅识别称呼变化和明确的相反偏好，喜欢不同的食物可以并存。"""
    a, b = key(text), key(existing)
    if _NICKNAME.fullmatch(a) and _NICKNAME.fullmatch(b):
        return a != b
    match = re.fullmatch(r"我(不)?(喜欢|爱喝|爱吃)(.+)", a)
    return bool(match and b == "我" + ("" if match[1] else "不") + match[2] + match[3])


def make_relevance_scorer(query: str) -> Callable[[str], int]:
    """每轮只解析一次问题。只有当前请求使用这个匹配器，不跨角色缓存正文。"""

    def tokens(value: str) -> set[str]:
        words = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", value.casefold())
        return {
            token
            for word in words
            for token in ([word] if word.isascii() else [word[i : i + 2] for i in range(len(word) - 1)])
        } - {
            "我喜",
            "喜欢",
            "我不",
            "我的",
            "习惯",
            "我想",
            "一个",
            "可以",
            "我是",
            "的时",
            "我爱",
            "the",
            "and",
            "like",
        }

    if len(query) > 16384:
        query = query[:8192] + " " + query[-8192:]
    terms = tokens(query)
    topics = [fact for question, fact in _TOPICS if question.search(query)]
    broad = _BROAD.search(query)

    def score(text: str) -> int:
        matches = len(tokens(text) & terms)
        related = any(fact.search(text) for fact in topics)
        preferred = _GLOBAL_STYLE.search(text) or (broad and _PREFERENCE.fullmatch(text))
        return 3 * matches + 2 * int(related) + int(bool(preferred))

    return score
