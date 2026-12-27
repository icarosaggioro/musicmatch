"""Transitions measured in the rendered audio: beats, seams, level, pitch and where they meet (ADR 0025)."""

import numpy as np
import pytest

from audio_synth import SR, sine
from mix_synth import MARKER_A, MARKER_B, PATTERNS, beat_offsets, song
from musicmatch.dsp.beats import BeatGrid, find_beats
from musicmatch.dsp.mixing import (
    audible_start,
    plan_transition,
    render_transition,
    source_positions,
    stretch,
)


def stereo(samples):
    return np.repeat(np.asarray(samples, dtype=np.float32)[:, None], 2, axis=1)


_grids = {}


def grid_of(samples, tempo):
    """find_beats(), once for each of the songs that several tests share (mix_synth.song returns the same array)."""
    if samples.flags.writeable:
        return find_beats(samples, SR, tempo)
    key = (id(samples), tempo)
    if key not in _grids:
        _grids[key] = samples, find_beats(samples, SR, tempo)  # holding the samples keeps their id unique
    return _grids[key][1]


def meet(outgoing, incoming, harmonic=True, earliest=0, tempos=(None, None)):
    """Where two songs meet, without rendering it."""
    grids = grid_of(outgoing, tempos[0]), grid_of(incoming, tempos[1])
    return plan_transition(stereo(outgoing), stereo(incoming), SR, *grids, harmonic, earliest)


def mix(outgoing, incoming, harmonic=True, earliest=0, tempos=(None, None)):
    a, b = stereo(outgoing), stereo(incoming)
    plan = meet(outgoing, incoming, harmonic, earliest, tempos)
    return plan, render_transition(plan, a, b, SR), a, b


def level(samples):
    return float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))


def quietest_second(samples):
    power = np.concatenate([[0.0], np.cumsum(samples.mean(axis=1).astype(np.float64) ** 2)])
    return float(np.sqrt((power[SR:] - power[:-SR]).min() / SR))


# ----------------------------------------------------------------------
# Beats
# ----------------------------------------------------------------------


def test_beats_stay_together_through_the_transition():
    """10 pairs of songs: other drums, tempos up to 8% apart, half and double tempo, drifting drummers."""
    rng, names, offsets = np.random.default_rng(11), list(PATTERNS), []
    for n in range(10):
        bpm = rng.uniform(72, 140)
        other = bpm * rng.uniform(0.93, 1.08) * rng.choice([1, 1, 1, 2 if bpm < 95 else 0.5])
        wander = (0.0, 0.002, 0.004)[n % 3]
        outgoing, _ = song(bpm, 30, names[rng.integers(5)], n, marker=MARKER_A, wander=wander, tail_silence=rng.uniform(0, 2), peak=0.97)
        incoming, _ = song(other, 27, names[rng.integers(5)], n + 99, marker=MARKER_B, wander=wander, lead_in=rng.uniform(0, 2), peak=0.97)
        plan, clip, _, _ = mix(outgoing, incoming, tempos=(bpm, other))
        assert plan.kind == "BEATS" and plan.beats == 16, (n, bpm, other)
        measured = beat_offsets(clip)
        assert measured.size >= 6  # where both can be heard, counted in the slower song's beats
        offsets.extend(np.abs(measured) * 1000)
    # People hear two drums as one below about 20 ms.
    assert np.median(offsets) < 3 and np.percentile(offsets, 95) < 10 and np.max(offsets) < 20


def test_the_measurement_notices_beats_that_are_not_aligned():
    """The same songs crossfaded without stretching: the test above would fail."""
    outgoing, _ = song(100, 35, "rock", 1, marker=MARKER_A)
    incoming, _ = song(106, 28, "rock", 2, marker=MARKER_B)
    overlap = stereo(outgoing[-10 * SR:]) + stereo(incoming[:10 * SR])
    assert np.max(np.abs(beat_offsets(overlap))) > 0.1


def test_the_tempo_glides_from_one_song_to_the_other():
    plan = meet(song(100, 35, "rock", 1)[0], song(106, 28, "house", 2)[0], tempos=(100, 106))
    tempos = 60.0 * SR / np.diff(plan.clip_marks)
    assert tempos[0] == pytest.approx(100, abs=0.7) and tempos[-1] == pytest.approx(106, abs=0.7)
    assert np.all(np.diff(tempos) > -0.3)
    assert (plan.bpm_from, plan.bpm_to) == (pytest.approx(100, abs=0.3), pytest.approx(106, abs=0.3))


def test_bars_meet_bars():
    plan = meet(song(100, 35, "rock", 3)[0], song(102, 28, "funk", 4, lead_in=1.0)[0], tempos=(100, 102))
    bar_out, bar_in = 4 * 60 / 100, 4 * 60 / 102
    assert (plan.out_marks[0] / SR) % bar_out == pytest.approx(0, abs=0.02) or (plan.out_marks[0] / SR) % bar_out > bar_out - 0.02
    assert (plan.in_marks[0] / SR - 1.0) % bar_in < 0.02 or (plan.in_marks[0] / SR - 1.0) % bar_in > bar_in - 0.02


# ----------------------------------------------------------------------
# Seams, level, pitch
# ----------------------------------------------------------------------


@pytest.mark.parametrize("harmonic", [True, False])
def test_the_clip_begins_and_ends_with_the_songs_own_samples(harmonic):
    plan, clip, a, b = mix(song(96, 35, "funk", 5)[0], song(103, 28, "rock", 6, lead_in=0.7)[0], harmonic, tempos=(96, 103))
    edge = int(0.1 * SR)
    assert plan.kind == "BEATS" and clip.shape[0] == plan.length
    assert np.abs(clip[:edge] - a[plan.out_frame:plan.out_frame + edge]).max() < 1e-6
    assert np.abs(clip[-edge:] - b[plan.in_frame - edge:plan.in_frame]).max() < 1e-6


def test_loud_songs_do_not_clip_and_the_level_does_not_sag():
    for n, (first, second) in enumerate([("house", "house"), ("breaks", "ballad")]):
        plan, clip, a, b = mix(song(120, 35, first, n, peak=1.0)[0], song(121, 28, second, n + 9, peak=1.0)[0], tempos=(120, 121))
        assert np.abs(clip).max() <= 1.0
        alone = min(quietest_second(a[10 * SR:plan.out_frame]), quietest_second(b[plan.in_frame:]))
        assert quietest_second(clip) > alone * 10 ** (-3 / 20)  # never 3 dB below the songs' own quietest second


def test_the_limiter_works_when_two_peaks_meet():
    """The same kick in both songs at full level adds up to far more than full scale."""
    samples, _ = song(120, 35, "house", 1, peak=1.0)
    other, _ = song(120, 28, "house", 1, peak=1.0)
    plan, clip, a, b = mix(samples, other, tempos=(120, 120))
    assert np.abs(a[-10 * SR:] + b[:10 * SR]).max() > 1.5 and np.abs(clip).max() <= 1.0
    assert np.abs(np.diff(clip, axis=0)).max() < 1.5 * np.abs(np.diff(a, axis=0)).max()  # turned down, not cut off


def test_stretching_changes_the_speed_and_not_the_pitch():
    tone = stereo(sine(440.0, 12, -6) + sine(97.0, 12, -12))
    marks = np.arange(0, 12) * SR
    for speed in (0.92, 1.08):
        new_marks = np.round(marks / speed).astype(int)
        out = stretch(tone, SR, marks, new_marks, int(new_marks[-1]))[SR:-SR].mean(axis=1)
        spectrum = np.abs(np.fft.rfft(out * np.hanning(out.size)))
        freqs = np.fft.rfftfreq(out.size, 1 / SR)
        for pitch in (440.0, 97.0):
            near = (freqs > pitch * 0.9) & (freqs < pitch * 1.1)
            found = freqs[near][np.argmax(spectrum[near])]
            assert abs(1200 * np.log2(found / pitch)) < 10  # cents; a semitone is 100
        assert level(out) == pytest.approx(level(tone), rel=0.1)


def test_stretching_copies_the_attack_on_each_beat():
    samples, beats = song(100, 20, "rock", 7)
    marks = np.round(beats * SR).astype(int)
    new_marks = np.round(beats * 1.06 * SR).astype(int)
    out = stretch(stereo(samples), SR, marks, new_marks, int(20 * 1.06 * SR))
    for mark, new in zip(marks[1:-2], new_marks[1:-2]):
        assert np.abs(out[new:new + 1000, 0] - samples[mark:mark + 1000]).max() < 1e-3


def test_the_bass_changes_hands_in_the_middle():
    """Low tones in both songs: they never sound at full level together."""
    t = np.arange(35 * SR) / SR
    drums, _ = song(120, 35, "house", 3, peak=0.4)
    first, second = drums + 0.3 * np.sin(2 * np.pi * 60 * t), drums[:28 * SR] + 0.3 * np.sin(2 * np.pi * 90 * t[:28 * SR])
    plan, clip, _, _ = mix(first, second, tempos=(120, 120))
    third = plan.length // 3

    def tone(part, hz):
        n = np.arange(part.shape[0])
        return 2 * abs(np.mean(part[:, 0] * np.exp(-2j * np.pi * hz * n / SR)))

    assert tone(clip[:third], 60) > 5 * tone(clip[:third], 90)
    assert tone(clip[-third:], 90) > 5 * tone(clip[-third:], 60)


# ----------------------------------------------------------------------
# Where and how two songs meet
# ----------------------------------------------------------------------


def test_clashing_keys_overlap_for_one_bar_only():
    songs = song(100, 35, "rock", 1)[0], song(103, 28, "funk", 2, marker=MARKER_B)[0]
    long = meet(*songs, harmonic=True, tempos=(100, 103))
    short, clip, _, _ = mix(*songs, harmonic=False, tempos=(100, 103))
    assert (long.beats, short.beats) == (16, 4)
    assert np.max(np.abs(beat_offsets(clip))) < 0.02 and short.length < 4 * SR


def test_tempos_too_far_apart_or_missing_beats_give_a_crossfade():
    a, b = song(100, 35, "rock", 1)[0], song(120, 28, "rock", 2)[0]
    plan, clip, _, _ = mix(a, b, tempos=(100, 120))
    assert plan.kind == "FADE" and plan.length == pytest.approx(2.5 * SR, abs=1)  # two rhythms: short
    t = np.arange(40 * SR) / SR
    pad = 0.3 * np.sin(2 * np.pi * 220 * t) + 0.3 * np.sin(2 * np.pi * 330 * t)
    plan, clip, _, _ = mix(a, pad)
    assert plan.kind == "FADE" and plan.length == pytest.approx(6 * SR, abs=1)  # nothing to clash with
    assert meet(a, pad, harmonic=False).length == pytest.approx(2.5 * SR, abs=1)
    assert clip.shape[0] == plan.length and np.abs(clip).max() <= 1.0


def test_silence_and_fade_outs_are_skipped_but_quiet_endings_are_not():
    body, _ = song(100, 30, "rock", 1)
    incoming, _ = song(100, 28, "funk", 2, lead_in=0.0)
    padded = np.concatenate([np.zeros(3 * SR), incoming])
    plan = meet(np.concatenate([body, np.zeros(6 * SR)]), padded, tempos=(100, 100))
    assert plan.out_frame + plan.length <= 30.5 * SR  # done before the silence
    assert plan.in_marks[0] / SR == pytest.approx(3.0, abs=0.03)  # the first beat after the silence
    faded, _ = song(100, 40, "rock", 1, fade_out=10)
    assert 30 * SR < meet(faded, incoming, tempos=(100, 100)).out_marks[-1] < 39 * SR
    quiet_end = np.concatenate([body, song(100, 30, "ballad", 1)[0] * 0.1])  # 30 s at -20 dB belong to the song
    assert meet(quiet_end, incoming, tempos=(100, 100)).out_marks[-1] > 40 * SR


def test_the_grid_continues_into_an_intro_without_drums():
    incoming, _ = song(100, 28, "rock", 2)
    pad = 0.1 * np.sin(2 * np.pi * 220 * np.arange(int(4.8 * SR)) / SR) * np.minimum(1, np.arange(int(4.8 * SR)) / SR)
    plan = meet(song(100, 35, "rock", 1)[0], np.concatenate([pad, incoming]), tempos=(100, 100))
    assert plan.kind == "BEATS" and plan.in_marks[0] < 2.6 * SR  # the intro is heard, two bars before the drums
    drums_at = 4.8 * SR
    assert np.abs(plan.in_marks - drums_at).min() < 0.02 * SR


def test_little_room_gives_shorter_transitions_down_to_a_cut():
    a, b = song(100, 35, "rock", 1)[0], song(100, 28, "funk", 2)[0]
    kinds = []
    for earliest in (0, 27, 30, 33.9, 34.95):
        plan, clip, _, _ = mix(a, b, earliest=int(earliest * SR), tempos=(100, 100))
        assert plan.out_frame >= int(earliest * SR) and clip.shape[0] == plan.length > 0
        kinds.append((plan.kind, plan.beats))
    assert kinds == [("BEATS", 16), ("BEATS", 8), ("BEATS", 4), ("CUT", 0), ("CUT", 0)]


def test_short_and_silent_passages():
    a = song(100, 35, "rock", 1)[0]
    for incoming in (sine(440, 3, -6), np.zeros(40 * SR), sine(440, 0.02, -6)):
        plan, clip, _, b = mix(a, incoming)
        assert plan.kind in ("FADE", "CUT") and clip.shape[0] == plan.length and plan.in_frame <= b.shape[0]
        assert np.isfinite(clip).all()
    plan, clip, _, _ = mix(np.zeros(20 * SR), a)
    assert np.isfinite(clip).all() and plan.length > 0


def test_a_stumble_in_a_grid_is_not_followed():
    steady = np.arange(80) * 0.6
    broken = steady.copy()
    broken[40:] += 0.25  # a beat and a half in the middle of where the songs would meet
    a, b = stereo(song(100, 50, "rock", 1)[0]), stereo(song(100, 28, "rock", 2)[0])
    plan = plan_transition(a, b, SR, BeatGrid(steady, 0), BeatGrid(np.concatenate([[0.0, 0.6, 1.2, 2.1], steady[5:60]]), 0), True)
    assert plan.kind == "FADE"


def test_positions_for_the_screen_run_through_the_incoming_song():
    plan = meet(song(100, 35, "rock", 1)[0], song(106, 28, "funk", 2, lead_in=1.0)[0], tempos=(100, 106))
    places = source_positions(plan, list(range(0, plan.length + 1, 500)) + [plan.length])
    assert np.all(np.diff(places) >= 0) and places[-1] == plan.in_frame
    assert source_positions(plan, [int(plan.clip_marks[5])])[0] == plan.in_marks[5]


def test_audible_start():
    assert audible_start(stereo(np.concatenate([np.zeros(2 * SR), sine(440, 5, -6)])), SR) == pytest.approx(2 * SR, abs=0.1 * SR)
    assert audible_start(stereo(np.zeros(SR)), SR) == 0
