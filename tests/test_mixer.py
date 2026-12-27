"""Mix mode in the real player, judged by what reaches the sound device (ADR 0025).

The songs are synthetic and their beats carry markers (mix_synth), so the recordings can be measured:
gaps, clipping, beat alignment, and that everything outside a transition is the untouched original.
"""

import shutil
import subprocess
import threading
import time
import wave
from unittest.mock import MagicMock

import numpy as np
import pytest

from audio_synth import SR, write_wav
from mix_recorder import RecordingOutput
from mix_synth import MARKER_A, MARKER_B, beat_offsets, song
from musicmatch.domain.models import Track
from musicmatch.domain.player import PlayerState
from musicmatch.services.audio_decoder import AudioDecoder
from musicmatch.services.audio_decoder import AudioDecodeError, PcmFormat, PcmStream
from musicmatch.services.mixer import TransitionMixer, to_stereo
from musicmatch.services.player import MiniaudioOutput, PlayerService, _find_sound
from musicmatch.storage.playback_store import SQLitePlaybackStore
from musicmatch.storage.sqlite_repo import SQLiteTrackRepository
from test_player_service import FakeOutput, kinds, wait_for

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="needs FFmpeg")


def wav_decoder():
    return AudioDecoder(ffmpeg_path=None, use_miniaudio=False, timeout_seconds=None)


def as_recorded(samples):
    """The samples as a 16-bit WAV file gives them back, in stereo."""
    pcm = (np.clip(samples, -1, 1) * 32767.0).astype("<i2").astype(np.float32) / 32768.0
    return np.repeat(pcm[:, None], 2, axis=1)


def make_track(path, name, seconds, bpm=100.0, key="A minor", **facts):
    values = dict(id=f"trk_{name}", title=name, artist="Tester", album="", genre="", duration_seconds=seconds, bitrate_kbps=1411,
                  bpm=bpm, bpm_source="tag", musical_key=key, file_path=str(path))
    return Track(**{**values, **facts})


@pytest.fixture
def tracks(tmp_path):
    """Factory: a song on disk. Short, so the tests are: 24 s hold a transition at each end."""

    def make(name, bpm=120.0, pattern="house", seconds=24, key="A minor", channels=2, marker=MARKER_A, tail_silence=0.0, **facts):
        samples, _ = song(bpm, seconds, pattern, seed=sum(name.encode()), marker=marker, tail_silence=tail_silence)
        path = write_wav(tmp_path / f"{name}.wav", samples, channels=channels)
        return make_track(path, name, samples.size / SR, bpm, key, **facts)

    return make


@pytest.fixture
def recorded():
    """Factory: a player in mix mode on a recording device."""
    players = []

    def make(decoder=None, mix=True, **kwargs):
        output = RecordingOutput()
        player = PlayerService(decoder=decoder or wav_decoder(), output=output, volume=100, tick_seconds=0.02, **kwargs)
        output.player = player
        events = []
        player.add_listener(events.append)
        if mix:
            player.set_mix(True)
        players.append(player)
        return player, output, events

    yield make
    for player in players:
        player.shutdown()


def play_all(player, events, *queue, timeout=90.0):
    for track in queue:
        player.queue_add_last(track)
    player.play_queue()
    assert wait_for(lambda: "QUEUE_ENDED" in kinds(events), timeout=timeout)


def started(events):
    return [(e.track.title, e.message) for e in events if e.kind == "TRACK_STARTED"]


def longest_silence(audio, seconds_at_the_end=0.5):
    """Longest run without sound, in seconds (10 ms steps), not counting what follows the last track."""
    step = SR // 100
    levels = np.abs(audio[: audio.shape[0] // step * step]).reshape(-1, step * audio.shape[1]).max(axis=1)
    sounding = np.nonzero(levels > 1e-3)[0]
    inside = levels[sounding[0]:sounding[-1] + 1] <= 1e-3
    longest = run = 0
    for quiet in inside:
        run = run + 1 if quiet else 0
        longest = max(longest, run)
    return longest / 100


def find_in(recording, passage):
    """Frame of the recording where a passage of a song starts, bit for bit."""
    left, first = recording[:, 0], passage[:8, 0]
    places = np.nonzero(np.all([left[n:left.size - 8 + n] == value for n, value in enumerate(first)], axis=0))[0]
    exact = [p for p in places if np.array_equal(recording[p:p + passage.shape[0]], passage)]
    assert len(exact) == 1, f"the passage is {len(exact)} times in the recording"
    return int(exact[0])


# ----------------------------------------------------------------------
# A whole set, recorded and measured
# ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def a_set(tmp_path_factory):
    """Five songs: close tempos, clashing keys, tempos too far apart, silences and a fade-out between them."""
    folder = tmp_path_factory.mktemp("set")
    songs = [
        dict(bpm=100, pattern="rock", marker=MARKER_A),
        dict(bpm=104, pattern="funk", marker=MARKER_B, lead_in=1.0, tail_silence=2.0),
        dict(bpm=98, pattern="house", marker=MARKER_A, lead_in=0.4, fade_out=6.0, tail_silence=2.0),
        dict(bpm=101, pattern="breaks", marker=MARKER_B, lead_in=0.3),
        dict(bpm=125, pattern="rock", marker=MARKER_A),
    ]
    keys = ["A minor", "E minor", "A minor", "Eb minor", "Eb minor"]
    originals, queue = [], []
    for n, (facts, key) in enumerate(zip(songs, keys)):
        samples, _ = song(seconds=40, seed=n, peak=0.98, **facts)
        originals.append(as_recorded(samples))
        path = write_wav(folder / f"{n}.wav", samples)
        queue.append(make_track(path, str(n), samples.size / SR, facts["bpm"], key))
    output, events = RecordingOutput(), []
    player = PlayerService(decoder=wav_decoder(), output=output, volume=100, tick_seconds=0.02)
    output.player = player
    player.add_listener(events.append)
    player.set_mix(True)
    play_all(player, events, *queue)
    player.shutdown()
    return output, events, originals


def test_the_set_plays_through_one_device_with_the_expected_transitions(a_set):
    output, events, _ = a_set
    assert len(output.handles) == 1
    assert started(events) == [
        ("0", None),
        ("1", "mixagem de 16 batidas, 100 → 104 BPM"),
        ("2", "mixagem de 16 batidas, 104 → 98 BPM"),
        ("3", "mixagem de 4 batidas, 98 → 101 BPM"),  # A minor and Eb minor do not go together
        ("4", "transição suave de 2,5 s"),  # 101 and 125 BPM
    ]
    assert kinds(events).count("TRACK_FINISHED") == kinds(events).count("PLAY_COUNTED") == 5
    assert not [e for e in events if e.kind.endswith("ERROR") or e.kind == "TRACK_MISSING"]


def test_the_set_has_no_gaps_and_no_clipping(a_set):
    output, _, originals = a_set
    assert longest_silence(output.audio) == 0.0  # not even 10 ms, although the songs have seconds of silence
    assert np.abs(output.audio).max() <= 1.0


def untouched(audio, original):
    """(first, last) frames of the recording where a song is its file, bit for bit, around the song's middle."""
    middle = original.shape[0] // 2
    place = find_in(audio, original[middle:middle + SR])  # a whole second: shorter passages of a song do repeat
    after = audio[place:place + original.shape[0] - middle] == original[middle:middle + audio.shape[0] - place]
    before = audio[max(0, place - middle):place][::-1] == original[max(0, middle - place):middle][::-1]
    lengths = [int(np.argmin(same)) if not same.all() else same.size for same in (before.all(axis=1), after.all(axis=1))]
    return place - lengths[0], place + lengths[1]


def test_outside_the_transitions_every_sample_is_the_original(a_set):
    output, _, originals = a_set
    for n, original in enumerate(originals):
        first, last = untouched(output.audio, original)
        assert last - first >= original.shape[0] - 25 * SR, n  # a transition of up to 10 s at each end, and silences
    assert first > 0 and last >= output.audio.shape[0] - 1024  # the last song plays to its very end


def test_the_beats_of_the_set_are_aligned_in_every_mix(a_set):
    output, _, originals = a_set
    places = [untouched(output.audio, original) for original in originals]
    for n, beats in enumerate([12, 12, 2]):
        offsets = np.abs(beat_offsets(output.audio[places[n][1]:places[n + 1][0]]))
        assert offsets.size >= beats and offsets.max() < 0.015 and np.median(offsets) < 0.005, (n, offsets)


# ----------------------------------------------------------------------
# The queue changes, the listener intervenes
# ----------------------------------------------------------------------


def successor_of(player):
    session = player._session
    return session.successor.track.title if session is not None and session.successor is not None else None


def test_changing_the_queue_replaces_the_prepared_transition(tracks):
    """In real time, so there is time to change one's mind."""
    player = PlayerService(decoder=wav_decoder(), output=FakeOutput(speed=1.0), volume=100, tick_seconds=0.02)
    player.set_mix(True)
    a, b, c = tracks("a", seconds=80), tracks("b"), tracks("c")  # a long one, for slow machines: it is not played out
    for track in (a, b):
        player.queue_add_last(track)
    player.play_queue()
    try:
        assert wait_for(lambda: successor_of(player) == "b", timeout=20)
        stale = player._session.successor
        player.queue_add_next(c)  # plays right after a, before b
        assert successor_of(player) is None and stale.cancel.is_set()
        assert wait_for(lambda: successor_of(player) == "c", timeout=20)
        player.queue_remove("trk_c")
        assert wait_for(lambda: successor_of(player) == "b", timeout=20)
        player.set_mix(False)
        assert successor_of(player) is None and player._mix_job is None
        player.queue_clear()
        player.set_mix(True)
        time.sleep(0.1)
        assert player._mix_job is None  # nothing follows
    finally:
        player.shutdown()


def test_a_queue_changed_in_the_instant_of_the_handover_ends_up_in_the_order_heard(tracks, recorded):
    player, _, _ = recorded(mix=False)
    a, b, c = tracks("a"), tracks("b"), tracks("c")
    for track in (a, c, b):  # c was added as next while b was already taking over
        player.queue_add_last(track)
    player._mix, player._cursor, player._current_entry, player._continue_queue = True, 1, None, True
    session = MagicMock(track=b)
    player._enter_queue_at(session)
    assert [t.title for t in player.status().queue] == ["a", "b", "c"]
    assert (player._current_entry, player._cursor) == (1, 2)  # b plays, c is next
    gone = MagicMock(track=tracks("gone"))
    player._enter_queue_at(gone)  # removed from the queue in that instant: it plays outside it
    assert player._current_entry is None and player._continue_queue and player._cursor == 2


def test_next_switches_at_once_and_mixing_goes_on_from_there(tracks):
    output = FakeOutput(speed=1.0)
    player = PlayerService(decoder=wav_decoder(), output=output, volume=100, tick_seconds=0.02)
    events = []
    player.add_listener(events.append)
    player.set_mix(True)
    for name, seconds in (("a", 80), ("b", 36), ("c", 24)):
        player.queue_add_last(tracks(name, seconds=seconds))
    player.play_queue()
    try:
        assert wait_for(lambda: successor_of(player) == "b", timeout=20)
        prepared = player._session.successor
        player.next()
        assert player.status().current.title == "b" and player.status().position_seconds < 0.5
        assert started(events)[-1] == ("b", None) and len(output.handles) == 2  # not the mixed version of b
        assert prepared.cancel.is_set() and player._session is not prepared
        assert wait_for(lambda: successor_of(player) == "c", timeout=20)
        output.speed = 20.0  # the rest of b is of no interest
        assert wait_for(lambda: started(events)[-1][0] == "c", timeout=25)
        assert "mixagem" in started(events)[-1][1] and len(output.handles) == 2
    finally:
        player.shutdown()


def test_pausing_inside_a_transition_resumes_the_new_track_where_it_was(tracks):
    output = FakeOutput(speed=1.0)
    player = PlayerService(decoder=wav_decoder(), output=output, volume=100, tick_seconds=0.02)
    events = []
    player.add_listener(events.append)
    player.set_mix(True)
    for name in ("a", "b"):
        player.queue_add_last(tracks(name, seconds=60))
    player.play_queue()
    try:
        assert wait_for(lambda: successor_of(player) == "b", timeout=20)
        output.speed = 20.0  # up to the transition
        assert wait_for(lambda: len(started(events)) == 2, timeout=40)
        output.speed = 4.0
        assert player.pause() is True
        status = player.status()
        assert status.current.title == "b" and 0 <= status.position_seconds < 8 and status.current_index == 1
        assert output.handles[0]._closed.is_set() and "STOPPED" not in kinds(events)
        assert player.resume() is True and len(output.handles) == 2
        assert wait_for(lambda: player.status().position_seconds > status.position_seconds + 1)
        assert player.status().current.title == "b"
    finally:
        player.shutdown()


@pytest.mark.parametrize("mode", ["repeat", "consume"])
def test_with_the_other_queue_modes(tracks, recorded, mode):
    player, output, events = recorded()
    getattr(player, f"set_{mode}")(True)
    for name in ("a", "b"):
        player.queue_add_last(tracks(name))
    player.play_queue()
    if mode == "repeat":
        assert wait_for(lambda: len(started(events)) >= 4, timeout=90)
        player.stop()
        assert [title for title, _ in started(events)][:4] == ["a", "b", "a", "b"] and "QUEUE_REPEATED" in kinds(events)
        assert len(output.handles) == 1
    else:
        assert wait_for(lambda: "QUEUE_ENDED" in kinds(events), timeout=60)
        assert player.status().queue == [] and len(output.handles) == 1


def test_outcomes_counts_and_the_mode_are_saved(tracks, recorded, tmp_path):
    db = str(tmp_path / "musicmatch.db")
    repo = SQLiteTrackRepository(db_path=db)
    queue = [tracks(name) for name in ("a", "b", "c")]
    for track in queue:
        repo.insert_track(track)
    store = SQLitePlaybackStore(db)
    player, _, events = recorded(store=store)
    play_all(player, events, *queue)
    assert [(row[0], row[3]) for row in reversed(store.recent_history())] == [(f"trk_{n}", "FINISHED") for n in "abc"]
    assert [repo.get_track(t.id).play_count for t in queue] == [1, 1, 1]  # 24 s songs, heard from transition to transition
    player.shutdown()
    assert store.load_session().mix is True
    restarted, _, _ = recorded(store=store, mix=False)
    assert restarted.mix is True and restarted.status().mix is True
    store.close()
    repo.close()


def test_mix_mode_is_off_by_default_and_then_nothing_changes(tracks, recorded):
    player, output, events = recorded(mix=False)
    assert player.mix is False
    play_all(player, events, tracks("a", seconds=12), tracks("b", seconds=12))
    assert len(output.handles) == 2 and started(events) == [("a", None), ("b", None)]


# ----------------------------------------------------------------------
# Files that make it difficult
# ----------------------------------------------------------------------


def test_unavailable_tracks_are_skipped_without_a_gap(tracks, recorded):
    from pathlib import Path

    player, output, events = recorded()
    a, gone, b = tracks("a"), tracks("gone"), tracks("b")
    for track in (a, gone, b):
        player.queue_add_last(track)
    Path(gone.file_path).unlink()
    play_all(player, events)
    assert [title for title, _ in started(events)] == ["a", "b"] and len(output.handles) == 1
    assert [e.track.title for e in events if e.kind == "TRACK_MISSING"] == ["gone"]
    assert longest_silence(output.audio) == 0.0


def test_a_broken_next_track_is_reported_and_skipped_as_always(tracks, recorded, tmp_path):
    player, _, events = recorded()
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"RIFF....WAVEjunk-not-audio")
    play_all(player, events, tracks("a"), make_track(broken, "broken", 24.0), tracks("b"))
    assert [title for title, _ in started(events)] == ["a", "b"]
    assert [e.track.title for e in events if e.kind == "TRACK_ERROR"] == ["broken"]


class ShiftedSeeks(AudioDecoder):
    """A decoder that lands somewhere else when it seeks, as with some damaged or headerless files."""

    shift = 0.0

    def open(self, file_path, cancel_event=None, start_seconds=0.0):
        return super().open(file_path, cancel_event, max(0.0, start_seconds + self.shift) if start_seconds else 0.0)


@pytest.mark.parametrize("shift,transition", [(0.01, "mixagem de 16 batidas, 120 → 120 BPM"), (-7.3, None)])
def test_inaccurate_seeking_is_corrected_or_avoided(tracks, recorded, shift, transition):
    """The ending is read by seeking. A little off: the seam moves. Far off: the next track simply follows."""
    decoder = ShiftedSeeks(ffmpeg_path=None, use_miniaudio=False, timeout_seconds=None)
    decoder.shift = shift
    player, output, events = recorded(decoder=decoder)
    a, b = tracks("a", seconds=90), tracks("b", seconds=30, marker=MARKER_B)
    play_all(player, events, a, b)
    assert started(events) == [("a", None), ("b", transition)] and len(output.handles) == 1
    assert longest_silence(output.audio) == 0.0
    original = as_recorded(song(120.0, 90, "house", seed=sum(b"a"))[0])
    heard = output.audio[: original.shape[0]]
    first_change = int(np.argmax(np.any(heard != original[: heard.shape[0]], axis=1)))
    if transition is None:
        assert first_change >= original.shape[0] - 1 or np.array_equal(heard, original)  # all of it, to its last sample
    else:
        jump = np.abs(np.diff(output.audio[first_change - 50:first_change + 50], axis=0)).max()
        assert jump <= np.abs(np.diff(original, axis=0)).max()  # no click where the clip takes over


@pytest.mark.parametrize("duration,mixed", [(0.0, True), (45.0, True), (8.0, False), (600.0, False)])
def test_a_wrong_duration_in_the_catalog(tracks, recorded, duration, mixed):
    """Unknown or not far off: a normal transition. Hopeless: the next track follows, still without a gap."""
    player, output, events = recorded()
    play_all(player, events, tracks("a").model_copy(update={"duration_seconds": duration}), tracks("b"))
    assert [title for title, _ in started(events)] == ["a", "b"] and len(output.handles) == 1
    assert bool(started(events)[1][1]) == mixed and longest_silence(output.audio) == 0.0


def test_mono_and_stereo_files_share_the_device(tracks, recorded):
    player, output, events = recorded()
    play_all(player, events, tracks("mono", channels=1), tracks("stereo"))
    assert len(output.handles) == 1 and output.audio.shape[1] == 2 and longest_silence(output.audio) == 0.0


def test_a_track_started_before_the_mode_was_turned_on(tracks, recorded):
    """A mono device cannot play the stereo track that follows: that one change has the old gap."""
    player, output, events = recorded(mix=False)
    for track in (tracks("mono", channels=1), tracks("b"), tracks("c")):
        player.queue_add_last(track)
    player.play_queue()
    player.set_mix(True)
    assert wait_for(lambda: "QUEUE_ENDED" in kinds(events), timeout=60)
    assert [t for t, _ in started(events)] == ["mono", "b", "c"] and len(output.handles) == 2


def test_very_short_tracks_follow_one_another(tracks, recorded, tmp_path):
    player, output, events = recorded()
    queue = []
    for n in range(4):
        path = write_wav(tmp_path / f"short{n}.wav", 0.5 * np.sin(2 * np.pi * (300 + 100 * n) * np.arange(SR) / SR))
        queue.append(make_track(path, f"short{n}", 1.0))
    play_all(player, events, *queue)
    assert [t for t, _ in started(events)] == [f"short{n}" for n in range(4)]
    assert len(output.handles) == 1 and longest_silence(output.audio) == 0.0


def test_a_failure_of_the_mixer_never_stops_the_music(tracks, recorded):
    mixer = MagicMock(spec=TransitionMixer)
    mixer.prepare.side_effect = RuntimeError("a bug")
    player, output, events = recorded(mixer=mixer)
    play_all(player, events, tracks("a"), tracks("b"))
    assert [t for t, _ in started(events)] == ["a", "b"]
    assert len(output.handles) == 2  # as without mix mode


@needs_ffmpeg
def test_compressed_files_through_ffmpeg(recorded, tmp_path):
    queue, encoders = [], []
    for n, (extension, options) in enumerate([("mp3", ["-b:a", "192k"]), ("m4a", ["-b:a", "192k"]), ("flac", [])]):
        samples, _ = song(100 + 2 * n, 28, "rock", seed=n, marker=(MARKER_A, MARKER_B)[n % 2])
        path = tmp_path / f"{n}.{extension}"
        raw = tmp_path / f"{n}.raw"
        samples.astype("<f4").tofile(raw)
        encoders.append(subprocess.Popen([FFMPEG, "-nostdin", "-y", "-loglevel", "error", "-f", "f32le", "-ar", str(SR), "-ac", "1",
                                          "-i", str(raw), "-ac", "2", *options, str(path)]))
        queue.append(make_track(path, str(n), 28.0, 100.0 + 2 * n))
    assert [encoder.wait(timeout=60) for encoder in encoders] == [0] * len(queue)
    player, output, events = recorded(decoder=AudioDecoder(timeout_seconds=None))
    play_all(player, events, *queue, timeout=120)
    assert [message.split(",")[0] for _, message in started(events)[1:]] == ["mixagem de 16 batidas"] * 2
    assert len(output.handles) == 1 and longest_silence(output.audio) == 0.0
    assert np.abs(beat_offsets(output.audio[14 * SR:34 * SR], threshold=0.3)).max() < 0.02  # the first one, under MP3 and AAC


def test_a_transition_at_the_very_end_of_a_file_is_not_taken_for_a_wrong_seek(tracks, caplog):
    """A cut takes place in the last 50 ms of the track: there is hardly anything after it to compare with."""
    player = PlayerService(decoder=wav_decoder(), output=FakeOutput(speed=8.0), volume=100, tick_seconds=0.01)
    events = []
    player.add_listener(events.append)
    player.set_mix(True)
    for name in ("a", "b"):
        player.queue_add_last(tracks(name, seconds=13))  # too short for anything but a cut, once preparing has taken its share
    player.play_queue()
    try:
        assert wait_for(lambda: len(started(events)) == 2, timeout=20)
        assert "not accurate" not in caplog.text
    finally:
        player.shutdown()


# ----------------------------------------------------------------------
# Real time
# ----------------------------------------------------------------------


def test_preparing_a_transition_does_not_starve_a_device_in_real_time(tracks):
    """miniaudio's null device asks for samples at the pace of a sound card while the mixer works."""
    sound = []

    class Listening(MiniaudioOutput):
        def open(self, sample_rate, channels, pull):
            def heard(frames):
                block = pull(frames)
                sound.append(bool(np.abs(block).max() > 1e-4))
                return block

            return super().open(sample_rate, channels, heard)

    player = PlayerService(decoder=wav_decoder(), output=Listening(backend="null"), volume=100)
    events = []
    player.add_listener(events.append)
    player.set_mix(True)
    for name in ("a", "b"):
        player.queue_add_last(tracks(name))
    player.play_queue()
    try:
        assert wait_for(lambda: len(started(events)) == 2, timeout=45)
        time.sleep(2.0)
        assert started(events)[1] == ("b", "mixagem de 16 batidas, 120 → 120 BPM")
        assert player.state == PlayerState.PLAYING and all(sound) and len(sound) > 100
    finally:
        player.shutdown()


# ----------------------------------------------------------------------
# Checking the seam
# ----------------------------------------------------------------------


def test_find_sound():
    rng = np.random.default_rng(0)
    area = rng.normal(0, 0.1, 10_000)
    assert _find_sound(area, area[3000:5000]) == 3000
    assert _find_sound(area, rng.normal(0, 0.1, 2000)) is None
    assert _find_sound(np.zeros(10_000), np.zeros(2000)) == 4000  # silence fits where it is
    assert _find_sound(area, np.zeros(2000)) is None
    tone = np.sin(2 * np.pi * 441 * np.arange(10_000) / SR)
    assert _find_sound(tone, tone[4000:6000]) == 4000  # not one of the equal periods around it


# ----------------------------------------------------------------------
# The command, the screens and older catalogs
# ----------------------------------------------------------------------


def test_the_command_toggles_and_explains_itself(capsys):
    from unittest.mock import patch

    from musicmatch.commands.base import CommandContext
    from musicmatch.commands.registry import CommandRegistry
    from musicmatch.ui.renderer import ConsoleUI

    player = PlayerService(output=MagicMock())
    ctx = CommandContext(ui=ConsoleUI(), agent=None, db=MagicMock(), registry=None)
    with patch("musicmatch.services.player.get_player_service", return_value=player):
        registry = CommandRegistry()
        for line, expected in (("/queue-mix", True), ("/queue-mix", False), ("/queue-mix on", True), ("/queue-mix on", True),
                               ("/queue-mix maybe", True), ("/queue-mix off", False)):
            registry.dispatch(line, ctx)
            assert player.mix is expected
        out = capsys.readouterr().out
        assert "Mixagem: ligada" in out and "Mixagem: desligada" in out and "Uso: /queue-mix [on|off]" in out
    player.shutdown()


def test_the_screens_show_the_mode_and_the_transition(capsys):
    from musicmatch.domain.player import PlayerEvent, PlayerStatus
    from musicmatch.ui.renderer import ConsoleUI

    ui, track = ConsoleUI(), make_track("/music/a.mp3", "Alpha", 200.0)
    ui.render_player_event(PlayerEvent(kind="TRACK_STARTED", state=PlayerState.PLAYING, track=track, background=True,
                                       message="mixagem de 16 batidas, 100 → 104 BPM"))
    ui.render_player_event(PlayerEvent(kind="TRACK_STARTED", state=PlayerState.PLAYING, track=track))
    ui.render_player_status(PlayerStatus(state=PlayerState.STOPPED, volume=80, queue=[track], mix=True))
    ui.render_player_status(PlayerStatus(state=PlayerState.STOPPED, volume=80, mix=True))
    ui.render_saved_playback(3, None, 0.0, mix=True)
    out = capsys.readouterr().out
    assert "16 batidas, 100 → 104 BPM" in out and out.count("Tocando agora") == 2
    assert "mixagem: ligada" in out and "/queue-mix off para desligar" in out and "3 faixa(s) · 🎚️  Mixagem" in out


def test_a_catalog_from_before_the_mixer_gains_the_mode_switched_off(tmp_path):
    import sqlite3

    db = str(tmp_path / "old.db")
    SQLitePlaybackStore(db).close()
    conn = sqlite3.connect(db)
    conn.execute("ALTER TABLE player_session DROP COLUMN mix_mode")
    conn.execute("INSERT INTO player_session (id, volume) VALUES (1, 55)")
    conn.commit()
    conn.close()
    store = SQLitePlaybackStore(db)
    assert store.load_session().mix is False and store.load_session().volume == 55
    store.save_session(None, 0.0, 0.0, False, volume=55, mix=True)
    assert store.load_session().mix is True
    store.close()



def test_a_next_track_that_ends_before_the_player_catches_up_still_moves_the_queue_on(tracks, tmp_path):
    """The next track may end (or fail) between taking over the device and the player making it the current one.
    Its end must not be lost as stale: the queue goes on (OCR on #69)."""
    output = FakeOutput(speed=1.0)
    player = PlayerService(decoder=wav_decoder(), output=output, volume=100, tick_seconds=0.02)
    events = []
    player.add_listener(events.append)
    player.set_mix(True)
    path = write_wav(tmp_path / "short.wav", 0.5 * np.sin(2 * np.pi * 440 * np.arange(SR) / SR))
    for track in (tracks("a", seconds=80), make_track(path, "b", 1.0), tracks("c")):
        player.queue_add_last(track)
    gate = threading.Event()
    player.play_queue()
    try:
        assert wait_for(lambda: successor_of(player) == "b", timeout=20)
        first, second = player._session, player._session.successor
        player._tick_seconds = 3600.0  # no tick catches up with the handover in between
        time.sleep(0.2)
        reported = threading.Event()
        first_end, second_end = first._on_end, second._on_end
        first._on_end = lambda session: (gate.wait(20), first_end(session))
        second._on_end = lambda session: (second_end(session), reported.set())
        output.speed = 50.0
        assert reported.wait(20)  # b ended, and said so, before the end of a was handled
        gate.set()
        assert wait_for(lambda: [t for t, _ in started(events)] == ["a", "b", "c"], timeout=10)
    finally:
        gate.set()
        player.shutdown()



@pytest.mark.parametrize("mix", [False, True])
def test_a_file_without_a_single_sample_is_reported_and_not_counted(tracks, recorded, tmp_path, mix):
    """It used to 'finish' at once, count as played and enter the history as heard to the end (OCR on #69)."""
    empty = tmp_path / "empty.wav"
    with wave.open(str(empty), "wb") as file:
        file.setnchannels(2)
        file.setsampwidth(2)
        file.setframerate(SR)
    player, _, events = recorded(mix=mix)
    play_all(player, events, tracks("a"), make_track(empty, "empty", 24.0), tracks("b"))
    assert [title for title, _ in started(events)] == ["a", "b"]
    assert [e.track.title for e in events if e.kind == "TRACK_ERROR"] == ["empty"]
    assert "empty" not in [e.track.title for e in events if e.kind == "PLAY_COUNTED"]


def test_following_closes_the_file_when_it_cannot_be_read(tmp_path):
    closed = []

    class Broken(PcmStream):
        def chunks(self):
            raise AudioDecodeError("broken in the middle")
            yield  # a generator

        def close(self):
            closed.append(True)

    decoder = MagicMock()
    decoder.open.return_value = Broken(PcmFormat(SR, 2))
    with pytest.raises(AudioDecodeError):
        TransitionMixer(decoder).follow(make_track(tmp_path / "x.wav", "x", 24.0), SR, threading.Event())
    assert closed == [True]


def test_more_than_two_channels_become_two():
    six = np.arange(12, dtype=np.float32).reshape(2, 6)
    assert to_stereo(six).tolist() == [[0, 1], [6, 7]]
    assert to_stereo(np.ones((3, 1), dtype=np.float32)).shape == (3, 2)
