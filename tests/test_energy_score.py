"""The energy score: ranks, weights and the final re-ranking (ADR 0024)."""

import numpy as np
import pytest

from musicmatch.curator.energy import WEIGHTS, combine, rank01, score_library

NAN = float("nan")


def library(n=200, seed=0, **override):
    rng = np.random.default_rng(seed)
    columns = dict(
        loudness=rng.uniform(-24, -6, n), density=rng.uniform(0, 8, n), tempo=rng.uniform(60, 200, n),
        brightness=rng.uniform(500, 3000, n), loudness_range=rng.uniform(2, 18, n), fullness=rng.uniform(0.3, 1, n),
    )
    columns.update(override)
    columns.setdefault("start_loudness", columns["loudness"])
    columns.setdefault("end_loudness", columns["loudness"])
    return columns


def test_ranks_share_ties_and_keep_gaps():
    assert rank01([10, 30, 20, 20, NAN]).tolist()[:4] == pytest.approx([0, 1, 0.5, 0.5])
    assert np.isnan(rank01([10, NAN])[1]) and rank01([7]).tolist() == [0.5]
    assert rank01([]).size == 0


def test_weights_are_documented_proportions():
    assert sum(WEIGHTS.values()) == pytest.approx(1.0) and min(WEIGHTS.values()) > 0


@pytest.mark.parametrize("column,sign", [("loudness", 1), ("density", 1), ("tempo", 1), ("brightness", 1),
                                         ("loudness_range", -1), ("fullness", 1)])
def test_every_measurement_moves_the_score_the_expected_way(column, sign):
    columns = library()
    before = score_library(**columns).score[0]
    extreme = np.array(columns[column], dtype=float)
    extreme[0] = extreme.max() + 1 if sign > 0 else extreme.min() - 1
    after = score_library(**{**columns, column: extreme}).score[0]
    assert after > before


def test_the_score_uses_the_whole_scale_evenly():
    score = score_library(**library(1000)).score
    assert score.min() == 0 and score.max() == 1
    # Without the final ranking, an average of ranks leaves the ends of the scale empty.
    assert np.mean(score >= 0.8) == pytest.approx(0.2, abs=0.01)
    assert np.mean(combine(score_library(**library(1000)).ranks) >= 0.8) < 0.03


def test_missing_measurements_leave_their_weight_to_the_others():
    columns = library()
    columns["tempo"][0] = NAN  # no pulse
    table = score_library(**columns)
    assert 0 <= table.score[0] <= 1 and np.isnan(table.ranks["tempo"][0])
    columns["loudness"][0] = NAN  # silence: no energy at all
    assert np.isnan(score_library(**columns).score[0])


def test_start_and_end_energy_sit_on_the_same_scale():
    columns = library()
    columns["start_loudness"] = columns["loudness"] - 10.0
    columns["end_loudness"] = columns["loudness"].copy()
    columns["end_loudness"][3] = NAN
    table = score_library(**columns)
    assert np.all(table.start <= table.score + 1e-9) and table.start.mean() < table.score.mean() - 0.05
    assert table.end == pytest.approx(table.score, abs=0.01)  # as loud at the end as on the whole (or unknown)


def test_libraries_of_any_size():
    assert score_library(**library(0)).score.size == 0
    assert score_library(**library(1)).score.tolist() == [0.5]
    assert sorted(score_library(**library(2)).score) == [0, 1]
