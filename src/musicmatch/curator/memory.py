"""What the play history says about each track: rules, not a learned model (ADR 0023, ADR 0024).

Affinity (-1..1) is a time-decayed average of how the plays of a track ended:

    finished                                +1
    skipped after hearing a share s of it   2s - 1   (at once: -1, half way: 0, near the end: almost +1)
    stopped                                 nothing: /stop is about the listener, not the track
    logged before outcomes existed          +0.5     (those plays were heard for a minute or more)

A play loses half of its weight every 90 days, and the average starts from a few imaginary
neutral plays, so one early skip lowers a track to -0.25, not to -1.

Rest (0..1) makes recently heard tracks less likely without banning them: 1 just after hearing
it, fading to 0 in 7 days. Without it the same request would bring back much the same set, and
finishing that set would tie it to the request even more.
"""

from dataclasses import dataclass
from typing import Optional, Tuple

from musicmatch.domain.curation import PlayedOnce

HALF_LIFE_DAYS = 90.0
NEUTRAL_PLAYS = 3.0
LEGACY_VALUE = 0.5
REST_DAYS = 7.0
HEARD_SECONDS = 60.0  # a play this long counts as hearing the track (the play-count rule, ADR 0016)
HEARD_SHARE = 0.5  # ... and so does half of a short one


@dataclass(frozen=True)
class Memory:
    affinity: float = 0.0
    rest: float = 0.0
    days_since_heard: Optional[float] = None


def _value(play: PlayedOnce, share: float) -> Optional[float]:
    if play.outcome == "FINISHED":
        return 1.0
    if play.outcome == "SKIPPED":
        return 2.0 * share - 1.0
    return LEGACY_VALUE if play.outcome is None else None


def remember(plays: Tuple[PlayedOnce, ...], track_seconds: float) -> Memory:
    """The memory of one track, from its plays in any order."""
    total, weight = 0.0, NEUTRAL_PLAYS
    last_heard: Optional[float] = None
    for play in plays:
        days = max(0.0, play.days_ago)  # a clock set back must not make plays weigh more
        share = min(1.0, play.seconds / track_seconds) if track_seconds > 0 else 0.0
        value = _value(play, share)
        if value is not None:
            decay = 0.5 ** (days / HALF_LIFE_DAYS)
            total += decay * value
            weight += decay
        if play.outcome == "FINISHED" or play.seconds >= HEARD_SECONDS or share >= HEARD_SHARE:
            last_heard = days if last_heard is None else min(last_heard, days)
    rest = 0.0 if last_heard is None else max(0.0, 1.0 - last_heard / REST_DAYS)
    return Memory(affinity=total / weight, rest=rest, days_since_heard=last_heard)
