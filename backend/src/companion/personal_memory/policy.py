"""只从用户亲口说出或键入的单句里识别明确指令和高置信度偏好。"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

from companion.text.speech_variants import comparison_text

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
    if withhold(value) and not other_frame(value) and not re.match(r"^(?:请)?(?:别|不要)记住.+", value):
        return "withdraw", ""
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


def local_intent(text: str) -> tuple[str, str] | None:
    """Treat a non-retention boundary as withdrawal, including a negated save with a named object."""
    if withhold(text) and not other_frame(text):
        return "withdraw", ""
    return command(text)


def conflict_matcher(text: str) -> Callable[[str], bool] | None:
    """只匹配称呼和明确相反的偏好。一般查询不必对每一条做规范化。"""
    if re.search(r"[?？]|什么|怎么|哪个|哪种|[吗么呢]$", text):
        return None
    a = key(text)
    if _NICKNAME.fullmatch(a):
        return lambda b: bool(a != b and _NICKNAME.fullmatch(b))
    match = re.fullmatch(r"我(不)?(喜欢|爱喝|爱吃)(.+)", a)
    if not match:
        return None
    opposite = "我" + ("" if match[1] else "不") + match[2] + match[3]
    return lambda b: b == opposite


def conflicts(text: str, existing: str) -> bool:
    match = conflict_matcher(text)
    return bool(match and match(key(existing)))


def always_relevant(text: str) -> bool:
    """称呼和表达风格不受当前问题话题的限制。"""
    if not _GLOBAL_STYLE.search(text):
        return False
    if re.search(
        r"在.{1,20}(?:时|里|场合|期间)|(?:开会|出差|读书会|工作|打字|语音)时|如果|仅限|英文名|中文名", text
    ):
        return False
    return bool(
        re.search(
            r"^(?:(?:请你?|希望你|我希望你|以后|今后|平时|我喜欢|我偏好|我习惯|默认|你|尽量|始终|用|我的))*"
            r"(?:叫我|称呼我|我的名字|我叫|说话|回复|回答|中文|英文|简体中文|繁体中文|简明|简短|分点|语言偏好)"
            r"|^(?:my name|call me |(?:please )?(?:reply|respond)|i prefer .{0,12}answers?)",
            text,
            re.IGNORECASE,
        )
    )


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


def make_relevance_scorer(query: str) -> Callable[[str], int]:
    """每轮只解析一次问题。只有当前请求使用这个匹配器，不跨角色缓存正文。"""

    if len(query) > 16384:
        query = query[:8192] + " " + query[-8192:]
    terms = tokens(query)
    topics = [fact for question, fact in _TOPICS if question.search(query)]
    broad = _BROAD.search(query)

    def score(text: str) -> int:
        matches = len(tokens(text) & terms)
        related = any(fact.search(text) for fact in topics)
        preferred = always_relevant(text) or (broad and _PREFERENCE.fullmatch(text))
        return 3 * matches + 2 * int(related) + int(bool(preferred))

    return score


# This gate is applied before forming an online job and again to model output.
# Time words and punctuation are intentionally allowed here, unlike the v1 single-line preference matcher.
_SENSITIVE = re.compile(
    r"病历|看病|确诊|疾病|医院|诊断|就医|医生|手术|住院|药物|处方|治疗|胰岛素|抑郁|患有|性取向|性生活|"
    r"宗教|政治倾向|收入|工资|手机号|电话号码|家庭地址|门牌|护照|银行账户|密保|信用卡|助记词|"
    r"医疗|复诊|初诊|门诊|挂号|牙科|牙医|诊所|服药|吃药|过敏|怀孕|体检|肿瘤|疫苗|健康状况|慢性病|艾滋|自杀|自残|"
    r"\b(?:medical|dentist|dental|clinic|prescription|diagnos\w*|disease|medication|passport|bank details|phone number|health|allerg\w*|"
    r"salary|diagnosed|hospital|therap\w*|password|private key|ssn|token|pin code)\b|"
    r"\b(?:ghp|github_pat|xox[barp])[-_][\w-]+|[A-Za-z0-9_-]{32,}",
    re.IGNORECASE,
)
_WITHHOLD = re.compile(
    r"(?:别|不要|不用|不准|不能|不许|不想让你|不需要)(?:你|帮我|再|把.*?|给我)?(?:记住|记下|记录|留到下次|保存|存入|存下来|(?:写进|写入|放进|放到|存到|加入)(?:你的|我的)?(?:长期)?记忆|记了|记这|记我|记(?=[，,。！\s]|$))"
    r"|(?:仅限|只限|只在|就这次)(?:这次|本次|当前)(?:聊天|会话|对话)|不要留痕|不留记录|别往心里记"
    r"|\b(?:do not|don't|never) (?:save|remember|store|record)\b|off the record",
    re.IGNORECASE,
)
_NO_ASK = re.compile(
    r"(?:别|不要|不必|不用|不准|不想|先不|暂时不)(?:你|主动|再|继续|来|一直|老|总是|追|跟我){0,5}(?:问|聊|提|催|打扰|关心|提醒)"
    r"|等我(?:自己|主动)?(?:讲|说|提|告诉)|(?:我|由我)(?:自己|主动)(?:说|提)|(?:do not|don't|never) (?:bring up|ask|remind)",
    re.IGNORECASE,
)
_OTHER_FRAME = re.compile(
    r"照着我说的|翻译(?:下|一|这|成)|听写|代.{0,6}回答|替.{0,6}(?:回答|说|查)|台词|扮演|角色扮演|读一段|"
    r"假设|假如|开玩笑|练习翻译|举个例子|念.{0,6}回信|不代表我|\b(?:role.?play|pretend|translate|dictation|hypothetical)\b",
    re.IGNORECASE,
)
_REVISION = re.compile(
    r"^(?:啊|嗯|哦|呃|哎|唉|等下|等一下|等会儿|等等|抱歉|刚才|上面|其实|那|我|[\s，,。])*(?:不对|不是|别记|说错|听错|弄错|口误|更正|纠正|改口|撤回|作废|取消|开玩笑)"
    r"|改(?:到|成|为)|不再|推迟|推到|取消了|不是我|别算我|\b(?:actually|correction|i meant|rescheduled)\b",
    re.IGNORECASE,
)


_OTHER_PERSON = (
    r"(?:同学|朋友|室友|同事|客户|老板|学生|邻居|师傅|老师|同伴|同桌|同事家人|"
    r"女友|男友|男朋友|女朋友|爱人|妻子|丈夫|太太|老婆|老公|儿子|女儿|孩子|"
    r"爸(?:爸)?|妈(?:妈)?|父亲|母亲|奶奶|爷爷|姥姥|姥爷|外婆|外公|阿姨|姑姑|舅舅|"
    r"[表堂师干]?[兄弟姐妹哥]{1,2}|亲戚|别人|对方|他(?:们)?|她(?:们)?)"
)
_INDEPENDENT_SUBJECT = re.compile(r"^(?:(?:我|用户)(?:家|的)?|咱们?的?)?" + _OTHER_PERSON + r"(.+)$")
_REASSIGNED = re.compile(
    r"(?:说|讲|提|指|描述)(?:的|到的|的是指)(?:那个人|那位|那个|那件事|那句)?(?:其实|明明|原来)?(?:是|指)(?:我|咱|用户)?的?"
    + _OTHER_PERSON
    + r"|(?:说|讲|指|提到)的?(?:并)?不是我(?:自己|本人)?|不是我(?:自己|本人)(?:[，。,.！!]|$)"
    r"|(?:刚才|刚刚|前面|那句|上句).{0,10}我(?:帮|替).{1,10}(?:说|念|答)的"
    r"|(?:i meant|i was talking about) (?:my (?:friend|sister|brother|colleague)|him|her|them)\b",
    re.IGNORECASE,
)


def reassigned(text: str) -> bool:
    """An explicit change of speaker revokes the previous evidence before contacting the provider."""
    return bool(_REASSIGNED.search(text))


def third_party_only(text: str) -> bool:
    # “同事聚餐”是集体活动名，“同事的聚餐”仍按第三方处理。
    if re.match(r"^(?:同事|同学|朋友)(?:聚餐|聚会)(?:的?时间)?(?:改|调整|提|挪|推|延|顺)", text.strip()):
        return False
    match = _INDEPENDENT_SUBJECT.match(text.strip())
    if not match or re.search(r"我|用户|咱|一起|共同", match[1]):
        return False
    # Include shared experiences and relationships, exclude somebody else's standalone biography.
    return bool(
        re.search(
            r"喜欢|偏爱|爱[吃喝听看]|讨厌|习惯|(?:不|只)[吃喝]|要去|打算|准备|出差|计划|要到|"
            r"(?:周|月|明天|今天|后天).{0,6}(?:去|来|飞|搬|做)|改了|搬家|改到|住在|去过|出生|叫|名字|在读|就职",
            match[1],
        )
    )


def withhold(text: str) -> bool:
    return bool(_WITHHOLD.search(clean(text)))


def no_ask(text: str) -> bool:
    return bool(_NO_ASK.search(clean(text)))


def other_frame(text: str) -> bool:
    return bool(_OTHER_FRAME.search(text))


def frame_length(text: str) -> int:
    if re.search(r"结束.{0,6}(?:扮演|演戏|翻译|练习|听写)|(?:扮演|台词|听写).{0,10}(?:结束|到这)", text):
        return 0
    if re.search(
        r"几轮|接下来.{0,3}(?:都|一直)|角色扮演|我(?:扮)?演|剧本|台词|role.?play", text, re.IGNORECASE
    ):
        return -1
    return 1


def ends_frame(text: str) -> bool:
    return bool(
        re.search(r"回到我本人|回到现实|退出角色|停止扮演|换个话题|不演了|翻译结束|下面说我自己", text)
    )


def revises(text: str) -> bool:
    return bool(_REVISION.search(text))


def eligible_text(text: str) -> bool:
    if not text or len(text) > 6000 or not text.strip():
        return False
    value = unicodedata.normalize("NFKC", comparison_text(text))
    return not (
        _PRIVATE.search(value)
        or _ACTION.search(value)
        or _SENSITIVE.search(value)
        or withhold(value)
        or reassigned(value)
        or third_party_only(value)
        or command(value)
    )


class Lexicon:
    """Per-revision lexical postings. No text retained beyond its originating index."""

    def __init__(self, texts: tuple[str, ...], always: frozenset[int]):
        self.size = len(texts)
        self.always = always
        self.by_word: dict[str, list[int]] = {}
        self.topics = [set() for _ in _TOPICS]
        self.preferences = set()
        for i, text in enumerate(texts):
            for term in tokens(text):
                self.by_word.setdefault(term, []).append(i)
            for j, (_, pattern) in enumerate(_TOPICS):
                if pattern.search(text):
                    self.topics[j].add(i)
            if _PREFERENCE.fullmatch(text):
                self.preferences.add(i)

    def scores(self, query: str) -> list[int]:
        if len(query) > 16384:
            query = query[:8192] + " " + query[-8192:]
        ranks = [0] * self.size
        for word in tokens(query):
            for i in self.by_word.get(word, ()):
                ranks[i] += 3
        relevant = set()
        for j, (pattern, _) in enumerate(_TOPICS):
            if pattern.search(query):
                relevant.update(self.topics[j])
        for i in relevant:
            ranks[i] += 2
        for i in self.always | self.preferences if _BROAD.search(query) else self.always:
            ranks[i] += 1
        return ranks
