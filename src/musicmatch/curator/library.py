"""The user's library as the curator sees it: one array per fact, in a fixed order."""

from typing import Collection, Dict, Hashable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from musicmatch.curator.energy import EnergyTable, score_library
from musicmatch.curator.memory import Memory
from musicmatch.domain.curation import TrackFeatures
from musicmatch.domain.tempo import alternative_tempos, tempo_fit
from musicmatch.domain.text import fold_text

_UNKNOWN_NAMES = {"", "unknown", "unknown artist", "unknown title"}


def _groups(keys_per_track: Sequence[Sequence[Hashable]]) -> np.ndarray:
    """Numbers the tracks so that those sharing any key get the same number (union-find)."""
    parent = list(range(len(keys_per_track)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first: Dict[Hashable, int] = {}
    for index, keys in enumerate(keys_per_track):
        for key in keys:
            parent[find(index)] = find(first.setdefault(key, index))
    return np.array([find(i) for i in range(len(parent))], dtype=np.int64)


def camelot_number(code: Optional[str]) -> int:
    """'1A' -> 0, '1B' -> 1, ... '12B' -> 23; -1 when the key is unknown."""
    return (int(code[:-1]) - 1) * 2 + (code[-1] == "B") if code else -1


class CuratorLibrary:
    """Tracks sorted by ID, so the same library gives the same set whatever order it was read in."""

    def __init__(self, tracks: Sequence[TrackFeatures], memory: Optional[Mapping[str, Memory]] = None) -> None:
        self.tracks: List[TrackFeatures] = sorted(tracks, key=lambda t: t.track_id)
        memory = memory or {}
        self.memory: List[Memory] = [memory.get(t.track_id, Memory()) for t in self.tracks]
        self.index = {t.track_id: i for i, t in enumerate(self.tracks)}

        def column(name: str) -> np.ndarray:
            return np.array([getattr(t, name) for t in self.tracks], dtype=np.float64)  # None -> NaN

        self.energy: EnergyTable = score_library(
            loudness=column("lufs"), density=column("density"), tempo=column("bpm"), brightness=column("brightness"),
            loudness_range=column("loudness_range"), fullness=column("fullness"),
            start_loudness=column("start_lufs"), end_loudness=column("end_lufs"),
        )
        self.seconds = column("seconds")
        self.playable = np.ones(len(self.tracks), dtype=bool)
        self.keys = np.array([camelot_number(t.camelot) for t in self.tracks], dtype=np.int64)
        self.alternatives: List[Tuple[float, ...]] = [
            () if t.bpm is None or t.bpm_is_tag else alternative_tempos(t.bpm, t.bpm_confidence, t.density)
            for t in self.tracks
        ]
        # Copies of a recording: identical audio, or the same artist and title.
        self.recording = _groups([self._recording_keys(t) for t in self.tracks])
        artists: Dict[str, int] = {}
        self.artist = np.array([
            -1 if fold_text(t.artist) in _UNKNOWN_NAMES else artists.setdefault(fold_text(t.artist), len(artists))
            for t in self.tracks
        ], dtype=np.int64)

    @staticmethod
    def _recording_keys(track: TrackFeatures) -> List[Hashable]:
        keys: List[Hashable] = [("id", track.track_id)]
        if track.fingerprint_hash:
            keys.append(("audio", track.fingerprint_hash))
        artist, title = fold_text(track.artist), fold_text(track.title)
        if artist not in _UNKNOWN_NAMES and title not in _UNKNOWN_NAMES:
            keys.append(("name", artist, title))
        return keys

    def __len__(self) -> int:
        return len(self.tracks)

    def leave_out(self, track_ids: Collection[str]) -> None:
        """Tracks that cannot be played: they keep their place in the energy ranking, but no set uses them."""
        for track_id in track_ids:
            if track_id in self.index:
                self.playable[self.index[track_id]] = False

    def same_recording(self, first: int, second: int) -> None:
        """Treats two tracks as copies from now on (their fingerprints turned out to match)."""
        self.recording[self.recording == self.recording[second]] = self.recording[first]

    def tempo_fits(self, low: float, high: float) -> Tuple[np.ndarray, np.ndarray]:
        """(surely in the range, only perhaps), one flag per track."""
        fits = [tempo_fit(t.bpm, alternatives, low, high) for t, alternatives in zip(self.tracks, self.alternatives)]
        return np.array([f == "SURE" for f in fits], dtype=bool), np.array([f == "DOUBTFUL" for f in fits], dtype=bool)
