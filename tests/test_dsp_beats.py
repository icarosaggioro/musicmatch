"""The beat grid against songs whose beats are known (ADR 0025)."""

import numpy as np
import pytest

from audio_synth import SR, _midi_to_hz, _note, silence
from mix_synth import PATTERNS, find_markers, nearest_distances, song
from musicmatch.dsp.beats import find_beats


def errors_ms(grid, beats):
    """Distance of each grid beat from the nearest real one (the passage's ragged ends left out)."""
    return np.abs(nearest_distances(beats, grid.times[2:-2])) * 1000


def test_the_ruler_is_accurate():
    """The markers that measure the mixes are found within a fraction of a millisecond, under a full song."""
    samples, beats = song(100, 20, "funk", seed=1)
    assert np.abs(nearest_distances(find_markers(samples, 14000.0), beats)).max() < 0.0003
    assert find_markers(samples, 17500.0).size == 0  # and one song's markers are not taken for the other's


@pytest.mark.parametrize("pattern", list(PATTERNS))
@pytest.mark.parametrize("bpm,wander", [(72, 0.0), (104.3, 0.004)])
def test_beats_and_bars_of_steady_and_drifting_songs(pattern, bpm, wander):
    samples, beats = song(bpm, 30, pattern, seed=int(bpm), wander=wander, tonic=3)
    grid = find_beats(samples, SR, expected_bpm=bpm)
    assert grid.bpm == pytest.approx(bpm, rel=0.02)
    errors = errors_ms(grid, beats)
    assert np.median(errors) < 5 and errors.max() < 20
    first_bar = grid.times[grid.bar]
    assert np.abs(beats[::4] - first_bar).min() < 0.02  # the bar starts where the harmony changes


def test_beats_are_found_without_a_hint_and_with_a_wrong_one():
    samples, beats = song(110, 30, "rock", seed=2)
    for hint in (None, 87.0):
        grid = find_beats(samples, SR, expected_bpm=hint)
        assert grid.bpm == pytest.approx(110, rel=0.01) and errors_ms(grid, beats).max() < 20


def test_a_hint_at_half_tempo_gives_every_other_beat():
    samples, beats = song(150, 30, "house", seed=3)
    grid = find_beats(samples, SR, expected_bpm=75.0)
    assert grid.bpm == pytest.approx(75, rel=0.01) and errors_ms(grid, beats).max() < 20


def test_the_level_of_the_recording_does_not_matter():
    samples, _ = song(100, 30, "rock", seed=4)
    loud, quiet = find_beats(samples, SR), find_beats(samples * 0.02, SR)
    assert np.allclose(loud.times, quiet.times, atol=0.001)


def free_tempo(seed):
    """Piano notes without a pulse."""
    rng = np.random.default_rng(seed)
    out, at = np.zeros(SR * 32), 0.0
    while at < 29:
        note = _note(_midi_to_hz(55 + int(rng.integers(16))), 1.5, SR) * 0.3
        start = int(at * SR)
        out[start:start + note.size] += note
        at += 0.6 * rng.choice([0.5, 1, 1, 2]) * rng.uniform(0.85, 1.15) if seed % 2 else rng.uniform(0.15, 1.1)
    return out[: SR * 30]


def test_music_without_a_steady_pulse_has_no_grid():
    t = np.arange(SR * 30) / SR
    pad = sum(np.sin(2 * np.pi * f * t) for f in (220.0, 277.2, 329.6)) / 3
    vibrato = np.sin(2 * np.pi * 220 * t + 3 * np.sin(2 * np.pi * 5 * t))
    noise = np.random.default_rng(0).standard_normal(SR * 30) * 0.1
    for samples in (pad, vibrato, noise, silence(30), song(100, 8)[0]):
        assert find_beats(samples, SR) is None
    assert [find_beats(free_tempo(seed), SR) for seed in range(8)] == [None] * 8
