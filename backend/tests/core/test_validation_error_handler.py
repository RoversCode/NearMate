"""验证全局 422 校验错误中文处理器和依赖检查脱敏提示。"""

from __future__ import annotations

import subprocess

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field, field_validator

from companion.background_agent.skill_dependencies import SkillDependencyChecker
from companion.background_agent.skill_models import SkillDependencySpec
from companion.core.api.exception_handlers import install_application_error_handlers
from companion.core.api.schemas import RecentMaterialForgetRequest
from companion.core.api.schemas.bootstrap import LlmConfigRequest, QWeatherApiKeyRequest
from companion.core.api.schemas.speech import (
    StreamVoxConfigRequest,
    StreamVoxRolePreviewRequest,
)


class _SamplePayload(BaseModel):
    """测试全局 422 翻译覆盖多种 Pydantic 校验错误类型。"""

    model_config = ConfigDict(extra="forbid")

    max_turns: int = Field(ge=0, le=200)
    qweather_api_key: str

    @field_validator("qweather_api_key")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        """拒绝空白密钥并返回中文错误。"""

        if not value.strip():
            raise ValueError("和风天气 API Key 不能为空")
        return value.strip()


def test_global_request_validation_handler_returns_chinese_message_and_structured_errors() -> None:
    """全局 422 处理器必须输出可读中文摘要并保留结构化 errors，不暴露英文 Pydantic 原文。"""

    app = FastAPI()
    install_application_error_handlers(app)

    @app.post("/test-validate")
    async def _endpoint(payload: _SamplePayload) -> dict[str, object]:
        return payload.model_dump()

    client = TestClient(app)

    range_response = client.post(
        "/test-validate",
        json={"max_turns": 999, "qweather_api_key": "ok"},
    )
    assert range_response.status_code == 422
    detail = range_response.json()["detail"]
    assert detail["code"] == "validation_error"
    assert "最大执行轮数" in detail["message"]
    assert "200" in detail["message"]
    assert "Input should" not in detail["message"]
    assert detail["errors"][0]["type"] == "less_than_equal"

    value_response = client.post(
        "/test-validate",
        json={"max_turns": 10, "qweather_api_key": "   "},
    )
    assert value_response.status_code == 422
    value_detail = value_response.json()["detail"]
    assert "和风天气 API Key 不能为空" in value_detail["message"]
    assert "Value error," not in value_detail["message"]

    extra_response = client.post(
        "/test-validate",
        json={"max_turns": 10, "qweather_api_key": "ok", "unknown_field": 1},
    )
    assert extra_response.status_code == 422
    assert "不受支持的字段" in extra_response.json()["detail"]["message"]


def test_skill_dependency_inspector_sanitizes_exception_and_gives_install_hint(monkeypatch) -> None:
    """依赖缺失给出安装提示，版本探测超时或系统异常不向界面泄露本地路径与英文异常。"""

    spec = SkillDependencySpec(kind="executable", name="demo-cli", minimum_version="1.0.0")
    checker = SkillDependencyChecker()

    monkeypatch.setattr("companion.background_agent.skill_dependencies.shutil.which", lambda _name: None)
    missing_status = checker.check(spec)
    assert missing_status.ready is False
    assert "安装 demo-cli" in str(missing_status.reason)

    checker.clear_cache()
    monkeypatch.setattr(
        "companion.background_agent.skill_dependencies.shutil.which",
        lambda _name: "C:\\secret-user\\bin\\demo-cli.exe",
    )

    def raise_timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="C:\\secret-user\\bin\\demo-cli.exe --version", timeout=3)

    monkeypatch.setattr("companion.background_agent.skill_dependencies.subprocess.run", raise_timeout)
    timeout_status = checker.check(spec)
    assert timeout_status.ready is False
    assert "超时" in str(timeout_status.reason)
    assert "secret-user" not in str(timeout_status.reason)


def test_speech_and_bootstrap_validation_messages_are_clear_chinese(tmp_path) -> None:
    """语音请求与启动初始化错误全部输出明确中文提示，不再残留英文 detail。"""

    import asyncio
    from types import SimpleNamespace
    import pytest

    from companion.bootstrap.service import BootstrapService
    from companion.core.application.errors import StateConflict
    from companion.core.application.runtime_reconfiguration import (
        RuntimeReconfigurationCoordinator,
    )
    from companion.core.settings import Settings
    from companion.records.bootstrap_secret_store import BootstrapSecretStore

    app = FastAPI()
    install_application_error_handlers(app)

    @app.post("/streamvox-config")
    async def _config(payload: StreamVoxConfigRequest) -> dict[str, object]:
        return payload.model_dump()

    @app.post("/streamvox-preview")
    async def _preview(payload: StreamVoxRolePreviewRequest) -> dict[str, object]:
        return payload.model_dump()

    client = TestClient(app)
    blank_model_resp = client.post(
        "/streamvox-config",
        json={"model": "   ", "role_name": "huohua"},
    )
    assert blank_model_resp.status_code == 422
    assert "语音模型和音色名称不能为空" in blank_model_resp.json()["detail"]["message"]

    blank_preview_resp = client.post("/streamvox-preview", json={"text": "   "})
    assert blank_preview_resp.status_code == 422
    assert "试听文本不能为空" in blank_preview_resp.json()["detail"]["message"]

    settings = Settings(
        bootstrap_db_path=str(tmp_path / "bootstrap.sqlite3"),
        user_settings_path=str(tmp_path / "user-settings.json"),
    )
    store = BootstrapSecretStore(settings.bootstrap_db_path)
    store.initialize()
    bootstrap_service = BootstrapService(secret_store=store, settings=settings)
    with pytest.raises(ValueError, match="同时填写和风天气 API Host"):
        bootstrap_service.normalize_secrets(
            qweather_api_key="weather-key",
            qweather_api_host="",
        )

    coordinator = RuntimeReconfigurationCoordinator(
        settings=settings,
        hub=SimpleNamespace(bootstrap=bootstrap_service),  # type: ignore[arg-type]
        realtime_input_runtime_owner=SimpleNamespace(),  # type: ignore[arg-type]
        assistant_process_supervisor=SimpleNamespace(),  # type: ignore[arg-type]
        activity_service=SimpleNamespace(),  # type: ignore[arg-type]
        background_agent_interactions=SimpleNamespace(),  # type: ignore[arg-type]
        interrupt_runtime_activities=lambda _epoch: [],
        release_runtime_memory_compaction=lambda _epoch: False,
        restart_livekit_media_session=lambda: asyncio.sleep(0, result=False),
    )
    with pytest.raises(StateConflict, match="模型凭据配置"):
        asyncio.run(
            coordinator.initialize_bootstrap(
                qweather_api_key=None,
                qweather_api_host=None,
            )
        )


class _LeakPayload(BaseModel):
    """测试全局 422 处理器拦截英文底层错误泄漏与句尾标点去重。"""

    microphone_name: str
    role_name: str

    @field_validator("microphone_name")
    @classmethod
    def reject_portaudio_leak(cls, _value: str) -> str:
        raise ValueError("Error opening '麦克风阵列': PaErrorCode -9996")

    @field_validator("role_name")
    @classmethod
    def reject_with_period(cls, _value: str) -> str:
        raise ValueError("音色名称格式不正确。")


def test_validation_handler_preserves_path_field_labels_subjects_and_sanitizes_leaks() -> None:
    """验证名为 path 的业务字段不被误剥离、句尾不出现双句号，且夹带中文的英文异常不会透传。"""

    from companion.core.api.routers.streamvox import _safe_streamvox_runtime_error

    app = FastAPI()
    install_application_error_handlers(app)

    @app.post("/forget-material")
    async def _forget(payload: RecentMaterialForgetRequest) -> dict[str, object]:
        return payload.model_dump()

    @app.put("/llm-config")
    async def _llm(payload: LlmConfigRequest) -> dict[str, object]:
        return payload.model_dump()

    @app.post("/leak-check")
    async def _leak(payload: _LeakPayload) -> dict[str, object]:
        return payload.model_dump()

    client = TestClient(app)

    # 业务字段名为 path 时必须保留为「文件路径」，不能当作 FastAPI 路径参数根前缀剥掉。
    missing_path_resp = client.post("/forget-material", json={})
    assert missing_path_resp.status_code == 422
    assert "「文件路径」" in missing_path_resp.json()["detail"]["message"]

    # 多厂商凭据与职责绑定报错必须带上明确主语，不能去重成无主语的「接口地址」。
    from companion.core.api.exception_handlers import _extract_field_label

    assert _extract_field_label(("body", "credentials", "deepseek", "base_url")) == "DeepSeek 接口地址"
    assert _extract_field_label(("body", "credentials", "qwen", "base_url")) == "Qwen 接口地址"
    assert _extract_field_label(("body", "path")) == "文件路径"
    assert _extract_field_label(None) == ""

    llm_resp = client.put(
        "/llm-config",
        json={
            "schema_version": 2,
            "credentials": {
                "deepseek": "invalid-credential-object",
                "qwen": "invalid-credential-object",
            },
            "role_bindings": {
                "foreground": 789,
                "summary": "deepseek:deepseek-flash:chat",
                "cognitive": "qwen:qwen3.6-plus:chat",
                "character_authoring": None,
            },
        },
    )
    assert llm_resp.status_code == 422
    llm_message = llm_resp.json()["detail"]["message"]
    assert "DeepSeek 凭据" in llm_message
    assert "Qwen 凭据" in llm_message
    assert "前台对话职责绑定" in llm_message

    # 已带中文句号的校验文案不能拼接出“。。”或“。；”，且英文底层错误不能因夹带中文名而外泄。
    leak_resp = client.post(
        "/leak-check",
        json={"microphone_name": "mic", "role_name": "bad"},
    )
    assert leak_resp.status_code == 422
    leak_message = leak_resp.json()["detail"]["message"]
    assert "PaErrorCode" not in leak_message
    assert "Error opening" not in leak_message
    assert "。。" not in leak_message
    assert "。；" not in leak_message
    assert leak_message.endswith("。")

    # StreamVox 运行时错误脱敏必须同时拦截 UNC 路径和夹带中文角色名的底层 C++/SDK 异常。
    unc_error = _safe_streamvox_runtime_error(
        "本地语音合成失败，请稍后重试。",
        RuntimeError(r"读取参考音频失败 \\fileserver\共享目录\secret.wav"),
    )
    assert "fileserver" not in unc_error
    assert unc_error == "本地语音合成失败，请稍后重试。"
    sdk_error = _safe_streamvox_runtime_error(
        "本地语音合成失败，请稍后重试。",
        RuntimeError("std::runtime_error: failed to load 角色音色"),
    )
    assert "std::runtime_error" not in sdk_error
    assert sdk_error == "本地语音合成失败，请稍后重试。"

    # 含 http:// 或 https:// 示例的受控中文 URL 校验提示不得被误判成盘符路径而降级；真实盘符路径仍被拦截。
    from companion.core.application.errors import is_safe_chinese_error_message

    for valid_url_guidance in (
        "ANTHROPIC_BASE_URL 格式不正确，请输入以 http:// 或 https:// 开头的完整地址。",
        "接口地址必须以 http:// 或 https:// 开头。",
        "Qwen 接口地址必须使用 https://，例如 https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1。",
    ):
        assert is_safe_chinese_error_message(valid_url_guidance) is True

    for drive_path_leak in (
        r"读取失败 C:\Users\secret\key.json",
        "文件D:/models/secret.onnx损坏",
        r"无法打开 ('E:\private\voice.wav')",
    ):
        assert is_safe_chinese_error_message(drive_path_leak) is False

    @app.post("/qweather-key")
    async def _qweather(payload: QWeatherApiKeyRequest) -> dict[str, object]:
        return payload.model_dump()

    bad_host_resp = client.post(
        "/qweather-key",
        json={"qweather_api_key": "ok-key", "qweather_api_host": "http://devapi.qweather.com"},
    )
    assert bad_host_resp.status_code == 422
    assert "必须使用 HTTPS" in bad_host_resp.json()["detail"]["message"]


def test_skill_dependency_inspector_handles_resolve_oserror_without_crashing(monkeypatch) -> None:
    """可执行文件软链损坏导致 Path.resolve() 抛异常时，不能冒泡成 500 或泄露路径。"""

    from pathlib import Path

    spec = SkillDependencySpec(kind="executable", name="broken-cli", minimum_version="1.0.0")
    checker = SkillDependencyChecker()
    monkeypatch.setattr(
        "companion.background_agent.skill_dependencies.shutil.which",
        lambda _name: r"\\corp-share\tools\broken-cli.exe",
    )

    def broken_resolve(self: Path, strict: bool = False) -> Path:
        raise OSError(r"[WinError 53] 找不到网络路径: \\corp-share\tools\broken-cli.exe")

    monkeypatch.setattr(Path, "resolve", broken_resolve)
    status = checker.check(spec)
    assert status.ready is False
    assert "corp-share" not in str(status.reason)
    assert "WinError" not in str(status.reason)
