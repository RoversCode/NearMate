"""End-to-end boundaries between live turns, role-owned service, API and online SDK."""

from __future__ import annotations

from types import SimpleNamespace

from companion.personal_memory.conversation import MemoryConversation
from companion.personal_memory.service import PersonalMemory
from companion.realtime.livekit_media_session import LiveKitMediaSession
from companion.realtime.visible_output_journal import VisibleOutputSettlement

from backend.tests.core.test_application_container_wiring import isolated_settings
from backend.tests.core.test_speech_resume import req
from backend.tests.personal_memory.test_background_learning import (
    CARD,
    change,
    wait_for,
)
from backend.tests.personal_memory.test_personal_memory_api import URL, action
from backend.tests.personal_memory.test_personal_memory_api import api as _api

api = _api


def settle(session, uid, text, *, derived=()):
    LiveKitMediaSession._handle_visible_output_settled(
        session,
        VisibleOutputSettlement(
            settlement_id=f"set-{uid}",
            request_id=uid,
            generation_id="g",
            history_policy="stable_dialogue",
            outcome="completed",
            visible_text=text,
            progress_references=(),
            derived_from_activity_ids=derived,
            settled_at=100.0,
            request_source="final_asr",
        ),
    )


def test_media_settlement_forwards_only_visible_context_and_ignores_tools_images(tmp_path):
    calls = []
    m = PersonalMemory(tmp_path, extractor=lambda j: calls.append(j) or '{"items":[]}')
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        media = SimpleNamespace(
            assistant_request_context_preparer=SimpleNamespace(personal_memory=m),
            _pending_permission_acknowledgements={},
        )
        for i, (user, reply) in enumerate(
            [("我有个外号", "叫什么呢？"), ("小南", "是不是客户编号？"), ("这张图里有材料", "能看出吗？")],
            1,
        ):
            r = req(user, str(i), frozen_visual_input=object() if i == 3 else None)
            c.register(c.prepare(r))
            settle(media, str(i), reply, derived=("activity-1",) if i == 2 else ())
        m.flush(CARD)
        wait_for(lambda: calls, timeout=1)
        assert "叫什么呢" in str(calls)
        assert "客户编号" not in str(calls) and "图里" not in str(calls)
    finally:
        m.close()


def test_container_connects_memory_to_current_runtime_provider_without_leaking_to_prompt_audits(
    tmp_path, monkeypatch
):
    from companion.core.application.container import (
        AppBuildOptions,
        build_application_container,
    )
    from companion.llm.chat_client import ChatCompletionsClient
    from companion.llm.config import LlmSettings

    settings = isolated_settings(tmp_path)
    container = build_application_container(AppBuildOptions(settings=settings))
    owner = container.personal_memory
    container.hub.settings.llm = LlmSettings(
        credentials={"deepseek": {"base_url": "https://synthetic.invalid/v1", "api_key": "test"}}
    )
    try:
        card = container.hub.character_cards.load_active_card().meta.card_id
        calls = []

        def complete(self, **kwargs):
            calls.append((self.model, kwargs["messages"], self._prompt_audit_recorder))
            return '{"items":[]}'

        monkeypatch.setattr(ChatCompletionsClient, "complete_text", complete)
        owner.change(card, owner.snapshot(card)["revision"], "online", enabled=True)
        owner.record(card, "chat", "u1", "我准备在厦门开画展")
        owner.settle("u1", "什么时候？", "completed")
        owner.flush(card)
        wait_for(lambda: calls, timeout=1)
        assert calls[0][0] == "deepseek-flash" and calls[0][2] is None
        assert "厦门" in str(calls[0][1])
    finally:
        owner.close()


def test_v2_api_edits_and_controls_are_strict_and_preserve_record_id(api):
    client, _m, _ = api
    cur = client.get(URL).json()
    r = action(client, cur, "online", enabled=True)
    assert r.status_code == 200, r.text
    cur = r.json()
    assert cur["online_enabled"] and cur["capacity"] > 100
    r = action(client, cur, "model", model="pro")
    assert r.status_code in (400, 422)
    assert cur["model"] == "flash"
    details = {
        "kind": "event",
        "topic": "画展",
        "important": True,
        "status": "planned",
        "event_date": "2027-01-25",
        "follow_up": True,
    }
    r = action(client, cur, "add", text="1月25日举办个人画展", details=details)
    assert r.status_code == 200
    cur = r.json()
    row = cur["entries"][0]
    assert row["kind"] == "event" and row["important"] and row["follow_up"]
    for mode in ["pin", "follow_up"]:
        cur = action(client, cur, mode, id=row["id"], enabled=(mode == "pin")).json()
    assert cur["entries"][0]["pinned"] and not cur["entries"][0]["follow_up"]
    for payload in (
        {"action": "online", "enabled": "1"},
        {"action": "online", "enabled": True, "text": "leak"},
        {"action": "model", "model": "remote-untrusted-url"},
        {"action": "pin", "id": "x"},
        {"action": "add", "text": "我的身份", "details": {"source_ids": ["x"]}},
        {"action": "add", "text": "不可存入", "details": {"kind": "event", "important": 1}},
    ):
        r = client.post(URL, json={"card_id": cur["card_id"], "revision": cur["revision"], **payload})
        assert r.status_code in (400, 422) and "不可存入" not in r.text
    assert action(client, cur, "proactive", enabled=True).json()["proactive_enabled"]


def test_settings_and_chat_do_not_permit_cross_role_suggestion_or_backfill_when_off(api):
    client, _m, active = api
    current = client.get(URL).json()
    assert action(client, current, "analyze").status_code == 400
    assert action(client, current, "consolidate").status_code == 400
    assert action(client, current, "online", enabled=True).status_code == 200
    active.meta.card_id = "other"
    updated = client.get(URL).json()
    assert not updated["online_enabled"] and not updated["proactive_enabled"]
    assert action(client, current, "online", enabled=False).status_code == 409


def test_real_preparer_empty_envelopes_allow_text_voice_and_commands_but_reject_attachments(tmp_path):
    from dataclasses import replace

    from backend.tests.core.test_assistant_request_material_identity import (
        InterleavingTurnMaterials,
        _service,
    )

    materials = InterleavingTurnMaterials()
    empty = replace(materials.contexts["context-a"], attachments=[])
    materials.contexts["context-a"] = empty
    materials.contexts["context-c"] = replace(
        empty, context_id="context-c", preflight_failures=({"code": "unreadable_file"},)
    )
    preparer = _service(materials)
    jobs = []
    owner = PersonalMemory(tmp_path, extractor=lambda work: jobs.append(work) or '{"items":[]}')
    try:
        change(owner, "online", enabled=True)
        c = MemoryConversation(owner, lambda: CARD)

        def real(uid, source, line, material_id):
            snap = preparer.prepare(
                request_id=uid, request_source=source, turn_material_context_id=material_id
            ).snapshot
            assert snap.turn_material_context_id and snap.frozen_visual_input is not None
            r = c.prepare(
                req(
                    line,
                    uid,
                    source=source,
                    foreground_context=snap.foreground_context,
                    turn_material_context_id=snap.turn_material_context_id,
                    frozen_visual_input=snap.frozen_visual_input,
                    history_policy=snap.history_policy,
                )
            )
            c.register(r)
            if r.foreground_context.get("personal_memory_command"):
                return c.execute(r)
            owner.settle(uid, "那只猫叫什么？", "completed")

        real("new-text", "text_input", "我在筹备周末读书会", "context-a")
        real("new-asr", "final_asr", "我家的猫叫榛子", "context-a")
        real("document", "text_input", "不该整理的文档", "context-b")
        real("broken", "final_asr", "不该整理的坏图片", "context-c")
        assert owner.snapshot(CARD)["learning"]["queued"] == 2
        assert owner.flush(CARD)
        wait_for(lambda: jobs)
        assert [t.uid for t in jobs[0].turns] == ["new-text", "new-asr"]
        assert "记住了" in real("local", "text_input", "记住我喜欢散步", "context-a")
        assert "没有保存" in real("bind", "text_input", "记住这个附件", "context-b")
    finally:
        owner.close()


def test_passive_desktop_capture_learns_independent_user_words_only_never_a_screen_chat_or_image(tmp_path):
    from companion.materials.foreground_images import FrozenVisualInput, VisualEvidence

    calls = []
    m = PersonalMemory(tmp_path, extractor=lambda j: calls.append(j) or '{"items":[]}')
    try:
        change(m, "online", enabled=True)
        c = MemoryConversation(m, lambda: CARD)
        for n, source, user, visual in (
            ("1", "text_input", "我平时喜欢听民谣", "desktop"),
            ("2", "final_asr", "我在准备第一次登山", "desktop"),
            ("3", "text_input", "你看截图上是写的什么", "desktop"),
            ("4", "text_input", "材料里的那只狗叫悠悠", "material"),
        ):
            pixels = FrozenVisualInput(images=(VisualEvidence(visual, "图像标题", "image-bytes"),))
            r = c.prepare(
                req(
                    user,
                    n,
                    source=source,
                    frozen_visual_input=pixels,
                    foreground_context={"environment_snapshot": {"active_window_title": "窗口标题"}},
                )
            )
            c.register(r)
            m.settle(n, "是不是屏幕里的小张？", "completed")
        assert m.flush(CARD)
        wait_for(lambda: calls)
        assert [t.user for t in calls[0].turns] == ["我平时喜欢听民谣", "我在准备第一次登山"]
        assert not any(t.assistant for t in calls[0].turns)
        assert not any(
            term in str(calls) for term in ("窗口", "小张", "图像", "image-bytes", "截图", "悠悠")
        )
    finally:
        m.close()
