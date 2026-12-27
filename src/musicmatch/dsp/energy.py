"""Measurements behind the curator's energy score that loudness and tempo do not cover (ADR 0024).

- Rhythmic density: onsets per second. A ballad and a drum'n'bass track may read the same tempo
  (a known half-tempo error, ADR 0014); their density differs by a factor of two.
- Spectral brightness: the centroid of the spectrum, weighted by level. It is measured on the
  11025 Hz excerpt the other metrics use, so it ignores everything above 5.5 kHz: the treble low
  bitrate encoders cut, which would make a copy of a track look darker than its original.
- Curve fullness: how close the loudness curve stays to its own loud parts. 1 = a wall of sound
  from start to end; low = mostly quiet with a few loud moments.

All three are independent of the playback level of the file (that is what loudness is for).
"""

from typing import Optional, Sequence

import numpy as np
from scipy.signal import find_peaks, get_window

from musicmatch.dsp.fingerprint import FINGERPRINT_SAMPLE_RATE, to_fingerprint_rate
from musicmatch.dsp.tempo import ENVELOPE_RATE, is_impulsive, onset_envelope

_MIN_SECONDS = 8.0
_MIN_ONSET_GAP_SECONDS = 0.045  # faster than 1/32 notes at 160 BPM: one onset, not two
_ONSET_DEVIATIONS = 0.5  # an onset rises this many standard deviations above the mean flux
_FRAME = 1024
_SILENCE_RMS = 1e-4  # -80 dBFS
_REFERENCE_RMS = 0.05  # the onset envelope compresses levels: every track is measured at this one


def estimate_onset_density(samples: np.ndarray, sample_rate: int) -> Optional[float]:
    """Onsets per second; 0.0 for music without attacks (pads, drones), None when too short or silent."""
    if samples.size < _MIN_SECONDS * sample_rate:
        return None
    x = to_fingerprint_rate(np.asarray(samples, dtype=np.float32).reshape(-1), sample_rate)
    rms = float(np.sqrt(np.mean(x * x)))
    if rms < _SILENCE_RMS:
        return None
    env = onset_envelope(x * np.float32(_REFERENCE_RMS / rms), FINGERPRINT_SAMPLE_RATE)
    if env.size == 0 or not np.any(env > 0):
        return None
    if not is_impulsive(env):
        return 0.0  # the ripple of a steady sound has peaks too, but nobody hears them as notes
    peaks, _ = find_peaks(
        env,
        height=float(env.mean() + _ONSET_DEVIATIONS * env.std()),
        distance=max(1, round(_MIN_ONSET_GAP_SECONDS * ENVELOPE_RATE)),
    )
    return round(peaks.size * ENVELOPE_RATE / env.size, 2)


def estimate_brightness(samples: np.ndarray, sample_rate: int) -> Optional[float]:
    """Spectral centroid in Hz (0 to 5512), weighted by level; None when silent or too short."""
    x = to_fingerprint_rate(np.asarray(samples, dtype=np.float32).reshape(-1), sample_rate)
    count = x.size // _FRAME
    if count == 0 or float(np.sqrt(np.mean(x * x))) < _SILENCE_RMS:
        return None
    window = get_window("hann", _FRAME).astype(np.float32)
    magnitude = np.abs(np.fft.rfft(x[: count * _FRAME].reshape(count, _FRAME) * window, axis=1)).sum(axis=0)
    magnitude[0] = 0.0  # a DC offset is not sound
    total = float(magnitude.sum())
    if total <= 0:
        return None
    freqs = np.fft.rfftfreq(_FRAME, 1.0 / FINGERPRINT_SAMPLE_RATE)
    return round(float(freqs @ magnitude) / total, 1)


def curve_fullness(rms: Sequence[float]) -> Optional[float]:
    """Mean of the loudness curve over its 95th percentile (0..1); None when silent."""
    values = np.asarray(rms, dtype=np.float64)
    if values.size == 0:
        return None
    loud = float(np.percentile(values, 95.0))
    if loud <= 0:
        return None
    return round(float(np.clip(values.mean() / loud, 0.0, 1.0)), 3)
