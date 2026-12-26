"""scripts/rate_energy.py: the owner runs it on a 0.3.3 library, so it must stand on its own (ADR 0024).

It repeats two measurements of musicmatch.dsp. The first tests here keep both copies in agreement;
ratings made with other numbers than the app's would calibrate the wrong thing.
"""

import array
import csv
import hashlib
import importlib.util
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from audio_synth import SR, silence, sine, synth_song, write_wav
from curation_library import catalog_track, plain_track
from musicmatch.curator.calibration import RATING_COLUMNS, read_ratings
from musicmatch.domain.analysis import AudioFeatures, TrackAnalysis
from musicmatch.dsp.energy import estimate_brightness, estimate_onset_density
from musicmatch.services.analysis import AcousticAnalysisService
from musicmatch.services.analyzer import AudioAnalyzer
from musicmatch.services.audio_decoder import AudioDecoder
from musicmatch.services.library import LibraryService
from musicmatch.storage.curation_repo import SQLiteCurationRepository
from musicmatch.storage.sqlite_repo import SQLiteTrackRepository

PATH = Path(__file__).resolve().parent.parent / "scripts" / "rate_energy.py"
FFMPEG = shutil.which("ffmpeg")


@pytest.fixture
def script(monkeypatch):
    spec = importlib.util.spec_from_file_location("rate_energy", PATH)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "rate_energy", module)  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


# ----------------------------------------------------------------------
# The same numbers as the app
# ----------------------------------------------------------------------


def test_it_needs_nothing_from_musicmatch():
    code = f"import runpy, sys; runpy.run_path({str(PATH)!r}); assert not [m for m in sys.modules if m.startswith('musicmatch')]"
    subprocess.run([sys.executable, "-c", code], check=True)


@pytest.mark.parametrize("rate", [44100, 48000, 11025])
@pytest.mark.parametrize("name", ["song", "fast", "quiet", "pad", "silence", "short"])
def test_measurements_are_identical_to_the_app(script, name, rate):
    t = np.arange(SR * 20) / SR
    signal = {
        "song": lambda: synth_song(seconds=30, bpm=100, seed=4), "fast": lambda: synth_song(seconds=30, bpm=174, seed=5),
        "quiet": lambda: synth_song(seconds=30, bpm=90, seed=6) * 0.01,
        "pad": lambda: np.sin(2 * np.pi * 220 * t) + np.sin(2 * np.pi * 277 * t),
        "silence": lambda: silence(12), "short": lambda: synth_song(seconds=5, seed=7),
    }[name]().astype(np.float32)  # the same samples, taken as recorded at `rate`
    low = script.to_low_rate(signal, rate)
    assert script.onset_density(low) == estimate_onset_density(signal, rate)
    assert script.brightness(low) == estimate_brightness(signal, rate)


def test_the_csv_columns_are_the_ones_calibration_reads(script):
    assert tuple(script.COLUMNS) == RATING_COLUMNS


@pytest.mark.parametrize("ffmpeg", [pytest.param(FFMPEG, marks=pytest.mark.skipif(not FFMPEG, reason="needs FFmpeg")), None])
def test_a_file_gives_the_numbers_of_analyze(script, tmp_path, ffmpeg):
    """From the file and a real catalog to the CSV's numbers, against what /analyze and the curator use."""
    music = tmp_path / "music"
    write_wav(music / "stereo.wav", synth_song(seconds=70, bpm=100, seed=1))
    write_wav(music / "mono.wav", synth_song(seconds=65, bpm=128, seed=2), channels=1)
    repo = SQLiteTrackRepository(db_path=tmp_path / "musicmatch.db")
    LibraryService(repository=repo).scan_and_ingest(str(music))
    AcousticAnalysisService(repo, AudioAnalyzer(AudioDecoder(ffmpeg_path=ffmpeg))).analyze_library()
    expected = {t.track_id: t for t in SQLiteCurationRepository(repo.conn).load_features()}
    paths = {t.file_path: t.id for t in repo.get_all_tracks()}
    found = script.candidates(script.read_catalog(tmp_path / "musicmatch.db"))
    repo.close()
    assert len(found) == 2
    for track in found:
        app = expected[paths[track.path]]
        assert script.measure(track.path, ffmpeg) == (pytest.approx(app.density, abs=0.02), pytest.approx(app.brightness, rel=0.002))
        lufs, loudness_range, bpm, full = map(float, track.known)
        assert (lufs, loudness_range, bpm) == (app.lufs, app.loudness_range, app.bpm)
        assert full == pytest.approx(app.fullness, abs=0.01)  # from the curve stored with 8 bits


# ----------------------------------------------------------------------
# A session on a catalog of version 0.3.3
# ----------------------------------------------------------------------

_sounds = {}  # what the script read from each of them
SECRETS = ("Secret Title", "Secret Artist", "secret-folder", "trk_")


@pytest.fixture
def catalog(tmp_path):
    """60 analysed tracks without the columns that came after 0.3.3, sharing three small audio files."""
    folder = tmp_path / "secret-folder"
    folder.mkdir()
    for n, bpm in enumerate((80, 100, 128)):
        write_wav(folder / f"{n}.wav", synth_song(seconds=12, bpm=bpm, seed=n))
    db = tmp_path / "musicmatch.db"
    repo = SQLiteTrackRepository(db_path=db)
    entries, analyses = [], []
    for n in range(60):
        f = plain_track(n)
        path = folder / f"copy-{n}.wav"
        path.hardlink_to(folder / f"{n % 3}.wav")
        entries.append(catalog_track(f, title=f"Secret Title {n}", artist="Secret Artist", file_path=str(path)))
        analyses.append(TrackAnalysis(track_id=f.track_id, analysis_version=1, source_mtime=1.0, source_size=1000, features=AudioFeatures(
            duration_seconds=240.0, sample_rate=44100, channels=2, decoder="ffmpeg", integrated_lufs=f.lufs, loudness_range_lu=6.0,
            bpm=100.0, bpm_confidence=0.8, fingerprint_algorithm="mmfp1", fingerprint_hash=f.fingerprint_hash,
            waveform_rms=[0.1 + 0.005 * n, 0.5, 0.5, 0.5])))
    repo.insert_batch(entries)
    repo.save_analyses(analyses)
    for column in ("onset_density", "brightness_hz", "curve_fullness", "start_lufs", "end_lufs"):
        repo.conn.execute(f"ALTER TABLE track_analysis DROP COLUMN {column}")
    repo.conn.commit()
    repo.close()
    return db


@pytest.fixture
def run(script, catalog, tmp_path, monkeypatch, capsys):
    """Runs the script with typed answers; the excerpt comes from the 12 s file, the device is replaced."""
    monkeypatch.setattr(script, "Playing", FakePlaying)
    FakePlaying.played = 0

    def session(*answers, output="ratings.csv", count=12, db=catalog):
        typed = iter(answers)

        def answer(_prompt=""):
            try:
                return next(typed)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr("builtins.input", answer)
        code = script.main([str(tmp_path / output), "--db", str(db), "--count", str(count)])
        path = tmp_path / output
        rows = list(csv.DictReader(path.read_text(encoding="utf-8").splitlines())) if path.exists() else []
        return code, rows, capsys.readouterr().out

    def once_per_sound(name, read):  # every test has the same three sounds, behind 60 file names
        def reading(path, ffmpeg):
            key = name, hashlib.md5(Path(path).read_bytes()).hexdigest()
            if key not in _sounds:
                _sounds[key] = read(path, ffmpeg)
            return _sounds[key]

        return reading

    opening = once_per_sound("opening", lambda path, ffmpeg: script.decode(path, ffmpeg, 0.0, 2.0))
    monkeypatch.setattr(script, "measure", once_per_sound("measure", script.measure))
    monkeypatch.setattr(script, "excerpt", lambda track, ffmpeg: opening(track.path, ffmpeg))
    return session


class FakePlaying:
    played = 0

    def __init__(self, samples, rate):
        assert samples.size and rate

    def __enter__(self):
        FakePlaying.played += 1

    def __exit__(self, *_exc):
        pass


def test_the_csv_holds_numbers_only(run, tmp_path):
    code, rows, out = run(*(["1", "2", "3", "4", "5", "3"] * 2))
    text = (tmp_path / "ratings.csv").read_text(encoding="utf-8")
    assert code == 0 and len(rows) == 12 and "All done" in out and text in out  # ready to paste
    header, *lines = text.splitlines()
    assert header == ",".join(RATING_COLUMNS)
    assert all(re.fullmatch(r"-?\d+\.\d\d(,\d+\.?\d*){5},[1-5]", line) for line in lines), lines
    assert not any(secret in text for secret in SECRETS)
    assert not any(secret in out.split("This is everything")[1] for secret in SECRETS)
    loudness = [float(row["loudness_lufs"]) for row in rows]
    assert loudness == sorted(loudness)  # not the order they were heard in
    library, ratings = read_ratings(tmp_path / "ratings.csv")
    assert len(library) == 12 and sorted(ratings.values()) == [1, 1, 2, 2, 3, 3, 3, 3, 4, 4, 5, 5]


def test_the_choice_covers_the_library_from_calm_to_energetic(run):
    _, rows, _ = run(*["3"] * 12)
    numbers = sorted(round((float(row["loudness_lufs"]) + 30) * 10) for row in rows)  # the track's number: its energy
    assert [n // 5 for n in numbers] == list(range(12))  # one from each twelfth of the 60


def test_the_catalog_and_the_music_are_only_read(run, catalog, tmp_path):
    def contents():
        return {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file() and p.name != "ratings.csv"}

    before = contents()
    run(*["3"] * 12)
    assert contents() == before


def test_it_works_while_musicmatch_has_the_catalog_open(run, catalog):
    app = sqlite3.connect(catalog)
    app.execute("UPDATE tracks SET play_count = 1")
    app.commit()  # still in the write-ahead log
    try:
        assert run(*["3"] * 12)[0] == 0
    finally:
        app.close()


def test_stopping_and_continuing(run):
    code, rows, out = run("1", "2", "q")
    assert code == 0 and len(rows) == 2 and "10 to go" in out
    first = {tuple(row.values()) for row in rows}
    code, rows, out = run(*["4"] * 3)  # then the input ends, as with Ctrl+C
    assert len(rows) == 5 and "7 to go" in out
    code, rows, out = run(*["5"] * 7)
    assert len(rows) == 12 and "All done" in out and first <= {tuple(row.values()) for row in rows}
    assert len({row["loudness_lufs"] for row in rows}) == 12  # nothing was asked twice
    FakePlaying.played = 0
    assert run()[0] == 0 and FakePlaying.played == 0  # complete: only shows the file


def test_a_finished_file_grows_with_a_higher_count(run):
    _, before, _ = run(*["2"] * 12)
    code, rows, out = run(*["4"] * 12, count=24)
    assert code == 0 and len(rows) == 24 and "All done" in out
    assert len({row["loudness_lufs"] for row in rows}) == 24 and sum(row["rating"] == "2" for row in rows) == len(before)


def test_going_back_corrects_the_last_rating(run):
    _, rows, _ = run("1", "5", "b", "2", "q")
    assert sorted(row["rating"] for row in rows) == ["1", "2"]
    _, rows, out = run("b", "q", output="other.csv")
    assert rows == [] and "nothing to go back to" in out


def test_skipping_offers_another_track_of_the_same_energy(run):
    _, rows, _ = run("s", "s", *["3"] * 12)
    assert len(rows) == 12
    numbers = sorted(round((float(row["loudness_lufs"]) + 30) * 10) for row in rows)
    assert [n // 5 for n in numbers] == list(range(12))


def test_enter_repeats_and_typos_are_explained(run):
    _, rows, _ = run("", "7", "x", "4", "q")
    assert [row["rating"] for row in rows] == ["4"]
    assert FakePlaying.played == 3  # the first time, the repetition, and the next track


def test_missing_and_broken_files_are_replaced(run, catalog):
    for n in range(0, 60, 2):
        (catalog.parent / "secret-folder" / f"copy-{n}.wav").unlink()
    broken = catalog.parent / "secret-folder" / "copy-1.wav"
    broken.unlink()
    broken.write_bytes(b"not audio")
    code, rows, out = run(*["3"] * 12)
    assert code == 0 and len(rows) == 12 and "could not be used" in out


def test_a_file_that_is_not_ours_is_never_overwritten(run, tmp_path):
    (tmp_path / "ratings.csv").write_text("my,own,data\n", encoding="utf-8")
    code, _, out = run("1")
    assert code == 1 and "choose another name" in out
    assert (tmp_path / "ratings.csv").read_text(encoding="utf-8") == "my,own,data\n"


def test_a_small_or_unreadable_catalog_says_what_to_do(run, tmp_path):
    assert "Run /scan and /analyze" in run(count=100)[2]
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    for db in (empty, tmp_path / "nothing.db"):
        code, _, out = run(db=db)
        assert code == 1 and "--db" in out
    assert not (tmp_path / "nothing.db").exists()



def test_a_count_below_one_is_refused(run, capsys):
    with pytest.raises(SystemExit) as exit_:
        run(count=0)
    assert exit_.value.code == 2 and "--count must be at least 1" in capsys.readouterr().err


def test_a_measurement_still_running_does_not_hold_up_the_next_track_or_quitting(script, run, monkeypatch):
    """A skipped track's measurement keeps running; the next track and 'q' must not wait for it."""
    measure, release, calls = script.measure, threading.Event(), []

    def slow_first(path, ffmpeg):
        calls.append(path)
        if len(calls) == 1:
            release.wait(10)
        return measure(path, ffmpeg)

    monkeypatch.setattr(script, "measure", slow_first)
    started = time.monotonic()
    try:
        code, rows, _ = run("s", "3", "q")
    finally:
        release.set()
    assert code == 0 and [row["rating"] for row in rows] == ["3"]
    assert time.monotonic() - started < 5

def test_the_fullest_catalog_is_found_by_itself(script, catalog, tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    shutil.copy(catalog, home / "musicmatch.db")
    sqlite3.connect(tmp_path / "empty.db").close()
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "empty.db"))  # damaged or ancient: passed over
    monkeypatch.setenv("MUSICMATCH_HOME", str(home))
    db, rows = script.choose_catalog()
    assert db == (home / "musicmatch.db").resolve() and len(rows) == 60


def test_copies_of_a_recording_are_offered_once(script, catalog):
    connection = sqlite3.connect(catalog)
    connection.execute("UPDATE track_analysis SET fingerprint_hash = 'same' WHERE track_id < ?", (plain_track(10).track_id,))
    connection.commit()
    connection.close()
    assert len(script.read_catalog(catalog)) == 51


# ----------------------------------------------------------------------
# Sound
# ----------------------------------------------------------------------


@pytest.mark.parametrize("ffmpeg", [pytest.param(FFMPEG, marks=pytest.mark.skipif(not FFMPEG, reason="needs FFmpeg")), None])
def test_the_excerpt_is_the_middle_of_the_track_at_its_own_level(script, tmp_path, ffmpeg):
    path = write_wav(tmp_path / "three.wav", np.concatenate([sine(300, 20, -6), sine(900, 20, -20), sine(300, 20, -6)]))
    samples, rate = script.excerpt(script.Candidate(str(path), 60.0, (), 0.5), ffmpeg)
    assert samples.shape == (20 * rate, 2)
    mono = samples.mean(axis=1)
    assert np.argmax(np.abs(np.fft.rfft(mono))) * rate / mono.size == pytest.approx(900, abs=1)
    assert np.abs(mono).max() == pytest.approx(10 ** (-20 / 20), rel=0.02) and abs(mono[0]) < 1e-3 and abs(mono[-1]) < 1e-3


def test_the_device_gets_the_samples_and_then_silence(script):
    samples = np.arange(1, 11, dtype=np.float32).reshape(5, 2)
    feed = script._feed(samples)
    next(feed)
    heard = np.concatenate([np.frombuffer(feed.send(3), dtype=np.float32) for _ in range(3)])
    assert heard.tolist() == [*range(1, 11), *[0] * 8]


def test_it_plays_through_a_real_device_stack(script, monkeypatch):
    monkeypatch.setenv("MUSICMATCH_AUDIO_BACKEND", "null")
    with script.Playing(np.zeros((4410, 1), dtype=np.float32), 44100):
        pass
    monkeypatch.setenv("MUSICMATCH_AUDIO_BACKEND", "nonsense")
    with pytest.raises(KeyError):
        script.Playing(np.zeros((4410, 1), dtype=np.float32), 44100)



def wav_header(channels: int) -> bytearray:
    header = bytearray(44)
    header[0:4], header[8:12], header[36:40] = b"RIFF", b"WAVE", b"data"
    header[22:24] = channels.to_bytes(2, "little")
    return header


@pytest.mark.parametrize("output", [
    pytest.param(bytes(wav_header(0)) + bytes(16), id="no channels"),
    pytest.param(bytes(wav_header(2))[:40], id="cut short"),
    pytest.param(bytes(wav_header(7)) + bytes(16), id="seven channels"),
])
def test_unreadable_ffmpeg_output_is_an_unplayable_file(script, monkeypatch, output):
    monkeypatch.setattr(script.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=output))
    with pytest.raises(script.Unplayable):
        script.decode("song.mp3", "ffmpeg", 0.0, 10.0)


def test_the_miniaudio_stream_is_closed_when_decoding_fails(script, monkeypatch):
    class Stream:
        closed = False

        def __init__(self, *_args, **_kwargs):
            self.blocks = iter([array.array("f", [0.0] * 3)])  # an odd number of samples cannot be two channels

        def __iter__(self):
            return self

        def __next__(self):
            return next(self.blocks)

        def close(self):
            Stream.closed = True

    info = type("Info", (), {"nchannels": 2, "sample_rate": 8000})()
    monkeypatch.setattr(script.miniaudio, "get_file_info", lambda path: info)
    monkeypatch.setattr(script.miniaudio, "stream_file", Stream)
    with pytest.raises(script.Unplayable):
        script.decode("song.mp3", None, 0.0, 1.0)
    assert Stream.closed
