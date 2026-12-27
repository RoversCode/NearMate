"""用虚构条目比较 NearMate 原有检索和加入本机 E5 后的效果。绝不打开真实用户目录。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np

DIRECTORY = Path(__file__).resolve().parent
sys.path.insert(0, str(DIRECTORY.parents[1] / "backend" / "src"))

from companion.personal_memory import semantic
from companion.personal_memory.policy import MemoryInputError, validate_text
from companion.personal_memory.service import PersonalMemory

_CARD = "synthetic"


def longmem_cases(path: Path) -> dict:
    """取 LongMemEval 中能直接放入一条个人记忆的用户原句。不是官方 QA 榜单。"""
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c":
        raise ValueError("LongMemEval oracle 文件与本次评测版本不匹配")
    cases = []
    for item in json.loads(raw):
        if item["question_type"] not in {"single-session-user", "single-session-preference"}:
            continue
        if item["question_id"].endswith("_abs"):
            continue
        evidence = [
            turn["content"]
            for session in item["haystack_sessions"]
            for turn in session
            if turn["role"] == "user" and turn.get("has_answer")
        ]
        if len(evidence) != 1:
            continue
        try:
            cases.append([validate_text(evidence[0]), item["question"]])
        except MemoryInputError:
            continue
    cases.sort(key=lambda row: hashlib.sha256(row[0].encode()).digest())
    return {"longmem": cases, "unrelated": []}


def general_questions(path: Path) -> dict:
    """使用 CMRC 2018 开发集原问题，统计带入个人信息的频次。"""
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != "e9ff74231f05c230c6fa88b84441ee334d97234cbb610991cd94b82db00c7f1f":
        raise ValueError("CMRC 开发集与本次评测版本不匹配")
    general = [
        q["question"]
        for article in json.loads(raw)["data"]
        for section in article["paragraphs"]
        for q in section["qas"]
    ]
    sets = [
        json.loads((DIRECTORY / f"{name}.json").read_text(encoding="utf8"))
        for name in ("memory_cases", "holdout")
    ]
    documents = [
        [row[0]]
        for data in sets
        for group, entries in data.items()
        if group != "unrelated"
        for row in entries
    ]
    return {"cmrc": documents, "unrelated": general}


def evaluate(memory: PersonalMemory, data: dict) -> dict:
    def check(rankings, expected):
        return {
            f"recall@{k}": sum(d in a[:k] for a, d in zip(rankings, expected, strict=True)) for k in [1, 3]
        }

    result = {}
    groups = [group for group in data if group != "unrelated"]
    for index, subset in enumerate(groups):
        questions = [(question, row[0]) for row in data[subset] for question in row[1:]]
        negative = data["unrelated"]
        unrelated = negative[
            index * (len(negative) // len(groups)) : (index + 1) * (len(negative) // len(groups))
        ]
        samples = [memory.recall(_CARD, q) for q, _ in questions]
        expected = [doc for _, doc in questions]
        result[subset] = {
            "n": len(samples),
            **check(samples, expected),
            "nonempty": sum(bool(row) for row in samples),
            "unrelated": len(unrelated),
            "unrelated_hits": sum(bool(memory.recall(_CARD, q)) for q in unrelated),
        }
    return result


def run(model: Path, backend: str, data: dict) -> dict:
    with (
        tempfile.TemporaryDirectory(prefix="nearmate-e5-") as root,
        patch.object(semantic, "native_backend", return_value=backend),
        patch.object(semantic, "model_directory", return_value=model),
    ):
        memory = PersonalMemory(Path(root))
        rows = [r for name, group in data.items() if name != "unrelated" for r in group]
        documents = [r[0] for r in rows]
        for fact in reversed(documents):
            memory.change(_CARD, memory.snapshot(_CARD)["revision"], "add", text=fact)
        results = {"count": len(documents), "keywords": evaluate(memory, data)}
        memory.close()
        # 模拟已开启时的冷启动。仅使用调用人准备好的文件；此测试不会下载模型。
        (Path(root) / "semantic.enabled").touch()
        start = time.perf_counter()
        memory = PersonalMemory(Path(root))
        try:
            memory.prewarm(_CARD)
            memory._semantic._worker.submit(lambda: None).result(timeout=45)
            if memory.snapshot(_CARD)["semantic"]["phase"] != "ready":
                raise RuntimeError("请核对本地模型目录与所选后端")
            results["startup_s"] = round(time.perf_counter() - start, 3)
            # 单独计数未使用向量的查询，防止把回退耗时误当作 GPU 加速。
            hybrid = semantic.hybrid_rank
            used = []

            def record(lexical, scores=None, reference=None):
                used.append(scores is not None)
                return hybrid(lexical, scores, reference)

            with patch.object(semantic, "hybrid_rank", record):
                results[backend] = evaluate(memory, data)
                results["quality_queries"] = len(used)
                results["keyword_fallbacks"] = used.count(False)
                elapsed = []
                if len(rows[0]) > 1:
                    for _ in range(200 // len(rows)):
                        for _, question, *_ in rows:
                            start = time.perf_counter()
                            memory.recall(_CARD, question)
                            if used[-1]:
                                elapsed.append(1000 * (time.perf_counter() - start))
                    results["timing_queries"] = len(used) - results["quality_queries"]
                    results["timing_fallbacks"] = results["timing_queries"] - len(elapsed)
                if elapsed:
                    results["warm_recall_ms_p50_p95_p99"] = (
                        np.percentile(elapsed, [50, 95, 99]).round(3).tolist()
                    )
            if memory.snapshot(_CARD)["semantic"]["phase"] != "ready":
                raise RuntimeError("评测过程中语义检索不可用")
            return results
        finally:
            memory.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("--backend", choices=("mlx", "cuda", "int8"), default=semantic.native_backend())
    parser.add_argument("--longmem", type=Path, help="可选，固定版本的 longmemeval_oracle.json")
    parser.add_argument("--cmrc", type=Path, help="可选，CMRC 2018 的 cmrc2018_dev.json")
    args = parser.parse_args()
    groups = {
        name: json.loads((DIRECTORY / (name + ".json")).read_text(encoding="utf8"))
        for name in ("memory_cases", "holdout")
    }
    if args.longmem:
        groups["longmem"] = longmem_cases(args.longmem)
    if args.cmrc:
        groups["cmrc"] = general_questions(args.cmrc)
    print(json.dumps({key: run(args.model, args.backend, group) for key, group in groups.items()}, indent=2))
