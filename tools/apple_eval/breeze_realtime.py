"""Measure the real NearMate opening gate and playback queue using local, pre-authorized voice IDs.

Each model runs in its own process. No recording, input audio, voice name or text is written to the report.
"""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict
import json
from pathlib import Path
import statistics
import time

from streamvox import TTSEngine
from streamvox.assets.verified_files import checked_sha256
from streamvox.realtime import TurnTiming, assess_realtime

from companion.audio.providers.tts_provider import StreamVoxProviderConfig, StreamVoxTtsProvider
from companion.audio.streamvox_engine import check_realtime_backend
from companion.audio.streamvox_models import BREEZE_ORIGINAL, BREEZE_REALTIME

TEXT = (
    "好，我们明天见。",
    "刚才还在下雨，怎么一下子就放晴了？",
    "等一下，我想起来了。",
    "我已经把窗户关好了，明天早上记得带伞。",
    "请把会议改到下周三下午四点半，记得通知小林。",
    "小声一点，隔壁的孩子好不容易才睡着。",
    "把 USB 接口接好，再打开 WiFi 看看。",
    "The next train stops at both ends of the bridge.",
    "你说的那家咖啡店，我去过两次。下周如果有空，我们一起去吧。",
    "从重庆北站坐高铁去成都东站，沿途会经过哪些地方？",
    "如果你愿意，我们可以把刚才没说完的故事接下去，看看那只小猫最后有没有找到回家的路。",
    "出门以前，我会检查一遍窗户和门锁，带上钥匙，再把写好的明信片投进巷口的信箱。",
)


def record(provider, text: str, generation: str) -> dict:
    turn = provider.begin_playback_measurement()
    if turn is None:
        raise ValueError("This comparison requires a native Mac model")
    start = time.perf_counter()
    gate, stream = provider.stream_opening(text, generation)
    packets = total = 0
    first = None
    ended = False
    with closing(stream):
        for chunk in stream:
            arrived = time.perf_counter()
            if ended:
                raise ValueError("Data after final packet")
            if chunk.is_final:
                ended = True
                continue
            if not chunk.pcm16 or chunk.sample_rate != 24000:
                raise ValueError("Invalid PCM")
            if first is None:
                first = (arrived - start) * 1000
            packets += 1
            total += len(chunk.pcm16)
            turn.observe(arrived, len(chunk.pcm16), chunk.sample_rate, gate)
    elapsed = time.perf_counter() - start
    timing = turn.finish()
    if not (ended and total and timing and first is not None):
        raise ValueError("Incomplete response")
    return dict(
        timing=timing, packets=packets, first_ms=first, delivered_ms=total / 48, wall_ms=elapsed * 1000
    )


def summary(rows):
    observations = [TurnTiming(**{k: v for k, v in r["timing"].items() if k != "manifest"}) for r in rows]
    stats = assess_realtime(observations)
    return dict(
        **asdict(stats),
        supported=stats.supported,
        first_ms=statistics.median(r["first_ms"] for r in rows),
        max_gap_ms=max(t.gap_ms for t in observations),
        slow_count=sum(t.elapsed_ms >= t.audio_ms for t in observations),
        wall_rtf=sum(r["wall_ms"] for r in rows) / sum(r["delivered_ms"] for r in rows),
    )


def measure(model, folder, voices, ids, seed):
    rows = []
    digest = checked_sha256(folder / "manifest.json")
    with TTSEngine(model=folder, voice_store_dir=voices, fast_verify=True) as engine:
        if engine.model_id != model:
            raise ValueError("Wrong model directory")
        check_realtime_backend(engine, model, "metal")
        for speaker, voice in enumerate(ids):
            engine.preload_voice(voice)
            provider = StreamVoxTtsProvider(
                engine=engine,
                config=StreamVoxProviderConfig(
                    model=model,
                    role_name=voice,
                    device="gpu",
                    llama_backend="metal",
                    onnx_provider="cpu",
                    streamvox_seed=seed,
                ),
            )
            for ix, text in enumerate(TEXT):
                r = record(provider, text, f"turn-{speaker}-{ix}")
                if r["timing"]["manifest"] != digest:
                    raise ValueError("Model changed during measurement")
                r.update(speaker=speaker, index=ix, hot_packet_ms=engine.last_telemetry.first_chunk_ms)
                rows.append(r)
                print(speaker, ix, round(r["first_ms"]), round(r["timing"]["gap_ms"]), flush=True)
    return dict(
        model=model,
        manifest_sha256=digest,
        seed=seed,
        summary=summary(rows),
        sdk_first_ms=statistics.median(r["hot_packet_ms"] for r in rows),
        rows=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", required=True, type=Path)
    parser.add_argument("--model", choices=[BREEZE_REALTIME, BREEZE_ORIGINAL], default=BREEZE_REALTIME)
    parser.add_argument("--voices", required=True, type=Path)
    parser.add_argument("--ids", nargs="+", required=True)
    parser.add_argument("--seed", default=42, type=int)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Use a new report path")
    report = measure(args.model, args.models / args.model, args.voices, args.ids, args.seed)
    with args.out.open("x") as target:
        json.dump(report, target, allow_nan=False, indent=2)
    print(report["summary"], flush=True)


if __name__ == "__main__":
    main()
