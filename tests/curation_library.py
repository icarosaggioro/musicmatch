"""Synthetic libraries for the curator's tests: feature data, no audio files (ADR 0023).

The numbers imitate a real collection: genres with their own tempo, loudness, density and length,
keys spread unevenly, tags on some tracks, octave errors in some measured tempos, some music
without a pulse or a clear key, and a few copies of the same recording.
"""

import hashlib
from typing import Dict, List, Optional

import numpy as np

from musicmatch.domain.curation import TrackFeatures

#        share  bpm       lufs        LRA      onsets/beat  brightness    minutes
GENRES = [
    (0.15, (72, 12), (-19, 3.0), (12, 3), (1.7, 0.4), (950, 200), (4.6, 1.2)),  # ballads, acoustic
    (0.15, (95, 9), (-11, 2.0), (6, 2), (2.6, 0.7), (1300, 250), (3.9, 0.7)),  # hip-hop, soul
    (0.25, (118, 14), (-10, 2.5), (6, 2), (2.1, 0.4), (1600, 300), (3.8, 0.8)),  # pop, rock
    (0.20, (126, 5), (-8, 1.5), (5, 2), (2.2, 0.4), (1700, 300), (5.8, 1.3)),  # house, techno
    (0.10, (172, 5), (-7, 1.5), (5, 2), (2.0, 0.3), (1900, 300), (4.8, 1.0)),  # drum'n'bass
    (0.15, (105, 25), (-16, 4.0), (9, 3), (2.0, 0.6), (1200, 300), (5.0, 2.0)),  # jazz, world
]


def track_id(number: int) -> str:
    return "trk_" + hashlib.sha256(str(number).encode()).hexdigest()


def synthetic_tracks(count: int, seed: int = 0) -> List[TrackFeatures]:
    rng = np.random.default_rng(seed)
    genres = rng.choice(len(GENRES), size=count, p=[g[0] for g in GENRES])
    key_weights = rng.dirichlet(np.full(24, 4.0))
    tracks: List[TrackFeatures] = []
    for n, genre in enumerate(genres):
        _, bpm, lufs, lra, per_beat, bright, minutes = GENRES[genre]
        real_bpm = float(np.clip(rng.normal(*bpm), 55, 198))
        density = max(0.3, rng.normal(*per_beat)) * real_bpm / 60.0
        tagged = rng.random() < 0.3
        read_bpm: Optional[float] = real_bpm
        if not tagged:
            if rng.random() < 0.04:
                read_bpm = None  # no pulse
            elif real_bpm >= 140 and rng.random() < 0.5:
                read_bpm = real_bpm / 2
            elif real_bpm <= 80 and rng.random() < 0.2:
                read_bpm = real_bpm * 2
        loud = float(np.clip(rng.normal(*lufs), -35, -4))
        code = int(rng.choice(24, p=key_weights))
        copy = n > 0 and rng.random() < 0.02  # the same audio under other tags
        original = tracks[int(rng.integers(n))] if copy else None
        tracks.append(TrackFeatures(
            track_id=track_id(n), title=f"Song {n}", artist=f"Artist {int(rng.integers(max(1, count // 12)))}",
            seconds=original.seconds if original else float(np.clip(rng.normal(*minutes), 0.6, 14)) * 60,
            bpm=None if read_bpm is None else round(read_bpm, 1), bpm_is_tag=bool(tagged),
            bpm_confidence=float(rng.uniform(0.35, 0.9)),
            camelot=None if rng.random() < 0.03 else f"{code // 2 + 1}{'AB'[code % 2]}",
            lufs=round(loud, 2), loudness_range=float(max(0.5, rng.normal(*lra))), density=round(density, 2),
            brightness=float(max(300, rng.normal(*bright))), fullness=float(np.clip(rng.normal(0.7, 0.1), 0.2, 1)),
            start_lufs=loud - abs(rng.normal(0, 4)), end_lufs=loud - abs(rng.normal(0, 3)),
            fingerprint_hash=original.fingerprint_hash if original else f"hash-{n}",
        ))
    return tracks


def plain_track(number: int, **facts) -> TrackFeatures:
    """A 4-minute track at 100 BPM in 8A; louder with a higher number, so energy follows the number."""
    values: Dict = dict(
        track_id=f"trk_{number:064x}", title=f"Track {number}", artist=f"Artist {number}", seconds=240.0, bpm=100.0,
        bpm_is_tag=True, bpm_confidence=0.8, camelot="8A", lufs=-30.0 + number / 10, loudness_range=6.0, density=3.3,
        brightness=1500.0, fullness=0.7, start_lufs=-30.0 + number / 10, end_lufs=-30.0 + number / 10,
        fingerprint_hash=f"hash-{number}",
    )
    values.update(facts)
    return TrackFeatures(**values)


def catalog_track(features: TrackFeatures, **facts):
    """The catalog entry of a synthetic track."""
    from musicmatch.domain.models import Track

    values: Dict = dict(
        id=features.track_id, title=features.title, artist=features.artist, album="Album", genre="Pop",
        duration_seconds=features.seconds, bitrate_kbps=320, bpm=features.bpm or 120.0,
        bpm_source="tag" if features.bpm_is_tag else "dsp" if features.bpm else "default",
        file_path=f"/music/{features.track_id}.mp3", file_mtime=1.0, file_size=1000,
    )
    values.update(facts)
    return Track(**values)
