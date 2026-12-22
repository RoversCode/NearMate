from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

PlayoutIdentity = tuple[str, str | None]  # request_id, generation_id
PlayoutInterjection = Literal["backchannel", "stop_playout"]

# 只消费完整的听者反应和播报控制词。保留「好」「同意」「取消任务」等有业务含义的输入。
_SEPARATORS = re.compile(r"[\s，。！？、,.!?…~～—-]+")
_BACKCHANNEL = re.compile(r"[嗯恩唔哦噢]{1,4}哼?|啊哈|m{1,3}hm{1,3}|uhhuh")
_WITHDRAW_PENDING = re.compile(
    r"(?:(?:请你?|你)?先?(?:别|不要|不用)(?:发(?:送)?|做|弄|打开|创建|提醒|执行|操作)?了?"
    r"|不|不对|说错了|我说错了|算了|取消(?:吧|了)?|撤回|cancel|nevermind|don['’]?t)"
)
_STOP_PLAYOUT = re.compile(
    r"(?:请你?|你)?先?(?:停{1,4}|停下来|停一停|暂?停一?下[啊呀吧]?|暂停|等一?下|等等|稍等|打住"
    r"|(?:别|不要)再?(?:说|讲|念|播报)了?)"
    r"|(?:please)?(?:stop(?:talking|speaking|please)?|wait(?:asecond)?|pause|holdon)"
)


def classify_playout_interjection(text: str, *, pending_action: bool = False) -> PlayoutInterjection | None:
    """只在开口时有播报或待执行语音操作的轮次使用。完整改口继续走普通途径。"""

    normalized = _SEPARATORS.sub("", unicodedata.normalize("NFKC", text).casefold())
    if _BACKCHANNEL.fullmatch(normalized):
        return "backchannel"
    if _STOP_PLAYOUT.fullmatch(normalized) or (pending_action and _WITHDRAW_PENDING.fullmatch(normalized)):
        return "stop_playout"
    return None


SpeakerGateStatus = Literal[
    "disabled",
    "waiting_audio",
    "passed",
    "rejected",
    "uncertain",
]


@dataclass
class BargeInCandidate:
    """记录一次用户插话候选的可确认条件。

    Args:
        turn_id: 候选插话所属的用户输入轮次。
        playout: 用户开始说话时的助手输出身份，迟到的识别结果不能取消下一条回复。
        speaker_status: 当前轮次说话人确认状态。
        text_actionable_seen: 最近的有效转写是否需要打断播报。
        cancel_sent: 是否已经发送过插话取消命令。
        stop_probe_byte_count: 只用来判断短叫停的快照长度，不能将它作为普通字幕。
        literal_partial: 中间转写中的完整易混短词，只供同轮最终识别核对。
        heard_acknowledgement: 最近一条有效中间识别是否支持附和，只用于核对同轮的易混鼻音。
    """

    turn_id: str
    playout: PlayoutIdentity
    speaker_status: SpeakerGateStatus
    text_actionable_seen: bool = False
    cancel_sent: bool = False
    stop_probe_byte_count: int | None = None
    literal_partial: str | None = None
    heard_acknowledgement: bool = False

    def matches_playout(self, current: PlayoutIdentity | None) -> bool:
        """允许同一请求稍后补齐生成编号，已知编号不能被替换。"""

        request_id, generation_id = self.playout
        return (
            current is not None
            and current[0] == request_id
            and (generation_id is None or current[1] == generation_id)
        )


def initial_speaker_gate_status(
    *,
    speaker_verification_enabled: bool,
) -> SpeakerGateStatus:
    """生成新用户轮次的初始说话人 gate 状态。

    Args:
        speaker_verification_enabled: 当前是否存在可用的说话人确认 provider。

    Returns:
        SpeakerGateStatus: 未启用时保持旧行为，已启用时等待足够音频做确认。
    """

    if not speaker_verification_enabled:
        return "disabled"
    return "waiting_audio"


def speaker_gate_allows_barge_in(status: SpeakerGateStatus) -> bool:
    """判断说话人 gate 状态是否允许确认插话。

    Args:
        status: 当前候选插话所属 turn 的说话人 gate 状态。

    Returns:
        bool: 未启用说话人验证或已确认主人时返回 True。
    """

    return status in {"disabled", "passed"}


def can_confirm_barge_in(
    candidate: BargeInCandidate | None,
    *,
    turn_id: str | None,
    current_playout: PlayoutIdentity | None,
) -> bool:
    """判断候选插话是否已经满足取消当前助手播报的条件。

    Args:
        candidate: 当前用户输入轮次的插话候选；没有候选时不能取消播报。
        turn_id: 当前 ASR 或说话人确认事实所属的用户输入轮次。
        current_playout: 当前真实播音的请求和生成编号。

    Returns:
        bool: 所有插话确认条件都满足时返回 True。
    """

    if candidate is None:
        return False
    if candidate.cancel_sent:
        return False
    if candidate.turn_id != turn_id:
        return False
    if not candidate.text_actionable_seen:
        return False
    if not speaker_gate_allows_barge_in(candidate.speaker_status):
        return False
    return candidate.matches_playout(current_playout)
