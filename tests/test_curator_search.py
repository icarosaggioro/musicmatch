"""The curator's search against the success bar of ADR 0023, judged by the independent checker."""

import random
import time

import numpy as np
import pytest

from curation_library import catalog_track, plain_track, synthetic_tracks
from musicmatch.curator.checker import check_set
from musicmatch.curator.library import CuratorLibrary
from musicmatch.curator.memory import Memory
from musicmatch.curator.planner import describe_picks, find_loosenings, plan_set
from musicmatch.curator.request import parse_request
from musicmatch.curator.search import find_set

ROADMAP_REQUEST = "calm, 90-110 bpm, build to energetic over 40 min"


@pytest.fixture(scope="module")
def big_tracks():
    return synthetic_tracks(10_000)


@pytest.fixture(scope="module")
def big(big_tracks):
    return CuratorLibrary(big_tracks)


def curate(text, library):
    request = parse_request(text)
    indices = plan_set(request, library)
    if indices is None:
        return request, None, None
    tracks = {library.tracks[i].track_id: catalog_track(library.tracks[i]) for i in indices}
    picks = describe_picks(request, library, indices, tracks)
    return request, picks, check_set(request, picks)


def ids(picks):
    return [p.track.id for p in picks]


# ----------------------------------------------------------------------
# Success bar
# ----------------------------------------------------------------------


def test_success_bar_on_ten_thousand_tracks(big_tracks):
    started = time.perf_counter()
    _, picks, report = curate(ROADMAP_REQUEST, CuratorLibrary(big_tracks))
    elapsed = time.perf_counter() - started
    assert elapsed < 5.0
    assert report.ok, report.violations
    # The same promises, spelled out without the checker.
    assert 38 <= sum(p.seconds for p in picks) / 60 <= 42
    assert all(90 <= p.bpm <= 110 and p.tempo_fit == "SURE" for p in picks)
    errors = [abs(p.energy - p.target_energy) for p in picks]
    assert max(errors) <= 0.20 and sum(errors) / len(errors) <= 0.10
    assert sum(p.harmonic for p in picks[1:]) / (len(picks) - 1) >= 0.9
    assert len(set(ids(picks))) == len(picks) >= 6
    assert picks[0].energy < 0.35 and picks[-1].energy > 0.65


@pytest.mark.parametrize("text", [
    "calm, build to energetic, then calm, 2 h", "medium, 6 h", "100 bpm, 90 min", "energetic, any key, 1 h",
    "intense, 165-180 bpm, 45 min", "upbeat, fall to calm, 30 min", "calm, build to intense, 10 min",
])
def test_other_requests_on_ten_thousand_tracks(big, text):
    started = time.perf_counter()
    _, picks, report = curate(text, big)
    assert time.perf_counter() - started < 15.0
    assert picks and report.ok, report


def test_random_requests_on_small_libraries_are_right_or_refused():
    """Whatever comes out of the search passes the checker, and most requests do get a set."""
    rng = random.Random(7)
    levels = ["calm", "relaxed", "medium", "upbeat", "energetic", "intense"]
    served = 0
    for round_number in range(60):
        library = CuratorLibrary(synthetic_tracks(rng.choice([30, 150, 600]), seed=round_number))
        parts = [" then ".join(rng.sample(levels, rng.choice([1, 1, 2, 3]))), f"{rng.choice([15, 30, 45, 75])} min"]
        if rng.random() < 0.5:
            low = rng.randrange(70, 130)
            parts.append(f"{low}-{low + rng.choice([15, 30, 60])} bpm")
        if rng.random() < 0.3:
            parts.append("any key")
        _, picks, report = curate(", ".join(parts), library)
        if picks is not None:
            served += 1
            assert report.ok, (parts, report.violations)
    assert served >= 30


# ----------------------------------------------------------------------
# Determinism and variations
# ----------------------------------------------------------------------


def test_the_same_library_gives_the_same_set_in_any_order(big_tracks, big):
    shuffled = list(big_tracks)
    random.Random(1).shuffle(shuffled)
    assert ids(curate(ROADMAP_REQUEST, CuratorLibrary(shuffled))[1]) == ids(curate(ROADMAP_REQUEST, big)[1])


def test_variations_are_other_valid_sets_and_repeatable(big):
    sets = [ids(curate(f"{ROADMAP_REQUEST}, variation {n}", big)[1]) for n in (1, 2, 1)]
    assert sets[0] == sets[2] and sets[0] != sets[1]
    assert set(sets[0]) != set(ids(curate(ROADMAP_REQUEST, big)[1]))
    assert curate(f"{ROADMAP_REQUEST}, variation 1", big)[2].ok


# ----------------------------------------------------------------------
# Repeats, artists, memory, doubtful tempos
# ----------------------------------------------------------------------


def test_copies_of_a_recording_never_meet_in_a_set():
    """12 recordings with 3 copies each (same audio, or same artist and title): only 48 min exist."""
    tracks = []
    for n in range(12):
        tracks.append(plain_track(n))
        tracks.append(plain_track(100 + n, lufs=-30 + n / 10, fingerprint_hash=f"hash-{n}"))
        tracks.append(plain_track(200 + n, lufs=-30 + n / 10, artist=f"ARTIST {n}", title=f"track {n}"))
    library = CuratorLibrary(tracks)
    _, picks, report = curate("100 bpm, 48 min", library)
    assert report.ok and len(picks) == 12
    assert len({library.recording[library.index[i]] for i in ids(picks)}) == 12
    assert curate("100 bpm, 60 min", library)[1] is None


def test_untitled_tracks_are_not_taken_for_copies():
    library = CuratorLibrary([plain_track(n, artist="Unknown Artist", title="Unknown Title") for n in range(12)])
    assert len(set(library.recording)) == 12


def test_the_same_artist_is_spread_out_when_there_is_a_choice():
    tracks = [plain_track(n, artist=f"Artist {n % 4}") for n in range(40)]
    _, picks, _ = curate("100 bpm, 40 min", CuratorLibrary(tracks))
    artists = [p.track.artist for p in picks]
    assert all(a != b for a, b in zip(artists, artists[1:]))
    one_artist = CuratorLibrary([plain_track(n, artist="Only One") for n in range(40)])
    assert curate("100 bpm, 40 min", one_artist)[2].ok  # a preference, not a rule


def test_neighbours_have_tempos_the_mixer_can_align(big):
    """A mild preference (ADR 0025): without it only half of the neighbours were within 10%."""
    close = []
    for text in ("calm, build to energetic, 1 h", "medium, 1 h", "energetic, 1 h"):
        _, picks, report = curate(text, big)
        assert report.ok and report.mean_energy_error < 0.02  # the arc does not pay for it
        octaves = [np.log2(b.bpm / a.bpm) for a, b in zip(picks, picks[1:]) if a.bpm and b.bpm]
        close += [abs(o - round(o)) <= np.log2(1.10) + 1e-9 for o in octaves]
    assert np.mean(close) > 0.9


def test_tempos_far_apart_are_accepted_when_there_is_nothing_else():
    tracks = [plain_track(n, bpm=80.0 if n % 2 else 105.0) for n in range(10)]
    assert curate("40 min", CuratorLibrary(tracks))[2].ok


def test_disliked_and_recently_heard_tracks_lose_to_equal_ones(big_tracks, big):
    first = ids(curate(ROADMAP_REQUEST, big)[1])
    heard = CuratorLibrary(big_tracks, {i: Memory(affinity=0.25, rest=1.0, days_since_heard=0.0) for i in first})
    _, picks, report = curate(ROADMAP_REQUEST, heard)
    assert report.ok and len(set(ids(picks)) & set(first)) <= 2
    disliked = CuratorLibrary(big_tracks, {i: Memory(affinity=-0.6) for i in first})
    assert len(set(ids(curate(ROADMAP_REQUEST, disliked)[1])) & set(first)) <= 4


def test_rest_never_bans_a_track():
    tracks = [plain_track(n) for n in range(10)]
    memory = {t.track_id: Memory(rest=1.0, days_since_heard=0.0) for t in tracks}
    assert curate("100 bpm, 40 min", CuratorLibrary(tracks, memory))[2].ok


def test_doubtful_tempos_are_the_last_resort():
    sure = [plain_track(n) for n in range(12)]
    busy = dict(bpm_is_tag=False, density=6.0)  # read as 100, with 3.6 onsets per beat: may be 200
    doubtful = [plain_track(100 + n, **busy) for n in range(12)]
    _, picks, report = curate("90-110 bpm, 40 min", CuratorLibrary(sure + doubtful))
    assert report.ok and report.doubtful_tempos == 0

    library = CuratorLibrary(sure[:8] + doubtful)  # 32 min of sure ones: not enough for 40
    _, picks, report = curate("90-110 bpm, 40 min", library)
    assert report.ok and 1 <= report.doubtful_tempos <= 3
    assert {p.tempo_fit for p in picks} == {"SURE", "DOUBTFUL"}


def test_interludes_and_very_long_tracks_stay_out():
    tracks = [plain_track(n) for n in range(12)]
    tracks += [plain_track(100 + n, seconds=40.0) for n in range(20)] + [plain_track(200, seconds=2400.0)]
    _, picks, _ = curate("100 bpm, 40 min", CuratorLibrary(tracks))
    assert {p.seconds for p in picks} == {240.0}


def test_one_clash_of_keys_is_allowed_only_in_ten_passages():
    def two_keys(count):  # 8A and 2A never mix: a set that needs both has exactly one clash
        return CuratorLibrary([plain_track(n, camelot="8A" if n < count / 2 else "2A") for n in range(count)])

    assert curate("100 bpm, 40 min", two_keys(10))[1] is None  # 10 tracks, 9 passages: 89%
    _, picks, report = curate("100 bpm, 48 min", two_keys(12))  # 11 passages: 91%
    assert report.ok and report.harmonic_share == pytest.approx(10 / 11, abs=1e-3)


# ----------------------------------------------------------------------
# Requests the library cannot satisfy
# ----------------------------------------------------------------------


def loosen(text, library):
    request = parse_request(text)
    assert plan_set(request, library) is None
    return {item.constraint: item for item in find_loosenings(request, library)}


def test_a_narrow_tempo_is_named_and_the_suggestion_works():
    tracks = [plain_track(n, bpm=100.0 + n) for n in range(30)]
    found = loosen("80-102 bpm, 40 min", CuratorLibrary(tracks))
    assert found["tempo"].suggestion == "70-112 bpm"
    assert curate(f"{found['tempo'].suggestion}, 40 min", CuratorLibrary(tracks))[2].ok


def test_an_unreachable_energy_is_named_and_the_suggestion_works():
    slow = [plain_track(n, bpm=80.0) for n in range(30)]  # the calm end of the library
    fast = [plain_track(300 + n, bpm=140.0) for n in range(30)]
    library = CuratorLibrary(slow + fast)
    found = loosen("energetic, 75-85 bpm, 40 min", library)
    assert "energia de 0 a 49" in found["energy"].message
    assert curate(f"{found['energy'].suggestion}, 75-85 bpm, 40 min", library)[2].ok


def test_incompatible_keys_are_named():
    wheel = [f"{1 + (n * 5) % 12}{'AB'[n % 2]}" for n in range(10)]
    library = CuratorLibrary([plain_track(n, camelot=None if n % 3 else wheel[n]) for n in range(12)])
    found = loosen("100 bpm, 40 min", library)
    assert found["key"].suggestion == "any key"
    assert curate("100 bpm, 40 min, any key", library)[2].ok


def test_too_little_music_names_the_duration():
    library = CuratorLibrary([plain_track(n) for n in range(10)])
    found = loosen("100 bpm, 80 min", library)
    assert found["duration"].suggestion == "40 min"


def test_when_no_single_change_is_enough_it_says_what_there_is():
    library = CuratorLibrary([plain_track(n, bpm=100.0 if n < 1 else 180.0, camelot=None) for n in range(2)])
    found = loosen("energetic, 90-110 bpm, 60 min", library)
    assert list(found) == ["library"] and "1 faixa(s)" in found["library"].message and "4 min" in found["library"].message


@pytest.mark.parametrize("tracks", [[], [plain_track(1, lufs=None)], [plain_track(1, bpm=None, bpm_is_tag=False)]])
def test_empty_silent_and_pulseless_libraries(tracks):
    library = CuratorLibrary(tracks)
    assert "library" in loosen("calm, 90-110 bpm, 40 min", library)
    assert find_set(parse_request("40 min"), library, np.ones(len(tracks), dtype=bool)) is None


# ----------------------------------------------------------------------
# The checker itself
# ----------------------------------------------------------------------


@pytest.fixture
def valid():
    request, picks, report = curate("calm, build to energetic, 90-110 bpm, 40 min", CuratorLibrary(
        [plain_track(n, camelot=f"{8 + n % 2}A") for n in range(120)]))
    assert report.ok
    return request, picks


@pytest.mark.parametrize("damage,complaint", [
    (lambda p: p[:-1], "dura"),
    (lambda p: p[:-1] + [p[-2]], "se repete"),
    (lambda p: p[:-1] + [p[-1].model_copy(update={"bpm": 140.0})], "fora do andamento"),
    (lambda p: p[:-1] + [p[-1].model_copy(update={"bpm": None})], "fora do andamento"),
    (lambda p: p[:-1] + [p[-1].model_copy(update={"energy": 0.3})], "do arco"),
    (lambda p: [q.model_copy(update={"energy": q.energy + 0.15}) for q in p], "em média"),
    (lambda p: list(reversed(p)), "arco"),
    (lambda p: [q.model_copy(update={"camelot": "2B" if i % 2 else "8A"}) for i, q in enumerate(p)], "tonalidades"),
    (lambda p: [q.model_copy(update={"camelot": None}) for q in p], "tonalidades"),
    (lambda p: [], "vazio"),
])
def test_the_checker_catches_every_broken_promise(valid, damage, complaint):
    request, picks = valid
    report = check_set(request, damage(picks))
    assert any(complaint in violation for violation in report.violations), report.violations


def test_the_checker_catches_a_copy_under_another_id(valid):
    request, picks = valid
    twin = picks[0].track.model_copy(update={"id": "trk_other"})
    damaged = picks[:1] + [picks[1].model_copy(update={"track": twin})] + picks[2:]
    assert any("se repete" in v for v in check_set(request, damaged).violations)


def test_the_search_and_the_checker_agree_on_the_camelot_wheel():
    from musicmatch.curator.checker import _wheel_distance
    from musicmatch.curator.library import camelot_number
    from musicmatch.curator.search import _COMPATIBLE
    from musicmatch.domain.music_keys import camelot_code, camelot_compatible

    # Music theory: compatible keys are the same, a fifth away in the same mode, or relative major/minor.
    keys = [(tonic, mode) for tonic in range(12) for mode in ("major", "minor")]
    for tonic_a, mode_a in keys:
        for tonic_b, mode_b in keys:
            if mode_a == mode_b:
                expected = (tonic_a - tonic_b) % 12 in (0, 5, 7)
            else:
                major, minor = (tonic_a, tonic_b) if mode_a == "major" else (tonic_b, tonic_a)
                expected = (major - minor) % 12 == 3
            a, b = camelot_code(tonic_a, mode_a), camelot_code(tonic_b, mode_b)
            assert camelot_compatible(a, b) == expected
            assert (_wheel_distance(a, b) <= 1) == expected
            assert bool(_COMPATIBLE[camelot_number(a), camelot_number(b)]) == expected
    assert not camelot_compatible(None, "8A") and not _COMPATIBLE[camelot_number(None)].any()


def test_the_search_finds_a_set_whenever_one_exists():
    """Tiny libraries, where trying every ordering tells the truth."""
    from itertools import permutations

    from musicmatch.curator.search import _keeps_its_promises

    def possible(request, library):
        for size in range(2, 7):
            for order in permutations(range(len(library)), size):
                minutes = library.seconds[list(order)].sum() / 60
                if abs(minutes - request.minutes) <= 2 and _keeps_its_promises(request, library, np.array(order)):
                    return True
        return False

    outcomes = set()
    for seed in range(40):
        rng = random.Random(seed)
        library = CuratorLibrary([
            plain_track(n, seconds=rng.uniform(100, 350), camelot=rng.choice(["7A", "8A", "8B", "9A", "3A"]), lufs=rng.uniform(-25, -6))
            for n in range(7)
        ])
        request = parse_request(rng.choice(["calm then energetic, 15 min", "medium, 14 min", "12 min", "upbeat then calm, 18 min"]))
        found = plan_set(request, library) is not None
        assert found == possible(request, library), (seed, request.text)
        outcomes.add(found)
    assert outcomes == {True, False}  # both cases were exercised
