"""按本次输入筛词后，分词 ID、遮罩、特殊符号与原始 E5 必须完全相同。"""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from tokenizers import Tokenizer, models, normalizers, pre_tokenizers, processors


def small_export(path):
    vocab = [
        ("<s>", 0.0),
        ("<pad>", 0.0),
        ("</s>", 0.0),
        ("<unk>", 0.0),
        ("▁", -1.0),
        ("天", -1.0),
        ("气", -2.0),
        ("天气", -1.5),
        ("▁天气", -2.1),
        ("▁天", -1.0),
        ("☁", -0.1),
        ("a", -0.3),
        ("▁a", -1.1),
        ("罕", -20.0),
        ("<mask>", 0.0),
    ]
    export = Tokenizer(models.Unigram(vocab, unk_id=3))
    export.add_special_tokens(["<s>", "<pad>", "</s>", "<unk>", "<mask>"])
    export.normalizer = normalizers.NFKC()
    export.pre_tokenizer = pre_tokenizers.Metaspace()
    export.post_processor = processors.TemplateProcessing(
        single="<s> $A </s>",
        special_tokens=[("<s>", 0), ("</s>", 2)],
    )
    export.save(str(path))


def original(path):
    ref = Tokenizer.from_file(str(path))
    ref.enable_truncation(max_length=256)
    ref.enable_padding(pad_id=1, pad_token="<pad>")
    return ref


def compare(model, reference, texts):
    ids, masks = model.encode(texts)
    expected = reference.encode_batch(texts)
    np.testing.assert_array_equal(ids, [item.ids for item in expected])
    np.testing.assert_array_equal(masks, [item.attention_mask for item in expected])
    assert ids.dtype == masks.dtype == np.int64


def test_subset_preserves_overlap_unicode_added_tokens_and_mixed_lengths(tmp_path):
    from companion.personal_memory.e5_tokenizer import E5Tokenizer

    path = tmp_path / "tokenizer.json"
    small_export(path)
    model, ref = E5Tokenizer(path), original(path)
    texts = ["天气☁", "天 气  未知", "▁天气", "ａa<mask>天气<pad>", "", "天气" * 300, "<s>天</s>"]
    compare(model, ref, texts)
    compare(model, ref, ["a 罕", "☁☁☁", "天气<unk>天气", "天气"])
    # 本次选出的词不能常驻，更不能被下一次查询当作整个词表。
    assert model._tokenizer.get_vocab_size() <= 6


def test_subset_is_independent_across_simultaneous_requests(tmp_path):
    from companion.personal_memory.e5_tokenizer import E5Tokenizer

    path = tmp_path / "tokenizer.json"
    small_export(path)
    model, ref = E5Tokenizer(path), original(path)
    cases = [["<s>☁️", "天气"], ["a☁", "天气", "罕"], ["a" * 290]] * 10
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda case: compare(model, ref, case), cases))


@pytest.mark.skipif(not os.getenv("NEARMATE_E5_TOKENIZER"), reason="需要本地 E5 模型文件")
def test_real_vocabulary_and_query_vectors_are_identical():
    from companion.personal_memory.e5 import E5Encoder
    from companion.personal_memory.semantic import _REFERENCES, GENERAL, PERSONAL

    directory = Path(os.environ["NEARMATE_E5_TOKENIZER"])
    ref = original(directory / "tokenizer.json")
    encoder = E5Encoder(directory, "mlx")
    cases = (
        *PERSONAL,
        *GENERAL,
        *_REFERENCES,
        "👋🏽🌦️ 朝食は ９時",
        "ＡＢＣ\nK音声",
        "a" * 1024,
        "<s>☁️<unk><pad>",
    )
    for i in range(0, len(cases), 8):
        samples = list(cases[i : i + 8])
        for query, prefix in ((True, "query: "), (False, "passage: ")):
            texts = [prefix + t for t in samples]
            compare(encoder.tokenizer, ref, texts)
            original_rows = ref.encode_batch(texts)
            expected = encoder.metal.encode(
                np.array([t.ids for t in original_rows], dtype=np.int64),
                np.array([t.attention_mask for t in original_rows], dtype=np.int64),
            )
            np.testing.assert_array_equal(encoder.encode(samples, query=query), expected)


@pytest.mark.skipif(not os.getenv("NEARMATE_E5_TOKENIZER"), reason="需要本地 E5 词表")
def test_all_real_pieces_and_mixed_queries_match_the_original():
    import random
    import string

    from companion.personal_memory.e5_tokenizer import E5Tokenizer

    path = Path(os.environ["NEARMATE_E5_TOKENIZER"]) / "tokenizer.json"
    ref, compact = original(path), E5Tokenizer(path)
    vocabulary = ref.get_vocab()
    pieces = sorted(vocabulary, key=vocabulary.__getitem__)
    assert len(pieces) == 250002
    for start in range(0, len(pieces), 64):
        compare(compact, ref, pieces[start : start + 64])

    rng = random.Random(212)
    alphabet = (
        " " + string.printable + "中文拼音漢字測試こんにちわ👓😆🧑🏽‍🍳\t\n\r▁\xa0\u034f\u200b\u200d\ufeff"
    ) * 9
    alphabet += "".join(chr(rng.randrange(1, 55000)) for _ in range(300))
    cases = [
        "".join(
            rng.choice(alphabet) if rng.random() < 0.97 else rng.choice(compact._base)
            for _ in range(rng.randrange(1, 135))
        )
        for _ in range(5000)
    ]
    cases.extend("".join(rng.choices(pieces, k=rng.randint(1, 18))) for _ in range(5000))
    cases.extend(
        [
            "a" * 1024,
            "我喜欢你给我推荐过的那本书" * 190,
            "we get a very very long sentence,好好好好。" * 100,
            "",
            "<s><unk></s> <pad>",
            "x<mask>\n  ａＢＣ",
        ]
    )
    for start in range(0, len(cases), 8):
        compare(compact, ref, cases[start : start + 8])
