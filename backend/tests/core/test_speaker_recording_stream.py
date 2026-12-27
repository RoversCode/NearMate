"""说话人注册与桌宠监听应各自保留连续的音频上下文。"""

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from companion.audio.bootstrap.realtime_asr_runtime import SileroVadRuntimeConfig
from companion.audio.providers.vad_provider import SileroVadProvider, SileroVadProviderConfig
from companion.core.api.routers.speaker_verification import router


RECORDING_URL = "/api/speaker-verification/recording-stream"
VOICE = b"\x00\x20" * 512
SILENCE = bytes(1024)


class ConsecutiveVoiceSession:
    """代替 ONNX 推理，连续两帧有声才判为人声。"""

    def __init__(self, config):
        self.previous_voiced = False

    def infer(self, frame):
        voiced = bool(frame.any())
        speech = voiced and self.previous_voiced
        self.previous_voiced = voiced
        return float(speech), 0.0


def recording_app(tmp_path, factory=ConsecutiveVoiceSession):
    vad = SileroVadProvider(SileroVadProviderConfig(
        runtime_config=SileroVadRuntimeConfig(model_path=tmp_path / "vad.onnx"),
        session_factory=factory,
    ))
    recordings = {}
    app = FastAPI()
    app.state.container = SimpleNamespace(
        hub=SimpleNamespace(speaker_recording_sessions=recordings),
        realtime_input_runtime_owner=SimpleNamespace(runtime=SimpleNamespace(vad_provider=vad)),
        speaker_verification=None,
        user_settings=None,
    )
    app.include_router(router)
    return TestClient(app), vad, recordings


def test_recording_progress_is_independent_of_live_microphone(tmp_path):
    client, live_vad, recordings = recording_app(tmp_path)
    with client.websocket_connect(RECORDING_URL) as recording:
        recording.send_bytes(SILENCE + VOICE + VOICE[:300])
        assert recording.receive_json()["speech_seconds"] == 0
        assert not live_vad.is_speech_frame(SILENCE)
        recording.send_bytes(VOICE[300:])
        assert recording.receive_json()["speech_seconds"] == 0.032
        assert not live_vad.is_speech_frame(VOICE)
        recording.send_bytes(VOICE * 99 + SILENCE)
        result = recording.receive_json()
        assert result["type"] == "completed"
        assert result["speech_seconds"] == 3.2
        assert recordings == {result["recording_id"]: VOICE * 100}


def test_cancelled_recording_leaves_no_voice_history(tmp_path):
    client, _, recordings = recording_app(tmp_path)
    for _ in range(2):
        with client.websocket_connect(RECORDING_URL) as recording:
            recording.send_bytes(VOICE)
            assert recording.receive_json()["speech_seconds"] == 0
    assert not recordings


def test_recording_vad_initialization_error_does_not_use_live_session(tmp_path):
    def factory(config):
        if sessions:
            raise RuntimeError("model unavailable")
        sessions.append(ConsecutiveVoiceSession(config))
        return sessions[0]

    sessions = []
    client, live_vad, recordings = recording_app(tmp_path, factory)
    with client.websocket_connect(RECORDING_URL) as recording:
        recording.send_bytes(VOICE * 2)
        result = recording.receive_json()
        assert result["type"] == "error"
        assert "重试" in result["message"]
    assert not live_vad.is_speech_frame(VOICE)
    assert not recordings
