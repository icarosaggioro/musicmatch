"""Compares the energy score with ratings made by ear, and suggests weights (ADR 0024).

The owner rates a few dozen tracks from 1 (calm) to 5 (energetic). Ratings are compared by rank
(Spearman): 1 means the score orders the tracks exactly as the ear does, 0 that they are unrelated.
Suggested weights start from the current ones and move only as far as the ratings insist, because
a few dozen ratings could otherwise be matched by chance. They are judged on tracks left out of
the fit (each track in turn), never on the ones they were fitted to.

The ratings come from scripts/rate_energy.py as a CSV without titles, artists, paths or IDs. The
measurements are ranked among the rated tracks, which were spread over the library's energy scale;
in simulations the agreement came out within 0.04 of ranking against the whole library.
"""

import csv

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Sequence, Tuple

import numpy as np
from scipy.optimize import nnls
from scipy.stats import spearmanr

from musicmatch.curator.energy import WEIGHTS, combine, rank01
from musicmatch.curator.library import CuratorLibrary
from musicmatch.domain.curation import TrackFeatures

RATING_COLUMNS = ("loudness_lufs", "loudness_range_lu", "bpm", "onset_density", "brightness_hz", "curve_fullness", "rating")
MIN_RATINGS = 12
WORTHWHILE_GAIN = 0.03  # smaller improvements are within the noise of a few dozen ratings
_PULL = 1.0  # how strongly the current weights hold against the ratings (0 = not at all)


@dataclass(frozen=True)
class Calibration:
    count: int
    agreement: float  # Spearman between the score and the ratings
    by_measurement: Dict[str, float]
    suggested: Dict[str, float]
    suggested_agreement: float  # on tracks left out of the fit
    surprises: List[int]  # library indices where score and ear differ the most, worst first

    @property
    def worth_changing(self) -> bool:
        return self.suggested_agreement >= self.agreement + WORTHWHILE_GAIN


def read_ratings(path: Path) -> Tuple[CuratorLibrary, Dict[int, float]]:
    """The rated tracks as a small library of their own, and the rating of each. Raises ValueError
    with the line of anything that is not a measurement or a rating from 1 to 5."""
    lines = list(csv.reader(path.read_text(encoding="utf-8-sig").splitlines()))
    if not lines or tuple(cell.strip() for cell in lines[0]) != RATING_COLUMNS:
        raise ValueError(f"The first line must be: {','.join(RATING_COLUMNS)}")
    tracks: List[TrackFeatures] = []
    rated: List[float] = []
    for number, row in enumerate(lines[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        try:
            lufs, loudness_range, bpm, density, brightness, fullness, rating = (
                float(cell) if cell.strip() else None for cell in row
            )
        except ValueError as exc:
            raise ValueError(f"Line {number}: expected {len(RATING_COLUMNS)} numbers.") from exc
        if rating is None or not 1 <= rating <= 5:
            raise ValueError(f"Line {number}: the rating must be from 1 to 5.")
        if bpm is not None and bpm <= 0:
            raise ValueError(f"Line {number}: the tempo must be above 0 BPM.")
        name = f"line {number:04d}"
        tracks.append(TrackFeatures(
            track_id=name, title=name, artist="", seconds=240.0, bpm=bpm, bpm_is_tag=False, bpm_confidence=1.0,
            camelot=None, lufs=lufs, loudness_range=loudness_range, density=density, brightness=brightness,
            fullness=fullness, start_lufs=lufs, end_lufs=lufs,
        ))
        rated.append(rating)
    return CuratorLibrary(tracks), dict(enumerate(rated))


def _correlation(a: np.ndarray, b: np.ndarray) -> float:
    if np.unique(a).size < 2 or np.unique(b).size < 2:
        return 0.0
    return float(spearmanr(a, b).statistic)


def _fit(ranks: np.ndarray, wanted: np.ndarray, current: np.ndarray) -> np.ndarray:
    """Non-negative weights adding up to 1: least squares, pulled towards the current ones."""
    pull = np.sqrt(_PULL)
    matrix = np.vstack([ranks - 0.5, pull * np.eye(current.size)])
    weights, _ = nnls(matrix, np.concatenate([wanted - 0.5, pull * current]))
    return weights / weights.sum() if weights.sum() > 0 else current


def calibrate(library: CuratorLibrary, ratings: Mapping[int, float]) -> Calibration:
    """`ratings`: library index -> rating. Raises ValueError with too few or all equal ratings."""
    indices: Sequence[int] = [i for i in sorted(ratings) if not np.isnan(library.energy.score[i])]
    if len(indices) < MIN_RATINGS:
        raise ValueError(f"{len(indices)} rated tracks are too few: rate at least {MIN_RATINGS}.")
    rated = np.array([float(ratings[i]) for i in indices])
    if np.unique(rated).size < 2:
        raise ValueError("Every track has the same rating: there is nothing to compare.")
    names = list(WEIGHTS)
    current = np.array([WEIGHTS[name] for name in names])
    ranks = np.column_stack([library.energy.ranks[name][indices] for name in names])
    score = library.energy.score[indices]
    filled = np.where(np.isnan(ranks), 0.5, ranks)
    wanted = rank01(rated)

    def combined(rows: np.ndarray, weights: np.ndarray) -> np.ndarray:
        return combine({name: rows[:, n] for n, name in enumerate(names)}, dict(zip(names, weights)))

    left_out = np.empty(len(indices))
    for n in range(len(indices)):
        others = np.arange(len(indices)) != n
        left_out[n] = combined(ranks[n:n + 1], _fit(filled[others], wanted[others], current))[0]
    order = np.argsort(-np.abs(rank01(score) - wanted), kind="stable")
    return Calibration(
        count=len(indices),
        agreement=_correlation(combined(ranks, current), rated),
        by_measurement={name: _correlation(filled[:, n], rated) for n, name in enumerate(names)},
        suggested={name: round(float(w), 3) for name, w in zip(names, _fit(filled, wanted, current))},
        suggested_agreement=_correlation(left_out, rated),
        surprises=[indices[int(n)] for n in order[:5]],
    )
