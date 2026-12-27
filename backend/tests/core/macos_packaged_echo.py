"""对安装版的两条回声参考路径执行本地三方回环。测试信号只在内存和临时文件中传递。"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import subprocess
import time
import wave
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from audio_aec_poc import macos_capture
from audio_aec_poc.session_transport import CaptureProfile, detect_capture_profile
from audio_aec_sidecar import main
from companion.livekit.token_service import LiveKitTokenConfig, LiveKitTokenService
from livekit import rtc


def port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@contextmanager
def local_room():
    auth = LiveKitTokenConfig(secrets.token_hex(16), secrets.token_hex(32))
    http, tcp = port(), port()
    while tcp == http:
        tcp = port()
    config = {
        "port": http,
        "bind_addresses": ["127.0.0.1"],
        "keys": {auth.api_key: auth.api_secret},
        "logging": {"level": "error"},
        "rtc": {
            "tcp_port": tcp,
            "udp_port": port(socket.SOCK_DGRAM),
            "enable_loopback_candidate": True,
            "use_external_ip": False,
        },
    }
    server = subprocess.Popen(["livekit-server"], env={**os.environ, "LIVEKIT_CONFIG": json.dumps(config)})
    try:
        for _ in range(100):
            assert server.poll() is None
            try:
                with socket.create_connection(("127.0.0.1", http), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            raise TimeoutError("测试用的 LiveKit 服务未就绪")
        yield f"ws://127.0.0.1:{http}", LiveKitTokenService(auth)
    finally:
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


class SyntheticHAL:
    """以真实 10 毫秒节奏回灌延迟 40ms 的扬声器音频，末尾加入本地独立信号。"""

    sample_rate = 48000

    def __init__(self, playback, system):
        self.playback = playback
        self.system = system
        self.frame = 0
        self.playback_index = None
        self.delay = deque([None] * 4)
        self.start = None

    def read_into(self, pair):
        if self.start is None:
            self.start = time.monotonic()
        time.sleep(max(0, self.start + (self.frame + 1) * 0.01 - time.monotonic()))
        i = self.frame
        pair.fill(0)
        # 麦克风可能比 UI 的 RTP 订阅先启动。独立推进播放游标，不让采集
        # 时钟永久领先网络包。只将真正播放过的帧延迟 40 ms 回灌到麦克风。
        if self.playback_index is None and len(self.playback) >= 3:
            self.playback_index = len(self.playback) - 3
        output = None
        if self.playback_index is not None and self.playback_index < len(self.playback):
            output = self.playback[self.playback_index]
            self.playback_index += 1
            if self.system:
                pair[:, 0] = output
        echo = self.delay.popleft()
        self.delay.append(output)
        if echo is not None:
            pair[:, 1] = echo * 0.45
        if i >= 415:
            pair[:, 1] += 0.22 * np.sin((np.arange(480) + i * 480) * (440 * 2 * np.pi / 48000))
        self.frame += 1


class SyntheticStream:
    """同一设备的两个采集句柄共享播放时钟，只有第一个句柄会故障。"""

    sample_rate = 48000

    def __init__(self, device, fault, replacement):
        self.device = device
        self.fault = fault
        self.priming = replacement
        self.closed = 0
        self.active_frames = 0

    def read_into(self, pair):
        assert not self.closed
        if self.priming:
            # 新句柄在后台试读，原句柄继续负责模拟设备的时钟。
            pair.fill(0)
            self.priming = False
            return
        self.device.read_into(pair)
        if self.device.frame > 175:
            if self.fault == "periodic_gaps":
                # 复现实机超过播放截止时间后，每个 HAL 周期固定缺掉一段的现象。
                pos = self.device.frame * len(pair) + np.arange(len(pair))
                pair[pos % 512 < 334, 0] = 0
            elif self.fault:
                pair[:, 0] = 0
        if np.any(pair[:, 0]):
            self.active_frames += 1

    def route_changed(self, **kwargs):
        return False

    def close(self):
        self.closed += 1


def verify_delayed_playback():
    """确定性复现麦克风比播放提前 150 ms 启动，再验证实际播放与回声的时间差。"""
    playback = []
    stream = SyntheticHAL(playback, True)
    block = np.empty((480, 2), dtype=np.float32)
    with patch.object(time, "sleep"):
        for _ in range(15):
            stream.read_into(block)
            assert not block.any()
        playback.extend([np.ones(480, np.float32), np.zeros(480, np.float32), np.zeros(480, np.float32)])
        stream.read_into(block)
        assert np.all(block[:, 0] == 1) and not block[:, 1].any()
        for _ in range(3):
            stream.read_into(block)
            assert not block.any()
        stream.read_into(block)
        np.testing.assert_allclose(block[:, 1], 0.45)


async def send_reference(source):
    rng = np.random.default_rng(1234)
    noise = np.convolve(rng.normal(size=48000 * 9) * 0.2, np.ones(3) / 3, mode="same")
    for chunk in noise.reshape(-1, 480):
        data = np.clip(chunk * 32767, -32768, 32767).astype(np.int16).tobytes()
        await source.capture_frame(rtc.AudioFrame(data, 48000, 1, 480))


async def receive(track, rate, frames):
    stream = rtc.AudioStream(track, sample_rate=rate, num_channels=1, frame_size_ms=10)
    try:
        async for packet in stream:
            frames.append(
                np.frombuffer(bytes(packet.frame.data), dtype=np.int16).astype(np.float32) / 32767
            )
    finally:
        await stream.aclose()


async def check_echo(url, tokens, system, *, fault=None):
    room = "local-audio-test-" + (fault or str(int(system)))
    debug = Path.cwd() / room
    playback, returned, tasks = [], [], []
    publisher, ui = rtc.Room(), rtc.Room()
    source = rtc.AudioSource(48000, 1, queue_size_ms=30)

    def token(name):
        return tokens.create_join_token(room, name, name)

    @publisher.on("track_subscribed")
    def subscribe_clean(track, publication, participant):
        if publication.name == "clean-mic":
            tasks.append(asyncio.create_task(receive(track, 16000, returned)))

    @ui.on("track_subscribed")
    def subscribe_output(track, publication, participant):
        if publication.name == "assistant-audio":
            tasks.append(asyncio.create_task(receive(track, 48000, playback)))

    try:
        await ui.connect(url, token("desktop-ui"))
        await publisher.connect(url, token("publisher"))
        await publisher.local_participant.publish_track(
            rtc.LocalAudioTrack.create_audio_track("assistant-audio", source)
        )
        tasks.append(asyncio.create_task(send_reference(source)))
        hal = SyntheticHAL(playback, system)
        streams = []

        def open_stream(mic, speaker):
            assert mic == "synth" and speaker == ("synth" if system else None)
            if streams and fault == "reopen_failed":
                raise OSError("test: tap unavailable")
            stream = SyntheticStream(hal, None if streams else fault, replacement=bool(streams))
            streams.append(stream)
            return stream

        watchdog = SimpleNamespace(is_parent_alive=lambda: hal.frame < 535)
        device = {
            "id": "synth",
            "name": "simulated",
            "inputs": 1,
            "outputs": 1,
            "default_input": True,
            "default_output": True,
        }
        config = main.SidecarConfig(
            url,
            token("desktop-aec"),
            room,
            "desktop-aec",
            os.getpid(),
            warmup_seconds=0.3,
            debug_output_dir=debug,
        )
        assert detect_capture_profile() is CaptureProfile.MACOS_CORE_AUDIO
        with (
            patch.object(
                macos_capture, "device_snapshot", return_value=macos_capture.CoreAudioBackend([device])
            ),
            patch.object(macos_capture, "host_supports_taps", return_value=system),
            patch.object(macos_capture, "_open_stream", side_effect=open_stream),
            patch.object(macos_capture, "load_library", side_effect=AssertionError("测试禁止接触真实硬件")),
            patch.object(main, "ParentWatchdog", return_value=watchdog),
        ):
            result = await main.run_from_config(config)
        await asyncio.sleep(0.2)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await source.aclose()
        await publisher.disconnect()
        await ui.disconnect()

    def recorded(name, rate):
        (path,) = debug.rglob(f"{name}.wav")
        with wave.open(str(path), "rb") as wav:
            assert wav.getframerate() == rate and wav.getnchannels() == 1
            return np.frombuffer(wav.readframes(wav.getnframes()), np.int16) / 32767

    def rms(samples):
        return np.sqrt(np.mean(samples**2))

    mic, clean = recorded("mic_raw", 48000), recorded("mic_clean", 16000)
    before, after = rms(mic[96000:144000]), rms(clean[32000:48000])
    suppression = 20 * np.log10((before + 1e-10) / (after + 1e-10))
    print(f"system={system} fault={fault} streams={len(streams)} suppression={suppression:.1f}dB")
    assert all(stream.closed == 1 for stream in streams)
    assert len(returned) > 350 and result.frames_published >= 500
    (report,) = debug.rglob("diagnostics.json")
    diagnostics = json.loads(report.read_text())["capture_diagnostics"]
    if fault in ("periodic_gaps", "missing_playback"):
        assert len(streams) == 2 and streams[1].active_frames > 100
        assert diagnostics["tap_recovery_reason"] == fault
        assert diagnostics["tap_recoveries"] == 1
    else:
        assert len(streams) == 1
        if fault == "reopen_failed":
            assert diagnostics["tap_recovery_reason"] == "missing_playback"
    assert rms(recorded("speaker_ref", 48000)) > 0.02, "测试未收到扬声器参考信号"
    assert before > 0.01, "模拟麦克风未收到延迟回声"
    assert suppression > 6
    # 只消掉相干回声，后加入的本地信号要能抵达远端。
    tail = np.concatenate(returned)[-12000:]
    assert rms(tail) > 0.01
    spectrum = np.abs(np.fft.rfft(tail * np.hanning(tail.size)))
    assert abs(np.argmax(spectrum) * 16000 / tail.size - 440) < 4


async def verify():
    verify_delayed_playback()
    with local_room() as (url, tokens):
        for system in (True, False):
            await asyncio.wait_for(check_echo(url, tokens, system), timeout=30)
        for fault in ("missing_playback", "periodic_gaps", "reopen_failed"):
            await asyncio.wait_for(check_echo(url, tokens, True, fault=fault), timeout=30)


if __name__ == "__main__":
    asyncio.run(verify())
