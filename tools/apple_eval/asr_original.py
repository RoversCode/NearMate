"""Compare native ASR with the upstream MPS model under the same unpadded mel, prompt and greedy sampling.

Run separately from application and other experiments. The local upstream
package and original files are pinned. Outputs contain private transcripts.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sys

import numpy as np

COMMIT = "7c6daf77a2421100f5fb066495372c00129d39ff"
PINS = {
    "__init__": "6de5cac018e0c994e04e855ef7fe9ed142383e88ffdcdf80463cbc7d5028b21d",
    "configuration_qwen3_asr": "acf6c3f1cb3dc1ea0df621a11f7df6ccca109be73b6bf51508b5052942f5bec1",
    "modeling_qwen3_asr": "2fb5d98da1933748f5117ee05ce4e7150c9ead8154fb8e25f7af3968b853adc7",
    "processing_qwen3_asr": "a61f1fbfc06e3dfc63a2b8d15e3b29e98b032792c3fb7d0e01c04ca9c2181ffb",
}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def subset(rows, count):
    groups = defaultdict(list)
    for row in rows:
        group = groups[row["role"]]
        if 0 < row["audio_s"] <= 12:
            group.append(row)
    if count < 1 or not groups or any(len(group) < count for group in groups.values()):
        raise ValueError("Need a complete one-window sample for every speaker")
    samples = []
    for key in sorted(groups):
        group = sorted(groups[key], key=lambda z: z["ix"])
        samples += group[:count]
    np.random.default_rng(131).shuffle(samples)
    return samples


def original(code, weights):
    import torch
    from tools.apple_checkpoints.export import source_for, verified_weight

    if not torch.backends.mps.is_available() or os.getenv("PYTORCH_ENABLE_MPS_FALLBACK", "0") != "0":
        raise RuntimeError("MPS without operator fallback is required")
    source = source_for("qwen3-asr-0.6b")["upstream"]
    for name in source["files"]:
        verified_weight(weights, source, name)
    root = code / "qwen_asr/core/transformers_backend"
    if any(digest(root / (k + ".py")) != v for k, v in PINS.items()):
        raise ValueError("Use the Qwen3-ASR code revision " + COMMIT)
    sys.path.insert(0, str(root.parent.resolve()))
    from transformers_backend import Qwen3ASRForConditionalGeneration

    if Path(sys.modules["transformers_backend"].__file__).resolve() != (root / "__init__.py").resolve():
        raise ValueError("Conflicting upstream package")
    if (
        digest(weights / "generation_config.json")
        != "1da527824d81e07118facff437e03f2e24a23311e3bdeb2368973fe77e5f275c"
    ):
        raise ValueError("Changed upstream generation configuration")
    # Pass explicit EOS, pad token, sampling and length settings.
    model = (
        Qwen3ASRForConditionalGeneration.from_pretrained(
            weights,
            local_files_only=True,
            dtype=torch.float32,
            attn_implementation="eager",
            use_safetensors=True,
        )
        .to("mps")
        .eval()
    )
    if model.device.type != "mps" or model.dtype != torch.float32:
        raise RuntimeError("Official model did not run in FP32 on MPS")
    return model, source


def equal_mel(model, mel):
    import torch

    x = torch.tensor(mel, device="mps", dtype=torch.float32)
    n = torch.tensor([x.shape[1]], device="mps", dtype=torch.long)
    return model.thinker.audio_tower(x, feature_lens=n).last_hidden_state.float().cpu().numpy()


def padded_input(net, mel):
    """Reproduce the earlier frontend with one second of Mel and cropped output."""
    import mlx.core as mx
    from streamvox.backends.apple.qwen_asr import valid_frames

    if not 0 < mel.shape[1] < 100:
        raise ValueError("Expected one short window")
    padded = np.pad(mel, ((0, 0), (0, 100 - mel.shape[1])))
    hidden = net._front(mx.array(padded[None]))[:, : valid_frames(mel.shape[1])]
    return np.asarray(net._back(hidden))[0]


def short_input(net, mel):
    """Run the three strides at the true input size, with no extra positions."""
    import mlx.core as mx
    from mlx import nn

    x = mx.array(mel[None, ..., None])
    for w, b in net.conv:
        x = nn.gelu(mx.conv2d(x, w, stride=2, padding=1) + b)
    t = x.shape[2]
    x = x.transpose(0, 2, 3, 1).reshape(1, t, -1)
    y = net._back(x @ net.projection + net.position[:, :t])
    return np.array(y)[0]


def pooled(a, b):
    from tools.apple_eval.probe import differences

    return {k: float(v[0]) for k, v in differences(a.reshape(1, -1), b.reshape(1, -1)).items()}


def application_prompt(tokenize, corpus):
    from companion.audio.qwen_asr_gguf.inference.native_prompt import prompt_parts

    if corpus not in {"asr-balanced", "asr-librispeech", "asr-short-zh"}:
        raise ValueError("Use an identified Chinese or English test collection")
    lang = None if corpus == "asr-librispeech" else "Chinese"
    left, right = prompt_parts("", lang, "")
    # Independently check the full sequence, including newlines, against chat_template.json.
    expected = "<|im_start|>system\n<|im_end|>\n<|im_start|>user\n<|audio_start|>"
    suffix = "<|audio_end|><|im_end|>\n<|im_start|>assistant\n"
    if lang:
        suffix += "language Chinese<asr_text>"
    if left != expected or right != suffix:
        raise ValueError("Changed production framing")
    return tokenize(left), tokenize(right)


def decode(engine, seq):
    """Use the actual NearMate prompt and greedy implementation. Observe only the prefill."""
    from companion.audio.qwen_asr_gguf.inference import llama

    decode_batch = engine.ctx.decode
    first = []

    def inspect(batch):
        code = decode_batch(batch)
        if not first:
            n = llama.llama_vocab_n_tokens(engine.model.vocab)
            first.append(np.ctypeslib.as_array(engine.ctx.get_logits_ith(-1), shape=(n,)).copy())
        return code

    engine.ctx.decode = inspect
    try:
        result = engine._decode(seq, "", 0, True)
    finally:
        engine.ctx.decode = decode_batch
    return result.text.strip(), first[0]


def measure(engine, model, wave, short, application=None):
    import torch
    from tools.apple_eval.probe import distributions

    if application:
        from companion.audio.qwen_asr_gguf.inference.encoder import encoder_window

        wave = encoder_window(engine.encoder, wave, 12 * 16000)
    mel = engine.encoder.mel_extractor(wave, dtype=np.float16)
    net = engine.encoder._apple
    if net is None:
        raise RuntimeError("Need MLX encoder")
    checks = {}
    for length in short:
        if mel.shape[1] >= length:
            part = np.ascontiguousarray(mel[:, :length])
            target = equal_mel(model, part)
            checks[str(length)] = {
                "normal": pooled(target, padded_input(net, part)),
                "exact_length": pooled(target, net.encode(part)),
            }
    encoded = net.encode(mel)
    tk = engine.model.tokenize
    if application:
        prefix, suffix = application_prompt(tk, application)
    else:
        prefix = [
            engine.ID_IM_START,
            *tk("system\nYou are a helpful assistant."),
            engine.ID_IM_END,
            engine.ID_IM_START,
            *tk("user\n"),
            engine.ID_AUDIO_START,
        ]
        suffix = [
            engine.ID_AUDIO_END,
            engine.ID_IM_END,
            engine.ID_IM_START,
            *tk("assistant\n"),
            engine.ID_ASR_TEXT,
        ]
    ids = [*prefix, *[model.config.thinker_config.audio_token_id] * len(encoded), *suffix]
    ref = np.concatenate([engine.embedding_table[prefix], encoded, engine.embedding_table[suffix]])
    if not application and not np.array_equal(engine._build_prompt_embd(encoded, "", "", None), ref):
        raise RuntimeError("SDK prompt changed")
    inputs = torch.tensor([ids], device="mps")
    data = []

    def hook(module, args, output):
        data.append(output.last_hidden_state.detach().cpu().numpy())

    record = model.thinker.audio_tower.register_forward_hook(hook)
    try:
        result = model.generate(
            input_ids=inputs,
            attention_mask=torch.ones_like(inputs),
            input_features=torch.tensor(mel[None], dtype=torch.float32, device="mps"),
            feature_attention_mask=torch.ones((1, mel.shape[-1]), dtype=torch.long, device="mps"),
            max_new_tokens=512,
            eos_token_id=[151643, 151645],
            pad_token_id=151643,
            do_sample=False,
            output_logits=True,
        )
    finally:
        record.remove()
    if len(data) != 1 or data[0].shape != encoded.shape:
        raise ValueError("Unexpected reference tower output")
    tokens = result.sequences[0, len(ids) :].tolist()
    end = tokens[-1] in engine.stop_tokens
    text = engine.model.detokenize(tokens[:-1] if end else tokens).strip()
    logits = result.logits[0].float().cpu().numpy()
    native, gguf = decode(engine, ref.astype(np.float32, copy=False))
    same_raw_text = text == native
    if application == "asr-librispeech":
        from stress_asr import clean_tag

        text = clean_tag(text)
        native = clean_tag(native)
    scores = distributions(logits, gguf[None])
    return dict(
        reference=text,
        native=native,
        eos=end,
        same_raw_text=same_raw_text,
        frames=mel.shape[1],
        hidden=pooled(data[0], encoded),
        first={k: float(v[0]) for k, v in scores.items()},
        short=checks,
    )


def main(args):
    from companion.core.native_runtime_env import configure_native_runtime_environment

    configure_native_runtime_environment()
    from companion.audio.bootstrap.qwen_asr_engine_adapter import (
        build_qwen_asr_config_from_model_dir,
        create_qwen_asr_engine,
    )
    from companion.audio.qwen_asr_gguf.inference.audio import load_audio
    from tools.apple_eval.generate import write
    import torch
    import transformers

    all_rows = []
    for folder in args.speech:
        rows = []
        for file in sorted(folder.glob("*.wav")):
            record = json.loads(file.with_suffix(".json").read_bytes())
            if digest(file) != record["sha256"]:
                raise ValueError("Speech checksum mismatch")
            rows.append(dict(record, path=file, corpus=folder.name))
        all_rows.extend(subset(rows, args.per_role))
    np.random.default_rng(657).shuffle(all_rows)
    if args.limit:
        all_rows = all_rows[: args.limit]
    model, source = original(args.code, args.weights)
    cfg = build_qwen_asr_config_from_model_dir(args.native)
    engine = create_qwen_asr_engine(
        replace(cfg, engine=replace(cfg.engine, onnx_provider="mlx", llm_backend="metal", verbose=False))
    )
    args.out.mkdir(exist_ok=True, parents=True)
    argspec = dict(
        source=source,
        code=COMMIT,
        stops=sorted(engine.stop_tokens),
        application_prompt=args.runtime,
        torch=torch.__version__,
        transformers=transformers.__version__,
        gguf=digest(next(args.native.glob("*.gguf"))),
        native=[digest(p) for p in sorted(args.native.glob("asr_*.json"))],
        rows=[row["sha256"] for row in all_rows],
        short_count=args.short_count,
        short_comparison="padded-one-second vs native variable width",
    )
    identity = args.out / "settings.json"
    if identity.exists() and json.loads(identity.read_bytes()) != argspec:
        raise ValueError("Changed comparison")
    write(identity, argspec)
    try:
        if engine.stop_tokens != {151643, 151645}:
            raise ValueError("Qwen3-ASR stop tokens do not match the original generation config")
        if engine.model.actual_backend != "metal":
            raise RuntimeError("GPU required")
        with torch.inference_mode():
            for i, item in enumerate(all_rows):
                file = args.out / (item["sha256"] + ".json")
                if file.exists():
                    continue
                wave = load_audio(str(item["path"]))
                result = measure(
                    engine,
                    model,
                    wave,
                    (18, 47, 66, 85, 99) if i < args.short_count else (),
                    item["corpus"] if args.runtime else None,
                )
                write(
                    file,
                    dict(
                        sha256=item["sha256"],
                        corpus=item["corpus"],
                        speaker=item["role"],
                        text=item["text"],
                        **result,
                    ),
                )
                print(
                    i + 1,
                    len(all_rows),
                    result["frames"],
                    result["hidden"]["relative_l2"],
                    result["first"]["kl"],
                    result["native"] == result["reference"],
                    flush=True,
                )
    finally:
        engine.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("code", "weights", "native", "out"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--speech", nargs="+", type=Path, required=True)
    parser.add_argument("--per-role", type=int, default=2)
    parser.add_argument("--short-count", type=int, default=48)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--runtime", action="store_true", help="Use the production prompts and floor")
    main(parser.parse_args())
