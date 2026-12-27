"""运行 Mac 版离线语音基准。仅使用随包的参考语音和本地模型，无需麦克风或云端凭据。"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[2]
PHRASE = "先检查一下麦克风，然后打开日历。你还可以随时叫我停下来。"


def measure(operation, rounds: int):
    result = operation()
    elapsed = []
    start = time.process_time()
    for _ in range(rounds):
        before = time.perf_counter()
        result = operation()
        elapsed.append(1000 * (time.perf_counter() - before))
    return result, {
        "median_ms": round(statistics.median(elapsed), 2),
        "mean_cpu_ms": round(1000 * (time.process_time() - start) / rounds, 2),
    }


def peak_mib():
    import resource

    # macOS 报告字节。RSS 是进程指标，不能把它当作整机的 GPU 或总内存用量。
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20)


class Usage(ctypes.Structure):
    """Darwin sys/resource.h 中的 rusage_info_v0。"""

    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
        (field, ctypes.c_uint64)
        for field in (
            "user_time",
            "system_time",
            "pkg_idle_wkups",
            "interrupt_wkups",
            "pageins",
            "wired_size",
            "resident_size",
            "phys_footprint",
            "proc_start_abstime",
            "proc_exit_abstime",
        )
    ]


class ProcessTreeMemory:
    """用独立的采样线程观察推理进程树，包括 ASR、TTS 及解码进程。"""

    def __init__(self):
        import psutil

        self.parent = psutil.Process()
        self.read = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage
        self.read.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.POINTER(Usage))
        self.read.restype = ctypes.c_int
        self.peak = 0
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.monitor, daemon=True)

    def sample(self):
        total = 0
        usage = Usage()
        for process in (self.parent, *self.parent.children(recursive=True)):
            if self.read(process.pid, 0, ctypes.byref(usage)) == 0:
                total += usage.phys_footprint
        self.peak = max(self.peak, total)

    def monitor(self):
        while not self.done.wait(0.05):
            self.sample()

    def __enter__(self):
        self.sample()
        if not self.peak:
            raise RuntimeError("无法测量当前进程的物理内存占用")
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.done.set()
        self.thread.join()


def input_models(backend: str, rounds: int):
    """保持正式语音输入的各模型驻留，再逐项测试语音输出。"""
    import numpy as np
    from companion.audio.bootstrap import realtime_asr_runtime as vad
    from companion.audio.bootstrap import speaker_verification_runtime as sv
    from companion.audio.bootstrap import wakeword_runtime as kws
    from companion.audio.bootstrap.qwen_asr_engine_adapter import (
        build_qwen_asr_config_from_model_dir,
        create_qwen_asr_engine,
    )
    from companion.audio.bootstrap.smart_turn_runtime import (
        build_smart_turn_runtime_config,
    )
    from companion.audio.providers.smart_turn_provider import (
        RealSmartTurnProvider,
        SmartTurnProviderConfig,
    )
    from companion.audio.providers.text_eou_provider import (
        RealTextEouProvider,
        TextEouProviderConfig,
    )
    from companion.audio.qwen_asr_gguf.inference.audio import load_audio
    from companion.config.realtime_audio import load_realtime_audio_config
    from companion.core.runtime_paths import BACKEND_ROOT, SEED_CHARACTER_CARDS_ROOT

    config = load_realtime_audio_config()
    root = BACKEND_ROOT / "ckpt"
    samples = load_audio(str(SEED_CHARACTER_CARDS_ROOT / "huohua/voice/reference.wav"))
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()
    report = {"seconds": round(len(samples) / 16000, 4)}
    detector = vad.create_vad_session(vad.build_realtime_asr_runtime_config().vad)
    frames = samples[: len(samples) // 512 * 512].reshape(-1, 512)

    def detect():
        detector.reset()
        return [detector.infer(frame)[0] for frame in frames]

    probabilities, report["silero_vad"] = measure(detect, rounds)
    if not np.isfinite(probabilities).all() or not len(probabilities):
        raise RuntimeError("VAD 没有产生有效输出")

    spotter = kws.create_keyword_spotter(
        kws.build_wakeword_runtime_config(
            keywords=["你好火花"],
            num_threads=config.wakeword.num_threads,
        )
    )

    def wake():
        stream = spotter.create_stream()
        stream.accept_waveform(16000, samples)
        stream.input_finished()
        count = 0
        while spotter.is_ready(stream):
            spotter.decode_stream(stream)
            count += 1
        return count

    decoded, report["wakeword"] = measure(wake, rounds)
    if decoded == 0:
        raise RuntimeError("唤醒词模型未执行")

    speaker = sv.create_speaker_embedding_extractor(
        sv.build_speaker_verification_runtime_config(num_threads=config.speaker_verification.num_threads)
    )
    embedding, report["cam_plus_plus"] = measure(
        lambda: sv._compute_embedding(speaker, samples, 16000), rounds
    )
    if np.size(embedding) != 192 or not np.isfinite(embedding).all():
        raise RuntimeError("CAM++ 声纹无效")

    policy = "mlx" if backend == "metal" else "cpu"
    endpoint = RealSmartTurnProvider(
        config=SmartTurnProviderConfig(
            runtime_config=build_smart_turn_runtime_config(
                provider="mlx" if backend == "metal" else "CPUExecutionProvider"
            )
        )
    )
    result, report["smart_turn"] = measure(lambda: endpoint.decide_turn_end(pcm), rounds)
    report["smart_turn"]["probability"] = result.probability
    for language in ("multilingual", "chinese"):
        eou = RealTextEouProvider(
            config=TextEouProviderConfig(model_dir=str(root / "turn_detector"), lang=language)
        )
        probability, timing = measure(
            lambda eou=eou: eou.predict_end_probability("你能帮我把这个文件整理一下吗"), rounds
        )
        report["text_eou_" + language] = {**timing, "probability": probability, "sme": eou.uses_sme}

    asr = build_qwen_asr_config_from_model_dir(root / "qwen_asr")
    asr = replace(asr, engine=replace(asr.engine, onnx_provider=policy, llm_backend=backend, verbose=False))
    start = time.perf_counter()
    engine = create_qwen_asr_engine(asr)
    load_seconds = time.perf_counter() - start

    def recognize(audio):
        return engine.asr(audio, context="", language="Chinese", chunk_size_sec=12.0, memory_chunks=1).text

    transcript, timing = measure(lambda: recognize(samples), rounds)
    if not transcript.strip():
        raise RuntimeError("ASR 未转写出参考语音")
    report["asr"] = {
        **timing,
        "encoder": engine.encoder.onnx_provider,
        "llama": engine.model.actual_backend,
        "load_seconds": round(load_seconds, 3),
        "transcript": transcript,
    }
    report["input_peak_rss_mib"] = peak_mib()
    return report, engine, (spotter, speaker, detector, endpoint, eou)


def audible_start(chunks: list[bytes], arrivals: list[float], rate: int) -> tuple[float, float]:
    """模拟实际前导静音门控，返回放行时刻和播放到首个非静音帧的时刻。"""
    from companion.audio.leading_silence_gate import LeadingSilenceGate
    from companion.audio.silence import is_silence_fast

    gate = LeadingSilenceGate(sample_rate=rate)
    block = 2 * max(1, int(rate * gate.frame_ms / 1000))
    for chunk, elapsed in zip(chunks, arrivals, strict=True):
        released = gate.push(chunk)
        if not released:
            continue
        pcm = released[0]
        for i in range(0, len(pcm) - block + 1, block):
            if not is_silence_fast(pcm[i : i + block], gate.threshold):
                return elapsed, elapsed + i / (2 * rate)
    raise RuntimeError("整段语音没有可播放的非静音帧")


def voice(model: Path, backend: str, rounds: int, work: Path, role: str, phrase: str):
    """在独立的语音输出进程中计时，经过产品相同的流式 PCM 和慢速保护逻辑。"""
    import wave

    import yaml
    from companion.audio.providers.tts_provider import (
        StreamVoxProviderConfig,
        StreamVoxTtsProvider,
    )
    from companion.core.runtime_paths import SEED_CHARACTER_CARDS_ROOT
    from streamvox import TTSEngine

    card = SEED_CHARACTER_CARDS_ROOT / role
    binding = yaml.safe_load((card / "card.yaml").read_text(encoding="utf-8"))["meta"]["voice_binding"]
    start = time.perf_counter()
    engine = TTSEngine(
        model=str(model), device="gpu" if backend == "metal" else "cpu",
        llama_backend=backend, onnx_provider="cpu", verify_model_sha256=True,
        precision="lossless" if os.getenv("NEARMATE_MAC_TTS_REFERENCE") == "1" else None,
    )
    loaded = time.perf_counter()
    try:
        from companion.audio.streamvox_engine import check_moss_backend, check_realtime_backend
        check_moss_backend(engine, model.name, backend)
        check_realtime_backend(engine, model.name, backend)
        engine.create_voice(
            voice_id="benchmark",
            audio_path=str(card / binding["reference_audio_path"]),
            prompt_text=binding["prompt_text"],
            persist=True,
        )
        provider = StreamVoxTtsProvider(
            engine=engine,
            role_name="benchmark",
            config=StreamVoxProviderConfig(model=model.name, streamvox_seed=42, llama_backend=backend),
        )
        prompt_ready = time.perf_counter()
        rate = int(engine.runtime.sample_rate)
        runs = []
        traces = []
        for index in range(rounds + 1):
            chunks = []
            arrivals = []
            first = None
            cpu_start = time.process_time()
            start_time = time.perf_counter()
            duration = deficit = 0.0
            for item in provider.stream_segment(phrase, f"run-{index}"):
                if not item.pcm16:
                    continue
                elapsed = time.perf_counter() - start_time
                if first is None:
                    first = elapsed
                deficit = max(deficit, elapsed - first - duration)
                duration += len(item.pcm16) / (2 * rate)
                chunks.append(item.pcm16)
                arrivals.append(elapsed)
            elapsed = time.perf_counter() - start_time
            cpu_seconds = time.process_time() - cpu_start
            if first is None or not duration or not any(map(any, chunks)):
                raise RuntimeError(f"{model.name} 未输出音频")
            gate_at, speech_at = audible_start(chunks, arrivals, rate)
            traces.append(
                [
                    {"arrival_ms": round(t * 1000, 2), "duration_ms": round(len(pcm) * 500 / rate, 2)}
                    for t, pcm in zip(arrivals, chunks, strict=True)
                ]
            )
            runs.append(
                {
                    "sdk_first_pcm_ms": round(engine.last_telemetry.first_chunk_ms, 1),
                    "sdk_prefill_ms": round(engine.last_telemetry.prefill_ms, 1),
                    "first_pcm_ms": round(first * 1000, 1),
                    "gate_open_ms": round(gate_at * 1000, 1),
                    "estimated_first_sound_ms": round(speech_at * 1000, 1),
                    "chunks": len(chunks),
                    "worker_cpu_s": round(cpu_seconds, 4),
                    "duration_s": round(duration, 4),
                    "elapsed_s": round(elapsed, 4),
                    "rtf": round(elapsed / duration, 4),
                    "delivery_deficit_ms": round(deficit * 1000, 1),
                }
            )
        with wave.open(str(work / "preview.wav"), "wb") as wav:
            wav.setparams((1, 2, rate, 0, "NONE", ""))
            wav.writeframes(b"".join(chunks))
        report = {
            "llama": engine.actual_backends.get("llama"),
            "rate": rate,
            "apple_streaming": bool(engine.actual_backends.get("mlx")),
            "backends": engine.actual_backends,
            "engine_mode": engine.runtime_info.metadata.get("engine_mode"),
            "precision": engine.precision.value,
            "chunk_traces": traces,
            "load_and_check_seconds": round(loaded - start, 3),
            "prompt_seconds": round(prompt_ready - loaded, 3),
            "voice_process_peak_rss_mib": peak_mib(),
            "cold": runs[0],
            "warm": runs[1:],
            "median": {key: round(statistics.median(item[key] for item in runs[1:]), 4) for key in runs[0]},
        }
        (work / "result.json").write_text(json.dumps(report), encoding="utf-8")
    finally:
        engine.shutdown()


def reference_models(model_root: Path, models: list[str] | None) -> list[str]:
    """要求对照组来自通用 GGUF，防止误把预转换的 MLX 当作原始路径。"""
    names = list(models or ("s2-pro-4b-gguf", "breeze-tts-2-gguf"))
    for name in names:
        path = model_root / name / "manifest.json"
        if not path.is_file():
            raise FileNotFoundError(f"缺少 {name} 的对照模型，请用 --models 指向已下载的通用目录")
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if (
            manifest.get("model") != name
            or "apple" in manifest
            or not any(item.get("path", "").endswith(".gguf") for item in manifest.get("assets", []))
        ):
            raise ValueError(f"{name} 的对照实验需要原始 GGUF，请用 --models 指向通用目录")
    return names


def measure_suite(args, model_root: Path) -> None:
    from companion.core.native_runtime_env import configure_native_runtime_environment

    configure_native_runtime_environment()
    from companion.core.voice_setup_assets import read_model_catalog, selectable_model_names

    catalog = read_model_catalog(
        ROOT / "installer/model-catalog.json",
        universal=args.backend != "metal" or args.reference or os.getenv("NEARMATE_MAC_TTS_REFERENCE") == "1",
    )
    model_names = selectable_model_names(catalog)

    for name in [*(args.model or []), *([args.worker] if args.worker else [])]:
        if name not in model_names:
            raise ValueError(f"未知模型 {name}，可选模型有 {', '.join(model_names)}")
    if args.reference:
        os.environ["NEARMATE_MAC_TTS_REFERENCE"] = "1"
    if os.getenv("NEARMATE_MAC_TTS_REFERENCE") == "1":
        args.model = reference_models(model_root, [args.worker] if args.worker else args.model)
    if args.worker:
        path = model_root / args.worker
        if not (path / "manifest.json").is_file():
            raise FileNotFoundError(f"请先安装或指定完整的本地模型目录 {path}")
        voice(path, args.backend, args.rounds, Path(os.environ["NEARMATE_DATA_ROOT"]), args.role, args.text)
        return
    results = {
        "os": platform.mac_ver()[0],
        "architecture": platform.machine(),
        "processor": subprocess.check_output(
            ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], text=True
        ).strip(),
        "backend": args.backend,
        "rounds": args.rounds,
        "phrase": args.text,
        "role": args.role,
        "reference": os.getenv("NEARMATE_MAC_TTS_REFERENCE") == "1",
        "voices": {},
    }
    results["input"], engine, resident_models = input_models(args.backend, args.rounds)
    try:
        for model in model_names:
            if args.model and model not in args.model:
                continue
            print(f"Testing {model}", flush=True)
            with tempfile.TemporaryDirectory(prefix="NearMate voice ") as folder:
                work = Path(folder)
                env = {
                    **os.environ,
                    "NEARMATE_DATA_ROOT": folder,
                    "STREAMVOX_HOME": str(work / "streamvox"),
                }
                with ProcessTreeMemory() as memory:
                    subprocess.run(
                        [
                            sys.executable,
                            "-I",
                            "-B",
                            "-X",
                            "utf8",
                            SCRIPT,
                            "--models",
                            model_root,
                            "--worker",
                            model,
                            "--backend",
                            args.backend,
                            "--rounds",
                            str(args.rounds),
                            "--role",
                            args.role,
                            "--text",
                            args.text,
                        ],
                        check=True,
                        env=env,
                        timeout=900,
                    )
                result = json.loads((work / "result.json").read_text(encoding="utf-8"))
                result["inference_tree_peak_footprint_mib"] = round(memory.peak / 2**20)
                text = engine.transcribe(str(work / "preview.wav"), language="Chinese").text.strip()
                result.update(transcript=text, text_matches=text == args.text)
                if args.audio_dir:
                    args.audio_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(work / "preview.wav", args.audio_dir / (model + ".wav"))
                results["voices"][model] = result
                print(model, result["median"], text, flush=True)
    finally:
        engine.shutdown()
        del resident_models
    contents = json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(contents, encoding="utf-8")
    else:
        print(contents)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, help="使用 NearMate.app 自带的 Python 和依赖")
    parser.add_argument("--models", type=Path, help="已下载的 ckpts 根目录")
    parser.add_argument("--rounds", type=int, default=3, help="预热后每项复测次数")
    preferred = "metal" if platform.machine() == "arm64" else "cpu"
    parser.add_argument("--backend", choices=("metal", "cpu"), default=preferred)
    parser.add_argument("--model", action="append", help="只测指定模型编号，可重复")
    parser.add_argument("--output", type=Path, help="保存为 JSON")
    parser.add_argument("--audio-dir", type=Path, help="另存各模型末轮原始单声道 WAV")
    parser.add_argument("--role", choices=("huohua", "yae-miko"), default="huohua", help="选择内置参考音色")
    parser.add_argument("--text", default=PHRASE, help="用于合成和回转检查的纯文本")
    parser.add_argument("--reference", action="store_true", help="对照 S2 和 Breeze 的原始 GGUF 生成路径")
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != "darwin" or args.rounds < 1:
        parser.error("请在 Mac 上运行且保证 --rounds 至少为 1")
    if args.app:
        from verify import bundle_environment

        app = args.app.resolve(strict=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", "--deep", app], check=True)
        runtime = app / "Contents/Resources/runtime"
        python = runtime / "python/bin/python3.12"
        models = args.models or Path.home() / "Library/Application Support/NearMate/streamvox/ckpts"
        cmd = [
            python,
            "-I",
            "-B",
            "-X",
            "utf8",
            SCRIPT,
            "--models",
            models.resolve(),
            "--rounds",
            str(args.rounds),
            "--backend",
            args.backend,
        ]
        cmd.extend(["--role", args.role, "--text", args.text])
        if args.reference:
            cmd.append("--reference")
        if args.audio_dir:
            cmd.extend(["--audio-dir", args.audio_dir.resolve()])
        if args.output:
            cmd.extend(["--output", args.output.resolve()])
        for model in args.model or []:
            cmd.extend(["--model", model])
        with tempfile.TemporaryDirectory(prefix="NearMate input ") as temp:
            subprocess.run(
                cmd, check=True, env=bundle_environment(runtime, python, temp), cwd=runtime / "backend"
            )
    else:
        measure_suite(args, (args.models or ROOT / "backend/data/streamvox/ckpts").resolve())


if __name__ == "__main__":
    main()
