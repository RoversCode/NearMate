from __future__ import annotations

from types import SimpleNamespace

import pytest
from companion.core.api.routers import personal_memory
from companion.personal_memory.service import PersonalMemory
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def api(tmp_path):
    memory = PersonalMemory(tmp_path)
    active = SimpleNamespace(meta=SimpleNamespace(card_id="cat", name="小猫"))
    app = FastAPI()
    app.include_router(personal_memory.router)
    app.state.container = SimpleNamespace(
        personal_memory=memory,
        hub=SimpleNamespace(character_cards=SimpleNamespace(load_active_card=lambda: active)),
    )
    return TestClient(app), memory, active


URL = "/api/personal-memory"


def action(client, snapshot, verb, **kwargs):
    return client.post(
        URL, json={"card_id": snapshot["card_id"], "revision": snapshot["revision"], "action": verb, **kwargs}
    )


def test_chat_previews_only_pending_and_user_can_edit_before_confirmation(api):
    client, mem, _ = api
    mem.suggest("cat", "我喜欢喝茶")
    response = client.get(URL + "?pending_only=true")
    assert response.headers["cache-control"] == "no-store"
    first = response.json()
    assert first["card_name"] == "小猫" and "entries" not in first
    candidate = first["suggestions"][0]
    edited = "我更喜欢茉莉花茶"
    result = action(client, first, "confirm", id=candidate["id"], text=edited)
    assert result.status_code == 200 and not result.json()["suggestions"]
    assert action(client, first, "dismiss", id=candidate["id"]).status_code == 409
    assert edited not in client.get(URL + "?pending_only=true").text
    saved = client.get(URL).json()
    assert saved["entries"][0]["text"] == edited
    entry = saved["entries"][0]["id"]
    updated = action(client, saved, "edit", id=entry, text="我喜欢绿茶").json()
    assert updated["entries"][0]["text"] == "我喜欢绿茶"
    assert action(client, updated, "delete", id=entry).json()["entries"] == []


def test_switch_roles_refuses_stale_submission_and_cannot_choose_another_role(api):
    client, mem, active = api
    first = client.get(URL).json()
    active.meta.card_id = "dog"
    assert action(client, first, "add", text="我喜欢喝红茶").status_code == 409
    assert client.get(URL + "?card_id=cat").json()["card_id"] == "dog"
    assert not mem.snapshot("cat")["entries"] and not mem.snapshot("dog")["entries"]


@pytest.mark.parametrize(
    "payload",
    [
        {"action": "add", "text": "我的密码是abc"},
        {"action": "add", "text": "hello", "enabled": True},
        {"action": "add", "text": "hi", "id": "another"},
        {"action": "remember", "text": "不能绕过确认"},
        {"action": "edit", "text": "unbound"},
        {"action": "confirm", "id": ""},
        {"action": "clear"},
        {"action": "recall", "enabled": "true"},
        {"action": "delete", "id": "a", "text": "wrong"},
    ],
)
def test_reject_ambiguous_or_unsafe_mutations(api, payload):
    client, _, _ = api
    response = action(client, client.get(URL).json(), payload.pop("action"), **payload)
    assert response.status_code in (400, 422)
    assert "密码是abc" not in response.text


def test_explicit_clear_confirmation_and_switches(api):
    client, _, _ = api
    first = client.get(URL).json()
    second = action(client, first, "add", text="我喜欢咖啡").json()
    third = action(client, second, "suggestions", enabled=False).json()
    assert third["suggestions_enabled"] is False
    assert action(client, third, "clear", confirmed=True).json()["entries"] == []


def test_semantic_settings_accept_only_explicit_local_toggle(api):
    client, _, _ = api
    state = client.get(URL).json()
    assert state["semantic"]["phase"] == "off" and state["semantic"]["size_mb"] > 100
    assert action(client, state, "semantic", enabled=1).status_code == 422
    assert action(client, state, "semantic", enabled=True, text="url").status_code == 422
    assert action(client, state, "semantic", enabled=False).status_code == 200
    assert "semantic" not in client.get(URL + "?pending_only=true").json()


def test_reminder_sync_is_separately_revocable_without_disabling_online_learning(api, tmp_path):
    client, memory, _ = api
    initial = client.get(URL).json()
    assert initial["reminder_sync_enabled"]
    on = action(client, initial, "online", enabled=True).json()
    assert action(client, on, "reminder_sync", enabled="false").status_code == 422
    updated = action(client, on, "reminder_sync", enabled=False).json()
    assert not updated["reminder_sync_enabled"] and updated["online_enabled"]
    reopened = PersonalMemory(tmp_path)
    try:
        assert not reopened.snapshot("cat")["reminder_sync_enabled"]
        assert reopened.snapshot("dog")["reminder_sync_enabled"]
    finally:
        reopened.close()
        memory.close()
