"""From a request to a set, or to the constraint that stands in the way (ADR 0024)."""

from typing import List, Mapping, Optional, Sequence, Tuple

import numpy as np

from musicmatch.curator.library import CuratorLibrary
from musicmatch.curator.search import BEAM, MIN_TRACK_SECONDS, WIDE_BEAM, find_set, longest_track_seconds
from musicmatch.domain.curation import MIN_DURATION_MINUTES, CuratedPick, CurationRequest, Loosening
from musicmatch.domain.models import Track
from musicmatch.domain.music_keys import camelot_compatible
from musicmatch.domain.tempo import tempo_fit

_WIDER_TEMPO = (5.0, 10.0, 15.0, 20.0, 30.0, 40.0)  # BPM added at each end, in this order
_SHORTER = (0.75, 0.5, 0.25)
# (beam, minutes longer or shorter to aim at): from the usual case to the most stubborn library.
_ATTEMPTS = ((BEAM, 0.0), (WIDE_BEAM, 0.0), (WIDE_BEAM, -1.5), (WIDE_BEAM, 1.5))


def fitting_tracks(request: CurationRequest, library: CuratorLibrary) -> Tuple[np.ndarray, np.ndarray]:
    """Playable tracks (surely, only perhaps) in the tempo range; without a range all surely are."""
    if request.has_tempo:
        sure, perhaps = library.tempo_fits(*request.tempo_range)
        return sure & library.playable, perhaps & library.playable
    return library.playable.copy(), np.zeros(len(library), dtype=bool)


def plan_set(request: CurationRequest, library: CuratorLibrary, thorough: bool = True) -> Optional[List[int]]:
    """Indices of the set in playing order, or None. Tracks with a doubtful tempo are the last resort."""
    sure, perhaps = fitting_tracks(request, library)
    attempts = _ATTEMPTS if thorough else _ATTEMPTS[:1]
    for beam, aim in attempts:
        found = find_set(request, library, sure, beam=beam, aim_minutes=aim)
        if found:
            return found
    if perhaps.any():
        for beam, aim in attempts:
            found = find_set(request, library, sure | perhaps, doubtful=perhaps, beam=beam, aim_minutes=aim)
            if found:
                return found
    return None


def describe_picks(request: CurationRequest, library: CuratorLibrary, indices: Sequence[int],
                   tracks: Mapping[str, Track]) -> List[CuratedPick]:
    """The facts behind every pick of a set, for the checker, the screen and /why."""
    picks: List[CuratedPick] = []
    total = float(library.seconds[list(indices)].sum())
    elapsed, previous = 0.0, None
    for index in indices:
        features, memory = library.tracks[index], library.memory[index]
        alternatives = library.alternatives[index]
        picks.append(CuratedPick(
            track=tracks[features.track_id],
            seconds=features.seconds,
            energy=float(library.energy.score[index]),
            target_energy=request.energy_at((elapsed + features.seconds / 2.0) / total),
            bpm=features.bpm,
            tempo_fit=tempo_fit(features.bpm, alternatives, *request.tempo_range) if request.has_tempo else None,
            alternative_bpm=list(alternatives),
            camelot=features.camelot,
            harmonic=None if previous is None else camelot_compatible(previous.camelot, features.camelot),
            affinity=memory.affinity,
            days_since_heard=memory.days_since_heard,
            energy_ranks={name: round(float(ranks[index]), 3) for name, ranks in library.energy.ranks.items()
                          if not np.isnan(ranks[index])},
        ))
        elapsed += features.seconds
        previous = features
    return picks


def _works(request: CurationRequest, library: CuratorLibrary) -> bool:
    return plan_set(request, library, thorough=False) is not None


def _percent(level: float) -> str:
    return f"{level * 100:.0f}"


def _tempo_text(low: Optional[float], high: Optional[float]) -> str:
    if low is None:
        return f"under {high:g} bpm"
    return f"over {low:g} bpm" if high is None else f"{low:g}-{high:g} bpm"


def _arc_text(arc: Tuple[float, ...]) -> str:
    return ", then ".join(f"energy {_percent(level)}" for level in arc)


def _loosen_tempo(request: CurationRequest, library: CuratorLibrary) -> Optional[Loosening]:
    if not request.has_tempo:
        return None
    low, high = request.min_bpm, request.max_bpm
    asked = _tempo_text(low, high)
    for margin in _WIDER_TEMPO:
        wider = (None if low is None else max(20.0, low - margin), None if high is None else high + margin)
        if _works(request.model_copy(update={"min_bpm": wider[0], "max_bpm": wider[1]}), library):
            return Loosening(constraint="tempo", message=f"O andamento ({asked}) deixa poucas faixas.", suggestion=_tempo_text(*wider))
    if _works(request.model_copy(update={"min_bpm": None, "max_bpm": None}), library):
        return Loosening(constraint="tempo", message=f"O andamento ({asked}) deixa poucas faixas: o set só sai sem esse limite.")
    return None


def _loosen_energy(request: CurationRequest, library: CuratorLibrary) -> Optional[Loosening]:
    if not request.arc or not _works(request.model_copy(update={"arc": ()}), library):
        return None
    sure, perhaps = fitting_tracks(request, library)
    energy = library.energy.score[(sure | perhaps) & ~np.isnan(library.energy.score)]
    low, high = float(energy.min()), float(energy.max())
    message = f"As faixas que servem têm energia de {_percent(low)} a {_percent(high)}; o arco pedido é {_arc_text(request.arc)}."
    for trim in (0, 1, 2, 5, 10, 15, 20, 30):  # bring the arc towards where the tracks are
        bottom, top = np.percentile(energy, [trim, 100 - trim])
        nearer = tuple(round(float(np.clip(level, bottom, top)), 2) for level in request.arc)
        if nearer != request.arc and _works(request.model_copy(update={"arc": nearer}), library):
            return Loosening(constraint="energy", message=message, suggestion=_arc_text(nearer))
    return Loosening(constraint="energy", message=message)


def _loosen_key(request: CurationRequest, library: CuratorLibrary) -> Optional[Loosening]:
    if request.harmonic and _works(request.model_copy(update={"harmonic": False}), library):
        return Loosening(constraint="key", message="As faixas que servem não combinam em tonalidade umas com as outras.",
                         suggestion="any key")
    return None


def _loosen_duration(request: CurationRequest, library: CuratorLibrary) -> Optional[Loosening]:
    for share in _SHORTER:
        minutes = float(5 * round(request.minutes * share / 5))
        if MIN_DURATION_MINUTES <= minutes < request.minutes and _works(request.model_copy(update={"minutes": minutes}), library):
            return Loosening(constraint="duration", message=f"Não há faixas suficientes para {request.minutes:g} min.",
                             suggestion=f"{minutes:g} min")
    return None


def _summary(request: CurationRequest, library: CuratorLibrary) -> Loosening:
    """No single change is enough: says how much music there is to work with."""
    sure, perhaps = fitting_tracks(request, library)
    longest = longest_track_seconds(request.minutes)
    usable = ((sure | perhaps) & ~np.isnan(library.energy.score)
              & (library.seconds >= MIN_TRACK_SECONDS) & (library.seconds <= longest))
    _, first = np.unique(library.recording[usable], return_index=True)
    minutes = float(library.seconds[usable][first].sum()) / 60.0
    return Loosening(constraint="library", message=(
        f"Nenhuma mudança sozinha resolve. Só {first.size} faixa(s) analisada(s) servem para este pedido, "
        f"{minutes:.0f} min ao todo (faixas de 1 a {longest / 60:g} min)."
    ))


def find_loosenings(request: CurationRequest, library: CuratorLibrary) -> List[Loosening]:
    """Tries each constraint on its own and reports those whose loosening gives a set."""
    attempts = (_loosen_tempo, _loosen_energy, _loosen_key, _loosen_duration)
    found = [loosening for loosening in (attempt(request, library) for attempt in attempts) if loosening is not None]
    return found or [_summary(request, library)]
