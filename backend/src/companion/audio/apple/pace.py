"""Estimate only the playout reserve. Never modify text, sampling or PCM."""

from __future__ import annotations

from dataclasses import dataclass
import re

_TAGS = re.compile(r"\[[^\[\]]{1,60}\]|<\|speaker:\d+\|>")
_UNITS = re.compile(r"[a-zA-Z]+(?:['’][a-zA-Z]+)?|\d|[^\W\d_]|[。！？，、；：.!?,;:]")


def spoken_budget(text: str) -> float:
    """Estimate milliseconds of speech, ignoring bracketed delivery cues."""
    text = _TAGS.sub("", text)
    tokens = _UNITS.findall(text)
    duration = 265.0
    for i, tok in enumerate(tokens):
        if tok[0].isascii() and tok[0].isalpha():
            duration += min(1200, 242 * len(tok)) if tok.isupper() else 260 + min(19 * len(tok), 180)
        elif tok.isdigit():
            duration += 286
        elif tok.isalnum():
            duration += 225
        elif i == len(tokens) - 1:
            duration += 155
        elif tok in "。！？!?":
            duration += 480
        elif tok in ".:：" and i and tokens[i - 1].isdigit() and tokens[i + 1].isdigit():
            duration += 200
        else:
            duration += 305
    # Several short clauses in a row leave less connected speech.
    breaks = len(re.findall(r"[，,、。！?!？]", text[:-1]))
    duration += max(0.0, breaks - len(text) / 12) * 180
    return min(duration, 120000.0)


def pause_allowance(
    text: str, estimate: float, *, expressive: bool = False, predicted_ms: float | None = None
) -> float:
    """Additional uncertainty for a slow generator. Never retain the text."""
    if estimate <= 0:
        return 0.0
    speech = _TAGS.sub("", text.strip())
    mix = bool(re.search(r"[a-zA-Z]", speech) and re.search(r"[\u3400-\u9fff]", speech))
    digits = len(re.findall(r"[0-9零一二三四五六七八九十百千万亿]", speech))
    stops = len(re.findall(r"[。？！!?]", speech[:-1]))
    commas = len(re.findall(r"[、，,:;：；]", speech))
    acronyms = len(re.findall(r"[A-Z]{2,}", speech))
    # A breath or syllabic reading of an abbreviation may vary by several
    # frames. Bound each contribution even on long pasted text.
    breaks = min(1550.0, max(0, stops + commas - 1) * 320.0 + stops * 250.0)
    numbers = min(600.0, digits * 70.0) if digits >= 3 else 0.0
    names = min(650.0, 350.0 * mix + acronyms * 140.0)
    style = min(0.15 * estimate, 960.0) if expressive else 0.0
    extra = 0.0
    if expressive and re.search(r"[\u3400-\u9fff]", speech):
        # 连续的短英语句子会拉低下一句中文的预计时长。仅在生成跟不上播放时，
        # 按字面估计补回一部分余量。数字、混读和外文专名可能逐字母念出。
        if predicted_ms is not None:
            extra = min(480.0, max(0.0, 1.05 * estimate - predicted_ms))
        latin = len(re.findall(r"[A-Za-z]+", speech))
        sequence = max(0, len(re.findall(r"\d", speech)) - 2)
        extra = min(1350.0, max(extra, 160.0 * sequence + 360.0 * latin))
    return min(260.0, estimate * 0.04) + breaks + numbers + names + style + extra


@dataclass(frozen=True, slots=True)
class Pace:
    """A short per-voice history of measured vs estimated duration. No retained audio or text."""

    ratios: tuple[float, ...] = ()
    deliveries: tuple[tuple[float, float], ...] = ()

    @property
    def faster_than_estimate(self) -> bool:
        """只有同一音色最近几段都短于字面时长时，才认为估计已有余量。"""
        return len(self.ratios) >= 2 and max(self.ratios[-3:]) < 1.0

    @property
    def steady(self) -> bool:
        """Only trust consecutive complete streams that almost kept up without buffering."""
        return len(self.deliveries) >= 2 and all(
            0.0 < rate <= 1.01 and 0.0 <= gap < 32.0 for rate, gap in self.deliveries
        )

    def record_delivery(self, decode_rtf: float, deficit_ms: float | None) -> Pace:
        if not decode_rtf or deficit_ms is None:
            return Pace(self.ratios)
        return Pace(self.ratios, (*self.deliveries[-2:], (decode_rtf, deficit_ms)))

    def after_pause(self, gap_s: float) -> Pace:
        # The speaker's articulation rate is still useful after an idle period.
        # The immediately preceding system load no longer predicts this request.
        return Pace(self.ratios) if gap_s > 15 else self

    def budget(self, estimate: float) -> float:
        scale = 1.12
        if len(self.ratios) >= 2:
            ordered = sorted(self.ratios)
            # Upper quartile plus a margin for changes in delivery and prosody.
            lo, rem = divmod(3 * (len(ordered) - 1), 4)
            value = ordered[lo] + (ordered[lo + 1] - ordered[lo]) * (rem / 4)
            scale = min(1.45, max(0.69, value + 0.1))
        return min(120000.0, estimate * scale)

    def breeze_limits(self, text: str, estimate: float) -> tuple[float, float | None]:
        """时长估计的保护范围，仅供持续慢于播放的单帧流使用。

        连续快速短句会低估下一句的时长，尤其是换语言、跨分句或逐字母朗读时。
        长段的字面估计已经计入标点，只有连续到包稳定才允许限制重复估计的停顿。
        """
        if estimate <= 0:
            return 0.0, None
        speech = _TAGS.sub("", text.strip())
        latin = re.search(r"[a-zA-Z]", speech)
        han = re.search(r"[\u3400-\u9fff]", speech)
        lower = 0.0
        if latin and not han:
            varied = re.search(r"[A-Z]{2,}|[0-9]|[?!,:…]", speech[:-1])
            lower = 1.18 if varied else 1.07
        elif han and not latin and re.search("[，,]", speech):
            lower = 1.13
        recent = max(self.ratios[-4:], default=0.0)
        if latin and recent > 1.16:
            lower = max(lower, min(1.85, recent + 0.16))
        upper = None
        if estimate >= 8000 and self.deliveries and max(self.ratios, default=0.0) < 1.15:
            upper = max(1.12 * estimate, self.budget(estimate) + 0.08 * estimate)
        return lower * estimate, upper

    def observe(self, estimate: float, actual: float) -> Pace:
        """Skip short acknowledgements and anomalously short or long outputs."""
        if estimate < 1600 or actual <= 1350 or not 0.45 <= actual / estimate <= 1.7:
            return self
        return Pace((*self.ratios[-8:], actual / estimate), self.deliveries)
