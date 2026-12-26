"""Records what the real player sends to the sound device, faster than real time (ADR 0025).

The recorder asks for blocks like a sound card, only without waiting for the clock: it waits for
the player instead. It never asks for samples that are not decoded yet or skips past a transition
still being prepared, so the recording is what a sound card gets from a player that keeps up.
(Whether it does keep up is another question, answered in real time by other tests.)
"""

import threading
import time
from typing import List

import numpy as np

from musicmatch.services.player import PlayerService, _Line


class RecordingOutput:
    def __init__(self, block: int = 1024) -> None:
        self.block = block
        self.player: PlayerService = None  # set after creating the player
        self.handles: List["RecordingHandle"] = []

    def open(self, sample_rate, channels, pull):
        handle = RecordingHandle(self, sample_rate, channels, pull)
        self.handles.append(handle)
        return handle

    @property
    def audio(self) -> np.ndarray:
        """Everything sent to every device that was opened, in order."""
        blocks = [block for handle in self.handles for block in handle.blocks]
        if blocks:
            return np.concatenate(blocks)
        return np.zeros((0, self.handles[0].channels if self.handles else 2), dtype=np.float32)


class RecordingHandle:
    backend = "Recorder"

    def __init__(self, output, sample_rate, channels, pull):
        self.output, self.sample_rate, self.channels, self.pull = output, sample_rate, channels, pull
        self.line: _Line = pull.__self__
        self.blocks: List[np.ndarray] = []
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def _run(self):
        while not self._closed.is_set():
            if self._player_is_ready():
                self.blocks.append(self.pull(self.output.block).copy())
            else:
                time.sleep(0.001)

    def _player_is_ready(self) -> bool:
        session, player = self.line.session, self.output.player
        if not session._producer_done and session._buffered < 2 * self.output.block:
            return False
        if session.successor is not None and not session.seam_checked:  # a sound card leaves seconds for this
            stop = session._stop_frame  # None when it has just been replaced
            return stop is None or stop - session.frames_played > 2.0 * self.sample_rate
        if not player.mix or session.successor is not None or session.paused:
            return True
        # Never wait for the lock here: the player may be holding it while it closes this very device.
        if not player._lock.acquire(blocking=False):
            return False
        try:
            job = player._mix_job
            if job is not None and job.session is session:
                return job.done
            if session.remaining_seconds > 80.0:
                return True
            return player._session is session and player._upcoming() is None  # the last track: nothing to wait for
        finally:
            player._lock.release()

    def close(self):
        self._closed.set()
        if threading.current_thread() is not self._thread:
            self._thread.join(timeout=5)
