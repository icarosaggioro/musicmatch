"""Play outcomes in the play history: finished, skipped, stopped (ADR 0024).

A play-through is one row, however many times it is paused or the application restarts, and
logging it never changes the play counters (ADR 0016).
"""

import sqlite3
from unittest.mock import MagicMock

import pytest

from musicmatch.storage.playback_store import SQLitePlaybackStore
from test_playback_persistence import add_track, db_path, make_player, repo, store  # noqa: F401 (fixtures)
from test_player_service import kinds, wait_for


def outcomes(store):
    """(track, outcome) of every play, oldest first."""
    return [(row[0], row[3]) for row in reversed(store.recent_history())]


def playing_past(player, seconds):
    return wait_for(lambda: player.status().position_seconds >= seconds, timeout=6)


def test_tracks_played_to_the_end_are_finished(store, repo, add_track):
    player, events, _ = make_player(store)
    for name in ("a", "b"):
        player.queue_add_last(add_track(name))
    player.play_queue()
    assert wait_for(lambda: "QUEUE_ENDED" in kinds(events))
    player.shutdown()
    assert outcomes(store) == [("trk_a", "FINISHED"), ("trk_b", "FINISHED")]
    assert repo.get_track("trk_a").play_count == 1 and store.total_plays() == 2


def test_an_early_skip_is_logged_without_counting_as_a_play(store, repo, add_track):
    a, b = add_track("a", (440.0,) * 4), add_track("b", (660.0,) * 4)
    player, _, _ = make_player(store, speed=1.0)
    player.queue_add_last(a)
    player.queue_add_last(b)
    player.play_queue()
    assert playing_past(player, 0.4)
    player.next()
    player.stop()
    player.shutdown()
    assert outcomes(store) == [("trk_a", "SKIPPED"), ("trk_b", "STOPPED")]
    assert 0.4 <= store.recent_history()[1][2] < 2.0  # the time really heard
    assert repo.get_track("trk_a").play_count == 0 and store.total_plays() == 0


def test_skipping_after_it_counted_closes_the_same_history_row(store, repo, add_track):
    a, b = add_track("a", (440.0,) * 5), add_track("b")
    player, events, _ = make_player(store, speed=1.0, play_count_seconds=0.5)
    player.play_track(a)
    assert wait_for(lambda: "PLAY_COUNTED" in kinds(events))
    assert outcomes(store) == [("trk_a", None)]  # counted, still open
    assert playing_past(player, 1.2)
    player.play_track(b)
    player.shutdown()
    assert outcomes(store)[0] == ("trk_a", "SKIPPED")
    assert len([o for o in outcomes(store) if o[0] == "trk_a"]) == 1
    assert store.recent_history()[-1][2] >= 1.2  # updated from the 0.5 s recorded when it counted
    assert repo.get_track("trk_a").play_count == 1


def test_restarting_the_same_track_is_not_a_skip(store, add_track):
    a = add_track("a", (440.0,) * 4)
    player, _, _ = make_player(store, speed=1.0)
    player.play_track(a)
    assert playing_past(player, 0.2)
    player.play_track(a)
    player.shutdown()
    assert outcomes(store) == [("trk_a", "STOPPED")]  # the second play-through is only paused


def test_a_paused_play_stays_open_across_a_restart_and_is_logged_once(store, repo, add_track):
    a = add_track("a", (440.0,) * 3)
    player, events, _ = make_player(store, speed=1.0, play_count_seconds=0.5)
    player.play_track(a)
    assert wait_for(lambda: "PLAY_COUNTED" in kinds(events))
    player.pause()
    player.shutdown()
    assert outcomes(store) == [("trk_a", None)]

    restarted, events, _ = make_player(store, play_count_seconds=0.5)
    restarted.resume()
    assert wait_for(lambda: "TRACK_FINISHED" in kinds(events))
    restarted.shutdown()
    assert outcomes(store) == [("trk_a", "FINISHED")]
    assert store.recent_history()[0][2] == pytest.approx(3.0, abs=0.2)
    assert repo.get_track("trk_a").play_count == 1


@pytest.mark.parametrize("leave,expected", [("next", "SKIPPED"), ("stop", "STOPPED"), ("play_queue", "SKIPPED")])
def test_leaving_a_paused_track_logs_how_it_was_left(store, add_track, leave, expected):
    a, b = add_track("a", (440.0,) * 4), add_track("b", (660.0,) * 4)
    player, _, _ = make_player(store, speed=1.0)
    player.queue_add_last(b)
    player.play_track(a)  # outside the queue
    assert playing_past(player, 0.2)
    player.pause()
    assert outcomes(store) == []
    getattr(player, leave)()
    assert outcomes(store) == [("trk_a", expected)]
    player.shutdown()


def test_a_crash_right_after_counting_does_not_lose_the_open_row(store, add_track):
    a = add_track("a", (440.0,) * 4)
    player, events, _ = make_player(store, speed=1.0, play_count_seconds=0.5)
    player._autosave_seconds = 1000.0  # only the save triggered by the count may store the row
    player.play_track(a)
    assert wait_for(lambda: "PLAY_COUNTED" in kinds(events))
    saved = store.load_session()  # what a new process would find if this one died now
    assert saved.play_counted and saved.history_id is not None
    player.shutdown()


def test_a_file_that_breaks_while_playing_has_no_outcome(store, add_track):
    player, events, _ = make_player(store, speed=1.0)
    player.play_track(add_track("a", (440.0,) * 4))
    session = player._session
    session.error = "corrupt frame"
    player._on_session_end(session)
    assert "TRACK_ERROR" in kinds(events) and outcomes(store) == []
    player.shutdown()


def test_outcomes_of_unindexed_and_moved_tracks(store, repo, add_track):
    a = add_track("a")
    store.record_outcome(a.id, 5.0, "SKIPPED")
    repo.relocate_track(a.id, a.model_copy(update={"id": "trk_moved", "file_path": a.file_path + ".moved"}))
    assert outcomes(store) == [("trk_moved", "SKIPPED")]  # history follows the file
    repo.delete_track("trk_moved")
    store.record_outcome("trk_moved", 9.0, "STOPPED")  # unindexed while it played
    assert outcomes(store) == [(None, "SKIPPED"), (None, "STOPPED")]


def test_a_failure_to_log_an_outcome_is_reported_once_and_playback_goes_on(store, add_track):
    broken = MagicMock(wraps=store)
    broken.record_outcome.side_effect = sqlite3.OperationalError("database is locked")
    player, events, _ = make_player(broken)
    for name in ("a", "b"):
        player.queue_add_last(add_track(name))
    player.play_queue()
    assert wait_for(lambda: "QUEUE_ENDED" in kinds(events))
    assert kinds(events).count("PERSISTENCE_ERROR") == 1 and kinds(events).count("TRACK_FINISHED") == 2
    player.shutdown()


def test_upgrade_adds_the_columns_and_closes_the_play_that_was_paused(db_path, repo, add_track):
    """A 0.3.3 catalog: no outcome/history_id columns, old plays, and a counted track on pause."""
    a = add_track("a", (440.0,) * 3)
    repo.close()
    conn = sqlite3.connect(db_path)
    conn.execute("ALTER TABLE play_history DROP COLUMN outcome")
    conn.execute("ALTER TABLE player_session DROP COLUMN history_id")
    conn.execute("INSERT INTO play_history (track_id, listened_seconds) VALUES ('trk_a', 60), ('trk_a', 61)")
    conn.execute("INSERT INTO player_session (id, current_track_id, position_seconds, listened_seconds, play_counted, state)"
                 " VALUES (1, 'trk_a', 2.0, 2.0, 1, 'PAUSED')")
    conn.commit()
    conn.close()

    store = SQLitePlaybackStore(db_path)
    try:
        assert outcomes(store) == [("trk_a", None), ("trk_a", None)]  # kept, outcome unknown
        player, events, _ = make_player(store)
        player.resume()
        assert wait_for(lambda: "TRACK_FINISHED" in kinds(events))
        player.shutdown()
        assert outcomes(store) == [("trk_a", None), ("trk_a", "FINISHED")]
    finally:
        store.close()
