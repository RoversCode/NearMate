"""汇总同一次 runtime_contention 的回放，保留逐轮结果，移除 250 毫秒的高频采样。"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

import numpy as np


def _compact(run: dict) -> dict:
    summary = {"turns": len(run["turns"]), **run["summary"]}
    if summary["turns"] != len(run["turns"]):
        raise ValueError("汇总与逐轮记录中的轮数不一致")
    if any(("stage" in r) != summary.get("avatar", False) for r in run["turns"]):
        raise ValueError("桌宠模型记录与回放配置不一致")
    chunks = summary["first_chunks_ms"]
    if len(chunks) != len(run["turns"]):
        raise ValueError("合成首包和回放轮次无法一一对应")
    samples = run["resources"]
    phases = defaultdict(list)
    for entry in samples:
        phases[entry["phase"]].append(entry)
    turns = []
    for row, first in zip(run["turns"], chunks, strict=True):
        batch = phases[f"voice-{row['trial']}"]
        if len(batch) < 2 or batch[-1]["t"] <= batch[0]["t"]:
            raise ValueError("单轮资源采样不足")
        observed = {}
        for field in (
            "t",
            "group_cpu_s",
            "backend_cpu_s",
            "group_wakeups",
            "backend_wakeups",
            "group_reads_mib",
            "backend_read_mib",
        ):
            observed[field] = round(batch[-1][field] - batch[0][field], 5)
        # 整机换页按本轮的首尾观测值计数，排除轮间停顿。旧记录可能没有这些字段。
        for field in ("system_swapins", "system_swapouts"):
            if field in batch[0] and field in batch[-1]:
                observed[field] = batch[-1][field] - batch[0][field]
        turns.append(
            {
                **row,
                "first_chunk_ms": first,
                "median_group_mib": round(
                    statistics.median(s["group_mib"] for s in batch), 1
                ),
                "pressure_pct": round(
                    100 * sum(s["pressure"] > 1 for s in batch) / len(batch), 1
                ),
                "delta": observed,
            }
        )
    return {
        "summary": {k: v for k, v in summary.items() if k != "first_chunks_ms"},
        "turns": turns,
    }


def playout_metrics(summary: dict) -> list[dict]:
    """旧记录只有最后一个窗口。新记录分组核对长度，绝不把重叠窗口多算一次。"""
    if "playout_windows" not in summary:
        return [summary["playout"]] if summary.get("playout") else []
    measured = []
    start = 0
    for window in summary["playout_windows"]:
        stop = window["stop"]
        metrics = window["metrics"]
        if stop <= start or stop > summary["turns"]:
            raise ValueError("供音统计窗口顺序异常")
        if metrics is not None:
            if metrics["samples"] != stop - start:
                raise ValueError("供音窗口与回放样本数不符")
            measured.append(metrics)
        start = stop
    if start != summary["turns"]:
        raise ValueError("供音窗口未覆盖全部回放")
    return measured


def _receiver_metrics(rows: list[dict]) -> dict:
    """桌面进程单列。进程树变化时不插补 CPU，模型更新率按实际窗口时长合并。"""
    result = {}
    observed = [t["receiver"] for t in rows if "receiver" in t]
    if observed:
        cpu = sum(s["cpu_s"] for s in observed)
        elapsed = sum(s["elapsed_s"] for s in observed)
        result.update(
            receiver_cpu_samples=len(observed),
            receiver_cpu_pct=round(100 * cpu / elapsed, 2),
        )
    stage = [t["stage"] for t in rows if "stage" in t]
    if stage:
        frames = sum(s["frames"] for s in stage)
        duration = sum(s["elapsed_ms"] for s in stage)
        result["stage"] = {
            "updates_s": round(1000 * frames / duration, 1),
            "frames": frames,
            "moving_mouth_turns": sum(s["lip_frames"] > 0 for s in stage),
            "max_gap_ms": max(s["max_gap_ms"] for s in stage),
            "over_50_ms": sum(s["over_50_ms"] for s in stage),
            "over_100_ms": sum(s["over_100_ms"] for s in stage),
        }
    return result


def _stats(runs: list[dict]) -> dict:
    info = [r["summary"] for r in runs]
    rows = [t for r in runs for t in r["turns"]]
    count = len(rows)

    def delta(field):
        return sum(t["delta"][field] for t in rows)

    def percentiles(key):
        return np.percentile([t[key] for t in rows], [50, 95, 100]).round(1).tolist()

    elapsed = delta("t")
    models = [(r["turn"] or {}).get("model") for r in rows]
    measured = [window for s in info for window in playout_metrics(s)]
    desktop = {}
    if info[0].get("electron", False):
        desktop = {
            "electron_ms_p50_p95_max": percentiles("electron_ms"),
            "playback_loss": sum(t["playback_loss"] for t in rows),
            **_receiver_metrics(rows),
        }
    return {
        "version": info[0]["version"],
        "tts": info[0]["tts"],
        "launches": len(runs),
        "turns": count,
        "correct": sum(t["correct"] for t in rows),
        "voxturn": models.count("voxturn"),
        "smart_turn": models.count("smart_turn"),
        "no_acoustic_result": models.count(None),
        "phase_errors": sum(t["phase"] == "error" for t in rows),
        "ended_with_vox": sum(r["turns"][-1]["active"] == "voxturn" for r in runs),
        "late_replies_drained": sum(s["late_replies_drained"] for s in info),
        "stale_frame_reports": sum(s["stale_frame_reports"] for s in info),
        "median_idle_group_mib": round(
            statistics.median(s["idle_group_mib"] for s in info), 1
        ),
        "peak_group_mib": max(s["peak_group_mib"] for s in info),
        "reads_mib_per_turn": round(delta("group_reads_mib") / count, 1),
        "group_cpu_s_per_turn": round(delta("group_cpu_s") / count, 3),
        "voice_group_cpu_pct": round(100 * delta("group_cpu_s") / elapsed, 2),
        "voice_backend_cpu_pct": round(100 * delta("backend_cpu_s") / elapsed, 2),
        "voice_group_wakeups_s": round(delta("group_wakeups") / elapsed, 1),
        "voice_backend_wakeups_s": round(delta("backend_wakeups") / elapsed, 1),
        "audio_ms_p50_p95_max": percentiles("audio_ms"),
        "first_chunk_ms_p50_p95_max": percentiles("first_chunk_ms"),
        "to_request_ms_p50_p95_max": percentiles("llm_ms"),
        "playout_samples": sum(p["samples"] for p in measured),
        "playout_interruptions": sum(p["interruptions"] for p in measured),
        **desktop,
    }


def combine(runs: list[dict]) -> dict:
    """按版本和合成模型分组。每轮等权算延迟，CPU 和唤醒率按实际采样时长加权。"""
    if not runs or not all(run["turns"] for run in runs):
        raise ValueError("没有完整的回放记录")
    fields = ("input_sha256", "delay_ms", "memory_entries", "target")
    conditions = {
        (
            *[s[k] for k in fields],
            s.get("mock_desktop", False),
            s.get("electron", False),
            s.get("avatar", False),
        )
        for s in (run["summary"] for run in runs)
    }
    gaps = {tuple(t["gap_s"] for t in run["turns"]) for run in runs}
    if len(conditions) != 1 or len(gaps) != 1:
        raise ValueError("输入语音或回放条件不同，不能合并")
    compact = [_compact(run) for run in runs]
    groups = defaultdict(list)
    for run in compact:
        info = run["summary"]
        groups[info["version"], info["tts"]].append(run)
    return {"groups": [_stats(group) for group in groups.values()], "runs": compact}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="一次完整回放的 --out 目录")
    args = parser.parse_args()
    data = [json.loads(p.read_bytes()) for p in sorted(args.folder.glob("run-*.json"))]
    print(json.dumps(combine(data), ensure_ascii=False, indent=2))
