"""Picks and orders the tracks of a set: a deterministic beam search (ADR 0024).

The set grows one track at a time. Of all the partial sets, the `beam` best by average cost
per minute survive each step, so the search looks well beyond the greedy choice at a bounded
price. Costs add up what the listener would notice, each on a scale where 1 is hard to accept:

    energy      (distance from the arc / tolerance) squared, at the middle of the track
    key         an incompatible neighbour
    artist      the same artist again within the last three tracks
    jump        a drop or leap between how one track ends and the next one starts
    tempo       a next track too far in tempo for the Mixer to align the beats (ADR 0025)
    memory      the play history: affinity lowers the cost, a recent hearing raises it
    doubt       a tempo that may be off by an octave (only when the sure ones are not enough)

Hard limits (tempo, energy tolerance, duration, repeats, share of compatible keys) are never
traded for cost. Ties go to the lowest track ID. Nothing is random: "variation N" adds a small
cost to every track, drawn from a generator seeded with N, which leads to other good sets.
"""

from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

from musicmatch.curator.library import CuratorLibrary
from musicmatch.domain.curation import (
    DURATION_TOLERANCE_MINUTES,
    MAX_ENERGY_TOLERANCE,
    MEAN_ENERGY_TOLERANCE,
    MIN_HARMONIC_SHARE,
    CurationRequest,
)

KEY_COST = 0.6
ARTIST_COSTS = (0.5, 0.2, 0.1)  # the previous track, the one before, and the one before that
JUMP_COST = 0.5
TEMPO_COST = 0.3  # mild: it decides between similar tracks, and the energy arc comes first
TEMPO_FREE, TEMPO_FAR = 0.04, 0.10  # changes nobody minds, and those the Mixer cannot follow (MAX_TEMPO_CHANGE)
JUMP_FREE = 0.15  # differences of energy between two tracks that nobody minds
AFFINITY_COST = 0.15
REST_COST = 0.25
DOUBT_COST = 0.5
DURATION_COST = 0.05  # for ending a whole tolerance away from the duration asked for
VARIATION_COST = 0.35

BEAM = 48
WIDE_BEAM = 240  # second attempt, for libraries where good sets are rare
_CHILDREN = 8  # partial sets that may grow from the same one, so the beam stays varied
_FINISHED = 200

MIN_TRACK_SECONDS = 60.0  # shorter ones are interludes and jingles
_EDGE = 1e-6


def longest_track_seconds(minutes: float) -> float:
    """A track may not fill more than a quarter of the set (6 to 15 min): an arc needs several tracks."""
    return 60.0 * min(15.0, max(6.0, minutes / 4.0))


@dataclass
class _Beam:
    """The partial sets of one step (one row each)."""

    tracks: np.ndarray  # (sets, steps) track indices
    seconds: np.ndarray
    cost: np.ndarray  # cost * seconds, summed
    clashes: np.ndarray  # incompatible adjacent keys
    used: np.ndarray  # (sets, pool) tracks whose recording is already in the set


def _compatible_keys() -> np.ndarray:
    """[a, b] -> compatible, for camelot_number() codes; the last row and column are the unknown key."""
    table = np.zeros((25, 25), dtype=bool)
    for a in range(24):
        for b in range(24):
            steps, same_letter = (a // 2 - b // 2) % 12, a % 2 == b % 2
            table[a, b] = steps in (0, 1, 11) if same_letter else steps == 0
    return table


_COMPATIBLE = _compatible_keys()


def find_set(request: CurationRequest, library: CuratorLibrary, allowed: np.ndarray, doubtful: Optional[np.ndarray] = None,
             beam: int = BEAM, aim_minutes: float = 0.0) -> Optional[List[int]]:
    """Indices of the best set found among the `allowed` tracks, in playing order, or None.
    `aim_minutes` plans for a set this much longer (or shorter) than asked, within the tolerance."""
    target = request.minutes * 60.0
    tolerance = DURATION_TOLERANCE_MINUTES * 60.0
    pool = np.nonzero(
        allowed
        & ~np.isnan(library.energy.score)
        & (library.seconds >= MIN_TRACK_SECONDS)
        & (library.seconds <= longest_track_seconds(request.minutes))
    )[0]
    if pool.size == 0:
        return None
    seconds, energy = library.seconds[pool], library.energy.score[pool]
    starts, ends = library.energy.start[pool], library.energy.end[pool]
    keys, artists, recordings = library.keys[pool], library.artist[pool], library.recording[pool]
    _, first_of_recording = np.unique(recordings, return_index=True)
    if seconds[first_of_recording].sum() < target - tolerance:
        return None  # everything together is too short

    own_cost = np.array([
        REST_COST * library.memory[i].rest - AFFINITY_COST * library.memory[i].affinity for i in pool
    ]) + AFFINITY_COST  # never negative: a track must not pay for the next one's faults
    if doubtful is not None:
        own_cost += DOUBT_COST * doubtful[pool]
    if request.variation:
        own_cost += np.random.default_rng(request.variation).uniform(0.0, VARIATION_COST, size=len(library))[pool]

    # Tempos as octaves, where half and double are the same place: beats align with every other beat too.
    octaves = np.log2(np.array([library.tracks[i].bpm or np.nan for i in pool], dtype=np.float64))

    arc = np.array(request.arc)
    knots = np.linspace(0.0, 1.0, arc.size) if arc.size else arc
    aim = target + aim_minutes * 60.0  # places the arc in time while the real duration is still unknown
    max_clashes = int((1.0 - MIN_HARMONIC_SHARE) * (target + tolerance) / float(np.median(seconds)) + _EDGE)

    state = _Beam(np.zeros((1, 0), dtype=np.int64), np.zeros(1), np.zeros(1), np.zeros(1, dtype=np.int64),
                  np.zeros((1, pool.size), dtype=bool))
    finished: List[Tuple[float, Tuple[int, ...]]] = []
    while state.tracks.shape[0]:
        elapsed = state.seconds[:, None] + seconds[None, :]
        possible = (elapsed <= target + tolerance) & ~state.used
        cost = np.broadcast_to(own_cost, elapsed.shape).copy()
        if arc.size:
            middle = (state.seconds[:, None] + seconds[None, :] / 2.0) / aim
            error = np.abs(energy[None, :] - np.interp(middle, knots, arc))
            possible &= error <= MAX_ENERGY_TOLERANCE - _EDGE
            cost += (error / MAX_ENERGY_TOLERANCE) ** 2
        clash = np.zeros(elapsed.shape, dtype=bool)
        steps = state.tracks.shape[1]
        if steps:
            last = state.tracks[:, -1]
            if request.harmonic:
                clash = ~_COMPATIBLE[keys[last]][:, keys]
                possible &= state.clashes[:, None] + clash <= max_clashes
                cost += KEY_COST * clash
            cost += JUMP_COST * np.maximum(0.0, np.abs(ends[last][:, None] - starts[None, :]) - JUMP_FREE)
            cost += TEMPO_COST * _tempo_distance(octaves[last][:, None] - octaves[None, :])
            for back, price in enumerate(ARTIST_COSTS[:steps], start=1):
                before = artists[state.tracks[:, -back]][:, None]
                cost += price * ((before == artists[None, :]) & (before >= 0))

        total = state.cost[:, None] + cost * seconds[None, :]
        average = np.where(possible, total / elapsed, np.inf)
        _collect_finished(state, average, elapsed, target, tolerance, finished)
        state = _grow(state, average, total, elapsed, clash, recordings, beam)

    finished.sort()
    for _, tracks in finished:
        chosen = pool[list(tracks)]
        if _keeps_its_promises(request, library, chosen):
            return [int(i) for i in chosen]
    return None


def _tempo_distance(octaves: np.ndarray) -> np.ndarray:
    """0 for tempos that go together, 1 for those that do not; in the middle when one is unknown."""
    apart = np.abs(octaves - np.round(octaves))
    free, far = np.log2(1 + TEMPO_FREE), np.log2(1 + TEMPO_FAR)
    return np.nan_to_num(np.clip((apart - free) / (far - free), 0.0, 1.0), nan=0.5)


def _collect_finished(state: _Beam, average: np.ndarray, elapsed: np.ndarray, target: float, tolerance: float,
                      finished: List[Tuple[float, Tuple[int, ...]]]) -> None:
    """Keeps the best sets that have reached their duration."""
    width = average.shape[1]
    done = np.where(elapsed.ravel() >= target - tolerance, average.ravel(), np.inf)
    done = done + DURATION_COST * np.abs(elapsed.ravel() - target) / tolerance
    for place in _best(done, _FINISHED // 4):
        row, column = divmod(int(place), width)
        finished.append((float(done[place]), (*map(int, state.tracks[row]), column)))
    if len(finished) > 2 * _FINISHED:
        finished.sort()
        del finished[_FINISHED:]


def _grow(state: _Beam, average: np.ndarray, total: np.ndarray, elapsed: np.ndarray, clash: np.ndarray,
          recordings: np.ndarray, beam: int) -> _Beam:
    """The best partial sets one track longer."""
    width = average.shape[1]
    first_step = state.tracks.shape[1] == 0  # a single, empty set: the beam starts as wide as it can
    rows: List[int] = []
    columns: List[int] = []
    children: dict = {}
    seen = set()
    for place in _best(average.ravel(), beam * _CHILDREN * 2):
        row, column = divmod(int(place), width)
        # Two sets that end on the same track at about the same time have the same future: keep the best.
        future = (column, round(float(elapsed[row, column]) / 30.0), int(state.clashes[row] + clash[row, column]))
        if future in seen or (children.get(row, 0) >= _CHILDREN and not first_step):
            continue
        seen.add(future)
        children[row] = children.get(row, 0) + 1
        rows.append(row)
        columns.append(column)
        if len(rows) == beam:
            break
    r, c = np.array(rows, dtype=np.int64), np.array(columns, dtype=np.int64)
    return _Beam(
        tracks=np.column_stack([state.tracks[r], c]),
        seconds=elapsed[r, c],
        cost=total[r, c],
        clashes=state.clashes[r] + clash[r, c],
        used=state.used[r] | (recordings[c][:, None] == recordings[None, :]),
    )


def _best(values: np.ndarray, count: int) -> np.ndarray:
    """Positions of the `count` lowest finite values, best first, ties by position."""
    known = np.nonzero(np.isfinite(values))[0]
    if known.size > count:
        limit = np.partition(values[known], count - 1)[count - 1]
        known = known[values[known] <= limit]
    return known[np.argsort(values[known], kind="stable")][:count]


def _keeps_its_promises(request: CurationRequest, library: CuratorLibrary, chosen: np.ndarray) -> bool:
    """The limits that depend on the whole set, measured on its real duration."""
    seconds = library.seconds[chosen]
    if request.arc:
        middles = (np.cumsum(seconds) - seconds / 2.0) / seconds.sum()
        wanted = np.array([request.energy_at(float(m)) for m in middles])
        errors = np.abs(library.energy.score[chosen] - wanted)
        if errors.max() > MAX_ENERGY_TOLERANCE or errors.mean() > MEAN_ENERGY_TOLERANCE:
            return False
    if request.harmonic and chosen.size > 1:
        keys = library.keys[chosen]
        if _COMPATIBLE[keys[:-1], keys[1:]].mean() < MIN_HARMONIC_SHARE - _EDGE:
            return False
    return True
