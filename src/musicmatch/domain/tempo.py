"""Which tempos a track may really have, and whether it fits a tempo range (ADR 0024).

A tempo detector can settle on the wrong metrical level: a 180 BPM track read as 90, or a 70 BPM
ballad read as 140 (ADR 0014). Its confidence does not give the error away, because the wrong
level is just as periodic. What does is how many notes fall on each supposed beat: music mostly
subdivides the beat in two, so clearly more onsets than that suggest a beat that is really
twice as fast, and hardly more than one suggests a beat that is really half as fast.

Measured on 234 synthetic songs (9 drum patterns, 62 to 190 BPM): the thresholds below flag 69 of
the 76 tempos read too slow and 28 of the 45 read too fast, and 24 of the 113 right ones. A false
alarm is cheap: a doubtful track is only the second choice for a tempo range.
"""

from typing import Literal, Optional, Tuple

from musicmatch.domain.models import DEFAULT_BPM

BUSY_ONSETS_PER_BEAT = 2.4  # at least this many: the real tempo may be double
SPARSE_ONSETS_PER_BEAT = 1.2  # at most this many: the real tempo may be half
LOW_CONFIDENCE = 0.2  # below this the reading may be off by an octave either way (as in ADR 0014)

TempoFit = Literal["SURE", "DOUBTFUL"]


def catalog_tempo_is_tag(bpm: float, bpm_source: Optional[str]) -> bool:
    """True when the catalog BPM comes from the file's tag. Tracks cataloged before the source was
    recorded hold a tag unless they have the placeholder value."""
    return bpm_source == "tag" or (bpm_source is None and bpm != DEFAULT_BPM)


def alternative_tempos(bpm: float, confidence: float, onset_density: Optional[float]) -> Tuple[float, ...]:
    """Other tempos a measured one may stand for; empty when there is no reason to doubt it."""
    if confidence < LOW_CONFIDENCE:
        return bpm / 2.0, bpm * 2.0
    if onset_density is None:
        return ()
    per_beat = onset_density * 60.0 / bpm
    if per_beat >= BUSY_ONSETS_PER_BEAT:
        return (bpm * 2.0,)
    if per_beat <= SPARSE_ONSETS_PER_BEAT:
        return (bpm / 2.0,)
    return ()


def tempo_fit(bpm: Optional[float], alternatives: Tuple[float, ...], low: float, high: float) -> Optional[TempoFit]:
    """How a track fits a tempo range: SURE, DOUBTFUL (the reading or one of its alternatives is in
    the range, but not all of them) or None. A track without a known tempo never fits."""
    if bpm is None:
        return None
    inside = [low <= tempo <= high for tempo in (bpm, *alternatives)]
    if all(inside):
        return "SURE"
    return "DOUBTFUL" if any(inside) else None
