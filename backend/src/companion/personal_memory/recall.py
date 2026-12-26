"""Scope, time and topic handling for one bounded, local voice query."""

from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING

from companion.personal_memory.dates import named_day
from companion.personal_memory.policy import (
    Lexicon,
    always_relevant,
    conflict_matcher,
    key,
    other_frame,
    tokens,
    withhold,
)
from companion.personal_memory.records import Document, Entry

if TYPE_CHECKING:
    from companion.personal_memory.semantic import SemanticRecall

_OTHER = re.compile(
    r"(?:帮|替|给|为了|为|是给)(?:我|咱|他|她)?的?(?:爸|妈|父亲|母亲|老板|叔叔|阿姨|爷爷|外公|外婆|奶奶|同学|弟弟|妹妹|哥|姐|朋友|同事|客户|室友|顾客|孩子|客人|别人|同伴|小[一-龥])"
    r"|(?:给|为|替|帮).{0,12}(?:朋友|同学|同事|顾客|老人|新手|人群|儿童|的[人他她]|学生|客户|经理)"
    r"|(?:帮|替|为|给)(?:我|咱们?|他|她)?的?(?:[表堂师干][哥弟姐妹父母兄]|师傅|师父|老师|学[长妹弟姐]|男友|女友|邻居|外公|姑姑|舅舅|侄[子女]|亲戚)"
    r"|(?:给|帮|为|替).{1,12}[，, ](?:他|她|对方)(?:爱|要|想|希望|偏好|不)"
    r"|(?:他|她|朋友|室友|同事).{0,5}(?:想买|喜欢吃|让我帮|有什么忌口)|不是给我|别按我的|for my (?:friend|colleague)",
    re.IGNORECASE,
)
_OBJECTIVE = re.compile(
    r"通用|知识点|由哪[些几个]|(?:流程|做法|规范|标准|规定|要求|条件|手续|规律|机制|步骤|过程)(?:是|有|都|如何|怎样)"
    r"|如何.{0,16}(?:标准|规范|评分|规定|条例)|是(?:怎么|怎样|如何).{1,24}的[呀吗呢？?。 ]*$|从什么(?:时候|年代).{0,16}(?:流行|开始|出现|兴起)"
    r"|(?:有哪些|介绍).{0,15}(?:原则|构造|结构|发展史|规定|条件|成分|方法)|换个话题|科普|历史由来|原理|(?:什么|啥)是|起源|原产|发明|多[高长重深宽大远]|[数价含]量是多少|怎么翻译|用.{1,4}语怎么说|"
    r"(?:翻译?|译)成.{1,3}[语文]|有什么区别|为什么|从.{1,4}上讲|物理学|如何计算|怎么计算|怎么算|谁提出|怎么来[的着]|"
    r"哪[个一]年代|最早|有[多几][久长高大重远]|现在几点|(?:的|是什么)原因|是什么意思|是什么意[思义]|是什么时候发明|"
    r"属于.{1,10}吗|英文怎么拼|通常有什么特点|在.{0,5}中的定义|用英语|怎么读|解释一下|制作过程|"
    r"一般.{0,16}(?:需要|会有|有什么|有哪些|能否|要注意)|(?:入门|通用|常识|科普|基础).{0,12}(?:指南|教程|知识)|"
    r"有哪些(?:营养|成分|用途|功能|规定)|有什么(?:用|功能|作用|历史|好处|意义|营养)|星期几[?？呀啊 ]*$|产自|"
    r"地理上|科学上|百科|真的只有|who invented|where was .+ invented|what is the definition",
    re.IGNORECASE,
)
_PERSONAL = re.compile(
    r"我(?:自己|之前|以前|喜欢|讨厌|平时|通常|一般|的|能不能|昨天|当时|家)|我们|还记得|适合我|上次|跟我|和我|对我|按我|给我推荐|我想选|我该|我们当年|my (?:own|favorite)",
    re.IGNORECASE,
)
_LINK = re.compile(
    r"^(?:那|它|这个|那个|再来|还[有能]|能不能再|换[个一]|继续|照|具体|和之前|按[以旧我]|以前|上次|我还|我跟谁|咱们?上回|第一[个次回]|之前|接着)"
    r"|(?:呢|来着)[啊吧吗呀？?。!！]*$|老规矩|以前一样|哪种|哪类|跟谁|我之前|我平常|怎么陪我|什么时候开始|还有吗|哪[个天边]|怎么样|行不行|还记得吗|再换|几号|"
    r"^what about|another one|as before",
    re.IGNORECASE,
)
_RECENT = re.compile(
    r"(?:我|咱们|我们)?(?:最近|近期|这几天|这周|接下来|近来|最近的).{0,6}(?:什么|哪些|安排|忙|计划|发生|有事|近况)|我的近况|未完成|接下来要"
)
_MOMENTS = re.compile(r"有意义|意义很大|共同经历|重要(?:时刻|经历|的事)|难忘|里程碑|一起经历|值得纪念")
_HISTORY = re.compile(
    r"以前|之前|原来|当初|还记得|老家|曾经|那次|那时|当时|过去|回想|上回|上一次|last time|used to",
    re.IGNORECASE,
)
_CITY = re.compile(r"住在|住哪|现居|现在住|常住|居住|搬到|定居")
_PROFILE = re.compile(r"我的背景|自我介绍|我是做什么的|我从事什么|我的职业|你对我了解")
_OCCUPATION = re.compile(r"职业|工作是|从事|工程师|插画师|设计师|我是.{1,10}师|在读|就读于|研究生")
_VOICE = re.compile(r"语音|说话时|说话速度|口头|朗读|播报|通话")
_TEXT = re.compile(r"打字|文字|文本|书面")
_NAME = re.compile(r"叫我|怎么称呼我|我叫什么|我的名字|我的昵称")
_COMFORT = re.compile(r"压力|烦心|难受|好烦|沮丧|心情不好|情绪低落|有点累|很难过|伤心")
_STATUS = {
    "active": "已记录",
    "planned": "计划中，未确认结果",
    "ongoing": "进行中",
    "completed": "已完成",
    "cancelled": "已取消",
    "unknown": "结果未知",
}


_COMMON = tokens(
    "我家 以前 上次 之前 是我 你还 记得 你说 说过 后来 最爱 平时 通常 一直 平常 每次 一般 我的 你知 知道 说的 时候 希望 要求 应该 什么 喜欢 不喜 最喜 经常 习惯 想去 名字 叫什 怎么 还会 还要 那个"
)


def impersonal(q: str) -> bool:
    if _OTHER.search(q) and not re.search(r"我和|和我|一起|还记得|我们|我也", q):
        return True
    return bool(other_frame(q) or withhold(q) or (_OBJECTIVE.search(q) and not _PERSONAL.search(q)))


def inherits(q: str) -> bool:
    if len(q) > 32 or impersonal(q):
        return False
    if _LINK.search(q):
        return True
    # Pronouns, possessives and indirect questions without a new named topic often omit the referent.
    anaphora = re.search(
        r"它|他俩|她们|你还记得|你印象|没忘|记不记得|那个|那样|当时|一起说|头一|同样|照旧|照常|按平时|照平常|老样子",
        q,
    )
    request = re.search(r"哪|怎么|谁|多久|啥|什么|多少|几[号次个点月]|[?？]|挑|推荐|选|找|筛|合适", q)
    directed = re.search(r"我|咱|对[他她它]|按照|要求|偏好|习惯|适合|合适|平时|往常|照常|上回|总是", q)
    return bool(
        anaphora
        or (request and directed)
        or (
            len(q) <= 12
            and re.search(
                r"什么时候|哪儿|在哪|啥时候|几号|谁|几时|多久|怎么样|该怎么|什么好|该选|哪个比较好", q
            )
        )
    )


def shown_status(entry: Entry, today: date) -> str:
    if entry.kind != "event":
        return entry.status
    if entry.status == "planned" and entry.event_date and entry.event_date < today.isoformat():
        return "unknown"
    return entry.status


def _day(entry: Entry) -> date:
    return date.fromisoformat(entry.event_date or entry.observed_on or entry.created_at[:10])


def _label(entry: Entry, today: date, history: bool) -> str:
    if entry.kind == "event":
        when = entry.event_date or f"记录于{entry.observed_on or entry.created_at[:10]}"
        status = _STATUS[shown_status(entry, today)]
        text = f"【{when}·{status}】{entry.text}"
    else:
        text = entry.text
    if entry.scope and entry.scope not in text:
        text = f"【限{entry.scope}】{text}"
    if entry.avoid_asking:
        text = f"【不主动追问】{text}"
    if history and entry.previous:
        prior = entry.previous[-1]
        text += f"（{prior.until}前的旧记录，已失效：{prior.text}）"
    return text


class RecallIndex:
    """Prepared once per revision, immutable and safe to rank without the writer's lock."""

    def __init__(self, doc: Document):
        self.extended = doc.version == 2
        self.rows = doc.entries if doc.recall_enabled else []
        self.texts = tuple(e.text for e in self.rows)
        self.keys = tuple(key(t) for t in self.texts)
        self.always = frozenset(
            i
            for i, e in enumerate(self.rows)
            if e.global_scope
            or (not e.observed_on and not e.scope and e.kind != "event" and always_relevant(e.text))
        )
        self.voice = frozenset(
            i for i, e in enumerate(self.rows) if e.kind == "interaction" and _VOICE.search(e.scope)
        )
        self.text = frozenset(
            i for i, e in enumerate(self.rows) if e.kind == "interaction" and _TEXT.search(e.scope)
        )
        # A channel can also be just one condition in a narrower instruction.
        self.channel_only = frozenset(
            i
            for i in self.voice | self.text
            if re.fullmatch(
                r"(?:(?:打字|文字|语音|口头|朗读|播报|说话|文本|书面|通话|和|或|与|、|/|回复|回答|聊天|对话|交流|时|中|的|模式|场景|下|期间|仅限))+",
                self.rows[i].scope,
            )
        )
        self.lexicon = Lexicon(
            tuple(f"{e.text} {e.topic} {e.scope}" if e.topic or e.scope else e.text for e in self.rows),
            self.always,
        )
        self.scopes = {i: tokens(e.scope) for i, e in enumerate(self.rows) if e.scope}
        self.strict = {
            i
            for i in self.scopes
            if self.rows[i].kind == "interaction"
            or _NAME.search(self.texts[i])
            or re.search(
                r"出差|旅游|上班|工作时|坐[车船]|飞机|高铁|火车|学校|开会|周末|平日|晚上|早晨|早上|睡前|仅限|只在|如果|场合|期间|时$",
                self.rows[i].scope,
            )
        }
        self.events = {i: _day(e) for i, e in enumerate(self.rows) if e.kind == "event"}
        self.moments = {i for i, e in enumerate(self.rows) if e.important}
        self.city = {i for i, e in enumerate(self.rows) if _CITY.search(e.text + e.topic)}
        self.names = {i for i, e in enumerate(self.rows) if _NAME.search(e.text + e.topic)}
        self.profession = {
            i for i, e in enumerate(self.rows) if e.kind == "profile" and _OCCUPATION.search(e.text)
        }
        self.care = {
            i
            for i, e in enumerate(self.rows)
            if e.kind == "interaction" and _COMFORT.search(e.text + e.scope)
        }

    def changes_subject(self, query: str, previous: str) -> bool:
        """An explicit new subject in the confirmed topic index wins over an apparent pronoun."""
        if not self.texts:
            return False
        current = tokens(query) - _COMMON
        before = tokens(previous) - _COMMON

        def targets(terms: set[str]) -> set[int]:
            return {i for term in terms for i in self.lexicon.by_word.get(term, ()) if i not in self.always}

        named = targets(current)
        return bool(named and named.isdisjoint(targets(before)))

    def select(
        self,
        engine: SemanticRecall,
        query: str,
        today: date,
        *,
        source: str = "",
        hidden: frozenset[str] = frozenset(),
    ) -> list[str]:
        if not self.texts or not query.strip():
            return []
        q = str(query)[:4096]
        personal = not impersonal(q)
        history = bool(_HISTORY.search(q))
        general = set(self.always)
        if source == "final_asr":
            general.update(self.voice & self.channel_only)
        if source == "text_input":
            general.update(self.text & self.channel_only)
        eligible = set(general)
        boost: dict[int, float] = {}
        if personal:
            ranked = engine.rank(self, q, self.texts, lexicon=self.lexicon, voice=source == "final_asr")
            for n, i in enumerate(ranked):
                boost[i] = 1 / (1 + n * 0.25)
            eligible.update(ranked)
            if self.events:
                recent = bool(_RECENT.search(q))
                day = named_day(q, today)
                for i, dt in self.events.items():
                    delta = (dt - today).days
                    if day == dt:
                        eligible.add(i)
                        boost[i] = 2.0
                    elif recent and -14 <= delta <= 30 and self.rows[i].status != "cancelled":
                        eligible.add(i)
                        boost[i] = max(boost.get(i, 0), 1 / (1 + abs(delta) * 0.08))
                    elif delta < -45 and not history and i not in self.moments and not self.rows[i].pinned:
                        eligible.discard(i)
            if _MOMENTS.search(q):
                eligible.update(self.moments)
            if _CITY.search(q):
                eligible.update(self.city)
            if _NAME.search(q):
                eligible.update(self.names)
            if _PROFILE.search(q):
                eligible.update(self.profession)
            if _COMFORT.search(q):
                eligible.update(self.care)
        qterms = tokens(q) if self.scopes else set()
        opposite = conflict_matcher(q)
        scored = []
        for i in sorted(eligible):
            row = self.rows[i]
            if row.id in hidden or (opposite and opposite(self.keys[i])):
                continue
            if i in self.scopes and i not in general:
                if (
                    i in self.voice
                    and i not in self.text
                    and source == "text_input"
                    and not _VOICE.search(q)
                ) or (
                    i in self.text and i not in self.voice and source == "final_asr" and not _TEXT.search(q)
                ):
                    continue
                if (
                    i in self.strict
                    and row.scope not in q
                    and not self.scopes[i].intersection(qterms)
                    and not (i in self.care and _COMFORT.search(q))
                ):
                    continue
            score = boost.get(i, 0.85)
            if i in general:
                score += 0.5
            if row.important:
                score += 0.24
            if row.pinned:
                score += 1.2
            if i in self.events:
                age = max(0, (today - self.events[i]).days)
                if not row.important and not history:
                    score /= 1 + age / 40
            scored.append((score, i))
        scored.sort(key=lambda item: item[0], reverse=True)
        limit = 6 if not self.extended or history or _RECENT.search(q) else 3
        result = []
        remaining = 480
        for _, i in scored:
            item = _label(self.rows[i], today, history)
            if len(item) <= remaining:
                result.append(item)
                remaining -= len(item)
            if len(result) >= limit:
                break
        return result
