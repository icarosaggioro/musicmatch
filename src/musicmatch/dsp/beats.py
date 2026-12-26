"""Beat grid: where the beats of a passage are, not just how fast they come (ADR 0025).

The Mixer needs the beats of two passages only (the end of one track and the start of the next),
found while music plays, so this works on a minute of audio and not on whole files.

1. Onset strength in three bands (bass, middle, treble), each on its own scale, so that the
   hi-hats between the beats cannot outshout the drums on them. 5.8 ms per frame.
2. Beat period from the autocorrelation, close to the tempo the catalog expects when it has one.
3. Beats by dynamic programming (Ellis 2007): the sequence that collects the most onset strength
   while its steps stay close to the period. It follows a drummer who speeds up and slows down.
4. Precision: each beat is moved to the line through its neighbours. Timing errors of single
   beats cancel out, and a real drift of the tempo remains.
5. Bar starts: the beat of four on which the harmony changes and the bass enters most.

A grid is only returned when the onsets really are on it. Rubato, ambient music and speech give
None, and the Mixer crossfades without beats. The grid may be at half or double the tempo a
listener would count; its beats are still beats, and the Mixer folds tempos by octaves.
"""

from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.ndimage import maximum_filter1d, uniform_filter1d
from scipy.signal import find_peaks, get_window

from musicmatch.dsp.fingerprint import FINGERPRINT_SAMPLE_RATE, to_fingerprint_rate

_RATE = FINGERPRINT_SAMPLE_RATE
_FRAME = 512
_HOP = 64
_FPS = _RATE / _HOP
# An attack shows as soon as it enters the end of the analysis window, this long before its time.
# Measured on 90 synthetic songs with known beats (median; every song was within 4 ms of it).
_ONSET_LEAD_SECONDS = 0.0104
_BANDS_HZ = ((30.0, 200.0, 1.5), (200.0, 2000.0, 1.0), (2000.0, 5500.0, 0.5))  # from, to, weight

_MIN_SECONDS = 10.0
_MIN_BPM, _MAX_BPM = 55.0, 200.0
_PRIOR_BPM, _PRIOR_OCTAVES = 120.0, 0.9
_EXPECTED_OCTAVES = 0.06  # how far the tempo of a passage may be from the catalog's (about 4%)
_TIGHTNESS = 400.0  # how much the steps between beats resist leaving the period
_SMOOTH_BEATS = 3  # neighbours at each side that define the line of a beat: more cannot follow a live drummer
# What tells a pulse from a coincidence. Measured: 131 synthetic songs (drifting drummers included) had
# at least 0.87 of their onsets on the grid and a jitter of at most 0.009; random notes and free-tempo
# piano had at most 0.81 or a jitter of 0.02 and more; grids at a wrong 3:2 tempo had 0.37 at most.
_MIN_ON_GRID = 0.70  # share of the clear onsets on the beats, their halves or their quarters
_ON_GRID_SECONDS = 0.020
_MIN_ON_BEAT = 0.45  # for triplets and swing: share on the beats themselves
_MAX_JITTER = 0.015  # typical distance of the raw beats from their lines, in beats


@dataclass(frozen=True)
class BeatGrid:
    """Beats of a passage. Times are seconds from its start."""

    times: np.ndarray
    bar: Optional[int]  # index (0-3) of the first beat that starts a bar; None when nothing suggests one

    @property
    def period(self) -> float:
        return float(np.median(np.diff(self.times)))

    @property
    def bpm(self) -> float:
        return 60.0 / self.period


def _spectrogram(x: np.ndarray) -> np.ndarray:
    padded = np.concatenate([np.zeros(_FRAME // 2, dtype=np.float32), x, np.zeros(_FRAME // 2, dtype=np.float32)])
    frames = np.lib.stride_tricks.sliding_window_view(padded, _FRAME)[::_HOP]
    return np.abs(np.fft.rfft(frames * get_window("hann", _FRAME).astype(np.float32), axis=1)).astype(np.float32)


def _onset_strength(spectrum: np.ndarray) -> np.ndarray:
    freqs = np.fft.rfftfreq(_FRAME, 1.0 / _RATE)
    level = float(np.sqrt(np.mean(spectrum * spectrum))) or 1.0
    logs = np.log1p(10.0 * spectrum / level)
    total = np.zeros(spectrum.shape[0])
    for low, high, weight in _BANDS_HZ:
        band = logs[:, (freqs >= low) & (freqs < high)]
        rise = np.concatenate([[0.0], np.maximum(0.0, np.diff(band, axis=0)).mean(axis=1)])
        rise = np.maximum(0.0, rise - uniform_filter1d(rise, size=int(_FPS), mode="nearest"))
        spread = float(rise.std())
        if spread > 1e-9:
            total += weight * rise / spread
    return total


def _find_period(envelope: np.ndarray, expected_bpm: Optional[float]) -> Optional[float]:
    """Beat period in frames."""
    centred = envelope - envelope.mean()
    size = 1 << int(np.ceil(np.log2(centred.size * 2)))
    spectrum = np.fft.rfft(centred, size)
    acf = np.fft.irfft(spectrum * np.conj(spectrum), size)[: centred.size]
    if acf[0] <= 0:
        return None
    acf = acf / (centred.size - np.arange(centred.size)) / (acf[0] / centred.size)
    lags = np.arange(60.0 * _FPS / _MAX_BPM, 60.0 * _FPS / _MIN_BPM, 0.25)
    at = lambda lag: np.interp(lag, np.arange(acf.size), acf)  # noqa: E731
    strength = np.maximum(0.0, at(lags) + 0.5 * at(2 * lags) + 0.25 * at(4 * lags))
    octaves = np.log2(60.0 * _FPS / lags / _PRIOR_BPM)
    usual = strength * np.exp(-0.5 * (octaves / _PRIOR_OCTAVES) ** 2)
    best = float(lags[int(np.argmax(usual))])
    if expected_bpm:
        near = strength * np.exp(-0.5 * (np.log2(60.0 * _FPS / lags / expected_bpm) / _EXPECTED_OCTAVES) ** 2)
        if near.max() >= 0.5 * strength.max():  # the passage does have the expected pulse
            best = float(lags[int(np.argmax(near))])
    return best


def _track(envelope: np.ndarray, period: float) -> np.ndarray:
    """Frames of the best sequence of beats."""
    lags = np.arange(int(round(period * 0.7)), int(round(period * 1.4)) + 1)
    penalty = -_TIGHTNESS * np.log(lags / period) ** 2
    strength = envelope / (envelope.std() or 1.0)
    score = strength.copy()
    previous = np.full(envelope.size, -1)
    for t in range(int(lags[0]), envelope.size):
        usable = lags[: np.searchsorted(lags, t, side="right")]
        options = score[t - usable] + penalty[: usable.size]
        best = int(np.argmax(options))
        if options[best] > 0:
            score[t] += options[best]
            previous[t] = t - usable[best]
    last = envelope.size - int(lags[-1])
    beat = last + int(np.argmax(score[last:]))
    beats = []
    while beat >= 0:
        beats.append(beat)
        beat = int(previous[beat])
    return np.array(beats[::-1])


def _refine(envelope: np.ndarray, beats: np.ndarray) -> np.ndarray:
    """Sub-frame position of the onset at each beat (a parabola through the peak near it)."""
    refined = beats.astype(np.float64)
    for n, beat in enumerate(beats):
        low, high = max(1, beat - 3), min(envelope.size - 1, beat + 4)
        peak = low + int(np.argmax(envelope[low:high]))
        a, b, c = envelope[peak - 1], envelope[peak], envelope[peak + 1] if peak + 1 < envelope.size else 0.0
        bend = a - 2 * b + c
        refined[n] = peak + (0.5 * (a - c) / bend if bend < 0 else 0.0)
    return refined


def _smooth(times: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Each beat on the weighted straight line through its neighbours; strays count less (two passes)."""
    numbers = np.arange(times.size, dtype=np.float64)
    smooth = times
    for _ in range(2):
        trust = weights / (1.0 + (np.abs(times - smooth) / 0.01) ** 2) + 1e-6
        result = np.empty_like(times)
        for n in range(times.size):
            near = slice(max(0, n - _SMOOTH_BEATS), n + _SMOOTH_BEATS + 1)
            w, k, t = trust[near], numbers[near] - n, times[near]
            mean_k, mean_t = (w @ k) / w.sum(), (w @ t) / w.sum()
            spread = w @ (k - mean_k) ** 2
            slope = (w @ ((k - mean_k) * (t - mean_t))) / spread if spread > 0 else 0.0
            result[n] = mean_t - slope * mean_k
        smooth = result
    return smooth


def _onsets_follow(envelope: np.ndarray, times: np.ndarray) -> bool:
    """True when the clear onsets of the passage really fall on the grid."""
    peaks, _ = find_peaks(envelope, height=float(envelope.mean() + envelope.std()), distance=4)
    moments = peaks / _FPS
    inside = (moments > times[0]) & (moments < times[-1])
    if inside.sum() < times.size // 2:
        return False
    strength = envelope[peaks[inside]]
    phase = np.interp(moments[inside], times, np.arange(times.size)) % 1.0
    period = float(np.median(np.diff(times)))

    def share(parts: int) -> float:
        away = np.abs(phase * parts - np.round(phase * parts)) / parts * period
        return float(strength[away < _ON_GRID_SECONDS].sum() / strength.sum())

    return share(4) >= _MIN_ON_GRID or (share(3) >= _MIN_ON_GRID and share(1) >= _MIN_ON_BEAT)


def _find_bar(spectrum: np.ndarray, times: np.ndarray) -> Optional[int]:
    """Which beat of every four starts the bar: where the harmony changes and the bass enters."""
    frames = np.clip((times * _FPS).round().astype(int), 0, spectrum.shape[0])
    freqs = np.fft.rfftfreq(_FRAME, 1.0 / _RATE)
    middle = (freqs >= 100.0) & (freqs < 2000.0)
    # The inside of each beat: its edges already hold some of the neighbours' sound.
    inner = [(a + (b - a) // 5, b - (b - a) // 5) for a, b in zip(frames, frames[1:])]
    segments = [spectrum[a:b][:, middle].mean(axis=0) for a, b in inner if b > a]
    if len(segments) < 16:
        return None
    shapes = np.array([s / (np.linalg.norm(s) or 1.0) for s in segments])
    change = np.concatenate([[0.0], 1.0 - np.sum(shapes[1:] * shapes[:-1], axis=1)])
    totals = np.array([change[phase or 4::4].mean() for phase in range(4)])  # nothing comes before beat 0
    order = np.argsort(-totals)
    return int(order[0]) if totals[order[0]] > 1.15 * totals[order[1]] else None


def find_beats(samples: np.ndarray, sample_rate: int, expected_bpm: Optional[float] = None) -> Optional[BeatGrid]:
    """The beats of a mono passage, or None when it has no steady, audible pulse."""
    if samples.size < _MIN_SECONDS * sample_rate:
        return None
    x = to_fingerprint_rate(np.asarray(samples, dtype=np.float32).reshape(-1), sample_rate)
    if float(np.sqrt(np.mean(x * x))) < 1e-4:
        return None
    spectrum = _spectrogram(x)
    envelope = _onset_strength(spectrum)
    period = _find_period(envelope, expected_bpm) if np.any(envelope > 0) else None
    if period is None:
        return None
    beats = _track(envelope, period)
    if beats.size < 12:
        return None
    raw = _refine(envelope, beats)
    peaks = maximum_filter1d(envelope, 5)
    smooth = _smooth(raw / _FPS, peaks[beats])
    jitter = float(np.median(np.abs(raw / _FPS - smooth)) / (period / _FPS))
    if jitter > _MAX_JITTER or not _onsets_follow(envelope, smooth):
        return None
    times = smooth + _ONSET_LEAD_SECONDS
    return BeatGrid(times=times, bar=_find_bar(spectrum, times))
