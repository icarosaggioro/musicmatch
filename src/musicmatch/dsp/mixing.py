"""Transitions between two tracks: where to meet, for how long, and the audio of the meeting (ADR 0025).

A transition is a finished piece of audio (the clip) and the two places where it fits:

    outgoing track ───────────────┐ out_frame
                                  ├── clip (both tracks) ──┐
                        incoming track       in_frame └────┴──────────────────

The player copies the outgoing track up to `out_frame`, then the clip, then the incoming track from
`in_frame`. The clip starts with the very samples the outgoing track would have played next and ends
with those that lead to `in_frame`, so neither seam can be heard, and nothing outside is touched.

With beats, both tracks are stretched so that beat k of one falls on beat k of the other, while
the tempo glides from the first song's to the second's. Each track is stretched most when it is
almost silent and not at all at its seam. Stretching moves short overlapping grains in time
(WSOLA), which leaves the pitch alone, and copies the attack on each beat as it is.
"""

from dataclasses import dataclass
from typing import List, Literal, Optional, Tuple

import numpy as np
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import butter, sosfiltfilt

from musicmatch.dsp.beats import BeatGrid

TransitionKind = Literal["BEATS", "FADE", "CUT"]

LONG_BEATS = 16  # four bars
SHORT_BEATS = 4  # one bar, for keys that do not go together
MAX_TEMPO_CHANGE = 0.10  # between the two songs; halfway each one is at most 5% off its own tempo
LONG_FADE_SECONDS = 6.0
SHORT_FADE_SECONDS = 2.5  # two rhythms that do not match, or two keys that do not go together
CUT_SECONDS = 0.05
_MAX_EXTENSION_BEATS = 16  # how far a grid may continue into an intro or ending without drums

_AUDIBLE_DB = -40.0  # below the loud part of the passage: silence, as far as a listener goes
_BODY_DB = -12.0  # a fade-out is left before it gets this far below the loud part
_MAX_LEFT_OUT_SECONDS = 15.0  # of a long fade-out or quiet ending: the rest of it is music too
_LEVEL_SECONDS = 0.1
_KEEP_AFTER_SECONDS = 5.0  # of the incoming track beyond the clip, or there is no point in mixing

_GRAIN = 2048  # 46 ms at 44.1 kHz: two periods of a 43 Hz bass note
_SEARCH_SECONDS = 0.010
_ATTACK_BEFORE, _ATTACK_AFTER = 0.024, 0.050  # around each beat, copied without any stretching
_BASS_HZ = 180.0


@dataclass(frozen=True)
class TransitionPlan:
    """Where two passages meet. Frames count from the start of each passage."""

    kind: TransitionKind
    out_frame: int  # first frame of the outgoing passage that belongs to the clip
    entry_frame: int  # first frame of the incoming passage in the clip
    in_frame: int  # first frame of the incoming passage after the clip
    length: int  # frames of the clip
    out_marks: np.ndarray  # frames of the beats in the outgoing passage, ...
    in_marks: np.ndarray  # ... in the incoming one ...
    clip_marks: np.ndarray  # ... and in the clip (all empty without beats)
    bpm_from: Optional[float] = None
    bpm_to: Optional[float] = None

    @property
    def beats(self) -> int:
        return max(0, self.clip_marks.size - 1)


# ----------------------------------------------------------------------
# Planning
# ----------------------------------------------------------------------


def _levels(samples: np.ndarray, rate: int) -> Tuple[np.ndarray, int]:
    step = max(1, min(int(_LEVEL_SECONDS * rate), samples.shape[0]))
    count = samples.shape[0] // step
    if not count:
        return np.zeros(0), step
    blocks = samples[: count * step].reshape(count, -1)
    return np.sqrt(np.mean(blocks * blocks, axis=1)), step


def audible_start(samples: np.ndarray, rate: int) -> int:
    """First frame that is not silence."""
    levels, step = _levels(samples, rate)
    loud = float(np.percentile(levels, 90)) if levels.size else 0.0
    above = np.nonzero(levels > loud * 10 ** (_AUDIBLE_DB / 20))[0]
    return int(above[0]) * step if above.size and loud > 0 else 0


def body_end(samples: np.ndarray, rate: int, below_db: float = _BODY_DB) -> int:
    """Where the passage stops being as loud as it was: before a fade-out gets far, or the final silence."""
    levels, step = _levels(samples, rate)
    loud = float(np.percentile(levels, 90)) if levels.size else 0.0
    above = np.nonzero(uniform_filter1d(levels, 5) > loud * 10 ** (below_db / 20))[0]
    return min(samples.shape[0], (int(above[-1]) + 1) * step) if above.size and loud > 0 else samples.shape[0]


def _extend(grid: BeatGrid, start: float, end: float) -> Tuple[np.ndarray, int]:
    """The grid continued at its own tempo to `start` and `end` (a few bars at most), and how many beats
    were added in front. Drums often enter after the intro and leave before the ending."""
    times = grid.times
    first, last = float(np.mean(np.diff(times[:9]))), float(np.mean(np.diff(times[-9:])))
    before = int(min(_MAX_EXTENSION_BEATS, max(0.0, (times[0] - start) / first + 0.05)))
    after = int(min(_MAX_EXTENSION_BEATS, max(0.0, (end - times[-1]) / last + 0.05)))
    return np.concatenate([times[0] - first * np.arange(before, 0, -1), times, times[-1] + last * np.arange(1, after + 1)]), before


def _bar_starts(grid: BeatGrid, added: int, size: int) -> np.ndarray:
    return np.arange(size) if grid.bar is None else np.arange((grid.bar + added) % 4, size, 4)


def _plan_beats(out_grid: BeatGrid, in_grid: BeatGrid, rate: int, beats: int, earliest: float, out_end: float,
                in_start: float, in_seconds: float) -> Optional[TransitionPlan]:
    """Meets on `beats` beats, as late as possible in the outgoing track and from the start of the incoming one."""
    octave = int(np.round(np.log2(out_grid.period / in_grid.period)))
    if abs(octave) > 1:
        return None
    out_step, in_step = (2 if octave < 0 else 1), (2 if octave > 0 else 1)  # the faster one counts every other beat
    if abs(np.log((in_grid.period * in_step) / (out_grid.period * out_step))) > np.log(1 + MAX_TEMPO_CHANGE):
        return None

    out_times, out_added = _extend(out_grid, earliest, out_end)
    in_times, in_added = _extend(in_grid, in_start, in_seconds)
    pad_out = out_grid.period * out_step / 2  # the clip starts and ends half a beat away from any attack
    for first_in in _bar_starts(in_grid, in_added, in_times.size):
        in_marks = in_times[first_in::in_step][: beats + 1]
        if in_marks[0] >= in_start - 0.02:
            break
    else:
        return None
    if in_marks.size < beats + 1 or in_marks[-1] + in_grid.period * in_step / 2 + _KEEP_AFTER_SECONDS > in_seconds:
        return None
    for first_out in _bar_starts(out_grid, out_added, out_times.size)[::-1]:
        out_marks = out_times[first_out::out_step][: beats + 1]
        if out_marks.size == beats + 1 and out_marks[-1] <= out_end + 0.05 and out_marks[0] - pad_out >= earliest:
            break
    else:
        return None

    # The tempo glides from one song to the other, interval by interval.
    progress = (np.arange(beats) + 0.5) / beats
    steps = np.exp((1 - progress) * np.log(np.diff(out_marks)) + progress * np.log(np.diff(in_marks)))
    if np.any(np.abs(np.log(steps / np.diff(out_marks))) > 0.2) or np.any(np.abs(np.log(steps / np.diff(in_marks))) > 0.2):
        return None  # a stumble in one of the grids
    lead = int(round(pad_out * rate))
    trail = int(round(in_grid.period * in_step / 2 * rate))
    clip_marks = lead + np.round(np.concatenate([[0.0], np.cumsum(steps)]) * rate).astype(np.int64)
    out_marks = np.round(out_marks * rate).astype(np.int64)
    in_marks = np.round(in_marks * rate).astype(np.int64)
    return TransitionPlan(
        kind="BEATS", out_frame=int(out_marks[0]) - lead, entry_frame=max(0, int(in_marks[0]) - lead),
        in_frame=int(in_marks[-1]) + trail, length=int(clip_marks[-1]) + trail,
        out_marks=out_marks, in_marks=in_marks, clip_marks=clip_marks,
        bpm_from=60.0 / (out_grid.period * out_step), bpm_to=60.0 / (in_grid.period * in_step),
    )


def plan_transition(outgoing: np.ndarray, incoming: np.ndarray, rate: int, out_grid: Optional[BeatGrid],
                    in_grid: Optional[BeatGrid], harmonic: bool, earliest: int = 0) -> TransitionPlan:
    """The best meeting of two passages: the end of one track and the start of another. `earliest` is the
    first frame of the outgoing passage that is still free (the rest has been, or is about to be, played)."""
    last_sound = body_end(outgoing, rate, _AUDIBLE_DB)
    out_end = max(body_end(outgoing, rate), last_sound - int(_MAX_LEFT_OUT_SECONDS * rate))
    in_start = audible_start(incoming, rate)
    if out_grid is not None and in_grid is not None:
        lengths = (LONG_BEATS, LONG_BEATS // 2, SHORT_BEATS) if harmonic else (SHORT_BEATS,)
        for beats in lengths:
            plan = _plan_beats(out_grid, in_grid, rate, beats, earliest / rate, out_end / rate, in_start / rate,
                               incoming.shape[0] / rate)
            if plan is not None:
                return plan
    clash = not harmonic or (out_grid is not None and in_grid is not None)
    room = min(max(0, out_end - earliest), max(0, incoming.shape[0] - in_start - int(_KEEP_AFTER_SECONDS * rate)))
    wanted = int((SHORT_FADE_SECONDS if clash else LONG_FADE_SECONDS) * rate)
    nothing = np.zeros(0, dtype=np.int64)
    if room >= int(SHORT_FADE_SECONDS * rate):
        length = min(wanted, room)
        return TransitionPlan("FADE", out_end - length, in_start, in_start + length, length, nothing, nothing, nothing)
    # Too little left for a crossfade: straight from the last sound of one track to the first of the other.
    length = min(int(CUT_SECONDS * rate), outgoing.shape[0] - earliest, incoming.shape[0] - in_start)
    start = max(earliest, min(last_sound, outgoing.shape[0]) - length)
    return TransitionPlan("CUT", start, in_start, in_start + length, length, nothing, nothing, nothing)


# ----------------------------------------------------------------------
# Rendering
# ----------------------------------------------------------------------


def _read(samples: np.ndarray, start: int, length: int) -> np.ndarray:
    """samples[start:start + length], with silence where there is nothing."""
    part = np.zeros((length, samples.shape[1]), dtype=np.float32)
    first, last = max(0, start), min(samples.shape[0], start + length)
    if last > first:
        part[first - start:last - start] = samples[first:last]
    return part


def stretch(samples: np.ndarray, rate: int, marks: np.ndarray, new_marks: np.ndarray, length: int) -> np.ndarray:
    """`length` frames in which samples[marks[k]] sounds at new_marks[k], at the original pitch. Between the marks
    the speed is even; before the first and after the last one the samples are copied as they are."""
    hop = _GRAIN // 2
    window = np.hanning(_GRAIN + 1)[:-1].astype(np.float32)[:, None]  # overlapped by half, it adds up to 1
    reach = int(_SEARCH_SECONDS * rate)
    before, after = int(_ATTACK_BEFORE * rate), int(_ATTACK_AFTER * rate)
    mono = samples.mean(axis=1)
    out = np.zeros((length + 2 * _GRAIN, samples.shape[1]), dtype=np.float32)
    previous: Optional[int] = None
    for at in range(-hop, length, hop):  # where the grain starts in the result
        centre = at + hop
        k = int(np.clip(np.searchsorted(new_marks, centre, side="right") - 1, 0, new_marks.size - 1))
        if centre <= new_marks[0]:
            source = int(marks[0]) + at - int(new_marks[0])
        elif centre >= new_marks[-1]:
            source = int(marks[-1]) + at - int(new_marks[-1])
        elif centre - new_marks[k] <= after:
            source = int(marks[k]) + at - int(new_marks[k])
        elif new_marks[k + 1] - centre <= before:
            source = int(marks[k + 1]) + at - int(new_marks[k + 1])
        else:
            place = marks[k] + (centre - new_marks[k]) * (marks[k + 1] - marks[k]) / (new_marks[k + 1] - new_marks[k])
            ideal = int(round(place)) - hop
            natural = ideal if previous is None else previous + hop
            source = natural if abs(natural - ideal) <= 2 else _most_alike(mono, natural, ideal, reach)
        out[at + _GRAIN:at + 2 * _GRAIN] += _read(samples, source, _GRAIN) * window
        previous = source
    return out[_GRAIN:_GRAIN + length]


def _most_alike(mono: np.ndarray, natural: int, ideal: int, reach: int) -> int:
    """The start near `ideal` whose sound continues the previous grain best (highest normalized correlation)."""
    if natural < 0 or natural + _GRAIN > mono.size or ideal - reach < 0 or ideal + reach + _GRAIN > mono.size:
        return ideal
    wanted = mono[natural:natural + _GRAIN]
    area = mono[ideal - reach:ideal + reach + _GRAIN]
    size = 1 << int(np.ceil(np.log2(area.size + _GRAIN)))
    match = np.fft.irfft(np.fft.rfft(area, size) * np.conj(np.fft.rfft(wanted, size)), size)[: 2 * reach + 1]
    energy = np.concatenate([[0.0], np.cumsum(area.astype(np.float64) ** 2)])
    energy = energy[_GRAIN:_GRAIN + 2 * reach + 1] - energy[: 2 * reach + 1]
    return ideal - reach + int(np.argmax(match / np.sqrt(energy + 1e-9)))


def _limit(mix: np.ndarray, rate: int) -> np.ndarray:
    """Keeps the sum of two loud songs within full scale by turning it down smoothly around each peak.
    The first and last moments are left as they are: they are one song alone, and must fit it exactly."""
    peaks = np.abs(mix).max(axis=1)
    if peaks.max() <= 1.0:
        return mix
    reach = max(1, int(0.005 * rate))
    gain = minimum_filter1d(np.minimum(1.0, 0.999 / np.maximum(peaks, 1e-9)), 2 * reach + 1)
    gain = uniform_filter1d(gain, 2 * reach + 1, mode="nearest")
    edge = np.minimum(1.0, np.minimum(np.arange(peaks.size), np.arange(peaks.size)[::-1]) / (4.0 * reach))
    return mix * (1.0 - (1.0 - gain) * edge).astype(np.float32)[:, None]


def render_transition(plan: TransitionPlan, outgoing: np.ndarray, incoming: np.ndarray, rate: int) -> np.ndarray:
    """The clip: plan.length frames of both tracks (arrays shaped (frames, channels), same rate and channels)."""
    if plan.kind == "BEATS":
        first = stretch(outgoing, rate, plan.out_marks, plan.clip_marks, plan.length)
        second = stretch(incoming, rate, plan.in_marks, plan.clip_marks, plan.length)
        fade_start, fade_end = int(plan.clip_marks[0]), int(plan.clip_marks[-1])
    else:
        first = _read(outgoing, plan.out_frame, plan.length)
        second = _read(incoming, plan.entry_frame, plan.length)
        fade_start, fade_end = 0, plan.length - 1
    time = np.arange(plan.length)
    progress = np.clip((time - fade_start) / max(1, fade_end - fade_start), 0.0, 1.0)
    if plan.kind != "BEATS":
        return _limit(_blend(first, second, progress), rate)
    # Two basses at once are mud, and two kicks at once are the loudest thing in the mix: the bass changes
    # hands within one beat in the middle, and the rest crosses over the whole length.
    middle = int(plan.clip_marks[plan.beats // 2])
    swap = float(np.median(np.diff(plan.clip_marks)))
    bass_progress = np.clip((time - (middle - swap)) / swap, 0.0, 1.0)  # done when the beat in the middle lands
    bass = butter(2, _BASS_HZ, output="sos", fs=rate)
    first_bass, second_bass = (sosfiltfilt(bass, x, axis=0).astype(np.float32) for x in (first, second))
    mix = _blend(first - first_bass, second - second_bass, progress) + _blend(first_bass, second_bass, bass_progress)
    return _limit(mix, rate)


def _blend(first: np.ndarray, second: np.ndarray, progress: np.ndarray) -> np.ndarray:
    """Equal-power crossfade: two different songs keep the loudness of one."""
    falling = np.cos(progress * np.pi / 2).astype(np.float32)[:, None]
    rising = np.sin(progress * np.pi / 2).astype(np.float32)[:, None]
    falling[progress >= 1.0] = 0.0
    return first * falling + second * rising


def source_positions(plan: TransitionPlan, clip_frames: List[int]) -> np.ndarray:
    """Frames of the incoming passage that sound at these frames of the clip (for the position on screen)."""
    if plan.kind != "BEATS":
        return np.asarray(clip_frames) + plan.entry_frame
    marks = np.concatenate([[0], plan.clip_marks, [plan.length]])
    places = np.concatenate([[plan.in_marks[0] - plan.clip_marks[0]], plan.in_marks, [plan.in_frame]])
    return np.interp(clip_frames, marks, places)
