from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from companion.core.application.errors import (
    ApplicationError,
    ApplicationOperationFailed,
    InvalidRequest,
    ResourceNotFound,
    ServiceUnavailable,
    StateConflict,
    is_safe_chinese_error_message,
)


ERROR_STATUS_CODES: dict[type[ApplicationError], int] = {
    InvalidRequest: 400,
    ResourceNotFound: 404,
    StateConflict: 409,
    ApplicationOperationFailed: 500,
    ServiceUnavailable: 503,
}

_FIELD_LABELS: dict[str, str] = {
    "expected_revision": "设置版本",
    "settings_revision": "设置版本",
    "show_speech_bubbles": "显示对话气泡",
    "followup_toggle_shortcut_enabled": "追问热区快捷键开关",
    "followup_toggle_shortcut": "追问热区快捷键",
    "avatar_visibility_shortcut_enabled": "虚拟形象显隐快捷键开关",
    "avatar_visibility_shortcut": "虚拟形象显隐快捷键",
    "selection_capture_shortcut_enabled": "选中内容捕获快捷键开关",
    "selection_capture_shortcut": "选中内容捕获快捷键",
    "selected_live2d_model_id": "虚拟形象",
    "user_self_intro": "自我简介",
    "user_extra_notes": "补充说明",
    "qweather_api_key": "和风天气 API Key",
    "qweather_api_host": "和风天气 API Host",
    "credentials": "模型厂商凭据",
    "role_bindings": "模型职责绑定",
    "base_url": "接口地址",
    "api_key": "API Key",
    "schema_version": "配置版本",
    "model": "模型",
    "model_id": "语音模型",
    "model_directory": "模型保存目录",
    "selection": "执行方式",
    "onnx_provider": "语音加速方式",
    "llama_backend": "计算后端",
    "device": "推理设备",
    "role_name": "音色名称",
    "prompt_text": "参考文本",
    "streamvox_seed": "随机种子",
    "inference_options": "推理参数",
    "environment": "环境变量",
    "effort_level": "推理强度",
    "max_turns": "最大执行轮数",
    "permission_mode": "权限模式",
    "credential_type": "凭据类型",
    "credential_value": "凭据内容",
    "mode": "设备模式",
    "microphone_id": "麦克风设备",
    "microphone_name": "麦克风名称",
    "speaker_loopback_id": "扬声器参考设备",
    "speaker_loopback_name": "扬声器参考名称",
    "content": "提醒内容",
    "trigger_at": "提醒时间",
    "delay_seconds": "倒计时秒数",
    "runtime_id": "运行实例编号",
    "reminder_ids": "提醒编号列表",
    "message_text": "消息内容",
    "submission_id": "提交编号",
    "text": "文本内容",
    "bucket": "时间段",
    "card_id": "角色卡编号",
    "name": "名称",
    "title": "头衔",
    "target_model": "目标语音模型",
    "outcome": "操作选择",
    "enabled": "启用开关",
    "items": "提交项",
    "path": "文件路径",
    "source": "材料来源",
    "display_name": "显示名称",
    "kind": "材料类型",
    "managed_asset_id": "受管资产编号",
}
_PROVIDER_LABELS: dict[str, str] = {
    "deepseek": "DeepSeek",
    "qwen": "Qwen",
}
_LLM_ROLE_FIELD_LABELS: dict[str, str] = {
    "foreground": "前台对话职责绑定",
    "summary": "对话摘要职责绑定",
    "cognitive": "联网与深度分析职责绑定",
    "character_authoring": "角色文案生成职责绑定",
}
_LOCATION_ROOT_PREFIXES = frozenset({"body", "query", "path", "header", "cookie"})


def _extract_field_label(loc: object) -> str:
    """从 Pydantic ``loc`` 路径提取最贴近用户的字段中文名。

    仅剥离 ``loc[0]`` 的请求位置根前缀（``body``/``query``/``path`` 等），保留业务
    结构中名为 ``path`` 的真实字段，并为多厂商凭据和职责绑定拼上明确主语。

    Args:
        loc: Pydantic 校验错误的位置元组。

    Returns:
        字段中文名；找不到具体字段时返回空字符串。
    """

    if not isinstance(loc, (list, tuple)) or not loc:
        return ""
    start_index = (
        1
        if isinstance(loc[0], str) and loc[0] in _LOCATION_ROOT_PREFIXES
        else 0
    )
    meaningful = [
        part
        for part in loc[start_index:]
        if isinstance(part, str) and part
    ]
    if not meaningful:
        return ""
    if len(meaningful) >= 2 and meaningful[0] == "credentials":
        provider_label = _PROVIDER_LABELS.get(meaningful[1], meaningful[1])
        if len(meaningful) == 2:
            return f"{provider_label} 凭据"
        leaf = meaningful[-1]
        leaf_label = _FIELD_LABELS.get(leaf, leaf)
        return f"{provider_label} {leaf_label}"
    if len(meaningful) >= 2 and meaningful[0] == "role_bindings":
        role_key = meaningful[1]
        return _LLM_ROLE_FIELD_LABELS.get(role_key, f"{role_key} 职责绑定")
    leaf = meaningful[-1]
    if leaf in _PROVIDER_LABELS:
        return f"{_PROVIDER_LABELS[leaf]} 凭据"
    if leaf in _LLM_ROLE_FIELD_LABELS:
        return _LLM_ROLE_FIELD_LABELS[leaf]
    return _FIELD_LABELS.get(leaf, leaf)


def _format_validation_issue(issue: Mapping[str, Any]) -> str:
    """把单条 Pydantic 422 校验错误转换为中文人话。

    Args:
        issue: FastAPI ``RequestValidationError.errors()`` 中的单条错误对象。

    Returns:
        不含英文 Pydantic 模板和内部路径前缀的可读中文提示。
    """

    error_type = str(issue.get("type") or "")
    raw_msg = str(issue.get("msg") or "").strip()
    ctx = issue.get("ctx") if isinstance(issue.get("ctx"), Mapping) else {}
    field_label = _extract_field_label(issue.get("loc"))
    subject = f"「{field_label}」" if field_label else "提交内容"

    if error_type == "value_error":
        cleaned = raw_msg.removeprefix("Value error, ").strip()
        if is_safe_chinese_error_message(cleaned):
            return cleaned
        return f"{subject}不符合格式要求，请检查后重试"

    if error_type == "missing":
        return f"缺少必填项{subject}"
    if error_type == "extra_forbidden":
        return f"包含不受支持的字段{subject}"
    if error_type == "json_invalid":
        return "请求内容不是有效的 JSON 格式"
    if error_type == "greater_than_equal" and "ge" in ctx:
        return f"{subject}不能小于 {ctx['ge']}"
    if error_type == "greater_than" and "gt" in ctx:
        return f"{subject}必须大于 {ctx['gt']}"
    if error_type == "less_than_equal" and "le" in ctx:
        return f"{subject}不能超过 {ctx['le']}"
    if error_type == "less_than" and "lt" in ctx:
        return f"{subject}必须小于 {ctx['lt']}"
    if error_type == "string_too_short" and "min_length" in ctx:
        return f"{subject}长度不能少于 {ctx['min_length']} 个字符"
    if error_type == "string_too_long" and "max_length" in ctx:
        return f"{subject}长度不能超过 {ctx['max_length']} 个字符"
    if error_type in {"too_short", "list_too_short"} and "min_length" in ctx:
        return f"{subject}至少需要 {ctx['min_length']} 项"
    if error_type in {"too_long", "list_too_long"} and "max_length" in ctx:
        return f"{subject}最多不能超过 {ctx['max_length']} 项"
    if error_type in {"int_type", "int_parsing", "int_from_float"}:
        return f"{subject}必须是整数"
    if error_type in {"float_type", "float_parsing"}:
        return f"{subject}必须是数字"
    if error_type in {"bool_type", "bool_parsing"}:
        return f"{subject}必须是布尔开关值"
    if error_type == "string_type":
        return f"{subject}必须是文本"
    if error_type == "dict_type":
        return f"{subject}必须是对象格式"
    if error_type == "list_type":
        return f"{subject}必须是列表格式"
    if error_type == "literal_error":
        return f"{subject}的取值不在允许范围内"
    if error_type in {"uuid_parsing", "uuid_type"}:
        return f"{subject}编号格式无效"
    if "datetime" in error_type:
        return f"{subject}时间格式无效"
    if is_safe_chinese_error_message(raw_msg):
        return raw_msg
    return f"{subject}格式不正确，请检查后重试"


def _normalize_json_loc(loc: object) -> list[int | str]:
    """把校验位置路径安全转换为可 JSON 序列化的列表。"""

    if not isinstance(loc, (list, tuple)):
        return []
    return [part if isinstance(part, int) and not isinstance(part, bool) else str(part) for part in loc]


async def request_validation_error_handler(
    request: Request,
    exception: RequestValidationError,
) -> JSONResponse:
    """把 FastAPI/Pydantic 422 校验异常统一翻译为中文人话响应。

    Args:
        request: 当前 HTTP 请求。
        exception: FastAPI 捕获到的请求参数校验异常。

    Returns:
        结构化 422 响应，包含稳定 ``code``、中文 ``message`` 与逐项 ``errors``。
    """

    _ = request
    translated_errors: list[dict[str, object]] = []
    messages: list[str] = []
    for issue in exception.errors():
        if not isinstance(issue, Mapping):
            continue
        translated_message = _format_validation_issue(issue).rstrip("。；;. ")
        if translated_message and translated_message not in messages:
            messages.append(translated_message)
        translated_errors.append(
            {
                "type": str(issue.get("type") or "validation_error"),
                "loc": _normalize_json_loc(issue.get("loc")),
                "msg": translated_message or "参数格式有误",
            }
        )
    summary = "；".join(messages) if messages else "提交的参数格式有误，请检查后重试"
    return JSONResponse(
        status_code=422,
        content={
            "detail": {
                "code": "validation_error",
                "message": f"{summary}。",
                "errors": translated_errors,
            }
        },
    )


async def application_error_handler(request: Request, exception: ApplicationError) -> JSONResponse:
    """把应用层错误映射为现有 FastAPI detail 响应。

    Args:
        request: 当前 HTTP 请求。
        exception: 应用服务抛出的可预期错误。

    Returns:
        保持既有错误载荷结构的 JSON 响应。
    """

    _ = request
    status_code = ERROR_STATUS_CODES.get(type(exception), 500)
    return JSONResponse(status_code=status_code, content={"detail": exception.detail})


def install_application_error_handlers(app: FastAPI) -> None:
    """给 FastAPI 注册应用错误与全局 422 校验错误中文映射。

    Args:
        app: 正在构建的控制服务应用。
    """

    app.add_exception_handler(ApplicationError, application_error_handler)
    app.add_exception_handler(RequestValidationError, request_validation_error_handler)
