from __future__ import annotations

import pytest

from companion.config.realtime_audio import load_realtime_audio_config
from companion.core.runtime_profile import resolve_runtime_profile, runtime_profile_defaults


def test_universal_profile_selects_only_profile_gpu_components(monkeypatch: pytest.MonkeyPatch) -> None:
    """通用安装包只切换 ASR、StreamVox 和 llama 后端，Text EOU 固定 CPU。"""

    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "universal")
    config = load_realtime_audio_config()

    assert config.asr.engine.onnx_provider == "dml"
    assert config.asr.engine.llm_backend == "vulkan"
    assert config.text_eou.provider == "CPUExecutionProvider"
    assert config.wakeword.provider == "cpu"
    assert config.vad.provider == "CPUExecutionProvider"
    assert config.smart_turn.provider == "CPUExecutionProvider"
    assert config.speaker_verification.provider == "cpu"


def test_cuda_profile_selects_cuda_components(monkeypatch: pytest.MonkeyPatch) -> None:
    """CUDA 安装包使用 CUDA ASR 和 llama 后端，Text EOU 固定 CPU。"""

    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "cuda")
    config = load_realtime_audio_config()

    assert config.asr.engine.onnx_provider == "cuda"
    assert config.asr.engine.llm_backend == "cuda"
    assert config.text_eou.provider == "CPUExecutionProvider"
    assert config.wakeword.provider == "cpu"
    assert config.vad.provider == "CPUExecutionProvider"
    assert config.smart_turn.provider == "CPUExecutionProvider"
    assert config.speaker_verification.provider == "cpu"


def test_invalid_profile_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """拼写错误的安装 profile 必须在启动配置阶段直接暴露。"""

    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "cpu")
    with pytest.raises(ValueError, match="NEARMATE_RUNTIME_PROFILE"):
        resolve_runtime_profile()


def test_profile_defaults_are_explicit() -> None:
    """profile 映射同时满足 Qwen ASR 与 StreamVox 的 provider 命名。"""

    universal = runtime_profile_defaults("universal")
    assert universal.asr_onnx_provider == "dml"
    assert universal.streamvox_onnx_provider == "directml"
    assert universal.text_eou_provider == "CPUExecutionProvider"
    assert universal.llama_backend == "vulkan"


@pytest.mark.parametrize(
    ("onnx_provider", "llama_backend", "expected_asr_onnx"),
    [
        ("cuda", "cuda", "cuda"),
        ("directml", "vulkan", "dml"),
        ("cpu", "cpu", "cpu"),
    ],
)
def test_apply_execution_configuration_maps_asr_and_keeps_lightweight_models_on_cpu(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    onnx_provider: str,
    llama_backend: str,
    expected_asr_onnx: str,
) -> None:
    """确认执行方式后，CUDA/DirectML/CPU 正确映射到 ASR，且 Text EOU/VAD/Smart Turn 固定 CPU。"""

    import json
    from companion.config.realtime_audio import apply_execution_configuration

    monkeypatch.delenv("NEARMATE_PACKAGED", raising=False)
    monkeypatch.delenv("NEARMATE_RUNTIME_PROFILE", raising=False)
    monkeypatch.setattr("companion.core.runtime_profile.default_runtime_profile", lambda: "cuda")
    config_path = tmp_path / "execution-config.json"
    config_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "selection": {
                    "onnx_provider": onnx_provider,
                    "llama_backend": llama_backend,
                },
                "model_directory": str(tmp_path / "models"),
            }
        ),
        encoding="utf-8",
    )
    base_config = load_realtime_audio_config()
    applied = apply_execution_configuration(base_config, execution_config_path=config_path)

    assert applied.asr.engine.onnx_provider == expected_asr_onnx
    assert applied.asr.engine.llm_backend == llama_backend
    assert applied.text_eou.provider == "CPUExecutionProvider"
    assert applied.vad.provider == "CPUExecutionProvider"
    assert applied.smart_turn.provider == "CPUExecutionProvider"
    assert applied.wakeword.provider == "cpu"
    assert applied.speaker_verification.provider == "cpu"


def test_probe_execution_capabilities_hides_cuda_on_universal_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Universal 发行档位不探测也不推荐 CUDA，只展示与当前安装包匹配的后端。"""

    from companion.core import execution_probe

    probed: list[tuple[str, str]] = []

    def fake_probe_backend(kind: str, backend: str) -> dict[str, object]:
        probed.append((kind, backend))
        return {"kind": kind, "backend": backend, "available": True}

    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "universal")
    monkeypatch.setattr(execution_probe, "probe_backend", fake_probe_backend)

    result = execution_probe.probe_execution_capabilities()

    assert all(backend != "cuda" for _, backend in probed)
    assert result["recommendation"] == {
        "onnx_provider": "directml",
        "llama_backend": "vulkan",
    }


def test_probe_execution_capabilities_restricts_cuda_profile_to_cuda_and_cpu(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CUDA 发行档位只探测并推荐 cuda/cpu，无 CUDA 时必须稳定降级到 cpu+cpu。"""

    from companion.core import execution_probe
    from companion.core.runtime_profile import normalize_execution_selection

    probed: list[tuple[str, str]] = []

    def fake_probe_backend(kind: str, backend: str) -> dict[str, object]:
        probed.append((kind, backend))
        # 模拟机器无可用 CUDA，若误探测 vulkan/directml 则不能被采用。
        available = backend != "cuda"
        return {
            "kind": kind,
            "backend": backend,
            "available": available,
            "reason": None if available else "未检测到可用 CUDA 设备。",
        }

    monkeypatch.setenv("NEARMATE_PACKAGED", "1")
    monkeypatch.setenv("NEARMATE_RUNTIME_PROFILE", "cuda")
    monkeypatch.setattr(execution_probe, "probe_backend", fake_probe_backend)

    result = execution_probe.probe_execution_capabilities()

    assert probed == [
        ("onnx", "cuda"),
        ("onnx", "cpu"),
        ("llama", "cuda"),
        ("llama", "cpu"),
    ]
    assert result["recommendation"] == {
        "onnx_provider": "cpu",
        "llama_backend": "cpu",
    }
    assert normalize_execution_selection(
        result["recommendation"]["onnx_provider"],
        result["recommendation"]["llama_backend"],
    ) == ("cpu", "cpu")


def test_probe_execution_capabilities_probes_all_backends_in_unpinned_source_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未打包且未显式指定 profile 的源码开发态仍探测完整 6 项后端并 sanitize 异常。"""

    from companion.core import execution_probe

    probed: list[tuple[str, str]] = []

    def fake_probe_backend(kind: str, backend: str) -> dict[str, object]:
        probed.append((kind, backend))
        return {"kind": kind, "backend": backend, "available": backend == "cpu"}

    monkeypatch.delenv("NEARMATE_PACKAGED", raising=False)
    monkeypatch.delenv("NEARMATE_RUNTIME_PROFILE", raising=False)
    monkeypatch.setattr("companion.core.runtime_profile.default_runtime_profile", lambda: "cuda")
    monkeypatch.setattr(execution_probe, "probe_backend", fake_probe_backend)

    execution_probe.probe_execution_capabilities()

    assert probed == [
        ("onnx", "cuda"),
        ("onnx", "directml"),
        ("onnx", "cpu"),
        ("llama", "cuda"),
        ("llama", "vulkan"),
        ("llama", "cpu"),
    ]
    leaked_error = RuntimeError(r"ONNXRuntimeError: Failed to open \\nas\模型\probe.onnx")
    sanitized = execution_probe._format_probe_failure_reason("onnx", "cuda", leaked_error)
    assert "ONNXRuntimeError" not in sanitized
    assert "nas" not in sanitized
    controlled = execution_probe._ProbeCheckError("当前环境缺少显卡加速运行库。")
    assert (
        execution_probe._format_probe_failure_reason("onnx", "cuda", controlled)
        == "当前环境缺少显卡加速运行库。"
    )
