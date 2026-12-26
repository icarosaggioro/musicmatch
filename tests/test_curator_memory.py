"""What the play history says about a track: rules of the curator's memory (ADR 0024)."""

import pytest

from musicmatch.curator.memory import remember
from musicmatch.domain.curation import PlayedOnce


def play(outcome, seconds=200.0, days=0.0):
    return PlayedOnce(days_ago=days, seconds=seconds, outcome=outcome)


def affinity(*plays, length=200.0):
    return remember(plays, length).affinity


def test_no_history_is_neutral():
    assert remember((), 200.0).affinity == 0 and remember((), 200.0).rest == 0


def test_one_early_skip_does_not_bury_a_track():
    assert affinity(play("SKIPPED", 2)) == pytest.approx(-0.245, abs=0.01)
    assert affinity(*[play("SKIPPED", 2)] * 10) < -0.7  # ten do
    assert affinity(play("SKIPPED", 2), play("FINISHED"), play("FINISHED")) > 0


def test_a_skip_weighs_by_how_much_was_heard():
    assert affinity(play("SKIPPED", 100)) == pytest.approx(0)
    assert affinity(play("SKIPPED", 20)) < affinity(play("SKIPPED", 60)) < 0 < affinity(play("SKIPPED", 190))
    assert affinity(play("SKIPPED", 190)) < affinity(play("FINISHED"))


def test_stopping_says_nothing_and_old_plays_count_a_little():
    assert affinity(play("STOPPED", 5)) == 0
    assert 0 < affinity(play(None, 60)) < affinity(play("FINISHED"))


def test_plays_fade_with_time():
    assert affinity(play("SKIPPED", 2, days=400)) > -0.02
    assert affinity(play("SKIPPED", 2, days=360), play("FINISHED")) > 0.2
    assert affinity(play("FINISHED", days=-3)) == affinity(play("FINISHED"))  # a clock set back


def test_rest_fades_in_a_week():
    rests = [remember((play("FINISHED", days=d),), 200.0).rest for d in (0, 3.5, 7, 30)]
    assert rests == pytest.approx([1, 0.5, 0, 0])
    both = remember((play("FINISHED", days=20), play("STOPPED", 90, days=2)), 200.0)
    assert both.days_since_heard == 2  # heard for a minute or more, however it ended


def test_a_glance_is_not_a_hearing():
    assert remember((play("SKIPPED", 10),), 200.0).days_since_heard is None
    assert remember((play("STOPPED", 45),), 80.0).days_since_heard == 0  # more than half of a short track


def test_unknown_length():
    assert remember((play("SKIPPED", 10),), 0.0).affinity == pytest.approx(-0.25)
