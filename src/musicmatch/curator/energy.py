"""The energy score: how energetic a track feels, relative to the user's own library (ADR 0024).

1. Every measurement is ranked against the library: 0 = the lowest, 1 = the highest, ties share
   their average rank. Ranks need no units and ignore outliers.
2. The ranks are combined with the weights below. A missing measurement (music without a
   pulse has no tempo) leaves its weight to the others.
3. The combined value is ranked once more. An average of ranks crowds around 0.5, so without
   this step almost nothing would reach the top or the bottom of the scale. With it, energy
   0.85 means "more energetic than 85% of the library", whatever the library holds.

Key is left out on purpose: major and minor relate to happy and sad, not to energy.
"""

from dataclasses import dataclass
from typing import Dict, Mapping, Sequence

import numpy as np
from scipy.stats import rankdata

# Set by reasoning, then compared with 40 tracks the owner rated by ear (tests/energy_ratings.csv) and
# kept: other weights did not agree with the ratings clearly better (ADR 0024). They add up to 1.
# To repeat the comparison: scripts/rate_energy.py, then scripts/calibrate_energy.py.
WEIGHTS: Dict[str, float] = {
    "loudness": 0.30,  # integrated loudness (LUFS)
    "density": 0.25,  # onsets per second
    "tempo": 0.15,  # BPM; the least reliable measurement (octave errors), so it weighs less
    "brightness": 0.15,  # spectral centroid (Hz)
    "steadiness": 0.075,  # small loudness range (LU, reversed): compressed music feels denser
    "fullness": 0.075,  # how close the loudness curve stays to its loud parts
}


@dataclass(frozen=True)
class EnergyTable:
    """Energy of every track of the library, in the order the measurements were given."""

    score: np.ndarray  # 0..1; NaN when the track cannot be scored (no loudness: silence)
    start: np.ndarray  # how it starts and ends, on the same scale
    end: np.ndarray
    ranks: Mapping[str, np.ndarray]  # the rank of each measurement (NaN when missing), to explain a score


def rank01(values: np.ndarray) -> np.ndarray:
    """Rank of each value among the others on a 0..1 scale; NaN stays NaN."""
    values = np.asarray(values, dtype=np.float64)
    ranks = np.full(values.shape, np.nan)
    known = ~np.isnan(values)
    count = int(known.sum())
    if count == 1:
        ranks[known] = 0.5
    elif count > 1:
        ranks[known] = (rankdata(values[known]) - 1.0) / (count - 1)
    return ranks


def _position(values: np.ndarray, scale: np.ndarray) -> np.ndarray:
    """Where `values` would rank (0..1) among the known values of `scale`; NaN stays NaN."""
    known = np.sort(scale[~np.isnan(scale)])
    if known.size < 2:
        return np.where(np.isnan(values), np.nan, 0.5)
    return np.interp(values, known, np.linspace(0.0, 1.0, known.size))


def combine(ranks: Mapping[str, np.ndarray], weights: Mapping[str, float] = WEIGHTS) -> np.ndarray:
    """Weighted mean of the ranks each track has."""
    stacked = np.stack([ranks[name] for name in weights])
    weight = np.array(list(weights.values()))[:, None] * ~np.isnan(stacked)
    total = weight.sum(axis=0)
    return np.divide(np.nansum(stacked * weight, axis=0), total, out=np.full(total.shape, np.nan), where=total > 0)


def score_library(
    loudness: Sequence[float],
    density: Sequence[float],
    tempo: Sequence[float],
    brightness: Sequence[float],
    loudness_range: Sequence[float],
    fullness: Sequence[float],
    start_loudness: Sequence[float],
    end_loudness: Sequence[float],
    weights: Mapping[str, float] = WEIGHTS,
) -> EnergyTable:
    """Scores the whole library (missing measurements are NaN)."""
    columns = [np.asarray(c, dtype=np.float64) for c in (loudness, density, tempo, brightness, loudness_range, fullness)]
    loud = columns[0]
    ranks = {
        "loudness": rank01(loud),
        "density": rank01(columns[1]),
        "tempo": rank01(columns[2]),
        "brightness": rank01(columns[3]),
        "steadiness": rank01(-columns[4]),
        "fullness": rank01(columns[5]),
    }
    combined = combine(ranks, weights)
    combined[np.isnan(loud)] = np.nan
    score = rank01(combined)

    def edge(edge_loudness: Sequence[float]) -> np.ndarray:
        # The same track, had it been as loud throughout as it is at that end.
        measured = np.asarray(edge_loudness, dtype=np.float64)
        shift = np.nan_to_num(_position(measured, loud) - ranks["loudness"])
        return _position(combined + weights["loudness"] * shift, combined)

    return EnergyTable(score=score, start=edge(start_loudness), end=edge(end_loudness), ranks=ranks)
