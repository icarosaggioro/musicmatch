"""CuratorService on a real catalog database: features, history, missing files, copies, words and /why (ADR 0024)."""

import time

import numpy as np
import pytest

from curation_library import catalog_track, plain_track, synthetic_tracks
from musicmatch.curator.request import RequestError
from musicmatch.domain.analysis import ANALYSIS_VERSION, AudioFeatures, TrackAnalysis
from musicmatch.services.curator import CuratorService
from musicmatch.storage.playback_store import SQLitePlaybackStore
from musicmatch.storage.sqlite_repo import SQLiteTrackRepository


def fingerprint(seed: int, flipped: float = 0.0) -> bytes:
    """A random fingerprint; `flipped` is the share of its bits changed, as a re-encode does."""
    rng = np.random.default_rng(seed)
    bits = rng.integers(0, 2, size=600 * 32, dtype=np.uint8)
    noise = np.random.default_rng(seed + 10_000).random(bits.size) < flipped
    return np.packbits(bits ^ noise, bitorder="little").tobytes()


def analysis_of(f, blob=None, version=ANALYSIS_VERSION, **stamp):
    features = AudioFeatures(
        duration_seconds=f.seconds, sample_rate=44100, channels=2, decoder="ffmpeg", integrated_lufs=f.lufs,
        loudness_range_lu=f.loudness_range, bpm=f.bpm, bpm_confidence=f.bpm_confidence, camelot_key=f.camelot,
        onset_density=f.density, brightness_hz=f.brightness, curve_fullness=f.fullness, start_lufs=f.start_lufs,
        end_lufs=f.end_lufs, fingerprint_algorithm="mmfp1", fingerprint_hash=f.fingerprint_hash, fingerprint=blob,
    )
    return TrackAnalysis(track_id=f.track_id, analysis_version=version, features=features,
                         **{"source_mtime": 1.0, "source_size": 1000, **stamp})


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "musicmatch.db")


@pytest.fixture
def repo(db_path):
    r = SQLiteTrackRepository(db_path=db_path)
    yield r
    r.close()


@pytest.fixture
def add(repo, tmp_path):
    """Catalogs tracks with an (empty) file on disk each and their analysis."""

    def make(tracks, blobs=None, **catalog):
        entries = []
        for f in tracks:
            path = tmp_path / f"{f.track_id}.mp3"
            path.touch()
            entries.append(catalog_track(f, file_path=str(path), **catalog))
        repo.insert_batch(entries)
        repo.save_analyses([analysis_of(f, (blobs or {}).get(f.track_id)) for f in tracks])
        return entries

    return make


@pytest.fixture
def service(repo):
    return CuratorService(repo)


def picked(result):
    return [t.id for t in result.tracks]


def test_ten_thousand_tracks_from_the_database_within_five_seconds(repo, service, monkeypatch):
    """The success bar of ADR 0023 through the service: reading, planning, checking and saving."""
    monkeypatch.setattr("musicmatch.services.curator.is_track_available", lambda track: True)  # feature data, no files
    tracks = synthetic_tracks(10_000)
    repo.insert_batch([catalog_track(f) for f in tracks])
    repo.save_analyses([analysis_of(f) for f in tracks])
    started = time.perf_counter()
    result = service.curate("calm, 90-110 bpm, build to energetic over 40 min")
    assert time.perf_counter() - started < 5.0
    assert result.report.ok and 38 <= result.report.minutes <= 42 and result.report.harmonic_share >= 0.9
    assert result.candidates > 1000 and result.pending_analysis == 0


def test_only_current_analyses_take_part(repo, service, add):
    tracks = [plain_track(n) for n in range(16)]
    add(tracks)
    repo.conn.execute("UPDATE tracks SET status = 'MISSING' WHERE id = ?", (tracks[0].track_id,))
    repo.conn.execute("UPDATE tracks SET file_size = 5 WHERE id = ?", (tracks[1].track_id,))  # modified since
    repo.save_analyses([analysis_of(tracks[2], version=ANALYSIS_VERSION - 1),
                        TrackAnalysis(track_id=tracks[3].track_id, status="ERROR", source_mtime=1.0, source_size=1000)])
    assert {f.track_id for f in service.store.load_features()} == {t.track_id for t in tracks[4:]}
    result = service.curate("100 bpm, 40 min")
    assert not set(picked(result)) & {t.track_id for t in tracks[:4]}
    assert result.pending_analysis == 2


def test_a_tempo_tag_wins_over_the_measurement(repo, service, add):
    add([plain_track(1, bpm=100.0)], bpm_source="tag")
    repo.conn.execute("UPDATE track_analysis SET bpm = 200")
    assert [(f.bpm, f.bpm_is_tag) for f in service.store.load_features()] == [(100.0, True)]
    repo.conn.execute("UPDATE tracks SET bpm_source = 'default', bpm = 120")  # a placeholder is not a tempo
    assert [(f.bpm, f.bpm_is_tag) for f in service.store.load_features()] == [(200.0, False)]
    repo.conn.execute("UPDATE track_analysis SET bpm = NULL")
    assert service.store.load_features()[0].bpm is None


def test_missing_files_are_left_out_and_counted(service, add):
    entries = add([plain_track(n) for n in range(30)])
    from pathlib import Path

    gone = set(picked(service.curate("100 bpm, 40 min")))
    for entry in entries:
        if entry.id in gone:
            Path(entry.file_path).unlink()
    result = service.curate("100 bpm, 40 min")
    assert result.report.ok and not set(picked(result)) & gone
    assert result.missing_files == 10


def test_reencoded_copies_are_recognised_by_their_fingerprints(service, add):
    """Other tags, other bits, same recording: only comparing the fingerprints reveals it."""
    tracks, blobs = [], {}
    for n in range(10):
        for copy in (0, 1):
            f = plain_track(n + 100 * copy, lufs=-30 + n / 10, title=f"Title {n}-{copy}", fingerprint_hash=f"hash-{n}-{copy}")
            tracks.append(f)
            blobs[f.track_id] = fingerprint(n, flipped=0.08 * copy)
    add(tracks, blobs)
    result = service.curate("100 bpm, 40 min")
    assert result.report.ok
    assert len({t.title.split("-")[0] for t in result.tracks}) == 10
    assert service.curate("100 bpm, 60 min").picks == []  # 80 min of files, 40 of music


def test_the_history_shapes_the_next_set(db_path, service, add):
    add([plain_track(n) for n in range(60)])
    first = picked(service.curate("100 bpm, 40 min"))
    assert picked(service.curate("100 bpm, 40 min")) == first  # same library, same history, same day
    store = SQLitePlaybackStore(db_path)
    try:
        for track_id in first:
            store.record_outcome(track_id, 240.0, "FINISHED")
        assert not set(picked(service.curate("100 bpm, 40 min"))) & set(first)  # they rest
        store._conn.execute("UPDATE play_history SET played_at = datetime('now', '-10 days')")
        store._conn.commit()
        assert set(picked(service.curate("100 bpm, 40 min"))) == set(first)  # rested, and liked
    finally:
        store.close()


def test_an_impossible_request_names_the_constraint(service, add):
    add([plain_track(n) for n in range(12)])
    result = service.curate("170-180 bpm, 40 min")
    assert result.picks == [] and result.report is None and result.loosen[0].constraint == "tempo"


def test_an_invalid_set_is_never_handed_out(service, add, monkeypatch):
    add([plain_track(n) for n in range(12)])
    monkeypatch.setattr("musicmatch.services.curator.plan_set", lambda request, library: [0, 1])  # a broken search
    with pytest.raises(RuntimeError, match="invalid set"):
        service.curate("100 bpm, 40 min")


# ----------------------------------------------------------------------
# /define
# ----------------------------------------------------------------------


def test_words_are_saved_used_replaced_and_removed(repo, service, add):
    add([plain_track(n) for n in range(20)])
    service.define("Foco", "100 bpm, 40 min")
    assert CuratorService(repo).curate("foco").report.minutes == pytest.approx(40)
    service.define("FOCO", "100 bpm, 20 min")
    assert [(d.word, d.constraints) for d in service.definitions()] == [("FOCO", "100 bpm, 20 min")]
    assert service.curate("foco, 40 min").request.minutes == 40
    assert service.undefine("foco") and not service.undefine("foco")
    with pytest.raises(RequestError, match="Não conheço"):
        service.curate("foco")


def test_a_word_that_does_not_work_is_not_saved(service):
    service.define("one", "calm")
    service.define("two", "one, 40 min")
    for word, constraints in (("bpm", "calm"), ("ok", "clam"), ("one", "two")):
        with pytest.raises(RequestError):
            service.define(word, constraints)
    assert [(d.word, d.constraints) for d in service.definitions()] == [("one", "calm"), ("two", "one, 40 min")]


# ----------------------------------------------------------------------
# /why
# ----------------------------------------------------------------------


def test_the_last_set_survives_a_restart_and_follows_the_catalog(db_path, repo, service, add):
    add([plain_track(n) for n in range(40)])
    result = service.curate("calm, build to energetic, 40 min")
    assert service.last_set() is None
    service.remember_set(result)
    reopened = SQLiteTrackRepository(db_path=db_path)
    try:
        last = CuratorService(reopened).last_set()
        assert last.request == result.request and last.picks == result.picks
        moved = last.picks[0].track
        reopened.relocate_track(moved.id, moved.model_copy(update={"id": "trk_moved", "file_path": "/elsewhere.mp3"}))
        reopened.delete_track(last.picks[1].track.id)
        after = CuratorService(reopened).last_set()
        assert after.picks[0].track.id == "trk_moved" and len(after.picks) == len(last.picks) - 1
    finally:
        reopened.close()


def test_why_not(repo, service, add):
    tracks = [plain_track(n) for n in range(60)]
    odd = {
        "fast": plain_track(300, bpm=150.0),
        "pulseless": plain_track(301, bpm=None, bpm_is_tag=False),
        "long": plain_track(302, seconds=1500.0),
        "loud": plain_track(303),
        "copy": plain_track(304),
        "doubtful": plain_track(305, bpm_is_tag=False, density=6.0),
    }
    entries = {t.id: t for t in add(tracks + list(odd.values()))}
    result = service.curate("relaxed, 90-110 bpm, 40 min")
    service.remember_set(result)
    original = result.tracks[0]
    repo.conn.execute("UPDATE track_analysis SET fingerprint_hash = (SELECT fingerprint_hash FROM track_analysis"
                      " WHERE track_id = ?) WHERE track_id = ?", (original.id, odd["copy"].track_id))
    last = service.last_set()

    def reasons(name):
        return " ".join(service.why_not(entries[odd[name].track_id], last))

    assert "150 BPM" in reasons("fast")
    assert "andamento reconhecível" in reasons("pulseless")
    assert "25.0 min" in reasons("long")
    assert "energia dela" in reasons("loud")
    assert "mesma gravação" in reasons("copy")
    assert "duvidoso" in reasons("doubtful") and "200" in reasons("doubtful")
    spare = next(t for t in tracks if t.track_id not in picked(result) and service.why_not(entries[t.track_id], last)[0].startswith("Ela serve"))
    assert spare
    repo.conn.execute("DELETE FROM track_analysis WHERE track_id = ?", (spare.track_id,))
    assert "/analyze" in service.why_not(entries[spare.track_id], last)[0]
    missing = entries[spare.track_id].model_copy(update={"file_path": "/gone.mp3"})
    assert "disco" in service.why_not(missing, last)[0]


def test_energy_of_a_track(service, add):
    add([plain_track(n) for n in range(11)] + [plain_track(50, lufs=None)])
    assert [service.energy_of(plain_track(n).track_id) for n in (0, 5, 10)] == pytest.approx([0, 0.5, 1])
    assert service.energy_of(plain_track(50).track_id) is None and service.energy_of("trk_nope") is None
