"""使用打包版的 Python、模型和 LiveKit 进行本机双向通话。全程没有物理录音、播放或外部 API。"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import signal
import socket
import subprocess
import sys
import threading
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import numpy as np
import pytest

APP = Path(os.environ.get(
    "NEARMATE_TEST_MAC_APP", Path(__file__).resolve().parents[3] / "dist/macos-arm64/NearMate.app"
)).resolve()
ANSWER = "我想听你讲一个关于海边的故事。"
MODEL = os.getenv("NEARMATE_TEST_MAC_SESSION_MODEL", "moss-tts-nano-onnx")
pytestmark = pytest.mark.skipif(
    sys.platform != "darwin"
    or platform.machine() != "arm64"
    or os.getenv("NEARMATE_TEST_MAC_SESSION") != "1",
    reason="用 macos:build --all-voices 准备应用后设置 NEARMATE_TEST_MAC_SESSION=1",
)


class LocalModel(BaseHTTPRequestHandler):
    """只替代云端文字回答，语音输入与合成均走正式推理链路。"""

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_error(404)
            return
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        info = {"id": "chatcmpl-local-test", "model": data["model"], "created": 1}
        message = {"role": "assistant", "content": ANSWER}
        if data.get("stream"):
            events = []
            for delta in (message, {}):
                choice = {"index": 0, "delta": delta, "finish_reason": None if delta else "stop"}
                payload = {**info, "object": "chat.completion.chunk", "choices": [choice]}
                events.append("data: " + json.dumps(payload) + "\n\n")
            body = ("".join(events) + "data: [DONE]\n\n").encode()
            content_type = "text/event-stream"
        else:
            choice = {"index": 0, "message": message, "finish_reason": "stop"}
            body = json.dumps({**info, "object": "chat.completion", "choices": [choice]}).encode()
            content_type = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _local_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def _runtime(folder: Path):
    from companion.llm.config import LlmSettings
    from companion.records.bootstrap_secret_store import BootstrapSecretStore

    from installer.macos.verify import bundle_environment

    base = APP / "Contents/Resources/runtime"
    python = base / "python/bin/python3.12"
    profile = folder / "隔离 Profile"
    profile.mkdir()
    env = bundle_environment(base, python, str(profile))
    control_port = _local_port()
    port = _local_port()
    url = f"ws://127.0.0.1:{port}"
    key, secret = uuid.uuid4().hex, uuid.uuid4().hex
    env.update(
        CONTROL_PORT=str(control_port),
        LIVEKIT_URL=url,
        LIVEKIT_API_KEY=key,
        LIVEKIT_API_SECRET=secret,
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
    )
    config = {
        "port": port,
        "bind_addresses": ["127.0.0.1"],
        "keys": {key: secret},
        "logging": {"level": "error"},
        "rtc": {
            "tcp_port": _local_port(),
            "udp_port": _local_port(socket.SOCK_DGRAM),
            "enable_loopback_candidate": True,
            "use_external_ip": False,
        },
    }
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as mock:
        settings = LlmSettings()
        for credential in settings.credentials.values():
            credential.api_key = "local-test"
            credential.base_url = f"http://127.0.0.1:{mock.server_port}/v1"
        store = BootstrapSecretStore(profile / "companion.sqlite3")
        store.initialize()
        store.save_llm_config_json(settings.model_dump_json())
        server = threading.Thread(target=mock.serve_forever, daemon=True)
        server.start()
        children = []
        try:
            for name, command, environment in (
                (
                    "livekit",
                    [base / "tools/livekit/livekit-server"],
                    {"LIVEKIT_CONFIG": json.dumps(config)},
                ),
                ("backend", [python, "-I", "-B", "-X", "utf8", "-u", "-m", "companion.core.main"], env),
            ):
                with (folder / f"{name}.log").open("wb") as log:
                    children.append(
                        subprocess.Popen(
                            command,
                            cwd=base / "backend",
                            env=environment,
                            stdout=log,
                            stderr=subprocess.STDOUT,
                            start_new_session=True,
                        )
                    )
            yield control_port, url, children
        finally:
            for child in reversed(children):
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
            mock.shutdown()
            server.join()
    assert all(child.returncode in (0, -signal.SIGTERM) for child in children)
    log = (folder / "backend.log").read_text(encoding="utf-8", errors="replace")
    for failure in (
        "Traceback (most recent call last)",
        "leaked semaphore objects",
        "Assistant runtime bridge thread failed",
        "LiveKit 媒体会话重建失败",
    ):
        assert failure not in log, log[-2500:]


async def _configure(client: httpx.AsyncClient, children):
    async def request(path, verb="GET", body=None):
        response = await client.request(verb, path, json=body)
        return response.raise_for_status().json()

    async with asyncio.timeout(50):
        while True:
            assert all(p.poll() is None for p in children)
            try:
                assert (await request("runtime/profile"))["profile"] == "macos"
                break
            except httpx.ConnectError:
                await asyncio.sleep(0.2)
    default_models = Path.home() / "Library/Application Support/NearMate/streamvox/ckpts"
    models = Path(os.environ.get("NEARMATE_TEST_MAC_TTS_DIR", str(default_models))).resolve()
    tts = "bootstrap/tts/"
    selection = (await request(tts + "probe", "POST"))["recommendation"]
    assert selection["llama_backend"] == "metal"
    await request(
        tts + "configuration",
        "PUT",
        {"schema_version": 1, "selection": selection, "model_directory": str(models)},
    )
    catalog = await request(tts + "models")
    # 必须使用已安装模型，测试不得意外触发下载。
    current = next(row for row in catalog["models"] if row["model_id"] == MODEL)
    assert current["local_state"] == "downloaded"
    native = current["repository"].endswith("-Apple")
    if native:
        assert current["realtime"]["source"] == "reference"
        assert current["realtime"]["hot_packet_ms"] > 0
    task_id = (await request(tts + "tasks", "POST", {"model_id": MODEL}))["task_id"]
    async with asyncio.timeout(180):
        while True:
            state = await request(tts + "status")
            if state["phase"] == "awaiting_confirmation" and state["can_confirm"]:
                break
            assert state["phase"] not in {"interrupted", "failed", "repair_required", "cancelled"}, (
                state.get("error")
            )
            await asyncio.sleep(0.25)
    actual = state["actual_backends"]
    if native:
        assert actual.get("mlx") and not actual.get("onnx_sessions")
        if MODEL == "moss-tts-nano-onnx":
            assert set(actual["mlx"]) == {"global_lm", "local_lm", "audio_heads", "codec_encoder", "codec_decoder"}
        if MODEL == "voxcpm2-gguf":
            assert actual["llama"] == "metal"
    elif MODEL == "moss-tts-nano-onnx":
        assert actual.get("llama") == "metal" and "codec_decode_step" in actual["onnx_sessions"]
    else:
        assert actual.get("mlx")
    task = tts + "tasks/" + task_id
    preview = (await client.get(task + "/preview")).raise_for_status().content
    assert preview[:4] == b"RIFF" and len(preview) > 2048
    await request(task + "/confirm", "POST")
    async with asyncio.timeout(60):
        while not (await request("bootstrap/status"))["is_initialized"]:
            await asyncio.sleep(0.3)
        while True:
            result = await client.get("livekit/session")
            if result.status_code != 503 or not result.json().get("retryable"):
                return result.raise_for_status().json(), native
            await asyncio.sleep(0.3)


async def _conversation(client, events, session, *, native: bool):
    from livekit import rtc

    playback, uplink = rtc.Room(), rtc.Room()
    source = rtc.AudioSource(16000, 1, queue_size_ms=40)
    ready = asyncio.Event()
    frames = []
    voice_arrivals = []
    clock = asyncio.get_running_loop().time
    tasks = []

    async def listen(track):
        stream = rtc.AudioStream(track, sample_rate=16000, num_channels=1, frame_size_ms=10)
        try:
            async for packet in stream:
                pcm = bytes(packet.frame.data)
                frames.append(pcm)
                if np.mean(np.abs(np.frombuffer(pcm, dtype=np.int16).astype(np.int32))) >= 100:
                    voice_arrivals.append(clock())
        finally:
            await stream.aclose()

    @playback.on("track_subscribed")
    def on_track(track, publication, participant):
        if publication.name == "assistant-audio" and participant.identity == "companion-backend-agent":
            tasks.append(asyncio.create_task(listen(track)))
            ready.set()

    async def receive_response(started, source):
        messages = {}
        async with asyncio.timeout(60):
            while "assistant.audio_finished" not in messages:
                item = json.loads(await events.recv())
                messages[item["type"]] = item["payload"]
        assert "assistant.tts_timing" not in messages
        assert messages["assistant.text_final"]["text"] == ANSWER
        await asyncio.sleep(0.65)  # 接收 RTP 管线末尾的帧
        pcm = np.frombuffer(b"".join(frames), dtype=np.int16)
        assert np.count_nonzero(np.abs(pcm) > 250) > 900
        assert voice_arrivals
        print(f"{MODEL} {source} 到 LiveKit 首个有效语音帧 {(voice_arrivals[0] - started) * 1000:.1f} ms")
        return messages["user.final_transcript"]["text"], pcm

    try:
        await playback.connect(session["url"], session["desktop_ui"]["token"])
        await asyncio.wait_for(ready.wait(), timeout=12)
        submission = str(uuid.uuid4())
        question = "你想听什么样的故事？"
        submitted_at = clock()
        (
            await client.post(
                "turn-submissions", json={"submission_id": submission, "message_text": question}
            )
        ).raise_for_status()
        (await client.put(f"turn-submissions/{submission}/context", json={})).raise_for_status()
        text, audio = await receive_response(submitted_at, "文字提交")
        assert text == question
        frames.clear()
        voice_arrivals.clear()
        # 直接将收到的第一轮合成语音送回 clean-mic，不打开系统麦克风或扬声器。
        await uplink.connect(session["url"], session["desktop_aec"]["token"])
        track = rtc.LocalAudioTrack.create_audio_track("clean-mic", source)
        await uplink.local_participant.publish_track(track)
        mode = (await client.post("followup/toggle")).raise_for_status().json()
        if mode["followup_state"] == "followup_cool":
            (await client.post("followup/toggle")).raise_for_status()
        samples = np.pad(audio, (16000, 48000 + (-len(audio)) % 160))
        last_speech_at = None
        for block in samples.reshape(-1, 160):
            if np.mean(np.abs(block.astype(np.int32))) >= 100:
                last_speech_at = clock()
            await source.capture_frame(rtc.AudioFrame(block.tobytes(), 16000, 1, 160))
        await source.wait_for_playout()
        assert last_speech_at is not None
        heard, reply = await receive_response(last_speech_at, "末帧输入语音提交")
        assert "".join(c for c in heard if c.isalnum()) == ANSWER.rstrip("。")
        assert reply.size >= 16000
        if native:
            # 再提交一轮，让主进程能用三个完成的开头句段替换参考机数据。
            frames.clear()
            voice_arrivals.clear()
            started = clock()
            more = str(uuid.uuid4())
            (await client.post("turn-submissions", json={"submission_id": more, "message_text": question})).raise_for_status()
            (await client.put(f"turn-submissions/{more}/context", json={})).raise_for_status()
            text, _ = await receive_response(started, "第三轮文字提交")
            assert text == question
            result = (await client.get("bootstrap/tts/models")).raise_for_status().json()
            current = next(r for r in result["models"] if r["model_id"] == MODEL)
            latest = current["realtime"]
            assert latest["source"] == "session" and latest["samples"] >= 3
            assert latest["rtf"] > 0 and latest["onset_ms"] > 0
            assert latest["supported"] == (
                latest["rtf"] < 1 and latest["interruptions"] <= 0.05 * latest["samples"]
            )
            print("本次会话实时性", latest)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await source.aclose()
        await uplink.disconnect()
        await playback.disconnect()


@pytest.mark.asyncio
async def test_signed_app_text_to_speech_to_livekit_to_asr_and_back(tmp_path, monkeypatch):
    from websockets.asyncio.client import connect

    for key in ("HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(key, raising=False)
    with _runtime(tmp_path) as (port, url, children):
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}/api/", timeout=100, trust_env=False
        ) as client:
            session, native = await _configure(client, children)
            assert session["url"] == url
            async with connect(f"ws://127.0.0.1:{port}/ws/control", max_size=2**24) as events:
                await _conversation(client, events, session, native=native)
