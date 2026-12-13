from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from companion.background_agent.settings import BackgroundAgentSettings
from companion.core.api.dependencies import get_background_agent_dependencies
from companion.core.api.exception_handlers import install_application_error_handlers
from companion.core.api.routers import background_agent_settings


class StubBackgroundAgentConfigCoordinator:
    """记录 Console 配置请求的应用服务替身。"""

    def __init__(self) -> None:
        self.updated: dict[str, object] | None = None
        self.response_payload: dict[str, object] = _safe_payload()

    async def current_background_agent_config_payload(self) -> dict[str, object]:
        """返回不含密钥明文的固定安全视图。"""

        return self.response_payload

    async def update_background_agent_config(self, **payload: object) -> dict[str, object]:
        """记录更新参数并返回安全视图。"""

        self.updated = payload
        return {
            **self.response_payload,
            "permission_mode": "bypassPermissions",
            "credential_configured": not bool(payload.get("clear_credential")),
        }

    async def clear_background_agent_credential(self) -> dict[str, object]:
        """记录仅清除凭据调用并返回清除后的安全视图。"""

        self.updated = {"clear_only": True}
        return {
            **self.response_payload,
            "credential_type": None,
            "credential_configured": False,
        }


def test_background_agent_config_api_never_returns_secret_value() -> None:
    """Console 只能看到凭据是否配置，不能读回 SQLite 明文。"""

    coordinator = StubBackgroundAgentConfigCoordinator()
    client = _client(coordinator)

    response = client.get("/api/background-agent/config")

    assert response.status_code == 200
    assert response.json()["credential_configured"] is True
    assert "credential_value" not in response.json()
    assert "ANTHROPIC_API_KEY" not in response.text


def test_background_agent_config_api_accepts_trusted_full_access_setting() -> None:
    """全权限模式只能通过 Console 配置接口写入可信用户设置，并归一化端点。"""

    coordinator = StubBackgroundAgentConfigCoordinator()
    client = _client(coordinator)

    response = client.put(
        "/api/background-agent/config",
        json={
            "settings": {
                "environment": {
                    "ANTHROPIC_BASE_URL": "endpoint.example.com/v1/",
                },
                "model": "claude-sonnet-4-5",
                "effort_level": "high",
                "max_turns": 40,
                "permission_mode": "bypassPermissions",
            },
            "credential_type": "api_key",
            "credential_value": "secret-value",
            "clear_credential": False,
        },
    )

    assert response.status_code == 202
    assert coordinator.updated is not None
    settings = coordinator.updated["settings"]
    assert isinstance(settings, BackgroundAgentSettings)
    assert settings.permission_mode == "bypassPermissions"
    assert settings.model == "claude-sonnet-4-5"
    assert settings.effort_level == "high"
    assert settings.environment == {
        "ANTHROPIC_BASE_URL": "https://endpoint.example.com/v1",
    }
    assert coordinator.updated["credential_value"] == "secret-value"


def test_background_agent_config_api_rejects_secret_reserved_and_unknown_env_keys() -> None:
    """凭据键、保留键和未知前缀环境变量不能静默丢失，必须返回明确中文错误。"""

    coordinator = StubBackgroundAgentConfigCoordinator()
    client = _client(coordinator)
    cases = [
        ({"ANTHROPIC_API_KEY": "must-not-enter-json"}, "认证凭据"),
        ({"ANTHROPIC_MODEL": "claude-sonnet-4-5"}, "主模型"),
        ({"CLAUDE_CONFIG_DIR": "C:/tmp"}, "自动管理"),
        ({"CUSTOM_ENV": "1"}, "仅支持以 ANTHROPIC_ 或 CLAUDE_CODE_ 开头"),
    ]

    for env_payload, expected_hint in cases:
        response = client.put(
            "/api/background-agent/config",
            json={
                "settings": {
                    "environment": env_payload,
                    "model": "claude-sonnet-4-5",
                    "effort_level": None,
                    "max_turns": 30,
                    "permission_mode": "acceptEdits",
                }
            },
        )
        assert response.status_code == 422
        assert expected_hint in response.text
    assert coordinator.updated is None


def test_background_agent_config_api_forwards_authoritative_settings_snapshot() -> None:
    """后台配置保存结果必须保留统一设置事务生成的完整快照。"""

    coordinator = StubBackgroundAgentConfigCoordinator()
    authoritative_settings = {
        "settings_revision": 12,
        "show_speech_bubbles": False,
    }
    coordinator.response_payload = {
        **_safe_payload(),
        "settings": authoritative_settings,
    }

    response = _client(coordinator).put(
        "/api/background-agent/config",
        json={
            "settings": {
                "environment": {},
                "model": "claude-sonnet-4-5",
                "effort_level": None,
                "max_turns": 30,
                "permission_mode": "acceptEdits",
            }
        },
    )

    assert response.status_code == 202
    assert response.json()["settings"] == authoritative_settings


def test_background_agent_config_api_requires_model_in_openapi() -> None:
    """PUT 输入必须把主模型声明为真正的必填字段。"""

    client = _client(StubBackgroundAgentConfigCoordinator())

    schema = client.app.openapi()["components"]["schemas"]
    settings_schema = schema["BackgroundAgentConfigSettingsRequest"]

    assert "model" in settings_schema["required"]


def test_background_agent_config_api_rejects_boolean_max_turns() -> None:
    """JSON 布尔值不能被悄悄转换成无限或单轮执行。"""

    client = _client(StubBackgroundAgentConfigCoordinator())
    payload = {
        "settings": {
            "environment": {"ANTHROPIC_BASE_URL": "https://endpoint.example.com"},
            "model": "claude-sonnet-4-5",
            "effort_level": None,
            "max_turns": False,
            "permission_mode": "acceptEdits",
        }
    }

    response = client.put("/api/background-agent/config", json=payload)

    assert response.status_code == 422


def test_background_agent_config_api_rejects_non_object_environment() -> None:
    """PUT 不能把数组环境静默归一成空对象并清除现有端点。"""

    client = _client(StubBackgroundAgentConfigCoordinator())
    payload = {
        "settings": {
            "environment": ["invalid"],
            "model": "claude-sonnet-4-5",
            "effort_level": None,
            "max_turns": 30,
            "permission_mode": "acceptEdits",
        }
    }

    response = client.put("/api/background-agent/config", json=payload)

    assert response.status_code == 422


def test_background_agent_clear_credential_preserves_saved_non_secret_settings(tmp_path) -> None:
    """仅清除凭据时不要求提交完整模型草稿，也不覆盖已落盘的非敏感后台配置。"""

    import asyncio
    from companion.background_agent.config_commit_lock import BackgroundAgentConfigCommitLock
    from companion.core.application.user_settings_reconfiguration import (
        UserSettingsCoordinator,
    )
    from companion.core.settings import Settings
    from companion.records.bootstrap_secret_store import BootstrapSecretStore

    coordinator = StubBackgroundAgentConfigCoordinator()
    client = _client(coordinator)

    delete_resp = client.delete("/api/background-agent/credential")
    assert delete_resp.status_code == 200
    assert delete_resp.json()["credential_configured"] is False
    assert coordinator.updated == {"clear_only": True}

    put_clear_resp = client.put(
        "/api/background-agent/config",
        json={"clear_credential": True},
    )
    assert put_clear_resp.status_code == 202
    assert coordinator.updated is not None
    assert coordinator.updated["settings"] is None
    assert coordinator.updated["clear_credential"] is True

    put_empty_model_clear_resp = client.put(
        "/api/background-agent/config",
        json={
            "settings": {
                "environment": {},
                "model": "",
                "effort_level": None,
                "max_turns": 30,
                "permission_mode": "acceptEdits",
            },
            "clear_credential": True,
        },
    )
    assert put_empty_model_clear_resp.status_code == 202
    assert coordinator.updated["settings"] is None

    # 真实协调器集成验证：清除 SQLite 凭据后，已保存的 model 与 environment 原样保留。
    settings_path = tmp_path / "user-settings.json"
    db_path = tmp_path / "bootstrap.sqlite3"
    settings = Settings(
        user_settings_path=str(settings_path),
        bootstrap_db_path=str(db_path),
        background_agent=BackgroundAgentSettings(
            environment={"ANTHROPIC_BASE_URL": "https://saved.example.com"},
            model="claude-sonnet-4-5",
            effort_level="high",
            max_turns=25,
            permission_mode="acceptEdits",
        ),
    )
    secret_store = BootstrapSecretStore(str(db_path))
    secret_store.initialize()
    secret_store.save_background_agent_credential(
        credential_type="api_key",
        credential_value="sk-ant-secret",
    )
    real_coordinator = UserSettingsCoordinator(
        settings=settings,
        hub=SimpleNamespace(  # type: ignore[arg-type]
            bootstrap_secret_store=secret_store,
            settings_revision=1,
            current_settings_payload=lambda: {"settings_revision": 1},
        ),
        background_agent_config_commit_lock=BackgroundAgentConfigCommitLock(settings_path),
    )
    cleared_payload = asyncio.run(real_coordinator.clear_background_agent_credential())
    assert cleared_payload["credential_configured"] is False
    assert cleared_payload["model"] == "claude-sonnet-4-5"
    assert cleared_payload["environment"] == {"ANTHROPIC_BASE_URL": "https://saved.example.com"}
    assert secret_store.background_agent_credentials() == {
        "ANTHROPIC_API_KEY": None,
        "ANTHROPIC_AUTH_TOKEN": None,
    }


def test_background_agent_config_rejects_invalid_env_key_syntax_duplicates_and_bad_urls() -> None:
    """拦截含等号或连字符的非法环境变量名、大小写重复键与损坏的端点地址。"""

    client = _client(StubBackgroundAgentConfigCoordinator())
    invalid_envs = [
        ({"ANTHROPIC_FOO=BAR": "1"}, "仅允许包含字母、数字和下划线"),
        ({"ANTHROPIC_BAD-KEY": "1"}, "仅允许包含字母、数字和下划线"),
        ({"ANTHROPIC_": "1"}, "仅允许包含字母、数字和下划线"),
        ({"anthropic_custom": "1", "ANTHROPIC_CUSTOM": "2"}, "重复"),
        ({"ANTHROPIC_BASE_URL": "http:/endpoint.example.com"}, "http:// 或 https://"),
        ({"ANTHROPIC_BASE_URL": "https://endpoint.example.com/v1?token=1"}, "查询参数"),
    ]
    for env_payload, expected_hint in invalid_envs:
        response = client.put(
            "/api/background-agent/config",
            json={
                "settings": {
                    "environment": env_payload,
                    "model": "claude-sonnet-4-5",
                    "effort_level": None,
                    "max_turns": 30,
                    "permission_mode": "acceptEdits",
                }
            },
        )
        assert response.status_code == 422
        assert expected_hint in response.json()["detail"]["message"]

    # 历史配置文件加载（strict=False）自动过滤损坏键名，避免 Windows 子进程环境块崩溃。
    from companion.background_agent.settings import load_background_agent_settings_payload

    loaded = load_background_agent_settings_payload(
        {
            "environment": {
                "ANTHROPIC_FOO=BAR": "corrupt",
                "ANTHROPIC_CUSTOM_HEADER": "ok",
            },
            "model": "claude-sonnet-4-5",
        },
        BackgroundAgentSettings(),
    )
    assert loaded.environment == {"ANTHROPIC_CUSTOM_HEADER": "ok"}


def _client(coordinator: StubBackgroundAgentConfigCoordinator) -> TestClient:
    """构造挂载全局异常处理器与后台智能体配置路由的测试客户端。"""

    app = FastAPI()
    install_application_error_handlers(app)
    app.include_router(background_agent_settings.router)
    app.dependency_overrides[get_background_agent_dependencies] = lambda: SimpleNamespace(
        user_settings=coordinator,
    )
    return TestClient(app)


def _safe_payload(permission_mode: str = "acceptEdits") -> dict[str, object]:
    """构造不含凭据明文的接口响应。"""

    return {
        "environment": {"ANTHROPIC_BASE_URL": "https://endpoint.example.com"},
        "model": "claude-sonnet-4-5",
        "effort_level": None,
        "max_turns": 30,
        "permission_mode": permission_mode,
        "credential_type": "api_key",
        "credential_configured": True,
    }
