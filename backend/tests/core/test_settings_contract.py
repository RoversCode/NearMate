from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from companion.character_cards.store import CharacterCardStoreError
from companion.core.api.dependencies import get_settings_dependencies
from companion.core.api.routers import settings
from companion.core.api.schemas.settings import (
    AudioDeviceSettingsRequest,
    SettingsRequest,
    ShortcutStatusItemRequest,
    ShortcutStatusReportRequest,
)
from companion.core.broadcast import BroadcastHub
from companion.core.settings import Settings


@pytest.mark.parametrize(
    "card_error",
    [
        CharacterCardStoreError("角色卡结构无效"),
        OSError("角色卡文件暂时被占用"),
        UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"),
    ],
)
def test_settings_snapshot_survives_unreadable_active_character_card(
    card_error: Exception,
) -> None:
    """角色卡资产异常不能让 Console 的普通设置全部变成 500。"""

    settings_model = Settings()

    def load_active_card() -> object:
        raise card_error

    hub = SimpleNamespace(
        settings=settings_model,
        settings_revision=4,
        character_cards=SimpleNamespace(load_active_card=load_active_card),
    )

    snapshot = BroadcastHub.current_settings_payload(hub)

    assert snapshot["settings_revision"] == 4
    assert snapshot["active_character_caption_timing"] is None
    assert snapshot["user_self_intro"] == settings_model.user_self_intro


@pytest.mark.asyncio
async def test_audio_device_settings_route_returns_committed_settings_snapshot() -> None:
    """音频设备保存必须把提交事务生成的最新设置快照交给 Console。"""

    committed_snapshot = {
        "settings_revision": 8,
        "audio_device_mode": "manual",
        "audio_input_device_id": "microphone-2",
        "audio_input_device_name": "USB 麦克风",
        "audio_output_reference_device_id": "speaker-1",
        "audio_output_reference_device_name": "扬声器回环",
    }
    published_events: list[dict[str, object]] = []

    class AudioPublisher:
        async def publish(self, event: dict[str, object]) -> None:
            published_events.append(event)

    class UserSettings:
        async def commit_user_settings(self, **kwargs: object) -> dict[str, object]:
            after_commit = kwargs["after_commit"]
            assert callable(after_commit)
            await after_commit(committed_snapshot)
            return committed_snapshot

    container = SimpleNamespace(
        hub=SimpleNamespace(
            publisher=lambda domain: (
                AudioPublisher() if domain == "audio_devices" else None
            )
        ),
        user_settings=UserSettings(),
    )

    response = await settings.update_audio_device_settings(
        AudioDeviceSettingsRequest(
            mode="manual",
            microphone_id="microphone-2",
            microphone_name="USB 麦克风",
            speaker_loopback_id="speaker-1",
            speaker_loopback_name="扬声器回环",
        ),
        container,
    )

    assert response["accepted"] is True
    assert response["request_id"].startswith("audio-device-")
    assert response["settings"] is committed_snapshot
    assert published_events[0]["payload"]["selection"] == {
        "mode": "manual",
        "microphone_id": "microphone-2",
        "microphone_name": "USB 麦克风",
        "speaker_loopback_id": "speaker-1",
        "speaker_loopback_name": "扬声器回环",
    }


@pytest.mark.parametrize(
    "unsupported_field",
    [
        "speak_task_completion",
        "speak_permission_requests",
        "streamvox_device",
        "streamvox_llama_backend",
        "speaker_verification_enabled",
        "speaker_whitelist_audio_paths",
        "audio_device_mode",
        "audio_input_device_id",
        "audio_input_device_name",
        "audio_output_reference_device_id",
        "audio_output_reference_device_name",
    ],
)
def test_settings_api_rejects_fields_owned_by_other_endpoints(
    unsupported_field: str,
) -> None:
    """普通设置 patch 必须拒绝退役字段和其他领域拥有的字段。"""

    app = FastAPI()
    app.include_router(settings.router)
    app.dependency_overrides[get_settings_dependencies] = lambda: object()
    client = TestClient(app)

    response = client.post(
        "/api/settings",
        json={
            "expected_revision": 0,
            "show_speech_bubbles": True,
            "selected_live2d_model_id": "Haru",
            unsupported_field: True,
        },
    )

    assert response.status_code == 422
    assert any(
        issue["type"] == "extra_forbidden"
        and issue["loc"][-1] == unsupported_field
        for issue in response.json()["detail"]
    )


def test_settings_request_rejects_revision_above_safe_integer_bound() -> None:
    """普通设置乐观锁版本不能超出 JavaScript 安全整数范围。"""

    with pytest.raises(ValueError):
        SettingsRequest(
            expected_revision=2**53,
            show_speech_bubbles=True,
            selected_live2d_model_id="Haru",
        )


def test_shortcut_status_rejects_revision_above_safe_integer_bound() -> None:
    """快捷键报告的根版本和单项版本都必须处于同一安全范围。"""

    valid_item = {
        "shortcut_id": "followup_toggle",
        "accelerator": "CommandOrControl+Alt+Space",
        "enabled": True,
        "status": "registered",
        "settings_revision": 0,
        "checked_at": "2026-08-12T10:00:00+08:00",
        "message": "快捷键可用",
    }
    with pytest.raises(ValueError):
        ShortcutStatusReportRequest(
            settings_revision=2**53,
            items=[ShortcutStatusItemRequest(**valid_item)],
        )
    with pytest.raises(ValueError):
        ShortcutStatusItemRequest(
            **{
                **valid_item,
                "settings_revision": 2**53,
            }
        )


def test_default_shortcuts_match_shared_contract_and_streamvox_allows_cpu(tmp_path) -> None:
    """Backend 默认快捷键必须与 shared/default-settings.json 一致，且支持 llama_backend=cpu。"""

    from companion.core.api.schemas.speech import StreamVoxConfigRequest
    from companion.core.settings import load_shared_default_settings
    from companion.core.user_settings_store import UserSettingsStore

    shared_defaults = load_shared_default_settings()
    assert Settings.model_fields["avatar_visibility_shortcut"].default == shared_defaults["avatar_visibility_shortcut"]
    assert SettingsRequest.model_fields["avatar_visibility_shortcut"].default == shared_defaults["avatar_visibility_shortcut"]
    assert SettingsRequest.model_fields["avatar_visibility_shortcut"].default == "CommandOrControl+Alt+P"

    streamvox_request = StreamVoxConfigRequest(
        model="s2-pro-4b-gguf",
        role_name="huohua",
        device="cpu",
        llama_backend="cpu",
    )
    assert streamvox_request.llama_backend == "cpu"

    store = UserSettingsStore(tmp_path / "user-settings.json")
    settings_model = Settings(
        bootstrap_db_path=str(tmp_path / "bootstrap.sqlite3"),
        user_settings_path=str(tmp_path / "user-settings.json"),
        streamvox_device="cpu",
        streamvox_llama_backend="cpu",
    )
    from companion.core.user_settings_store import USER_SETTINGS_FIELDS
    dumped = settings_model.model_dump(mode="json")
    snapshot = {
        "settings_revision": 1,
        **{field: dumped[field] for field in USER_SETTINGS_FIELDS},
    }
    store.save(snapshot)
    reloaded_payload = store.load(
        Settings(
            bootstrap_db_path=str(tmp_path / "bootstrap.sqlite3"),
            user_settings_path=str(tmp_path / "user-settings.json"),
        )
    )
    assert reloaded_payload is not None
    assert reloaded_payload["streamvox_llama_backend"] == "cpu"


def test_load_shared_default_settings_falls_back_safely_on_missing_keys_or_string_booleans(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """共享默认设置 JSON 缺字段或包含字符串 'false' 时，必须安全回退内置类型化默认值而不崩盘或误判为 True。"""

    import json
    from companion.core import settings as settings_module

    minimal_shared = tmp_path / "default-settings.json"
    minimal_shared.write_text(
        json.dumps({"show_speech_bubbles": "false", "avatar_visibility_shortcut": ""}),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings_module, "SHARED_ROOT", tmp_path)
    settings_module.get_shared_default_settings.cache_clear()
    try:
        resolved = settings_module.get_shared_default_settings()
        # 非布尔值字符串 "false" 不能被 bool("false") 误转成 True，必须回退到内置布尔默认值。
        assert isinstance(resolved["show_speech_bubbles"], bool)
        assert resolved["avatar_visibility_shortcut"] == "CommandOrControl+Alt+P"
        assert resolved["selected_live2d_model_id"] == "DeepSeekChibi"
    finally:
        settings_module.get_shared_default_settings.cache_clear()
