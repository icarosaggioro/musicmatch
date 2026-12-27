"""Mood Curator domain models (ADR 0023, ADR 0024): what was asked, what was picked and why."""

from dataclasses import dataclass
from typing import List, Literal, Optional, Tuple

from pydantic import BaseModel, Field

from musicmatch.domain.models import Track
from musicmatch.domain.tempo import TempoFit

# Success bar of the curator (ADR 0023; the energy tolerances were agreed with the owner).
DURATION_TOLERANCE_MINUTES = 2.0
MEAN_ENERGY_TOLERANCE = 0.10
MAX_ENERGY_TOLERANCE = 0.20
MIN_HARMONIC_SHARE = 0.90

DEFAULT_DURATION_MINUTES = 60.0
MIN_DURATION_MINUTES = 10.0
MAX_DURATION_MINUTES = 360.0


@dataclass(frozen=True, slots=True)
class TrackFeatures:
    """What the catalog and the acoustic analysis know about one track (no blobs)."""

    track_id: str
    title: str
    artist: str
    seconds: float
    bpm: Optional[float]  # the tag when there is one, else the measured tempo
    bpm_is_tag: bool
    bpm_confidence: float
    camelot: Optional[str]
    lufs: Optional[float]
    loudness_range: Optional[float]
    density: Optional[float]
    brightness: Optional[float]
    fullness: Optional[float]
    start_lufs: Optional[float]
    end_lufs: Optional[float]
    fingerprint_hash: Optional[str] = None


@dataclass(frozen=True)
class PlayedOnce:
    """One row of the play history."""

    days_ago: float
    seconds: float
    outcome: Optional[str]


class CurationRequest(BaseModel):
    """A parsed request. `arc` holds the energy levels the set goes through, evenly spaced in time:
    one level is a steady set, two a straight climb or descent, three a peak or a valley."""

    text: str = Field(..., description="The request as typed")
    arc: Tuple[float, ...] = Field(default=(), description="Energy levels (0..1); empty = any energy")
    min_bpm: Optional[float] = Field(default=None, gt=0)
    max_bpm: Optional[float] = Field(default=None, gt=0)
    minutes: float = Field(default=DEFAULT_DURATION_MINUTES, ge=MIN_DURATION_MINUTES, le=MAX_DURATION_MINUTES)
    harmonic: bool = Field(default=True, description="Keep adjacent keys compatible on the Camelot wheel")
    variation: int = Field(default=0, ge=0, description="0 = the best set; other numbers give other sets")

    @property
    def has_tempo(self) -> bool:
        return self.min_bpm is not None or self.max_bpm is not None

    @property
    def tempo_range(self) -> Tuple[float, float]:
        return (self.min_bpm or 0.0, self.max_bpm or float("inf"))

    def energy_at(self, progress: float) -> Optional[float]:
        """The energy asked for at a point of the set (0 = its start, 1 = its end)."""
        if not self.arc:
            return None
        place = min(1.0, max(0.0, progress)) * (len(self.arc) - 1)
        index = min(int(place), len(self.arc) - 2)
        if index < 0:
            return self.arc[0]
        return self.arc[index] + (self.arc[index + 1] - self.arc[index]) * (place - index)


class CuratedPick(BaseModel):
    """One track of the set and the facts behind the choice."""

    track: Track
    seconds: float = Field(gt=0, description="Decoded duration (tags can be wrong)")
    energy: float = Field(ge=0, le=1)
    target_energy: Optional[float] = Field(default=None, description="What the arc asked for at this point")
    bpm: Optional[float] = None
    tempo_fit: Optional[TempoFit] = Field(default=None, description="None when no tempo was asked for")
    alternative_bpm: List[float] = Field(default_factory=list, description="Tempos the reading may stand for")
    camelot: Optional[str] = None
    harmonic: Optional[bool] = Field(default=None, description="Compatible with the previous key; None for the first")
    affinity: float = Field(default=0.0, ge=-1, le=1, description="What the play history says: -1 avoided, 1 loved")
    days_since_heard: Optional[float] = Field(default=None, ge=0)
    energy_ranks: dict[str, float] = Field(default_factory=dict, description="Rank of each measurement in the library")


class SetReport(BaseModel):
    """The verdict of the independent checker on a set."""

    minutes: float
    tracks: int
    mean_energy_error: Optional[float] = None
    max_energy_error: Optional[float] = None
    harmonic_share: Optional[float] = Field(default=None, description="Share of adjacent pairs with compatible keys")
    doubtful_tempos: int = 0
    violations: List[str] = Field(default_factory=list, description="Broken promises; empty = the set is valid")

    @property
    def ok(self) -> bool:
        return not self.violations


class Loosening(BaseModel):
    """A constraint that stands in the way and what to ask for instead."""

    constraint: Literal["tempo", "energy", "duration", "key", "library"]
    message: str
    suggestion: Optional[str] = Field(default=None, description="Request text that works instead of the constraint")


class CurationResult(BaseModel):
    """A set, or the constraints to loosen when the library cannot satisfy the request."""

    request: CurationRequest
    picks: List[CuratedPick] = Field(default_factory=list)
    report: Optional[SetReport] = None
    loosen: List[Loosening] = Field(default_factory=list)
    candidates: int = Field(default=0, ge=0, description="Tracks that fit the tempo range and have every measurement")
    pending_analysis: int = Field(default=0, ge=0, description="Tracks left out because /analyze has not measured them")
    missing_files: int = Field(default=0, ge=0, description="Tracks left out because their files are not on disk")

    @property
    def tracks(self) -> List[Track]:
        return [pick.track for pick in self.picks]


class CuratedSet(BaseModel):
    """The last set built, as '/why' remembers it. Tracks that left the library are gone from it."""

    request: CurationRequest
    picks: List[CuratedPick]
    created_at: str


class MoodDefinition(BaseModel):
    """A word of the user's own vocabulary ('/define')."""

    word: str
    constraints: str
    updated_at: Optional[str] = None
