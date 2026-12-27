"""中文短反应分类。只为已确认重叠的播报提供保守的附和证据。

模型取自 Project Alicization 的 overlap_textclf_v3en，按本地输入域裁剪。
模型来源及变更见 NOTICE 与 tools/dialogue_eval/project_overlap.py。
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from bisect import bisect_left
from functools import lru_cache
from pathlib import Path

_SPACE = re.compile(r"""[\s。、,.!?…・「」『』()\[\]【】"':;~〜]+""")
_LENGTHS = (1, 2, 3, 4, 6, 8, 12, 20)
# 模型也会给「确认」「好的，打开微信」低打断概率。限定可由模型消费的语义范围，
# 问句、独立答复、授权、续说、否定和对播报的控制仍走各自原有通道。
_REACTION = re.compile(
    r"[嗯恩唔噢哦喔啊哇呀欸诶哎呃哼嚯哟嗷哈嘿呵咦]*"
    r"(?:[哈嘿呵]{2,}|对{2,4}|(?:原来)?(?:是?这样子?[啊呀哦啦哇]?|如此)|(?:我)?在听(?:着呢|呢|啊|呀)?|"
    r"(?:我)?听着呢|(?:可?真[是的]?|好|太|这么|还挺|挺|也太|非常|超级|蛮)?"
    r"(?:厉害|精彩|棒|有意思|有道理|有趣|好笑|酷|赞|学到了)[了啦啊呀哦哇耶]?)"
)
# 流式字幕可能只有半个词。延迟判断不会改变最终文本，下一次转写随时可以接管。
_OPENING = re.compile(
    r"(?:[嗯恩唔噢哦喔啊哇呀欸诶哎呃哼嚯哟嗷哈嘿呵咦]|原来|我在|我听着|这样|是这样|对对|好[有友]|可?真[是的]?有|太厉)"
)


@lru_cache(maxsize=1)
def _model() -> tuple[frozenset[str], float, dict[str, float]] | None:
    try:
        data = json.loads(Path(__file__).with_name("overlap_zh.json").read_bytes())
        return (
            frozenset(data["alphabet"]),
            float(data["bias"]),
            {name: float(value) for name, value in data["weights"].items()},
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _probability(
    words: str, end: str, seconds: float, sustained: bool, bias: float, weights: dict[str, float]
) -> float:
    """保留原中文头的长度分桶、首尾形态、字频、双字频和时长特征。"""
    size = len(words)
    score = bias + weights.get(f"END:{end}", 0) + weights.get(f"LEN:{bisect_left(_LENGTHS, size)}", 0)
    score += weights.get(f"W:{words}", 0)
    for n in range(1, min(size, 3) + 1):
        score += weights.get(f"P{n}:{words[:n]}", 0) + weights.get(f"S{n}:{words[-n:]}", 0)
        if n <= 2:
            score += weights.get(f"S{n}{end}:{words[-n:]}", 0)
            score += sum(weights.get(f"G{n}:{words[i : i + n]}", 0) for i in range(size + 1 - n))
    score += weights.get("NUM:dur", 0) * seconds + weights.get("NUM:sustained", 0) * sustained
    return 1.0 / (1.0 + math.exp(-max(-80.0, min(80.0, score))))


def is_backchannel(text: str, seconds: float, *, partial: bool) -> bool:
    if not 0 < seconds <= 2.0 or len(text) > 32:
        return False
    raw = unicodedata.normalize("NFKC", text).strip()
    words = _SPACE.sub("", raw)
    if not 1 <= len(words) <= 8 or "?" in raw:
        return False
    if not _REACTION.fullmatch(words) and not (partial and _OPENING.match(words)):
        return False
    head = _model()
    if head is None or not head[0].issuperset(words):
        return False
    tail = raw[raw.rfind(words[-1]) + 1 :]
    if "!" in tail:
        end = "x"
    elif "," in tail or "、" in tail:
        end = "c"
    elif "..." in tail:
        end = "e"
    else:
        end = "p" if tail else "n"
    sustained = seconds >= 1.2
    probability = _probability(words, end, seconds, sustained, head[1], head[2])
    # 先给低置信的字幕半句补全机会，最终消费要求更强的证据。
    return probability < (0.32 if partial else 0.12)
