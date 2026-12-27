"""中文短反应模型的数值和拒识边界。"""

import pytest
from companion.realtime import overlap_reaction
from companion.realtime.overlap_reaction import _model, _probability, is_backchannel


@pytest.mark.parametrize(
    ("words", "end", "seconds", "expected"),
    [
        ("我在听", "p", 0.8, 0.0010235229658641278),
        ("哦原来是这样", "p", 1.4, 0.0005216975724304242),
        ("好厉害", "x", 1.1, 0.0002429308731277478),
        ("真有趣", "p", 1.5, 0.6674622246269456),
        ("好有道", "p", 0.7, 0.019737293866744256),
        ("哈哈哈", "n", 1.1, 0.00042871445195663267),
    ],
)
def test_projected_chinese_scores_match_full_reference(words, end, seconds, expected):
    alphabet, bias, weights = _model()
    assert alphabet.issuperset(words)
    assert _probability(words, end, seconds, seconds >= 1.2, bias, weights) == pytest.approx(
        expected, abs=1e-12
    )


@pytest.mark.parametrize(
    "words", ["我听着呢。", "我在听啊。", "可真有意思。", "真的有趣。", "嗯，我在听啊。"]
)
def test_short_listener_variants(words):
    assert is_backchannel(words, 0.8, partial=False)


def test_low_confidence_does_not_consume_or_hallucinate_intent(monkeypatch):
    assert is_backchannel("真有趣。", 0.6, partial=False)
    assert not is_backchannel("真有趣。", 1.5, partial=False)
    assert not is_backchannel("真的有趣？", 0.6, partial=True)
    assert not is_backchannel("好有道。", 0.7, partial=False)
    assert is_backchannel("好有道。", 0.7, partial=True)
    monkeypatch.setattr(overlap_reaction, "_model", lambda: None)
    assert not is_backchannel("哦，原来是这样。", 0.8, partial=False)
