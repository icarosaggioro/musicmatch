"""Synthetic songs for the Mixer's tests, with beats that can be measured in the final mix (ADR 0025).

Every beat carries a marker: a very short, very quiet tone far above the 5.5 kHz that the beat
finder looks at. It cannot help the Mixer find the beats, but a band-pass filter finds it again in
the recorded output, sample by sample, even under two songs playing at once.
"""

from functools import lru_cache
from typing import Dict, List, Sequence, Tuple

import numpy as np
from scipy.signal import butter, find_peaks, sosfiltfilt

from audio_synth import SR, _midi_to_hz, _note

MARKER_A, MARKER_B = 14000.0, 17500.0
_MARKER_SECONDS = 0.004
_MARKER_LEVEL = 0.02  # -34 dBFS

EIGHTHS = [n / 2 for n in range(8)]
#            kick (beats)    snare     hi-hat
PATTERNS: Dict[str, Tuple[Sequence[float], Sequence[float], Sequence[float]]] = {
    "rock": ([0, 2], [1, 3], EIGHTHS),
    "house": ([0, 1, 2, 3], [1, 3], [0.5, 1.5, 2.5, 3.5]),
    "funk": ([0, 0.75, 2.5], [1, 3], [n / 4 for n in range(16)]),
    "ballad": ([0, 2], [1, 3], [0, 1, 2, 3]),
    "breaks": ([0, 2.5], [1, 3], EIGHTHS),
}


def beat_times(bpm: float, seconds: float, lead_in: float = 0.0, wander: float = 0.0, seed: int = 0) -> np.ndarray:
    """Beat positions in seconds. `wander` is how much a live drummer drifts (relative tempo change per beat)."""
    rng = np.random.default_rng(seed + 500)
    count = int((seconds - lead_in) * bpm / 60.0) + 1
    tempo = 1.0 + np.clip(np.cumsum(rng.normal(0.0, wander, count)), -0.03, 0.03) if wander else np.ones(count)
    times = lead_in + np.concatenate([[0.0], np.cumsum(60.0 / bpm / tempo)])
    return times[times < seconds - 0.05]


@lru_cache(maxsize=64)
def song(bpm: float, seconds: float = 70.0, pattern: str = "rock", seed: int = 0, tonic: int = 0, marker: float = MARKER_A,
         lead_in: float = 0.0, fade_out: float = 0.0, tail_silence: float = 0.0, wander: float = 0.0,
         peak: float = 0.8) -> Tuple[np.ndarray, np.ndarray]:
    """(mono samples, beat positions in seconds), shared between tests: never change them in place. The first
    beat after `lead_in` starts a bar."""
    kick, snare, hat = PATTERNS[pattern]
    rng = np.random.default_rng(seed)
    beats = beat_times(bpm, seconds, lead_in, wander, seed)
    out = np.zeros(int(seconds * SR) + 3 * SR)
    grid = np.append(beats, beats[-1] + np.diff(beats[-2:]))

    def add(sound: np.ndarray, at_beat: float, gain: float) -> None:
        start = int(round(float(np.interp(at_beat, np.arange(grid.size), grid)) * SR))
        out[start:start + sound.size] += gain * sound

    t = np.arange(int(0.15 * SR)) / SR
    drum = np.sin(2 * np.pi * (50 + 80 * np.exp(-t * 30)) * t) * np.exp(-t * 18)
    for first in range(0, beats.size, 4):
        root = tonic + (0, 5, 7, 0)[first // 4 % 4]
        chord = [add_pc for add_pc in (0, 4, 7)]
        beat = 60.0 / bpm
        here = beats.size - first
        for pc in chord:
            add(_note(_midi_to_hz(60 + (root + pc) % 12), min(4, here) * beat, SR, decay=0.6), first, 0.1)
        for at in [k for k in kick if k < here]:
            add(drum, first + at, 0.6)
            add(_note(_midi_to_hz(36 + root % 12), beat * 0.8, SR, 4, 4.0), first + at, 0.2)
        for at in [s for s in snare if s < here]:
            add(rng.standard_normal(int(0.12 * SR)) * np.exp(-np.arange(int(0.12 * SR)) / SR * 30), first + at, 0.22)
        for at in [h for h in hat if h < here]:
            click = np.diff(rng.standard_normal(int(0.03 * SR)), prepend=0.0)
            add(click * np.exp(-np.arange(click.size) / SR * 150), first + at, 0.08)
        for half in range(min(8, 2 * here)):
            if rng.random() < 0.6:
                add(_note(_midi_to_hz(72 + (root + (0, 4, 7, 9)[int(rng.integers(4))]) % 12), beat * 0.45, SR, 5, 5.0), first + half / 2, 0.1)
    out = _below(out[: int(seconds * SR)], 12000.0)  # the markers' band is theirs alone
    if fade_out:
        n = int(fade_out * SR)
        out[-n:] *= np.linspace(1.0, 0.0, n) ** 2
    out *= peak * (1 - _MARKER_LEVEL) / np.abs(out).max()
    tone = np.arange(int(_MARKER_SECONDS * SR)) / SR
    tone = np.hanning(tone.size) * np.sin(2 * np.pi * marker * tone) * _MARKER_LEVEL
    for beat_at in beats:
        start = int(round(beat_at * SR))
        part = out[start:start + tone.size]
        part += tone[: part.size]
    out = np.concatenate([out, np.zeros(int(tail_silence * SR))])
    out.setflags(write=False)
    return out, beats


def _below(x: np.ndarray, hz: float) -> np.ndarray:
    return sosfiltfilt(butter(8, hz, output="sos", fs=SR), x)


def _marker_level(audio: np.ndarray, marker: float) -> np.ndarray:
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    band = sosfiltfilt(butter(4, [marker - 900, marker + 900], btype="band", output="sos", fs=SR), mono)
    return sosfiltfilt(butter(2, 500, output="sos", fs=SR), np.abs(band))


def find_markers(audio: np.ndarray, marker: float, threshold: float = 0.15) -> np.ndarray:
    """Positions (seconds) of a song's beats in recorded audio, however the Mixer moved them."""
    peaks, _ = find_peaks(_marker_level(audio, marker), height=threshold * _MARKER_LEVEL * 0.5, distance=int(0.15 * SR))
    return peaks / SR - _MARKER_SECONDS / 2


def beat_offsets(audio: np.ndarray, threshold: float = 0.15) -> np.ndarray:
    """For every beat while both songs can be heard (their markers are above `threshold` of their full level):
    how far the beat of one song is from the nearest of the other, in seconds."""
    levels = [_marker_level(audio, marker) for marker in (MARKER_A, MARKER_B)]
    full = threshold * _MARKER_LEVEL * 0.5
    found = [find_peaks(level, height=full, distance=int(0.15 * SR))[0] for level in levels]
    first, second = found
    if not first.size or not second.size:
        return np.zeros(0)
    start, end = max(first[0], second[0]) - int(0.03 * SR), min(first[-1], second[-1]) + int(0.03 * SR)
    inside = [peaks[(peaks >= start) & (peaks <= end)] for peaks in found]
    few, many = sorted(inside, key=len)  # a song at half the tempo has a beat on every other one of the other's
    if not few.size:
        return np.zeros(0)
    return np.array([many[np.abs(many - beat).argmin()] - beat for beat in few]) / SR


def nearest_distances(a: np.ndarray, b: Sequence[float]) -> List[float]:
    """Distance from each position in `b` to the nearest in `a` (signed, seconds)."""
    return [float(a[np.abs(a - t).argmin()] - t) for t in b]
