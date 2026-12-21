"""让首次试听与正式语音共用同一份模型参数规则。"""

from __future__ import annotations

from typing import Any

from companion.audio.streamvox_models import resolve_streamvox_model_profile


def normalize_streamvox_inference_options(model: str, inference_options: dict[str, Any] | None) -> dict[str, Any]:
    """按模型族归一化 StreamVox 推理参数。

    Args:
        model: 当前 StreamVox 模型名。
        inference_options: 控制台提交的模型族专属参数。

    Returns:
        可传给 StreamVox SDK 的参数字典。
    """

    raw_options = inference_options or {}
    family = resolve_streamvox_model_profile(model).family
    if family == "breeze":
        # 角色切换模型时保留其它模型的配置，但不向 Breeze 透传。seed 由角色卡单独提供。
        from streamvox.families.breeze import BreezeTTS2GGUFFamily

        allowed = {
            "instruction",
            "cfg_scale",
            "temperature",
            "top_k",
            "top_p",
            "depth_temperature",
            "depth_top_k",
            "depth_top_p",
            "repetition_penalty",
            "do_sample",
            "chunk_frames",
            "max_new_tokens",
            "first_chunk_frames",
        }
        requested = {k: v for k, v in raw_options.items() if k in allowed}
        normalized = BreezeTTS2GGUFFamily().normalize_synthesize_kwargs(**requested)
        if normalized["cfg_scale"] != 1.0 and not normalized["instruction"].strip():
            raise ValueError("Breeze TTS 2 调整 cfg_scale 时需同时提供 instruction")
        return {k: normalized[k] for k in requested}

    if family == "qwen3":
        language = str(raw_options.get("language", "chinese")).strip().lower() or "chinese"
        icl = raw_options.get("icl", False)
        supported_languages = {
            "auto",
            "chinese",
            "english",
            "japanese",
            "korean",
            "german",
            "french",
            "russian",
            "portuguese",
            "spanish",
            "italian",
        }
        if language not in supported_languages:
            raise ValueError("StreamVox qwen3 language is not supported")
        if not isinstance(icl, bool):
            raise ValueError("StreamVox qwen3 icl must be true or false")
        return {"language": language, "icl": icl}

    if family == "moss":
        mode = raw_options.get("mode", 0)
        if type(mode) is not int or mode not in {0, 1}:
            raise ValueError("StreamVox moss mode must be 0 or 1")
        # 沿用角色卡的整数 mode 和独立种子。只传用户填写的 MOSS 参数，旧卡继续使用 SDK 默认值。
        fields = {
            "phrase_mode",
            "max_length",
            "max_new_frames",
            "do_sample",
            "text_temperature",
            "end_guard",
            "audio_temperature",
            "audio_top_p",
            "audio_top_k",
            "audio_repetition_penalty",
            "first_chunk_frames",
            "steady_chunk_frames",
        }
        requested = {k: v for k, v in raw_options.items() if k in fields and v is not None}
        if not requested:
            return {"mode": mode}
        from streamvox.families.moss_tts_nano import MossTTSNanoFamily

        if mode == 1 and requested.get("end_guard"):
            raise ValueError("MOSS 结束保护仅适用于音色克隆，续说请关闭该选项")
        normalized = MossTTSNanoFamily().normalize_synthesize_kwargs(**requested)
        return {"mode": mode, **normalized}

    if family == "voxcpm2":
        mode = raw_options.get("mode", 1)
        if mode not in {1, 2, 3}:
            raise ValueError("StreamVox voxcpm2 mode must be 1, 2 or 3")
        normalized_options: dict[str, Any] = {"mode": mode}
        control_text = str(raw_options.get("control_text", "")).strip()
        if mode == 1 and control_text:
            normalized_options["control_text"] = control_text
        return normalized_options

    return {}
