import numpy as np
import pytest
from state_replay import boundaries, metrics, replay


def test_keeps_one_boundary_per_pause_and_requires_a_confirmed_onset():
    frames = np.array([1] * 4 + [0] * 9 + [1] * 6 + [0] * 7 + [1] * 19 + [0] * 10, bool)
    assert list(boundaries(frames)) == [(7, 19, 26, 6), (7, 45, 445, 25)]
    assert not list(boundaries(frames[:9]))


def test_metrics_separate_no_request_and_early_cuts():
    value = metrics([-150, None, 210, 410])
    assert value["early"] == 1 and value["not_submitted"] == 1 and value["on_time"] == 2
    assert value["p50_ms"] == 310


@pytest.mark.asyncio
async def test_worker_replay_delays_uncertain_border_but_not_a_confident_end():
    events = [
        {"start": 800, "st": 0.8, "sec": None, "eou": None, "et": None, "text": None},
        {"start": 2144, "st": 0.99, "sec": 0.99, "eou": None, "et": None, "text": None},
    ]
    row = {"target": 2144, "events": events, "speech": [*range(25), *range(40, 67)]}
    assert await replay(row, "baseline") < 0
    assert await replay(row, "adaptive") == 448
