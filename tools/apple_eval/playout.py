"""Replay the SDK's recorded chunk arrivals through NearMate's actual initial buffering rules.

This does not include sound-card or network latency. A late packet is measured against
the amount already available at its arrival, not the average synthesis RTF.
"""

from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import wave

import numpy as np
from companion.audio.apple.pace import Pace, pause_allowance, spoken_budget
from companion.audio.leading_silence_gate import LeadingSilenceGate
from companion.audio.streamvox_models import BREEZE_MODELS
from companion.audio.providers.tts_provider import _MacPlaybackStart, _estimate_speech_ms


def gated(path, record, start_ms, *, policy=None, exhausted=False):
    """Replay one generation through the app's first-sound gate using the saved PCM16.

    A long leading pause is not all available as playout credit. Each sample
    is the first segment of an independent turn. Subsequent segments in the
    same turn would pass through an already open gate.
    """
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != record["sha256"]:
            raise ValueError("Audio changed after measurement")
    rate = record["rate"]
    gate = LeadingSilenceGate(sample_rate=rate, adaptive=policy is not None)
    chunks = record["chunks"]
    batch = [(t, n) for t, n in chunks if t <= start_ms]
    batched_samples = sum(n for _, n in batch)
    start = None
    last = sent = seen = 0
    onset_gap = 0.0
    voice_sample = None
    with wave.open(str(path), "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, rate):
            raise ValueError("Expected mono PCM16 at the measured rate")
        if sum(n for _, n in record["chunks"]) != source.getnframes():
            raise ValueError("Audio length does not match the packet trace")
        for index, (at, n) in enumerate(chunks, 1):
            if n <= 0 or not np.isfinite(at) or at < last:
                raise ValueError("Invalid packet trace")
            last = at
            block = source.readframes(n)
            if len(block) != n * 2:
                raise ValueError("Truncated packet")
            seen += n
            reserve = 0.0
            if policy is not None and not gate.completed and not exhausted:
                generated = max(batched_samples, seen)
                reserve = policy.onset_reserve_ms(
                    max(len(batch), index), generated * 1000 / rate, max(start_ms, at) - chunks[0][0]
                ) - (generated - seen) * 1000 / rate
            pieces = gate.push(block, reserve_ms=max(0.0, reserve))
            if not pieces and index == len(chunks):
                pieces = gate.finish()
            if not pieces:
                continue
            if start is None:
                gate_open = at
                start = max(at, start_ms)
                minimum = at
            minimum = max(minimum, at - sent * 1000 / rate)
            if voice_sample != gate.voice_start_sample:
                voice_sample = gate.voice_start_sample
                onset_gap = max(0.0, minimum - start)
            sent += sum(len(part) // 2 for part in pieces)
    if start is None:
        return None
    removed = seen - sent
    return dict(
        gate_open=gate_open,
        start=start,
        audible=start + (gate.voice_start_sample - removed) * 1000 / rate + onset_gap,
        onset_gap=onset_gap,
        trimmed=removed * 1000 / rate,
        minimum=minimum,
        remaining_late=max(0.0, minimum - start),
    )


def gate_summary(rows):
    measured = [item["gate"] for item in rows if item["gate"] is not None]
    result = dict(n=len(rows), silent=len(rows) - len(measured))
    if not measured:
        return result
    for field in ("start", "audible", "minimum", "remaining_late", "trimmed"):
        result[field] = np.percentile([r[field] for r in measured], [50, 95, 99, 100]).round(2).tolist()
    for th in (20, 80, 200):
        result[f"remaining_late_{th}"] = sum(item["remaining_late"] > th for item in measured)
    result["trimmed_count"] = sum(item["trimmed"] > 0 for item in measured)
    return result


def replay(model, r, previous, *, adaptive=True, limits=True, audio=None):
    chunks = r["chunks"]
    if not chunks:
        raise ValueError("Missing chunks")
    rate = r["rate"]
    first_ms = chunks[0][1] * 1000 / rate
    t0 = chunks[0][0]
    pace = previous[2] if len(previous) > 2 else Pace()
    if len(previous) > 3:
        pace = pace.after_pause(r.get("unix", 0.0) - previous[3])
    basis = 0.0
    if adaptive and (
        (model == "s2-pro-4b-gguf" and first_ms < 70) or (model in BREEZE_MODELS and first_ms <= 85)
    ):
        basis = spoken_budget(r["text"])
    predicted_ms = pace.budget(basis) if basis else _estimate_speech_ms(r["text"])
    policy = _MacPlaybackStart(
        model,
        len(r["text"]),
        first_ms,
        max(0.0, r.get("initial_decode_ms", r["first_ms"] - r["prefill_ms"])) / first_ms,
        previous[0],
        t0,
        previous[1],
        predicted_ms,
        packet_schedule_ms=tuple(r.get("packet_schedule_ms", ())),
        stable_history=adaptive and pace.steady,
        faster_than_estimate=adaptive and pace.faster_than_estimate,
        breeze_limits=(
            pace.breeze_limits(r["text"], basis) if limits and model in BREEZE_MODELS else (0.0, None)
        ),
        pause_allowance_ms=pause_allowance(
            r["text"], basis, expressive=model in BREEZE_MODELS, predicted_ms=predicted_ms
        ),
    )
    start = None if policy.needs_buffer() else t0
    amount = 0.0
    required = t0
    peak_interval = 0.0
    last = t0
    for i, (at, n) in enumerate(chunks):
        required = max(required, at - amount)
        latest = n * 1000 / rate
        amount += latest
        if latest <= 0 or at < last:
            raise ValueError("Invalid chunk sample count or arrival order")
        peak_interval = max(peak_interval, (at - last) / latest)
        last = at
        if i and start is None and policy.ready(i + 1, at - t0, amount, latest, peak_interval=peak_interval):
            start = at
    exhausted = start is None
    if exhausted:
        start = chunks[-1][0]
    after = amount - first_ms
    last = (0.0, None) if after < 500 else ((chunks[-1][0] - t0) / after, required - t0)
    result = dict(
        first=t0,
        start=start,
        buffer=start - t0,
        minimum=required,
        raw_late=required - t0,
        remaining_late=max(0.0, required - start),
        audio_ms=amount,
    )
    until = max(required, start) + amount
    if audio is not None:
        gate = gated(audio, r, start, policy=policy, exhausted=exhausted)
        result["gate"] = gate
        # Match the provider's playback credit when expiring cross-turn pace history.
        until = 0.0 if gate is None else (
            gate["start"] + gate["remaining_late"] + amount - gate["trimmed"]
        )
    return result, (
        *last,
        pace.observe(basis, amount).record_delivery(*last),
        r.get("unix", 0.0) + until / 1000,
    )


def stress_orders(samples, model, gates, count):
    """Shuffle within a voice/session only. Replays are not additional independent recordings."""
    if count < 1 or model not in BREEZE_MODELS:
        raise ValueError("Positive number of Breeze replays required")
    groups = {}
    for session, _, name, record in samples:
        groups.setdefault((session, record["role"]), []).append((name, record))
    if not groups or set(gates) != {s[2] for s in samples} or len(gates) != len(samples):
        raise ValueError("Missing or duplicate gate data")
    if any(v is None for v in gates.values()):
        raise ValueError("Silent recordings require separate review")
    seed = 620190
    rng = np.random.default_rng(seed)
    results = dict(seed=seed, orders=count, groups=len(groups), trials=len(samples) * count)
    values = {"control": [], "candidate": []}
    for _ in range(count):
        for items in groups.values():
            order = rng.permutation(len(items))
            for side in values:
                state = (0.0, None)
                for i in order:
                    name, record = items[i]
                    # Simulate a fresh turn 500 ms after the end of the previous playback.
                    start = state[3] + 0.5 if len(state) > 3 else 0.0
                    row, state = replay(model, dict(record, unix=start), state, limits=side == "candidate")
                    gate = gates[name]
                    sent = max(row["start"], gate["gate_open"])
                    values[side].append((row["start"], max(0.0, gate["minimum"] - sent)))
    for side, rows in values.items():
        delay, late = np.asarray(rows).T
        results[side] = dict(
            start=np.percentile(delay, [50, 95, 99]).round(2).tolist(),
            late20=int((late > 20).sum()),
            late80=int((late > 80).sum()),
            worst_late=float(late.max()),
        )
    return results


def summarize(root, *, adaptive=True, with_gate=False, orders=0):
    inputs = {}

    def read(path):
        raw = path.read_bytes()
        inputs[path.name] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)

    if (root / "settings.json").exists():
        read(root / "settings.json")
    sessions = {p.stem.split("-")[-1]: read(p)["model"] for p in root.glob("run-*.json")}
    samples = []
    for f in root.glob("*-*-*-*.json"):
        r = read(f)
        if r.get("chunks") and str(r["session"]) in sessions:
            samples.append((r["session"], r["ordinal"], f.stem, r))
    results = []
    prev = (0.0, None)
    session = None
    samples.sort()
    for s, _, name, r in samples:
        context = (s, r["role"])
        if context != session:
            session = context
            prev = (0.0, None)
        row, prev = replay(
            sessions[str(s)], r, prev, adaptive=adaptive,
            audio=root / (name + ".wav") if with_gate else None,
        )
        results.append(dict(case=name, **row))
    if not results:
        raise ValueError(f"Missing runs in {root.name}")
    summary = {
        k: np.percentile([r[k] for r in results], [50, 95, 99, 100]).round(2).tolist()
        for k in ("first", "start", "minimum", "remaining_late")
    }
    for th in (20, 80, 200):
        for key in ("raw_late", "remaining_late"):
            summary[f"{key}_{th}"] = sum(r[key] > th for r in results)
    if with_gate:
        summary["gate"] = gate_summary(results)
    if orders:
        if not with_gate or not adaptive or len(set(sessions.values())) != 1:
            raise ValueError("Order test requires gate replay, adaptive estimates and a single model")
        gates = {r["case"]: r["gate"] for r in results}
        summary["orders"] = stress_orders(samples, sessions[str(session[0])], gates, orders)
    return dict(
        inputs=inputs,
        n=len(results),
        model=sessions[str(session[0])],
        adaptive=adaptive,
        summary=summary,
        records=results,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folders", type=Path, nargs="+")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--fixed-estimate", action="store_true", help="Control without per-role pace history")
    p.add_argument("--orders", type=int, default=0, help="Replay Breeze with different utterance orders")
    p.add_argument(
        "--with-gate", action="store_true", help="Also replay the first-sound gate on the saved audio"
    )
    a = p.parse_args()
    a.out.mkdir(exist_ok=True, parents=True)
    for folder in a.folders:
        rows = summarize(folder, adaptive=not a.fixed_estimate, with_gate=a.with_gate, orders=a.orders)
        (a.out / (folder.name + ".json")).write_text(json.dumps(rows, indent=2, allow_nan=False))
        s = rows["summary"]
        print(
            folder.name,
            rows["n"],
            s["start"],
            s["minimum"],
            s["raw_late_80"],
            s["remaining_late_80"],
            s["remaining_late_200"],
        )


if __name__ == "__main__":
    main()
