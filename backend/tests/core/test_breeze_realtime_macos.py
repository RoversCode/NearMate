"""Optional local Mac smoke test. Uses a temporary character, execution state and voice cache."""

from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import time
import wave

import pytest
from pydantic import BaseModel

from companion.audio.leading_silence_gate import LeadingSilenceGate
from companion.audio.providers.tts_provider import StreamVoxProviderConfig, StreamVoxTtsProvider
from companion.audio.streamvox_models import BREEZE_ORIGINAL, BREEZE_REALTIME
from companion.character_cards.models import VoiceBindingSection
from companion.core.settings import Settings
from companion.core.streamvox_runtime_config import read_prepared_character_voice
from companion.core.tts_setup_service import PREVIEW_TEXT, TtsSetupService


class _Meta(BaseModel):
    card_id: str = "sample"
    voice_binding: VoiceBindingSection


class _Card(BaseModel):
    meta: _Meta


def exercise_switch(tmp_path, models, reference, prompt, catalog):
    card_dir = tmp_path / "characters/sample"
    card_dir.mkdir(parents=True)
    ref = card_dir / "voice/reference.wav"
    ref.parent.mkdir()
    shutil.copyfile(reference, ref)
    settings = Settings(
        user_settings_path=str(tmp_path / "settings.json"),
        bootstrap_db_path=str(tmp_path / "test.sqlite3"),
        character_cards_dir=str(card_dir.parent),
        streamvox_model_dir=str(models),
        voice_setup_path=str(tmp_path / "voice-setup.json"),
        execution_config_path=str(tmp_path / "execution.json"),
        model_catalog_path=str(catalog),
    )
    execution = Path(settings.execution_config_path)
    setup = Path(settings.voice_setup_path)
    execution.write_text(
        json.dumps(
            dict(
                schema_version=1,
                model_directory=str(models),
                selection=dict(onnx_provider="cpu", llama_backend="metal"),
            )
        )
    )
    card = _Card(
        meta=_Meta(
            voice_binding=VoiceBindingSection(
                streamvox_model=BREEZE_ORIGINAL,
                role_name="demo",
                reference_audio_path="voice/reference.wav",
                prompt_text=prompt,
                seed=17,
                inference_options={},
            )
        )
    )

    def save(value):
        nonlocal card
        card = value

    def service():
        return TtsSetupService(settings=settings, active_card_provider=lambda: card, save_card=save)

    rows = []
    for key in (BREEZE_REALTIME, BREEZE_ORIGINAL, BREEZE_REALTIME):
        svc = service()
        before = card.meta.voice_binding.streamvox_model
        try:
            choices = svc.catalog_payload()["models"]
            assert [m["model_id"] for m in choices if m.get("is_default")] == [BREEZE_REALTIME]
            assert {m["model_id"] for m in choices if m["local_state"] == "downloaded"} >= {
                BREEZE_REALTIME,
                BREEZE_ORIGINAL,
            }
            if rows:
                assert svc.status_payload()["is_ready"]
            task = svc.start(key)
            svc._future.result(timeout=240)
            status = svc.status_payload()
            assert status["phase"] == "awaiting_confirmation" and status["can_confirm"], status
            with wave.open(io.BytesIO(svc.preview_bytes(task["task_id"]))) as audio:
                assert (
                    audio.getframerate() == 24000 and audio.getnchannels() == 1 and audio.getsampwidth() == 2
                )
                preview = audio.readframes(audio.getnframes())
            assert card.meta.voice_binding.streamvox_model == before
            assert svc.confirm(task["task_id"])["is_ready"]
            assert card.meta.voice_binding.streamvox_model == key
            assert [r["model_id"] for r in svc.catalog_payload()["models"] if r["is_current"]] == [key]
        finally:
            svc.shutdown()

        prepared = read_prepared_character_voice(
            card=card, reference_audio=ref, execution_config_path=execution, voice_setup_path=setup
        )
        config = StreamVoxProviderConfig(
            model=key,
            device="gpu",
            llama_backend=prepared.llama_backend,
            onnx_provider=prepared.onnx_provider,
            model_directory=prepared.model_directory,
            voice_directory=prepared.voice_directory,
            voice_setup_path=setup,
            execution_config_path=execution,
            streamvox_seed=17,
            role_name="demo",
            inference_options={},
        )
        provider = StreamVoxTtsProvider(config=config)
        try:
            engine = provider._engine
            assert provider.runtime_state()["model"] == key and engine.model_id == key
            assert engine.model == BREEZE_ORIGINAL
            assert (engine.runtime_info.metadata.get("variant") == BREEZE_REALTIME) == (
                key == BREEZE_REALTIME
            )
            with closing(iter(provider.stream_segment(PREVIEW_TEXT, "cancelled"))) as stream:
                assert next(stream).pcm16
            start = time.perf_counter()
            audio = bytearray()
            first = None
            gaps = []
            count = 0
            for block in provider.stream_segment(PREVIEW_TEXT, "new"):
                received = (time.perf_counter() - start) * 1000
                if block.is_final:
                    assert block.pcm16 == b""
                    continue
                if first is None:
                    first = received
                gaps.append(received - first - len(audio) / 48)
                count += 1
                audio.extend(block.pcm16)
            elapsed = time.perf_counter() - start
            assert count > 1 and audio == preview and first is not None
            gate = LeadingSilenceGate(sample_rate=24000, adaptive=True)
            assert any(
                chunk.pcm16
                for chunk in list(
                    provider.stream_segment("雨停了，我们出去走走吧。", "gate", leading_gate=gate)
                )
            )
            row = dict(
                model=key,
                cache=prepared.voice_directory.name,
                sha256=hashlib.sha256(audio).hexdigest(),
                packets=count,
                first_ms=first,
                rtf=elapsed * 48000 / len(audio),
                max_gap_ms=max(gaps),
            )
            print("verified", json.dumps(row), flush=True)
            rows.append(row)
        finally:
            provider._engine.shutdown()
    assert rows[0]["cache"] == rows[2]["cache"] != rows[1]["cache"]
    assert rows[0]["sha256"] == rows[2]["sha256"]
    return rows


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Silicon only")
def test_switch_real_voice_in_both_directions(tmp_path, monkeypatch):
    keys = ("NEARMATE_TEST_APPLE_VOICE_MODELS", "NEARMATE_TEST_VOICE_WAV", "NEARMATE_TEST_VOICE_PROMPT")
    if not all(os.getenv(k) for k in keys):
        pytest.skip("Provide a local Mac model directory, approved speech sample and transcript")
    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "macos")
    monkeypatch.setenv("STREAMVOX_HOME", str(tmp_path / "sdk"))
    models = Path(os.environ[keys[0]]).resolve()
    exercise_switch(
        tmp_path,
        models,
        Path(os.environ[keys[1]]),
        os.environ[keys[2]],
        Path(__file__).resolve().parents[3] / "installer/model-catalog.json",
    )
