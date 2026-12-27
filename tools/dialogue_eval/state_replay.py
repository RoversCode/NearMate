"""用本机语音模型采集时间线，把同一批判断结果按 32 ms 帧送入真实输入状态机。

仅用于离线回归。不会连接对话模型、播放声音或执行工具。输出中只保存帧序号、
分类分数、非空标志与时长，不保存转写和音频。
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import logging
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from turns import _DATASET, ROOT, check_file, pause_window, predictor

sys.path.insert(0, str(ROOT))
FRAME_MS = 32


def boundaries(vad):
    """普通语音需连续 6 帧。停顿 7 帧时触发初判。这里不使用标注划分音频。"""
    first = np.flatnonzero(np.convolve(vad.astype(int), np.ones(6, dtype=int), "valid") == 6)
    if not len(first):
        return
    onset = max(0, int(first[0]) - 6)
    voiced = np.flatnonzero(vad)
    voiced = voiced[voiced >= first[0]]
    for k in np.flatnonzero(np.diff(voiced, append=len(vad) + 400) > 7):
        last = int(voiced[k]) + 1
        following = int(voiced[k + 1]) if k + 1 < len(voiced) else last + 400
        yield onset, last, following, int(k) + 1


def collect(parquet, output, model, assets):
    import pyarrow.parquet as pq
    import soundfile as sf

    check_file(parquet, _DATASET)
    with tempfile.TemporaryDirectory(prefix="near-turn-") as temp:
        os.environ.update(NEARMATE_DATA_ROOT=temp, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        from companion.core.native_runtime_env import (
            configure_native_runtime_environment,
        )

        configure_native_runtime_environment()
        from companion.core.settings import Settings
        from companion.realtime.asr_scheduler import AsrScheduler, EndpointEouSnapshot
        from companion.realtime.realtime_input_runtime import RealtimeInputRuntime

        settings = Settings(
            speaker_verification_enabled=False,
            speaker_whitelist_audio_paths=[],
            execution_config_path=str(Path(temp) / "test-config.json"),
        )
        runtime = RealtimeInputRuntime.from_settings(settings, wakeword_keywords=("你好火花",))
        try:
            scheduler = AsrScheduler(
                asr_provider=runtime.asr_provider, text_eou_provider=runtime.text_eou_provider
            )
            signals = []
            traces = []
            for index, row in enumerate(
                pq.read_table(parquet, columns=["silence_spans", "audio"]).to_pylist()
            ):
                runtime.vad_provider.reset()
                audio, sr = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="int16")
                if sr != 16000 or audio.ndim != 1:
                    raise ValueError("Expected 16 kHz mono")
                # 文件尾补足静音供判断，不把任何后文提前送入声学模型。
                audio = np.pad(audio, (0, (-len(audio)) % 512 + 512 * 36))
                vad = np.array(
                    [runtime.vad_provider.is_speech_frame(x.tobytes()) for x in audio.reshape(-1, 512)], bool
                )
                events = []
                for onset, last, following, count in boundaries(vad):
                    cutoff = (last + 7) * 512
                    segment = audio[onset * 512 : cutoff]
                    first = runtime.smart_turn_provider.decide_turn_end(segment.tobytes()).probability
                    second = probability = cost = has_text = None
                    if following - last >= 26:
                        second = runtime.smart_turn_provider.decide_turn_end(
                            audio[onset * 512 : (last + 26) * 512].tobytes()
                        ).probability
                    if count >= 19 and following - last >= 14:
                        start = time.perf_counter()
                        res = scheduler._run_endpoint_eou_sync(
                            EndpointEouSnapshot(
                                pcm16=segment.tobytes(),
                                turn_id=str(index),
                                input_track_generation=1,
                                byte_count=segment.nbytes,
                                submitted_at=start,
                            )
                        )
                        cost = 1000 * (time.perf_counter() - start)
                        probability = float(res.eou_probability)
                        has_text = bool(res.text.strip())
                    events.append(
                        {
                            "start": last * FRAME_MS,
                            "st": first,
                            "sec": second,
                            "eou": probability,
                            "et": cost,
                            "text": has_text,
                        }
                    )
                    if model:
                        signals.append(pause_window(segment, len(segment)))
                traces.append(
                    {
                        "speech": np.flatnonzero(vad).tolist(),
                        "events": events,
                        "target": row["silence_spans"][-1]["start"] * 1000,
                    }
                )
        finally:
            runtime.asr_provider.shutdown()
        if model:
            infer = predictor(model, assets, "eot")
            for event, frame in zip((e for r in traces for e in r["events"]), signals, strict=True):
                event["v"] = infer(frame)
        output.write_text(json.dumps(traces), encoding="utf8")


async def replay(row, mode):
    from companion.realtime.asr_scheduler import EndpointEouResult

    from backend.tests.core.test_realtime_voice_overlap import VoiceSession

    session = VoiceSession(playing=False)
    worker = session.worker
    if mode != "adaptive":
        # 关闭这次增加的补说宽限与声学复查，复现更新前没有播报的普通用户话轮。
        worker._ordinary_boundary = lambda: False
    if mode == "vox":
        worker.smart_turn_ambiguous_probability = 0.08
    threshold = 0.175 if mode == "vox" else 0.70
    events = {e["start"] + 224: e for e in row["events"]}
    voiced = set(row["speech"])
    pending = {}
    current = None

    def decide(_pcm):
        nonlocal current
        if now in events:
            current = events[now]
            value = current["v" if mode == "vox" else "st"]
        else:
            if current is None or current["sec"] is None:
                raise ValueError("Unexpected recheck without valid audio")
            value = current["sec"]
        return SimpleNamespace(is_turn_finished=value >= threshold, probability=value)

    worker.smart_turn_provider.decide_turn_end = decide
    for frame in range(max(voiced, default=0) + 350):
        now = (frame + 1) * FRAME_MS
        if now in pending:
            event = pending.pop(now)
            worker.asr_scheduler.drain_completed_endpoint_eou = lambda event=event: [event]
            worker._drain_endpoint_eou_results()
        await session.frames(1, speech=frame in voiced)
        if session.endpoints:
            fields = session.endpoints.pop().copy()
            fields.pop("pcm16")
            if current["et"] is not None:
                due = now + max(1, math.ceil(current["et"] / FRAME_MS)) * FRAME_MS
                pending[due] = EndpointEouResult(
                    **fields, text="测试文本" if current["text"] else "", eou_probability=current["eou"]
                )
        if session.finals or session.requests:
            return round(now - row["target"])
    return None


def metrics(delays):
    valid = [x for x in delays if x is not None and x >= 0]
    return {
        "n": len(delays),
        "not_submitted": delays.count(None),
        "early": sum(x is not None and x < 0 for x in delays),
        "on_time": len(valid),
        **{f"p{k}_ms": round(float(np.percentile(valid, k)), 1) if valid else None for k in (50, 90, 95)},
    }


async def compare(path):
    data = json.loads(path.read_bytes())
    methods = ["baseline", "adaptive"]
    if all("v" in event for row in data for event in row["events"]):
        methods.append("vox")
    for name in methods:
        values = [await replay(row, name) for row in data]
        print(name, json.dumps(metrics(values)), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--collect", type=Path, metavar="ZH_PARQUET", help="只在此模式运行真实语音模型")
    parser.add_argument("--vox", choices=("metal", "cuda"))
    parser.add_argument("--assets", type=Path)
    args = parser.parse_args()
    logging.disable(logging.INFO)
    if args.collect:
        if args.vox and not args.assets:
            parser.error("--vox requires --assets")
        collect(args.collect, args.trace, args.vox, args.assets)
    asyncio.run(compare(args.trace))
