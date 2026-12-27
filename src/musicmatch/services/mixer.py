"""Prepares the transition from one track to the next while the first one plays (ADR 0025).

Everything happens ahead of time, on a background thread: decode the last minute of the track that
plays and the beginning of the next one, find their beats, plan the meeting and render it. The
player then only copies finished samples, so a busy computer cannot make a transition stutter.

Nothing is measured in advance or stored. Only the two tracks about to meet are looked at, which
takes a few seconds of work per transition and works for any file that plays, analysed or not. What
the catalog knows (tempo and key) is used as a hint.

When something is missing the result is simpler, never a failure: no beats gives a crossfade, an
ending that cannot be read gives the next track right after the last sample of this one.
"""

import logging
import threading
from collections import deque
from dataclasses import dataclass
from typing import Callable, Deque, Iterator, List, Optional, Tuple

import numpy as np

from musicmatch.domain.models import Track
from musicmatch.domain.music_keys import camelot_compatible, camelot_for_key_name
from musicmatch.domain.tempo import catalog_tempo_is_tag
from musicmatch.dsp.beats import find_beats
from musicmatch.dsp.mixing import TransitionPlan, plan_transition, render_transition, source_positions
from musicmatch.services.audio_decoder import AudioDecodeError, AudioDecoder, PcmFormat, PcmStream

logger = logging.getLogger(__name__)

CHANNELS = 2
TAIL_SECONDS = 60.0  # of the outgoing track: its last four bars, with enough music before them to find the beats
HEAD_SECONDS = 45.0  # of the incoming one
# Room between "now" and the earliest start of a transition: preparing it takes a few seconds.
PREPARATION_SECONDS = 10.0


def to_stereo(chunk: np.ndarray) -> np.ndarray:
    """Mono is doubled; more than two channels keep the front left and right (the WAV fallback does not downmix)."""
    if chunk.shape[1] == 1:
        return np.repeat(chunk, 2, axis=1)
    return chunk[:, :CHANNELS] if chunk.shape[1] > CHANNELS else chunk


class StereoStream(PcmStream):
    """A decoder's stream with two channels, so that one open device can play every track."""

    def __init__(self, stream: PcmStream) -> None:
        super().__init__(PcmFormat(stream.format.sample_rate, CHANNELS))
        self.backend = stream.backend
        self._stream = stream

    def chunks(self) -> Iterator[np.ndarray]:
        for chunk in self._stream.chunks():
            yield to_stereo(chunk)

    def close(self) -> None:
        self._stream.close()


class _MixedStream(PcmStream):
    """What the player plays for the incoming track: the clip, the rest of the passage already decoded and
    then the same decoder where it stopped, so there is no seam to get wrong."""

    def __init__(self, ready: List[np.ndarray], chunks: Iterator[np.ndarray], stream: PcmStream) -> None:
        super().__init__(stream.format)
        self.backend = stream.backend
        self._ready, self._chunks, self._stream = ready, chunks, stream

    def chunks(self) -> Iterator[np.ndarray]:
        while self._ready:
            yield self._ready.pop(0)
        yield from self._chunks

    def close(self) -> None:
        self._stream.close()


@dataclass
class PreparedTransition:
    """The incoming track, ready to follow the outgoing one."""

    stream: PcmStream  # starts with the clip
    plan: Optional[TransitionPlan]  # None: right after the last sample of the outgoing track
    out_frame: Optional[int]  # frame of the outgoing file where the stream takes over (None: at its end)
    opening: np.ndarray  # what the outgoing track would have played there, to check that it is the right place

    @property
    def first_file_frame(self) -> int:
        """The frame of the incoming file that the first frame of the stream would be without the clip."""
        return 0 if self.plan is None else self.plan.in_frame - self.plan.length

    @property
    def unheard_seconds(self) -> float:
        """How much less time than its position in the file the incoming track takes to get beyond the clip: the
        silence it does not play, and what stretching saved (negative: it was slowed down)."""
        return 0.0 if self.plan is None else (self.plan.in_frame - self.plan.length) / self.stream.format.sample_rate

    def position_seconds(self, frames: int) -> float:
        """Position in the incoming file after `frames` of the stream."""
        rate = self.stream.format.sample_rate
        if self.plan is None:
            return frames / rate
        if frames < self.plan.length:
            return max(0.0, float(source_positions(self.plan, [frames])[0]) / rate)
        return (self.plan.in_frame + frames - self.plan.length) / rate

    @property
    def summary(self) -> str:
        """One line for the user; empty for a plain cut."""
        plan = self.plan
        if plan is None or plan.kind == "CUT":
            return ""
        if plan.kind == "FADE":
            seconds = f"{plan.length / self.stream.format.sample_rate:.1f}".replace(".0", "").replace(".", ",")
            return f"transição suave de {seconds} s"
        return f"mixagem de {plan.beats} batidas, {plan.bpm_from:.0f} → {plan.bpm_to:.0f} BPM"


def _expected_bpm(track: Track) -> Optional[float]:
    """The catalog's tempo as a hint, unless it is only the placeholder."""
    known = track.bpm_source == "dsp" or catalog_tempo_is_tag(track.bpm, track.bpm_source)
    return track.bpm if known else None


class TransitionMixer:
    """Stateless: every call works on its own decoders and may run on any thread."""

    def __init__(self, decoder: AudioDecoder) -> None:
        self._decoder = decoder

    def prepare(self, outgoing: Track, incoming: Track, sample_rate: int, cancel: threading.Event,
                position: Callable[[], float]) -> PreparedTransition:
        """Raises AudioDecodeError, DecoderUnavailableError or DecodeCancelled when `incoming` cannot be played, and
        ValueError when its sample rate is not the one of the open device. `position`: seconds played of `outgoing`."""
        stream = StereoStream(self._decoder.open(incoming.file_path, cancel))
        try:
            if stream.format.sample_rate != sample_rate:
                raise ValueError(f"{stream.format.sample_rate} Hz after {sample_rate} Hz")
            chunks = stream.chunks()
            head = _read_head(chunks, int(HEAD_SECONDS * sample_rate))
            if not head.size:
                raise AudioDecodeError("no audio samples could be decoded")
            try:
                return self._mix(outgoing, incoming, head, chunks, stream, cancel, position)
            except Exception as exc:
                if cancel.is_set():
                    raise
                # Whatever is wrong with the ending of this track, the next one can still follow it at once.
                logger.warning("No transition out of %s (%s: %s): the next track follows it directly",
                               outgoing.file_path, type(exc).__name__, exc)
                return self._after_the_end(head, chunks, stream)
        except BaseException:
            stream.close()
            raise

    def follow(self, incoming: Track, sample_rate: int, cancel: threading.Event) -> PreparedTransition:
        """The incoming track right after the last sample of the outgoing one, without looking at it."""
        stream = StereoStream(self._decoder.open(incoming.file_path, cancel))
        if stream.format.sample_rate != sample_rate:
            stream.close()
            raise ValueError(f"{stream.format.sample_rate} Hz after {sample_rate} Hz")
        try:
            chunks = stream.chunks()
            head = _read_head(chunks, sample_rate)
            if not head.size:
                raise AudioDecodeError("no audio samples could be decoded")
            return self._after_the_end(head, chunks, stream)
        except BaseException:
            stream.close()
            raise

    @staticmethod
    def _after_the_end(head: np.ndarray, chunks: Iterator[np.ndarray], stream: PcmStream) -> PreparedTransition:
        return PreparedTransition(_MixedStream([head], chunks, stream), None, None, head[:0])

    def _mix(self, outgoing: Track, incoming: Track, head: np.ndarray, chunks: Iterator[np.ndarray], stream: PcmStream,
             cancel: threading.Event, position: Callable[[], float]) -> PreparedTransition:
        rate = stream.format.sample_rate
        tail, tail_start = self._read_tail(outgoing, rate, cancel)
        harmonic = camelot_compatible(camelot_for_key_name(outgoing.musical_key), camelot_for_key_name(incoming.musical_key))
        out_grid = find_beats(tail.mean(axis=1), rate, _expected_bpm(outgoing))
        in_grid = find_beats(head.mean(axis=1), rate, _expected_bpm(incoming))
        earliest = int((position() + PREPARATION_SECONDS) * rate) - tail_start
        if earliest >= tail.shape[0] - rate:
            return self._after_the_end(head, chunks, stream)  # no room left for a transition
        plan = plan_transition(tail, head, rate, out_grid, in_grid, harmonic, max(0, earliest))
        clip = render_transition(plan, tail, head, rate)
        return PreparedTransition(
            stream=_MixedStream([clip, head[plan.in_frame:]], chunks, stream),
            plan=plan,
            out_frame=tail_start + plan.out_frame,
            opening=tail[plan.out_frame:plan.out_frame + min(2048, plan.length)].copy(),
        )

    def _read_tail(self, track: Track, rate: int, cancel: threading.Event) -> Tuple[np.ndarray, int]:
        """(the last TAIL_SECONDS of a file, the frame of the file where they start). The duration in the catalog
        may be wrong: when it points past the end, the whole file is decoded."""
        start = max(0.0, (track.duration_seconds or 0.0) - TAIL_SECONDS - 5.0)
        for start_seconds in ((start, 0.0) if start > 0 else (0.0,)):
            try:
                tail, total = self._read_last(track, start_seconds, rate, cancel)
            except AudioDecodeError:
                if start_seconds == 0.0:
                    raise
                continue
            if total >= min(TAIL_SECONDS / 2, track.duration_seconds or 0.0) * rate or start_seconds == 0.0:
                return tail, int(round(start_seconds * rate)) + total - tail.shape[0]
        raise AudioDecodeError("the end of the track could not be decoded")

    def _read_last(self, track: Track, start_seconds: float, rate: int, cancel: threading.Event) -> Tuple[np.ndarray, int]:
        keep, total, held = int(TAIL_SECONDS * rate), 0, 0
        blocks: Deque[np.ndarray] = deque()
        with self._decoder.open(track.file_path, cancel, start_seconds=start_seconds) as stream:
            if stream.format.sample_rate != rate:
                raise AudioDecodeError("its sample rate is not the one of the open device")
            for chunk in stream.chunks():
                blocks.append(to_stereo(chunk))
                total += chunk.shape[0]
                held += chunk.shape[0]
                while held - blocks[0].shape[0] >= keep:
                    held -= blocks.popleft().shape[0]
        if not total:
            raise AudioDecodeError("no audio samples could be decoded")
        return np.concatenate(blocks)[-keep:], total


def _read_head(chunks: Iterator[np.ndarray], frames: int) -> np.ndarray:
    """The first `frames` of a stream, or a little more: whole chunks, so that the rest follows exactly."""
    blocks: List[np.ndarray] = []
    held = 0
    while held < frames and (chunk := next(chunks, None)) is not None:
        blocks.append(chunk)
        held += chunk.shape[0]
    return np.concatenate(blocks) if blocks else np.zeros((0, CHANNELS), dtype=np.float32)
