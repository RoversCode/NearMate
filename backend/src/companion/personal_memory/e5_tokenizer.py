"""固定版 multilingual-e5-small 的低内存分词，保留原分词器和词表 ID。"""

from __future__ import annotations

import json
import re
from array import array
from pathlib import Path
from threading import Lock

import numpy as np
from pydantic_core import from_json
from tokenizers import Tokenizer
from tokenizers.models import Unigram


class E5Tokenizer:
    """只为能匹配这批输入的词构建 Unigram 前缀树。只接收已校验的 E5 配置。"""

    def __init__(self, path: Path):
        # 不把整份多语言 JSON 展开成一个四字节 Unicode 字符串。
        data = from_json(path.read_bytes(), cache_strings=False)
        model = data["model"]
        if model["type"] != "Unigram" or model["unk_id"] != 3:
            raise ValueError("E5 分词器版本不匹配")
        entries = model.pop("vocab")
        self._ids = {token: i for i, (token, _) in enumerate(entries)}
        self._scores = array("d", (score for _, score in entries))
        self._max_length = max(map(len, self._ids))
        special = [item["content"] for item in data["added_tokens"]]
        if special != ["<s>", "<pad>", "</s>", "<unk>", "<mask>"]:
            raise ValueError("E5 特殊符号不匹配")
        self._split = re.compile("|".join(map(re.escape, special)))
        # 未知字符的惩罚分取决于全表最低分。必须把这个词和所有特殊符号一直保留下来。
        self._base = (*special, min(entries, key=lambda item: item[1])[0])
        model["vocab"] = [entries[self._ids[token]] for token in self._base]
        for i, item in enumerate(data["added_tokens"]):
            item["id"] = i
        self._tokenizer = Tokenizer.from_str(json.dumps(data, ensure_ascii=False))
        self._tokenizer.enable_truncation(max_length=256)
        self._base_model = self._tokenizer.model
        self._lock = Lock()

    def _candidates(self, texts: list[str]) -> dict[str, int]:
        # 固定版的特殊符号在标准化之前逐字匹配，其余片段沿用原始标准化和 Metaspace。
        # 一个词一定是某一个预切分片段的连续子串，最长 16 个字符。保留所有候选和原分数。
        keep = {token: self._ids[token] for token in self._base}
        normalize = self._tokenizer.normalizer.normalize_str
        split = self._tokenizer.pre_tokenizer.pre_tokenize_str
        for text in texts:
            for part in self._split.split(text):
                if not part:
                    continue
                for piece, _ in split(normalize(part)):
                    length = len(piece)
                    for start in range(length):
                        for end in range(start + 1, min(start + self._max_length, length) + 1):
                            token = piece[start:end]
                            if (index := self._ids.get(token)) is not None:
                                keep[token] = index
        return keep

    def encode(self, texts: list[str]) -> tuple[np.ndarray, np.ndarray]:
        with self._lock:
            words = self._candidates(texts)
            lookup = list(words.values())
            # 使用原生 Unigram 选择整条最优路径、处理未知字符和截断。映射回原始词表行号。
            model = Unigram([(key, self._scores[i]) for key, i in words.items()], unk_id=3)
            try:
                self._tokenizer.model = model
                rows = [self._tokenizer.encode(text) for text in texts]
            finally:
                # 不在模型中保留本次输入选出的词。
                self._tokenizer.model = self._base_model
        width = max(map(len, rows), default=0)
        ids = np.full((len(rows), width), 1, dtype=np.int64)
        mask = np.zeros_like(ids)
        for i, row in enumerate(rows):
            ids[i, : len(row)] = [lookup[token] for token in row.ids]
            mask[i, : len(row)] = row.attention_mask
        return ids, mask
