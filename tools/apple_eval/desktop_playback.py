"""可选的本机桌面音轨观测。仅对测试房间使用，进程退出后丢弃整个 Electron 配置。"""

from __future__ import annotations

import asyncio
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
import psutil

_DESKTOP = Path(__file__).resolve().parents[2] / "desktop"
_FRONTEND = _DESKTOP / "scripts" / "playback"
_MODULES = _DESKTOP / "node_modules"
_ELECTRON = _MODULES / "electron/dist/Electron.app/Contents/MacOS/Electron"


def build_receiver(root: Path, *, avatar: bool = False) -> Path:
    """仅构建一次，避免把打包时间计入就绪时间。"""
    target = root / "playback"
    target.mkdir()
    subprocess.run(
        [
            _MODULES / ".bin/vite",
            "build",
            _FRONTEND,
            "--base",
            "./",
            "--outDir",
            target,
            "--logLevel",
            "error",
        ],
        env={**os.environ, "VITE_NEARMATE_PLAYBACK_AVATAR": str(int(avatar))},
        check=True,
        timeout=90,
    )
    if avatar:
        assets = _DESKTOP / "src/renderer/public/live2d"
        for part in ("runtime", "resources/DeepSeekChibi"):
            shutil.copytree(assets / part, target / "live2d" / part)
    return target


def stage_measurement(data: dict) -> dict:
    """真实模型更新间隔不含首尾两个不完整区间，最长停顿和超限数包含两端。"""
    ticks = np.asarray(data["ticks"], dtype=float)
    span = data["elapsed"]
    if (
        len(ticks) < 2
        or not math.isfinite(span)
        or span <= 0
        or not np.isfinite(ticks).all()
        or not 0 <= data["lipFrames"] <= len(ticks)
    ):
        raise RuntimeError("桌宠模型的有效更新时间不足")
    gaps = np.diff(ticks, prepend=0, append=span)
    if np.any(gaps < 0):
        raise RuntimeError("桌宠模型更新越过本轮计时窗口")
    return {
        "canvas": data["canvas"],
        "from_idle_limit": data["fromIdleLimit"],
        "elapsed_ms": round(span, 1),
        "frames": len(ticks),
        "lip_frames": data["lipFrames"],
        "updates_s": round(len(ticks) * 1000 / span, 1),
        "interval_p95_ms": round(float(np.percentile(gaps[1:-1], 95)), 1),
        "max_gap_ms": round(float(gaps.max()), 1),
        "over_50_ms": int(np.count_nonzero(gaps > 50)),
        "over_100_ms": int(np.count_nonzero(gaps > 100)),
    }


def _snapshot(pid: int):
    """只读这个测试用 Electron 的进程树，身份仅用来匹配同一轮的两端。"""
    try:
        parent = psutil.Process(pid)
        cpu = {}
        for process in [parent, *parent.children(recursive=True)]:
            usage = process.cpu_times()
            cpu[process.pid, process.create_time()] = usage.user + usage.system
        return time.monotonic(), cpu
    except psutil.Error:
        return None


def receiver_cpu(before, after) -> dict | None:
    if before is None or after is None:
        return None
    start, a = before
    stop, b = after
    if stop <= start or a.keys() != b.keys() or any(b[k] < a[k] for k in a):
        return None
    return {
        "cpu_s": round(sum(b[k] - a[k] for k in a), 5),
        "elapsed_s": round(stop - start, 4),
    }


def clock_bounds(samples: list[tuple[float, float, float]]) -> tuple[float, float]:
    """桌面读时位于请求与应答之间。将两端单调时钟的偏移区间取交集。"""
    # 给浏览器 performance.now() 的计时精度留 0.15 毫秒。不依赖两端的墙上时间。
    # 偏移定义为桌面时钟减去回放时钟，通常为负值。
    low = max(remote / 1000 - end for _, remote, end in samples) - 0.00015
    high = min(remote / 1000 - start for start, remote, _ in samples) + 0.00015
    if high < low or high - low > 0.003:
        raise RuntimeError("桌面与回放时钟无法对齐到 3 毫秒以内")
    return low, high


def playback_measurement(
    event: dict,
    *,
    offset_before: float,
    offset_after: float,
    speech_end: float,
    request: float,
) -> dict:
    """用包围实际偏移的上下界，把浏览器时间转换到回放的单调时钟。"""
    if abs(offset_after - offset_before) > 0.003:
        raise RuntimeError("本轮系统时钟变化，无法对照桌面端时间")
    timestamp = event.get("time")
    if not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp):
        raise RuntimeError("桌面端未收到有效音频")
    first = timestamp / 1000 - (offset_before + offset_after) / 2
    if first <= max(speech_end, request):
        raise RuntimeError("桌面音频早于本轮回复，无法对照")
    return {
        "electron_ms": round((first - speech_end) * 1000, 1),
        "playback_loss": event["packetsLost"],
    }


class _Receiver:
    def __init__(self, process):
        self.process = process
        self._samples: list[tuple[float, float, float]] = []
        self._cpu_start = None

    async def expect(self, kind: str) -> dict:
        async with asyncio.timeout(25):
            while line := await self.process.stdout.readline():
                if not line.startswith(b"RTC "):
                    continue
                response = json.loads(line[4:])
                if response.get("kind") != kind:
                    break
                return response
        raise RuntimeError(f"桌面音频测试未能完成 {kind}")

    async def send(self, action: str, **fields) -> None:
        line = json.dumps({"action": action, **fields}).encode()
        self.process.stdin.write(line + b"\n")
        await self.process.stdin.drain()

    async def _calibrate(self) -> None:
        for _ in range(3):
            start = time.monotonic()
            await self.send("clock")
            response = await self.expect("clock")
            self._samples.append((start, response["time"], time.monotonic()))

    async def arm(self) -> None:
        self._samples.clear()
        await self._calibrate()
        self._cpu_start = _snapshot(self.process.pid)
        await self.send("arm")
        await self.expect("armed")

    async def measure(self, speech_end: float, request: float) -> dict:
        await self.send("read")
        result = await self.expect("read")
        cpu = receiver_cpu(self._cpu_start, _snapshot(self.process.pid))
        await self._calibrate()
        low, high = clock_bounds(self._samples)
        measured = playback_measurement(
            result,
            offset_before=low,
            offset_after=high,
            speech_end=speech_end,
            request=request,
        )
        if cpu is not None:
            measured["receiver"] = cpu
        if "stage" in result:
            measured["stage"] = stage_measurement(result["stage"])
        return measured

    async def close(self) -> None:
        if self.process.returncode is not None:
            return
        try:
            await self.send("quit")
            await asyncio.wait_for(self.process.wait(), 6)
        except (ConnectionError, TimeoutError):
            if self.process.returncode is None:
                self.process.terminate()
            await self.process.wait()


@asynccontextmanager
async def observe_playback(api, directory: Path | None):
    if directory is None:
        yield None
        return
    # 为第二个独立订阅者申请专用身份，避免把原有回环观察者挤出房间。
    session = (await api.get("livekit/session")).raise_for_status().json()
    if not session["url"].startswith("ws://127.0.0.1:"):
        raise ValueError("只允许连接本机临时媒体服务")
    with tempfile.TemporaryDirectory(dir=directory) as profile:
        process = await asyncio.create_subprocess_exec(
            _ELECTRON,
            _FRONTEND / "main.cjs",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=512 * 1024,
            env={
                "PATH": os.environ["PATH"],
                "HOME": profile,
                "TEST_RTC_DATA": profile,
                "NO_PROXY": "127.0.0.1,localhost",
            },
        )
        receiver = _Receiver(process)
        try:
            await receiver.expect("init")
            await receiver.send(
                "start", url=session["url"], access=session["desktop_ui"]["token"]
            )
            await receiver.expect("ready")
            yield receiver
        finally:
            await receiver.close()
