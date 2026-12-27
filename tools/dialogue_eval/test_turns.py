import numpy as np
import pytest
from turns import out_of_fold, pause_window, ranking_auc, summarize


def test_left_padding_and_no_future_samples():
    samples = np.arange(8000, dtype=np.int16)
    window = pause_window(samples, 4000)
    assert window.dtype == np.int16 and window.shape == (128000,)
    np.testing.assert_array_equal(window[-4000:], samples[:4000])
    assert not np.any(window[:-4000])
    future = samples.copy()
    future[4000:] = -123
    np.testing.assert_array_equal(window, pause_window(future, 4000))
    with pytest.raises(ValueError):
        pause_window(samples, 8001)


def test_auc_accounts_for_ties():
    assert ranking_auc(np.array([0.5, 0.9]), np.array([0.5, 0.7])) == 0.625


def test_threshold_never_uses_scores_from_test_fold():
    p = np.array([0.2, 0.9, 0.5, 0.9, 0.4, 0.9, 0.6, 0.9])
    folds = np.arange(8) // 2
    holds = np.arange(8) % 2 == 1
    result, original = out_of_fold(p, holds, folds, 0.8)
    p[0] = 0.95
    adjusted, new = out_of_fold(p, holds, folds, 0.8)
    assert original[0] == new[0]
    assert not result[0] and adjusted[0]


def test_two_bad_pauses_count_as_one_affected_turn():
    rows = [{"idx": i, "fold": i, "ms": 500.0, "hold": h} for i in range(4) for h in (True, True, False)]
    result = summarize(rows, np.ones((12, 2)))
    assert result["false_holds"] == 8 and result["turns_at_400ms"] == 4
    assert result["detected_endings"] == 4


def test_paired_check_resamples_whole_turns_without_separating_the_two_models():
    from turns import paired_interval

    rows = [{"idx": i, "fold": i % 4, "hold": hold} for i in range(20) for hold in (True, False)]
    first = np.tile([0.9, 0.8], 20)
    stronger = np.tile([0.1, 0.8], 20)
    assert paired_interval(rows, first, first, 0.8, draws=25) == [0.0, 0.0]
    assert paired_interval(rows, first, stronger, 0.8, draws=25) == [100.0, 100.0]
