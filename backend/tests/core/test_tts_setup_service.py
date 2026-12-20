from __future__ import annotations

import hashlib
import json
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

from companion.core.settings import Settings
from companion.core.execution_config import ExecutionConfiguration, ExecutionSelection
from companion.core.tts_setup_service import TtsSetupService
from companion.core.voice_setup_assets import voice_context


def _settings(tmp_path: Path) -> Settings:
    """为语音配置测试创建隔离的用户目录。"""

    return Settings(
        bootstrap_db_path=str(tmp_path / "bootstrap.sqlite3"),
        user_settings_path=str(tmp_path / "user-settings.json"),
        character_cards_dir=str(tmp_path / "character-cards"),
        streamvox_model_dir=str(tmp_path / "models"),
        voice_setup_path=str(tmp_path / "voice-setup.json"),
        execution_config_path=str(tmp_path / "execution-config.json"),
        model_catalog_path=str(tmp_path / "model-catalog.json"),
    )


def test_tts_setup_catalog_and_unconfigured_status_are_stable(tmp_path: Path) -> None:
    """首次启动没有模型时仍返回固定五项目录和明确未配置状态。"""

    settings = _settings(tmp_path)
    service = TtsSetupService(
        settings=settings,
        active_card_provider=lambda: None,  # type: ignore[return-value]
        save_card=lambda _card: None,
    )
    try:
        catalog = service.catalog_payload()
        status = service.status_payload()
    finally:
        service.shutdown()

    assert catalog["provider"] == "local_streamvox"
    assert {item["sdk_version"] for item in catalog["models"]} == {version("streamvox")}
    assert [item["model_id"] for item in catalog["models"]] == [
        "qwen3-tts-clone-0.6b-gguf",
        "qwen3-tts-clone-1.7b-gguf",
        "s2-pro-4b-gguf",
        "voxcpm2-gguf",
        "moss-tts-nano-onnx",
        "breeze-tts-2-gguf",
    ]
    assert {key: status[key] for key in ("provider", "is_ready", "phase", "model_id", "role_name", "error")} == {
        "provider": "local_streamvox",
        "is_ready": False,
        "phase": "unconfigured",
        "model_id": None,
        "role_name": None,
        "error": None,
    }


def test_packaged_profile_migration_keeps_legacy_ready_voice_state(tmp_path: Path, monkeypatch) -> None:
    """通用包升级后，旧 CUDA 指纹不能把已有的 ready 音色误判为待修复。"""

    settings = _settings(tmp_path)
    model_id = "s2-pro-4b-gguf"
    model_root = Path(settings.streamvox_model_dir) / model_id
    model_root.mkdir(parents=True)
    manifest = model_root / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    manifest_sha256 = hashlib.sha256(manifest.read_bytes()).hexdigest()
    model = {
        "model_id": model_id,
        "revision": "revision",
        "manifest_sha256": manifest_sha256,
        "files": [{"path": "manifest.json", "size_bytes": manifest.stat().st_size}],
    }
    execution = {
        "schema_version": 1,
        "selection": {"onnx_provider": "cuda", "llama_backend": "cuda"},
        "model_directory": settings.streamvox_model_dir,
    }
    Path(settings.execution_config_path).write_text(json.dumps(execution), encoding="utf-8")
    card_root = Path(settings.character_cards_dir) / "card-1"
    card_root.mkdir(parents=True)
    (card_root / "reference.wav").write_bytes(b"reference")
    binding = SimpleNamespace(
        reference_audio_path="reference.wav",
        prompt_text="你好",
        role_name="huohua",
        seed=42,
        inference_options={},
        streamvox_model=model_id,
        audio_sha256="normalized-audio",
    )
    card = SimpleNamespace(meta=SimpleNamespace(card_id="card-1", voice_binding=binding))
    raw_configuration = ExecutionConfiguration(
        selection=ExecutionSelection(onnx_provider="cuda", llama_backend="cuda"),
        model_directory=settings.streamvox_model_dir,
    )
    raw_context = voice_context(card, Path(settings.character_cards_dir), model, raw_configuration)
    preview = Path(settings.voice_setup_path).parent / "voices" / raw_context["fingerprint"] / "preview.wav"
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"preview")

    service = TtsSetupService(
        settings=settings,
        active_card_provider=lambda: card,
        save_card=lambda _card: None,
    )
    service._catalog = {model_id: model}
    service._state = {
        "phase": "ready",
        "is_ready": True,
        "model_id": model_id,
        "role_name": "huohua",
        "normalized_audio_sha256": "normalized-audio",
        "preview_sha256": hashlib.sha256(preview.read_bytes()).hexdigest(),
        "context": {"fingerprint": raw_context["fingerprint"]},
        "model_files": [{"path": "manifest.json", "size_bytes": manifest.stat().st_size,
                         "mtime_ns": manifest.stat().st_mtime_ns}],
    }
    monkeypatch.setenv("NEARMATE_PACKAGED", "1")
    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "universal")
    try:
        status = service.status_payload()
        assert status["phase"] == "ready", status
        assert status["is_ready"] is True
    finally:
        service.shutdown()


def test_tts_setup_restores_interrupted_task_as_retryable(tmp_path: Path) -> None:
    """程序在下载中退出后，下一次启动必须显示中断并允许重试。"""

    settings = _settings(tmp_path)
    Path(settings.voice_setup_path).write_text(
        '{"provider":"local_streamvox","is_ready":false,"phase":"download",'
        '"model_id":"qwen3-tts-clone-0.6b-gguf","task_id":"task-1",'
        '"progress":{"phase":"download","completed_bytes":12,"total_bytes":100}}',
        encoding="utf-8",
    )

    service = TtsSetupService(settings=settings, active_card_provider=lambda: None, save_card=lambda _card: None)
    try:
        status = service.status_payload()
        assert status["phase"] == "interrupted"
        assert status["task_id"] == "task-1"
        assert status["can_retry"] is True
        assert status["progress"]["completed_bytes"] == 12
    finally:
        service.shutdown()


def test_legacy_sparse_progress_is_complete_when_restored(tmp_path: Path) -> None:
    """旧版本在校验文件时遗漏的字节字段不能让刷新后的页面再次拒绝状态。"""

    settings = _settings(tmp_path)
    Path(settings.voice_setup_path).write_text(json.dumps({
        'phase': 'failed', 'model_id': 's2-pro-4b-gguf', 'task_id': 'existing-task',
        'error': '语音组件不可用', 'progress': {'phase': 'verify', 'current_file': 'weights.gguf'},
    }), encoding='utf-8')
    service = TtsSetupService(settings=settings, active_card_provider=lambda: None, save_card=lambda _card: None)
    try:
        status = service.status_payload()
        assert status['progress'] == {'phase': 'verify', 'current_file': 'weights.gguf', 'completed_bytes': 0, 'total_bytes': None}
        assert status['error'] == '语音组件不可用'
        assert status['can_retry']
    finally:
        service.shutdown()


def test_legacy_confirmation_requires_current_execution_and_asset_verification(tmp_path: Path) -> None:
    """没有素材与后端指纹的旧试听必须重新准备，不能沿用旧确认资格。"""

    settings = _settings(tmp_path)
    model_id = "qwen3-tts-clone-0.6b-gguf"
    preview_path = Path(settings.streamvox_model_dir) / model_id / ".nearmate-preview.wav"
    preview_path.parent.mkdir(parents=True)
    preview_path.write_bytes(b"RIFF-test")
    Path(settings.voice_setup_path).write_text(
        json.dumps(
            {
                "provider": "local_streamvox",
                "is_ready": False,
                "phase": "awaiting_confirmation",
                "model_id": model_id,
                "task_id": "task-2",
            }
        ),
        encoding="utf-8",
    )

    service = TtsSetupService(settings=settings, active_card_provider=lambda: None, save_card=lambda _card: None)
    try:
        status = service.status_payload()
        assert status["phase"] == "repair_required"
        assert status["can_confirm"] is False
        assert status["can_retry"] is True
        assert "preview_path" not in status
        assert "preview_path" not in json.dumps(status)
    finally:
        service.shutdown()


def test_tts_setup_discards_invalid_persisted_model_id(tmp_path: Path) -> None:
    """持久化文件里的模型编号必须来自固定目录，防止路径穿越读取试听文件。"""

    settings = _settings(tmp_path)
    outside_preview = tmp_path / "outside.wav"
    outside_preview.write_bytes(b"must-not-read")
    Path(settings.voice_setup_path).write_text(
        json.dumps(
            {
                "provider": "local_streamvox",
                "is_ready": False,
                "phase": "awaiting_confirmation",
                "model_id": "..",
                "task_id": "task-3",
            }
        ),
        encoding="utf-8",
    )

    service = TtsSetupService(settings=settings, active_card_provider=lambda: None, save_card=lambda _card: None)
    try:
        assert service.status_payload()["phase"] == "unconfigured"
        assert service.status_payload()["model_id"] is None
    finally:
        service.shutdown()


def test_interrupted_file_download_restores_without_overwriting_voice_state(tmp_path: Path) -> None:
    """重启只把独立文件下载标为中断，保留语音配置文件的原始内容。"""

    settings = _settings(tmp_path)
    voice_state = {'schema_version': 2, 'phase': 'unconfigured', 'is_ready': False}
    Path(settings.voice_setup_path).write_text(json.dumps(voice_state), encoding='utf-8')
    original_voice = Path(settings.voice_setup_path).read_bytes()
    download_path = Path(settings.voice_setup_path).with_name('voice-setup-model-download.json')
    download_path.write_text(json.dumps({'phase': 'download', 'model_id': 's2-pro-4b-gguf',
        'task_id': 'old-download', 'progress': {'phase': 'download', 'completed_bytes': 2, 'total_bytes': 10}}), encoding='utf-8')
    service = TtsSetupService(settings=settings, active_card_provider=lambda: None, save_card=lambda _card: None)
    try:
        status = service.download_status_payload()
        assert status['phase'] == 'interrupted'
        assert status['can_retry']
        assert status['progress']['completed_bytes'] == 2
        assert not status['can_confirm']
        assert Path(settings.voice_setup_path).read_bytes() == original_voice
    finally:
        service.shutdown()


def test_configure_auto_probes_when_capabilities_cache_is_empty(tmp_path: Path) -> None:
    """重启后无探测缓存时，保存执行方式与目录必须自动按需探测而不报错拦截。"""

    settings = _settings(tmp_path)
    probe_calls: list[int] = []

    def fake_probe() -> dict[str, object]:
        probe_calls.append(1)
        return {
            "backends": [
                {"kind": "onnx", "backend": "cpu", "available": True},
                {"kind": "llama", "backend": "cpu", "available": True},
            ],
            "recommendation": {"onnx_provider": "cpu", "llama_backend": "cpu"},
        }

    service = TtsSetupService(
        settings=settings,
        active_card_provider=lambda: None,
        save_card=lambda _card: None,
        capability_probe=fake_probe,
    )
    try:
        configured = service.configure(
            ExecutionConfiguration(
                selection=ExecutionSelection(onnx_provider="cpu", llama_backend="cpu"),
                model_directory=str(tmp_path / "models"),
            )
        )
        assert len(probe_calls) == 1
        assert configured["confirmed"] is True
        assert configured["selection"] == {"onnx_provider": "cpu", "llama_backend": "cpu"}
        assert settings.streamvox_llama_backend == "cpu"
    finally:
        service.shutdown()


def test_catalog_hides_internal_qa_jargon_and_disk_error_uses_gb(tmp_path: Path, monkeypatch) -> None:
    """模型目录不再暴露内部 QA 文案，磁盘不足报错换算为 GB 并显示可用空间。"""

    import shutil
    from companion.core.voice_setup_assets import validate_model_directory

    settings = _settings(tmp_path)
    service = TtsSetupService(
        settings=settings,
        active_card_provider=lambda: None,
        save_card=lambda _card: None,
    )
    try:
        for item in service.catalog_payload()["models"]:
            assert "数值与实机未验证" not in str(item["verification_status"])
    finally:
        service.shutdown()

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: shutil._ntuple_diskusage(10 * 1024**3, 9 * 1024**3, 1 * 1024**3),
    )
    try:
        validate_model_directory(str(tmp_path / "models"), required_bytes=5 * 1024**3)
    except ValueError as error:
        assert "1.0 GB" in str(error)
        assert "5.0 GB" in str(error)
        assert "字节" not in str(error)
    else:
        raise AssertionError("预期抛出磁盘空间不足错误")


def test_verify_context_file_missing_does_not_leak_windows_path(tmp_path: Path) -> None:
    """本地文件缺失触发待修复态时，不向前端泄露绝对路径或英文异常原文。"""

    settings = _settings(tmp_path)
    service = TtsSetupService(
        settings=settings,
        active_card_provider=lambda: None,
        save_card=lambda _card: None,
    )
    service._state = {"phase": "ready", "is_ready": True, "model_id": "s2-pro-4b-gguf"}
    service._verify_context = lambda: (_ for _ in ()).throw(  # type: ignore[method-assign]
        FileNotFoundError(2, "No such file", "C:\\Users\\secret\\models\\preview.wav")
    )
    try:
        status = service.status_payload()
        assert status["phase"] == "repair_required"
        assert "secret" not in str(status["error"])
        assert "C:\\" not in str(status["error"])
        assert "缺失" in str(status["error"])
    finally:
        service.shutdown()


def test_configure_checks_idle_before_probing_deduplicates_probes_and_releases_mutation_lock(
    tmp_path: Path,
) -> None:
    """运行中拒绝配置不得白跑硬件探测；并发首次配置单飞探测且不占用全局配置变更锁。"""

    import asyncio
    from concurrent.futures import Future
    import threading
    from types import SimpleNamespace

    from companion.core.application.errors import StateConflict
    from companion.core.application.runtime_reconfiguration import (
        RuntimeReconfigurationCoordinator,
    )
    from companion.core.tts_setup_service import _format_tts_user_error
    from companion.llm.config import LlmSettings

    settings = _settings(tmp_path)
    settings.llm = LlmSettings.model_validate(
        {
            "schema_version": 2,
            "credentials": {
                "deepseek": {"base_url": "https://api.deepseek.com/v1", "api_key": "k1"},
                "qwen": {
                    "base_url": "https://ws.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
                    "api_key": "k2",
                },
            },
            "role_bindings": {
                "foreground": "deepseek:deepseek-flash:chat",
                "summary": "deepseek:deepseek-flash:chat",
                "cognitive": "qwen:qwen3.6-plus:chat",
                "character_authoring": None,
            },
        }
    )

    probe_started = threading.Event()
    release_probe = threading.Event()
    probe_calls: list[bool] = []
    mutation_lock_states: list[bool] = []
    coordinator_holder: list[RuntimeReconfigurationCoordinator] = []

    def controlled_probe() -> dict[str, object]:
        probe_calls.append(True)
        if coordinator_holder:
            mutation_lock_states.append(
                coordinator_holder[0]._configuration_mutation_lock.locked()
            )
        probe_started.set()
        assert release_probe.wait(timeout=3.0)
        return {
            "backends": [
                {"kind": "onnx", "backend": "cpu", "available": True},
                {"kind": "llama", "backend": "cpu", "available": True},
            ],
            "recommendation": {"onnx_provider": "cpu", "llama_backend": "cpu"},
        }

    service = TtsSetupService(
        settings=settings,
        active_card_provider=lambda: None,
        save_card=lambda _card: None,
        capability_probe=controlled_probe,
    )
    try:
        # 1. 有未完成的语音任务时，configure 必须在拉起探测子进程前直接抛 StateConflict。
        running_future: Future[None] = Future()
        service._future = running_future
        try:
            service.configure(
                ExecutionConfiguration(
                    selection=ExecutionSelection(onnx_provider="cpu", llama_backend="cpu"),
                    model_directory=str(tmp_path / "models"),
                )
            )
        except StateConflict:
            pass
        else:
            raise AssertionError("任务运行中调用 configure 应当抛出 StateConflict")
        assert probe_calls == []
        running_future.set_result(None)
        service._future = None

        # 2. 通过 RuntimeReconfigurationCoordinator 并发触发时，探测不在全局配置锁内且单飞执行。
        coordinator = RuntimeReconfigurationCoordinator(
            settings=settings,
            hub=SimpleNamespace(  # type: ignore[arg-type]
                bootstrap=SimpleNamespace(status_payload=lambda: {"voice": {"is_ready": False}}),
                publisher=lambda _domain: SimpleNamespace(publish_ephemeral=lambda _e: asyncio.sleep(0)),
                publish_application_status=lambda: asyncio.sleep(0),
            ),
            realtime_input_runtime_owner=SimpleNamespace(shutdown=lambda: None),  # type: ignore[arg-type]
            assistant_process_supervisor=SimpleNamespace(  # type: ignore[arg-type]
                detach_for_shutdown=lambda: None,
                shutdown=lambda: None,
            ),
            activity_service=SimpleNamespace(),  # type: ignore[arg-type]
            background_agent_interactions=SimpleNamespace(),  # type: ignore[arg-type]
            interrupt_runtime_activities=lambda _epoch: [],
            release_runtime_memory_compaction=lambda _epoch: False,
            restart_livekit_media_session=lambda: asyncio.sleep(0, result=False),
            tts_setup=service,
        )
        coordinator_holder.append(coordinator)

        config = ExecutionConfiguration(
            selection=ExecutionSelection(onnx_provider="cpu", llama_backend="cpu"),
            model_directory=str(tmp_path / "models"),
        )

        async def run_concurrent_configure() -> None:
            task1 = asyncio.create_task(coordinator.configure_voice_execution(config))
            task2 = asyncio.create_task(coordinator.configure_voice_execution(config))
            assert await asyncio.to_thread(probe_started.wait, 3.0)
            assert coordinator._configuration_mutation_lock.locked() is False
            release_probe.set()
            res1, res2 = await asyncio.gather(task1, task2)
            assert res1["confirmed"] is True
            assert res2["confirmed"] is True

        asyncio.run(run_concurrent_configure())
        assert len(probe_calls) == 1
        assert mutation_lock_states == [False]

        # 3. _format_tts_user_error 必须拦截 UNC 路径和夹带中文名的英文 ValueError。
        assert "nas" not in _format_tts_user_error(ValueError(r"模型校验失败 \\nas\语音\m.gguf"))
        assert "Invalid" not in _format_tts_user_error(ValueError("Invalid role '火花': missing token"))
    finally:
        release_probe.set()
        service.shutdown()
