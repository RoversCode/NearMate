"""Near-boundary discrepancies are reported even when all mean errors appear tiny."""

from pathlib import Path
import runpy

import pytest


def test_turn_threshold_ties_and_worst_case():
    module = runpy.run_path(str(Path(__file__).resolve().parents[3] / "tools/apple_eval/turns.py"))
    compare = module["comparison"]
    result = compare([(0.69999, 0.70), (0.5, 0.5), (0.1, 0.1)], [0.5, 0.7])
    assert result["different_at_threshold"] == {"0.5": 0, "0.7": 1}
    assert result["max_abs"] == pytest.approx(0.00001)
    with pytest.raises(ValueError):
        compare([(0.7, float("nan"))], [0.7])
