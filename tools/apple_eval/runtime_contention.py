"""在 macOS 完整本地语音链路上串行比较多个 .app，使用临时配置和同一段合成输入。

从仓库根目录执行 python -m tools.apple_eval.runtime_contention --help。
在线回答由回环服务代替，可选模拟桌面端及时回传无截图状态。不打开物理麦克风、扬声器或用户的对话库。
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import hashlib
import io
import json
import mmap
import os
import plistlib
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
import numpy as np
import psutil
from companion.personal_memory.service import PersonalMemory
from livekit import rtc
from websockets.asyncio.client import connect

from backend.tests.core import test_macos_session as mac
from installer.macos import verify
from tools.apple_eval.desktop_playback import build_receiver, observe_playback

clock = time.monotonic
VOICE = "breeze-tts-2-realtime-apple"
VOICES = (VOICE, "moss-tts-nano-onnx")
FACT = "我更喜欢读悬疑小说"
SEED_FILES = ("execution-config.json", "voice-setup.json", "voices", "character-cards")


def voice_plan(count: int, choices: list[str] | None) -> list[str]:
    choices = choices or [VOICE]
    if len(choices) not in (1, count) or any(name not in VOICES for name in choices):
        raise ValueError("--voice 只需指定一次或按顺序给每个 --app 各指定一次")
    return choices * count if len(choices) == 1 else choices


def playout_checkpoints(count: int) -> list[int]:
    """应用只展示最近 12 轮。由后往前分组，开头不足 12 轮时单独读取一次。"""
    return list(reversed(range(count, 0, -12)))


def session_metrics(catalog: list[dict], voice: str) -> dict | None:
    (entry,) = (row for row in catalog if row["model_id"] == voice)
    timing = entry.get("realtime")
    if not timing or timing["source"] != "session":
        return None
    return {
        k: timing[k]
        for k in ("samples", "rtf", "onset_ms", "interruptions", "supported")
    }


def clone(source: Path, target: Path) -> None:
    """同一 APFS 卷内克隆模型，不能指向用户文件或已经存在的输出。"""
    if target.exists() or target.is_symlink() or source.is_symlink():
        raise ValueError(f"克隆路径不可用 {target.name}")
    subprocess.run(["/bin/cp", "-cR", source, target], check=True)


class VirtualMemory(ctypes.Structure):
    """mach/vm_statistics.h 的 vm_statistics64，取到 HOST_VM_INFO64_REV1_COUNT。"""

    _fields_ = [
        ("_page_counts", ctypes.c_uint32 * 3),
        ("wire_count", ctypes.c_uint32),
        ("_counters", ctypes.c_uint64 * 9),
        ("_reclaimable", ctypes.c_uint32 * 2),
        ("_compression", ctypes.c_uint64 * 2),
        ("swapins", ctypes.c_uint64),
        ("swapouts", ctypes.c_uint64),
        ("compressor_page_count", ctypes.c_uint32),
        ("_throttled", ctypes.c_uint32),
        ("_external", ctypes.c_uint32),
        ("internal_page_count", ctypes.c_uint32),
        ("_uncompressed", ctypes.c_uint64),
    ]


class MachineMemory:
    """同一采样时刻记录整机状态，避免把 GPU 占用和进程物理占用直接相加。"""

    def __init__(self):
        self.library = ctypes.CDLL("/usr/lib/libSystem.dylib")
        self.host = self.library.mach_host_self()

    def snapshot(self):
        data = VirtualMemory()
        words = ctypes.sizeof(data) // ctypes.sizeof(ctypes.c_uint32)
        count = ctypes.c_uint32(words)
        # HOST_VM_INFO64 = 4。单位是本机页数，不能把交换计数当成磁盘字节数。
        err = self.library.host_statistics64(
            self.host, 4, ctypes.byref(data), ctypes.byref(count)
        )
        if err or count.value != words:
            raise RuntimeError("无法读取 macOS 虚拟内存计数")
        scale = mmap.PAGESIZE / 2**20
        used = data.wire_count + data.internal_page_count + data.compressor_page_count
        return {
            "system_wired_mib": round(data.wire_count * scale, 1),
            "system_used_mib": round(used * scale, 1),
            "system_swapins": data.swapins,
            "system_swapouts": data.swapouts,
        }

    def close(self):
        task = ctypes.c_uint32.in_dll(self.library, "mach_task_self_")
        self.library.mach_port_deallocate(task, self.host)


class Resources:
    """采样后端、LiveKit 及当前子进程。phys_footprint 不等于包括文件缓存的全部物理内存。"""

    def __init__(self, children):
        self.backend = psutil.Process(children[-1].pid)
        self.livekit = psutil.Process(children[0].pid)
        self.usage = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage
        self.sysctl = ctypes.CDLL("/usr/lib/libSystem.dylib").sysctlbyname
        self.memory = MachineMemory()
        self.phase = "startup"
        self.start = clock()
        self.rows = []
        self.last_usage = {}
        self.done = threading.Event()
        self.sample()
        self.thread = threading.Thread(target=self.record, daemon=True)
        self.thread.start()

    def sample(self):
        level = ctypes.c_int()
        size = ctypes.c_size_t(ctypes.sizeof(level))
        self.sysctl(
            b"kern.memorystatus_vm_pressure_level",
            ctypes.byref(level),
            ctypes.byref(size),
            None,
            0,
        )
        mem = cpu = wakeups = reads = threads = 0
        processes = [self.backend, self.livekit, *self.backend.children(recursive=True)]
        for p in processes:
            # Darwin rusage_info_v2，UUID 占两个 uint64。仅记录数值，丢弃系统进程标识。
            raw = (ctypes.c_uint64 * 20)()
            if self.usage(p.pid, 2, ctypes.byref(raw)):
                continue
            mem += raw[9]
            usage = p.cpu_times()
            self.last_usage[p.pid] = (usage.user + usage.system, raw[5], raw[18])
            if p.pid == self.backend.pid:
                cpu = usage.user + usage.system
                wakeups = raw[5]
                reads = raw[18]
                threads = p.num_threads()
        self.rows.append(
            {
                **self.memory.snapshot(),
                "t": round(clock() - self.start, 3),
                "phase": self.phase,
                "pressure": level.value,
                "group_mib": round(mem / 2**20, 1),
                "group_cpu_s": round(sum(c[0] for c in self.last_usage.values()), 5),
                "group_wakeups": sum(c[1] for c in self.last_usage.values()),
                "group_reads_mib": round(
                    sum(c[2] for c in self.last_usage.values()) / 2**20, 2
                ),
                "backend_cpu_s": round(cpu, 5),
                "backend_wakeups": wakeups,
                "backend_threads": threads,
                "backend_read_mib": round(reads / 2**20, 2),
            }
        )

    def record(self):
        while not self.done.wait(0.25):
            try:
                self.sample()
            except (psutil.Error, OSError):
                continue

    def finish(self) -> list[dict]:
        self.done.set()
        self.thread.join()
        self.memory.close()
        return self.rows


def active(frame) -> bool:
    return np.mean(np.abs(frame.astype(np.int32))) >= 100


async def collect_reply(
    events, desktop: httpx.AsyncClient | None
) -> tuple[dict, float | None]:
    """可选模拟 Desktop 在开口后立即回传“无屏幕内容”，只响应本轮请求。"""
    messages = {}
    acknowledged = None
    async with asyncio.timeout(90):
        while "assistant.audio_finished" not in messages:
            event = json.loads(await events.recv())
            kind, payload = event["type"], event["payload"]
            messages[kind] = payload
            if desktop is None or kind != "environment.snapshot_requested":
                continue
            if acknowledged is not None or payload["reason"] != "voice_turn_started":
                raise RuntimeError("桌面回传请求重复或类型不正确")
            metadata = {
                "request_id": payload["request_id"],
                "turn_id": payload["turn_id"],
                "reason": payload["reason"],
                "captured_at": payload["created_at"],
                "capture_error": "synthetic_no_display",
            }
            response = await desktop.post(
                "environment/current", data={"metadata": json.dumps(metadata)}
            )
            response.raise_for_status()
            acknowledged = clock()
    if desktop is not None and acknowledged is None:
        raise RuntimeError("未收到本轮桌面回传请求")
    return messages, acknowledged


@asynccontextmanager
async def playback(session, events):
    room, ready = rtc.Room(), asyncio.Event()
    frames, voice, readers = [], [], []

    async def read(track):
        audio = rtc.AudioStream(
            track, sample_rate=16000, num_channels=1, frame_size_ms=10
        )
        try:
            async for item in audio:
                block = np.frombuffer(bytes(item.frame.data), dtype="<i2")
                frames.append(block)
                if not voice and active(block):
                    voice.append(clock())
        finally:
            await audio.aclose()

    @room.on("track_subscribed")
    def on_track(track, publication, participant):
        if (
            publication.name == "assistant-audio"
            and participant.identity == "companion-backend-agent"
        ):
            readers.append(asyncio.create_task(read(track)))
            ready.set()

    def reset():
        frames.clear()
        voice.clear()

    async def finish(desktop=None):
        messages, acknowledged = await collect_reply(events, desktop)
        await asyncio.sleep(0.65)
        if messages["assistant.text_final"]["text"] != mac.ANSWER or not voice:
            raise RuntimeError("本地固定回答或音轨无效")
        return (
            messages["user.final_transcript"]["text"],
            voice[0],
            np.concatenate(frames),
            acknowledged,
        )

    try:
        await room.connect(session["url"], session["desktop_ui"]["token"])
        await asyncio.wait_for(ready.wait(), 20)
        yield reset, finish
    finally:
        for task in readers:
            task.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        await room.disconnect()


def client(port):
    return httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{port}/api/", timeout=150, trust_env=False
    )


def events(port):
    return connect(f"ws://127.0.0.1:{port}/ws/control", max_size=2**24)


async def prepare(folder: Path, args, voice: str) -> np.ndarray:
    """只初始化一次音色和可选的 Metal 缓存。待测进程另起，首轮没有试播预热。"""
    stage = folder / "setup"
    stage.mkdir()
    voices = folder / "models"
    voices.mkdir()
    clone(args.models / voice, voices / voice)
    env = {"NEARMATE_TEST_MAC_TTS_DIR": str(voices)}
    with (
        patch.dict(os.environ, env),
        patch.object(mac, "MODEL", voice),
        patch.object(mac, "APP", args.app[-1]),
        mac._runtime(stage) as (port, _, children),
    ):
        async with client(port) as api:
            session, _ = await mac._configure(api, children)
            async with events(port) as ws, playback(session, ws) as (reset, finish):
                reset()
                uid = uuid.uuid4().hex
                (
                    await api.post(
                        "turn-submissions",
                        json={
                            "submission_id": uid,
                            "message_text": "你想听什么样的故事？",
                        },
                    )
                ).raise_for_status()
                (
                    await api.put(f"turn-submissions/{uid}/context", json={})
                ).raise_for_status()
                _, _, signal, _ = await finish()
    seed = folder / "seed"
    seed.mkdir()
    for name in SEED_FILES:
        clone(stage / "隔离 Profile" / name, seed / name)
    if args.vox:
        path = seed / "turn-detection" / "voxturn-v1"
        path.mkdir(parents=True)
        for group in ("q", "vox"):
            clone(args.vox / group, path / group)
        (path.parent / "voxturn.enabled").touch()
        if not args.cold:
            packed = "metal-fp16-v1.safetensors"
            if (args.vox / packed).is_file():
                clone(args.vox / packed, path / packed)
            else:
                python = (
                    args.app[-1] / "Contents/Resources/runtime/python/bin/python3.12"
                )
                code = (
                    "import sys; from pathlib import Path; from companion.audio.voxturn.metal import MetalTurn; "
                    "m = MetalTurn(Path(sys.argv[1]), cache=True); assert m.mapped"
                )
                await asyncio.to_thread(
                    subprocess.run,
                    [python, "-I", "-B", "-c", code, path],
                    check=True,
                    timeout=90,
                )
    if args.e5:
        path = seed / "personal-memory"
        path.mkdir()
        clone(args.e5, path / "multilingual-e5-small")
        memory = PersonalMemory(path)
        try:
            memory.change(
                "huohua", memory.snapshot("huohua")["revision"], "add", text=FACT
            )
        finally:
            memory.close()
        (path / "semantic.enabled").touch()
    span = np.flatnonzero(np.abs(signal.astype(np.int32)) > 120)
    return signal[max(0, span[0] - 2400) : span[-1] + 3200].copy()


async def ready(api, children, args):
    async with asyncio.timeout(120):
        while True:
            if any(p.poll() is not None for p in children):
                raise RuntimeError("测试进程在初始化期间退出")
            try:
                state = (
                    (await api.get("runtime/initialization"))
                    .raise_for_status()
                    .json()["state"]
                )
                if state in {"failed", "error"}:
                    raise RuntimeError("测试配置未能完成初始化")
                if state == "ready":
                    info = (
                        (await api.get("settings/turn-detection"))
                        .raise_for_status()
                        .json()
                    )
                    if info["phase"] == "error":
                        raise RuntimeError("所选模型未能加载")
                    session = await api.get("livekit/session")
                    if session.is_success and info["phase"] == "ready":
                        if info["active"] != ("voxturn" if args.vox else "smart_turn"):
                            raise RuntimeError("初始接话模型与指定条件不符")
                        if args.e5:
                            memory = (
                                (await api.get("personal-memory"))
                                .raise_for_status()
                                .json()
                            )
                            if [entry["text"] for entry in memory["entries"]] != [FACT]:
                                raise RuntimeError("未读取到指定的测试记忆")
                            if memory["semantic"]["phase"] != "ready":
                                await asyncio.sleep(0.2)
                                continue
                        return session.json()
            except httpx.ConnectError:
                pass
            await asyncio.sleep(0.25)


async def record_trial(row, output, receiver, speech_end, request) -> None:
    """即使桌面端计时失败，保留已完成的本机回放数据。仅完整批次进入正式汇总。"""
    try:
        if receiver:
            row.update(await receiver.measure(speech_end, request))
    finally:
        print(json.dumps(row, ensure_ascii=False), file=output, flush=True)
        print(row, flush=True)


async def replay(
    api, ws, session, signal, resources, hits, args, voice_id, journal, receiver=None
):
    source = rtc.AudioSource(16000, 1, queue_size_ms=40)
    uplink = rtc.Room()
    rows = []
    windows = []
    checkpoints = set(playout_checkpoints(len(args.gaps)))
    try:
        async with playback(session, ws) as (reset, finish):
            resources.phase = "idle"
            await asyncio.sleep(args.idle)
            await uplink.connect(session["url"], session["desktop_aec"]["token"])
            track = rtc.LocalAudioTrack.create_audio_track("clean-mic", source)
            await uplink.local_participant.publish_track(track)
            blocks = np.pad(signal, (16000, 48000 + (-len(signal)) % 160)).reshape(
                -1, 160
            )
            for i, gap in enumerate(args.gaps):
                resources.phase = f"gap-{i}"
                await asyncio.sleep(gap)
                reset()
                hits.clear()
                mode = (await api.post("followup/toggle")).raise_for_status().json()
                if mode["followup_state"] == "followup_cool":
                    (await api.post("followup/toggle")).raise_for_status()
                if receiver:
                    await receiver.arm()
                resources.phase = f"voice-{i}"
                last = None
                async with asyncio.TaskGroup() as group:
                    # 开口即响应，不能等整段音频送完才处理已排队的桌面请求。
                    listener = (
                        group.create_task(finish(api)) if args.mock_desktop else None
                    )
                    for block in blocks:
                        if active(block):
                            last = clock()
                        await source.capture_frame(
                            rtc.AudioFrame(block.tobytes(), 16000, 1, 160)
                        )
                    await source.wait_for_playout()
                text, first, audio, acknowledged = (
                    listener.result() if listener else await finish()
                )
                status = (
                    (await api.get("settings/turn-detection")).raise_for_status().json()
                )
                if (
                    last is None
                    or first <= last
                    or audio.size < 16000
                    or len(hits) != 1
                ):
                    raise RuntimeError("未取得唯一的前台请求和有效回复音频")
                correct = "".join(c for c in text if c.isalnum()) == mac.ANSWER.rstrip(
                    "。"
                )
                row = {
                    "trial": i,
                    "gap_s": gap,
                    "correct": correct,
                    "turn": status["last_decision"],
                    "wait_ms": status.get("last_vox_wait_ms"),
                    "active": status["active"],
                    "phase": status["phase"],
                    "llm_ms": round((hits[0] - last) * 1000, 1),
                    "audio_ms": round((first - last) * 1000, 1),
                }
                if acknowledged is not None:
                    if acknowledged >= last:
                        raise RuntimeError("模拟桌面回传晚于本轮有效语音，无法对照")
                    row["desktop_lead_ms"] = round((last - acknowledged) * 1000, 1)
                resources.phase = "measurement"
                await record_trial(row, journal, receiver, last, hits[0])
                rows.append(row)
                if len(rows) in checkpoints:
                    # 模型目录的读取和统计不应算到语音推理的读盘量、CPU 和唤醒次数里。
                    catalog = (
                        (await api.get("bootstrap/tts/models"))
                        .raise_for_status()
                        .json()
                    )
                    windows.append(
                        {
                            "stop": len(rows),
                            "metrics": session_metrics(catalog["models"], voice_id),
                        }
                    )
    finally:
        await source.aclose()
        await uplink.disconnect()
    return rows, windows


def recognition_waits(log: str) -> dict[str, list[float]]:
    """只保留调度器的等待毫秒数。停顿判断可能已经产出最终文本，按实际任务分别统计。"""
    times = {"partial": [], "endpoint_eou": [], "final": []}
    starts = re.compile(
        r"(?:ASR 开始 kind=(partial|endpoint_eou|final)|"
        r"跑一次(?:(partial|final) ASR|endpoint EOU)任务) "
        r"turn_id=\S+ byte_count=\d+ queue_wait_ms=(\d+(?:\.\d+)?)"
    )
    for current, previous, delay in starts.findall(log):
        times[current or previous or "endpoint_eou"].append(float(delay))
    return times


def acoustic_counts(rows: list[dict]) -> dict:
    models = [(row["turn"] or {}).get("model") for row in rows]
    return {
        "voxturn": models.count("voxturn"),
        "smart_turn": models.count("smart_turn"),
        "no_acoustic_result": models.count(None),
    }


def summarize(samples: list[dict], rows: list[dict]) -> dict:
    idle = [s for s in samples if s["phase"] == "idle"]
    runs = {}
    for item in samples:
        if item["phase"].startswith("voice-"):
            runs.setdefault(item["phase"], []).append(item)
    if (
        not idle
        or len(runs) != len(rows)
        or any(len(batch) < 2 for batch in runs.values())
    ):
        raise RuntimeError("资源样本不足")

    def total_delta(key):
        return sum(batch[-1][key] - batch[0][key] for batch in runs.values())

    def idle_delta(key):
        return round(statistics.median(s[key] for s in idle) - samples[0][key], 1)

    elapsed = total_delta("t")
    return {
        "turns": len(rows),
        "correct": sum(r["correct"] for r in rows),
        **acoustic_counts(rows),
        "errors": sum(r["phase"] == "error" for r in rows),
        "idle_group_mib": round(statistics.median(s["group_mib"] for s in idle), 1),
        "peak_group_mib": max(s["group_mib"] for s in samples),
        "idle_system_used_delta_mib": idle_delta("system_used_mib"),
        "idle_system_wired_delta_mib": idle_delta("system_wired_mib"),
        "peak_system_wired_delta_mib": round(
            max(s["system_wired_mib"] for s in samples)
            - samples[0]["system_wired_mib"],
            1,
        ),
        "voice_group_reads_mib": round(total_delta("group_reads_mib"), 1),
        "voice_backend_reads_mib": round(total_delta("backend_read_mib"), 1),
        "voice_system_swapins": total_delta("system_swapins"),
        "voice_system_swapouts": total_delta("system_swapouts"),
        "voice_group_cpu_pct": round(total_delta("group_cpu_s") * 100 / elapsed, 2),
        "voice_group_irq_wakeups_s": round(total_delta("group_wakeups") / elapsed, 1),
        "voice_backend_cpu_pct": round(total_delta("backend_cpu_s") * 100 / elapsed, 2),
        "voice_backend_irq_wakeups_s": round(
            total_delta("backend_wakeups") / elapsed, 1
        ),
        "pressure_above_normal_pct": round(
            100 * sum(s["pressure"] > 1 for s in samples) / len(samples), 1
        ),
        "llm_ms_p50": round(statistics.median(r["llm_ms"] for r in rows), 1),
        "audio_ms_p50_p95_max": np.percentile(
            [r["audio_ms"] for r in rows], [50, 95, 100]
        )
        .round(1)
        .tolist(),
    }


async def measure(app, root, run, signal, args, voice_id: str, journal):
    hits = []
    environment = verify.bundle_environment

    def setup(runtime, python, directory):
        data = Path(directory)
        if not data.resolve().is_relative_to(run.resolve()):
            raise ValueError("只允许写入隔离测试目录")
        for item in (root / "seed").iterdir():
            clone(item, data / item.name)
        path = data / "voice-setup.json"
        voice = json.loads(path.read_bytes())
        if voice["model_id"] != voice_id:
            raise ValueError("合成模型与测试条件不符")
        voice["context"]["reference_audio"] = str(
            data / "character-cards/huohua/voice/reference.wav"
        )
        path.write_text(json.dumps(voice, ensure_ascii=False))
        return environment(runtime, python, directory)

    class Model(mac.LocalModel):
        def do_POST(self):
            # 只对真实流式生成模拟网络延迟。预热 ping 不得混入识别时间。
            payload = self.rfile.read(int(self.headers["Content-Length"]))
            if json.loads(payload).get("stream"):
                hits.append(clock())
                time.sleep(args.delay_ms / 1000)
            with patch.object(self, "rfile", io.BytesIO(payload)):
                super().do_POST()

        def log_message(self, *args):
            pass

    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    version = info.get("NearMateLocalBuild", info["CFBundleShortVersionString"])
    print("Testing", version, voice_id, flush=True)
    with (
        patch.object(mac, "APP", app),
        patch.object(mac, "LocalModel", Model),
        patch.object(verify, "bundle_environment", setup),
        mac._runtime(run) as (port, _, children),
    ):
        resources = Resources(children)
        try:
            async with client(port) as api:
                session = await ready(api, children, args)
                ready_s = round(clock() - resources.start, 2)
                async with (
                    events(port) as ws,
                    observe_playback(api, args.receiver_dir) as receiver,
                ):
                    rows, windows = await replay(
                        api,
                        ws,
                        session,
                        signal,
                        resources,
                        hits,
                        args,
                        voice_id,
                        journal,
                        receiver,
                    )
                    resources.phase = "end"
        finally:
            samples = resources.finish()
    logs = run / "隔离 Profile" / "logs"
    main = (logs / "backend-main.jsonl").read_text()
    output = (logs / "assistant-runtime.jsonl").read_text()
    result = summarize(samples, rows)
    result.update(
        {
            "version": version,
            "tts": voice_id,
            "playout": windows[-1]["metrics"],
            "playout_windows": windows,
            "ready_s": ready_s,
            "memory_entries": int(bool(args.e5)),
            "target": "voxturn" if args.vox else "smart_turn",
            "input_sha256": hashlib.sha256(signal.tobytes()).hexdigest(),
            "delay_ms": args.delay_ms,
            "mock_desktop": args.mock_desktop,
            "electron": args.electron,
            "avatar": args.avatar,
            "cache_bytes": sum(
                p.stat().st_size
                for p in (logs.parent / "turn-detection/voxturn-v1").glob(
                    "metal-*.safetensors"
                )
            ),
            "stale_frame_reports": main.count("丢弃过期音频")
            + main.count("音频chunk消费延迟过大"),
            "late_replies_drained": main.count("已回收迟到结果"),
            "asr_queue_ms": recognition_waits(main),
            "first_chunks_ms": [
                float(t)
                for t in re.findall(r"首个音频块已生成.*?耗时=([0-9.]+)", output)
            ],
        }
    )
    print(result, flush=True)
    return {"summary": result, "turns": rows, "resources": samples}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--app",
        type=Path,
        action="append",
        required=True,
        help="按测试顺序重复指定 .app 路径，最后一个应用负责合成统一的输入",
    )
    parser.add_argument(
        "--models", type=Path, required=True, help="已安装合成模型的父目录"
    )
    parser.add_argument(
        "--voice",
        choices=VOICES,
        action="append",
        help="默认实时版 Breeze。按应用顺序列出时，用最后一个合成模型的语音作为统一输入",
    )
    parser.add_argument(
        "--vox", type=Path, help="已下载的 voxturn-v1 目录，省略则使用 Smart Turn"
    )
    parser.add_argument(
        "--e5",
        type=Path,
        help="multilingual-e5-small 目录，提供时使用一条模拟记忆并校验 E5 就绪",
    )
    parser.add_argument("--idle", type=float, default=9)
    parser.add_argument(
        "--delay-ms", type=int, default=0, help="本地流式回答的模拟延迟"
    )
    parser.add_argument(
        "--mock-desktop",
        action="store_true",
        help="收到开口事件时向隔离服务回传无截图状态，验证回传已在语音结束前完成",
    )
    parser.add_argument(
        "--electron",
        action="store_true",
        help="用项目自带的 Electron 和桌面播放组件增加独立的静音接收端，记录首响及入站丢包",
    )
    parser.add_argument(
        "--avatar",
        action="store_true",
        help="同时渲染默认桌宠并绑定回复音轨，记录模型更新时间与口型，自动开启 --electron",
    )
    parser.add_argument(
        "--gaps", type=float, nargs="+", default=[0, 0, 10, 0, 30, 0, 5, 0]
    )
    parser.add_argument(
        "--cold", action="store_true", help="各次启动仅提供原始接话模型，不复用派生缓存"
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="全新测试目录，不能指向已有目录"
    )
    args = parser.parse_args()
    args.electron = args.electron or args.avatar
    if (
        sys.platform != "darwin"
        or min(args.gaps) < 0
        or args.idle < 1
        or not 0 <= args.delay_ms <= 30000
    ):
        parser.error("需要 macOS、非负间隔、至少 1 秒空闲时间及 0–30000 毫秒模拟延迟")
    args.app = [app.resolve(strict=True) for app in args.app]
    try:
        plan = voice_plan(len(args.app), args.voice)
    except ValueError as exc:
        parser.error(str(exc))
    args.out = args.out.resolve()
    args.out.mkdir(mode=0o700, parents=True)
    with (
        tempfile.TemporaryDirectory(dir=args.out) as tmp,
        patch.dict(
            os.environ,
            {
                "NO_PROXY": "localhost,127.0.0.1",
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
            },
        ),
    ):
        root = Path(tmp)
        args.receiver_dir = (
            await asyncio.to_thread(build_receiver, root, avatar=args.avatar)
            if args.electron
            else None
        )
        signals = {}
        for voice in dict.fromkeys(plan):
            (root / voice).mkdir()
            signals[voice] = await prepare(root / voice, args, voice)
        signal = signals[plan[-1]]
        for index, (app, voice) in enumerate(zip(args.app, plan, strict=True)):
            with (
                tempfile.TemporaryDirectory(dir=root) as run,
                (args.out / f"trials-{index:02d}.jsonl").open(
                    "x", encoding="utf-8"
                ) as journal,
            ):
                metrics = await measure(
                    app, root / voice, Path(run), signal, args, voice, journal
                )
            (args.out / f"run-{index:02d}.json").write_text(
                json.dumps(metrics, indent=2, ensure_ascii=False)
            )


if __name__ == "__main__":
    asyncio.run(main())
