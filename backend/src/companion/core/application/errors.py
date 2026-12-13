from __future__ import annotations

import re


_UNSAFE_RAW_ERROR_PATTERN = re.compile(
    r"(?:^[A-Za-z_][A-Za-z0-9_.\[\] -]{0,40}:"
    r"|^(?:Input should|String should|Value error|Assertion failed|Invalid |Failed to |Cannot |Could not |Unable to |Error )"
    r"|\[(?:Errno|WinError)\b"
    r"|ONNXRuntimeError|PaError|Traceback|std::"
    r"|\\\\"
    r"|(?<![A-Za-z0-9_])[A-Za-z]:[\\/]"
    r"|(?:^|\s)/(?:Users|home|tmp|var|etc|mnt|opt)/)",
    re.IGNORECASE,
)


def is_safe_chinese_error_message(text: str) -> bool:
    """判断异常文本是否为受控的面向用户中文提示，防止夹带中文名称的英文异常或路径外泄。

    Args:
        text: 待检查的异常消息字符串。

    Returns:
        不含本地/网络路径、不含英文底层异常模板且具有明确中文正文时返回真。
    """

    cleaned = text.strip()
    if not cleaned or "\n" in cleaned:
        return False
    if _UNSAFE_RAW_ERROR_PATTERN.search(cleaned) is not None:
        return False
    chinese_count = sum("\u4e00" <= ch <= "\u9fff" for ch in cleaned)
    return chinese_count >= 2


class ApplicationError(Exception):
    """应用层可预期错误的基类。

    Args:
        detail: 可以安全返回给本地控制客户端的错误详情。
    """

    def __init__(self, detail: object) -> None:
        super().__init__(str(detail))
        self.detail = detail


class InvalidRequest(ApplicationError):
    """请求内容不满足业务校验规则。"""


class ResourceNotFound(ApplicationError):
    """请求引用的本地资源不存在。"""


class StateConflict(ApplicationError):
    """当前运行状态不允许执行请求动作。"""


class ServiceUnavailable(ApplicationError):
    """请求依赖的可选运行服务尚不可用。"""


class ApplicationOperationFailed(ApplicationError):
    """外部运行时或基础设施操作执行失败。"""
