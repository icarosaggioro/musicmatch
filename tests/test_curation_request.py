"""The request language of the Mood Curator: what it accepts, what it means and where it fails (ADR 0024)."""

import pytest

from musicmatch.curator.request import LEVELS, RESERVED_WORDS, RequestError, check_definition, parse_request


def parse(text, **definitions):
    return parse_request(text, definitions)


def error(text, **definitions):
    """(message, the part of the text the error points to)"""
    with pytest.raises(RequestError) as caught:
        parse(text, **definitions)
    return caught.value.message, text[caught.value.start:caught.value.end]


def test_the_request_of_the_roadmap():
    request = parse("calm, 90-110 bpm, build to energetic over 40 min")
    assert request.arc == (LEVELS["calm"], LEVELS["energetic"])
    assert (request.min_bpm, request.max_bpm, request.minutes) == (90, 110, 40)
    assert request.harmonic and request.variation == 0


@pytest.mark.parametrize("text", [
    "calm 90-110 bpm build to energetic over 40 min",
    "CALM,90 – 110 BPM,Build To Energetic,40 minutes",
    "40 min, 90-110 bpm, calm, build to energetic",
    "from calm to energetic, 90-110 bpm for 40 min",
    "calm then energetic, 90-110bpm, 40min",
    "energy 15, rise to energy 85%, 90-110 bpm, about 40 mins",
])
def test_other_ways_to_say_the_same(text):
    expected = parse("calm, 90-110 bpm, build to energetic over 40 min")
    assert parse(text).model_dump(exclude={"text"}) == expected.model_dump(exclude={"text"})


@pytest.mark.parametrize("text,arc", [
    ("medium", (0.5,)),
    ("100 bpm", ()),  # any energy
    ("calm, build to energetic, then calm", (0.15, 0.85, 0.15)),
    ("energetic, wind down to relaxed", (0.85, 0.30)),
    ("energetic cool down to relaxed then upbeat", (0.85, 0.30, 0.70)),
    ("calm, then build to intense, then fall to medium", (0.15, 0.95, 0.5)),
    ("build to energetic", (0.15, 0.85)),  # from calm
    ("build to energy 20", (0.10, 0.20)),  # calm is not clearly below it
    ("fall to calm", (0.85, 0.15)),  # from energetic
])
def test_arcs(text, arc):
    assert parse(text).arc == pytest.approx(arc)


@pytest.mark.parametrize("text,low,high", [
    ("100 bpm", 95, 105), ("under 100 bpm", None, 100), ("below 92.5 bpm", None, 92.5),
    ("over 120 bpm", 120, None), ("above 120 bpm", 120, None), ("128-128 bpm", 128, 128),
])
def test_tempos(text, low, high):
    request = parse(text)
    assert (request.min_bpm, request.max_bpm) == (low, high) and request.has_tempo
    assert not parse("calm").has_tempo


@pytest.mark.parametrize("text,minutes", [
    ("calm", 60), ("calm, 45 min", 45), ("calm for 1 hour", 60), ("calm, 1h30", 90), ("calm, 1h30 min", 90),
    ("calm, 1 h 30 min", 90), ("calm, 1.5 h", 90), ("calm over 2 hours", 120), ("calm in 20 m", 20),
])
def test_durations(text, minutes):
    assert parse(text).minutes == minutes


def test_an_hour_followed_by_a_tempo_is_two_clauses():
    request = parse("1 h 90-110 bpm")
    assert (request.minutes, request.min_bpm, request.max_bpm) == (60, 90, 110)
    assert parse("1 h 100 bpm").min_bpm == 95


def test_over_means_tempo_or_duration_by_its_unit():
    request = parse("over 120 bpm over 30 min")
    assert (request.min_bpm, request.minutes) == (120, 30)


def test_key_rule_and_variation():
    request = parse("calm, any key, variation 3")
    assert not request.harmonic and request.variation == 3


@pytest.mark.parametrize("text,says,where", [
    ("", "vazio", ""),
    ("energtic, 40 min", "'energetic'", "energtic"),  # suggests the nearest word
    ("calm, sunny, 40 min", "/define", "sunny"),
    ("calm, 90-110", "'bpm'", ""),
    ("calm, 90, 40 min", "unidade", "90"),
    ("calm over 40", "unidade", "40"),
    ("110-90 bpm", "invertida", "110-90 bpm"),
    ("calm, 5 bpm", "andamento vai de", "5 bpm"),
    ("calm, 40 min, 50 min", "já define a duração", "50 min"),
    ("90-100 bpm, 110-120 bpm", "já define o andamento", "110-120 bpm"),
    ("calm, upbeat", "'then'", "upbeat"),
    ("calm, 5 min", "duração vai de", "5 min"),
    ("calm for 9 hours", "duração vai de", "for 9 hours"),
    ("energetic, build to calm", "subir de 85 para 15", "build to calm"),
    ("calm, fall to calm", "descer", "fall to calm"),
    ("calm, build energetic", "'to'", "energetic"),
    ("calm, wind to relaxed", "'down'", "to"),
    ("build to energetic, calm", "vem antes", "calm"),
    ("then calm", "precisa de uma energia antes", "then calm"),
    ("energy 130", "0 a 100", "130"),
    ("calm to 40 min", "nível de energia", "40"),
    ("calm,, 40 min", "Falta um trecho", ","),
    ("calm, $5", "'$'", "$"),
    ("under 40 min", "andamento", "under"),
    ("for 100 bpm", "duração", "for 100 bpm"),
    ("under 90-110 bpm", "um só número", "under 90-110 bpm"),
    ("variation 0", "1 a 9999", "0"),
    ("any, calm", "'key'", ","),
])
def test_errors_say_what_and_where(text, says, where):
    message, pointed = error(text)
    assert says in message and pointed == where


# ----------------------------------------------------------------------
# Words of the user's own ('/define')
# ----------------------------------------------------------------------


def test_a_defined_word_stands_for_its_constraints():
    request = parse("focus, 40 min", focus="energy 35, 90-110 bpm, any key")
    assert (request.arc, request.min_bpm, request.max_bpm, request.minutes, request.harmonic) == ((0.35,), 90, 110, 40, False)
    assert parse("Café", cafe="relaxed").arc == (0.30,)  # case and accents do not matter


def test_the_request_wins_over_what_a_word_brings_along():
    word = "calm, 80-90 bpm, 30 min"
    request = parse("slow, 100-120 bpm, 2 h", slow=word)
    assert (request.arc, request.min_bpm, request.minutes) == ((0.15,), 100, 120)
    assert parse("slow, upbeat", slow=word).arc == (0.70,)


def test_a_built_in_level_can_be_redefined_in_terms_of_itself():
    request = parse("calm, build to energetic", calm="calm, under 95 bpm")
    assert request.arc == (0.15, 0.85) and request.max_bpm == 95
    assert parse("calm, build to energetic", calm="energy 5").arc == (0.05, 0.85)


def test_defined_words_inside_arcs():
    party = dict(party="energy 92, over 120 bpm")
    request = parse("calm, build to party", **party)
    assert request.arc == (0.15, 0.92) and request.min_bpm is None  # only its energy counts as a target
    assert parse("party, then calm", **party).arc == (0.92, 0.15)
    assert parse("evening, then party", evening="calm, build to upbeat", **party).arc == (0.15, 0.70, 0.92)
    assert "subir" in error("party, build to calm", **party)[0]
    assert "não define uma energia" in error("calm, build to fast", fast="over 140 bpm")[0]


def test_words_that_contradict_each_other():
    assert error("slow, fast", slow="under 90 bpm", fast="over 140 bpm") == ("'slow' e 'fast' se contradizem.", "fast")
    assert error("one, two", one="calm", two="upbeat")[1] == "two"
    assert parse("one, two", one="calm, 40 min", two="any key, 40 min").minutes == 40


def test_a_broken_definition_points_to_the_word_that_uses_it():
    message, where = error("calm, old", old="nonsense")
    assert "definição de 'old'" in message and "'nonsense'" in message and where == "old"


def test_definitions_in_a_circle_are_refused():
    with pytest.raises(RequestError, match="ela mesma"):
        check_definition("one", "two", {"two": "one"})
    with pytest.raises(RequestError, match="ela mesma"):
        check_definition("sunny", "sunny", {})
    assert "ela mesma" in error("one", one="two", two="one")[0]


def test_names_that_can_be_defined():
    check_definition("calm", "energy 10", {})  # the example of ADR 0023
    check_definition("Manhã", "relaxed, build to upbeat", {})
    check_definition("set2", "upbeat", {})
    for name in ("two words", "90s", "", "a,b"):
        with pytest.raises(RequestError, match="não serve como nome"):
            check_definition(name, "calm", {})
    for name in sorted(RESERVED_WORDS):
        with pytest.raises(RequestError, match="não pode ser redefinida"):
            check_definition(name, "calm", {})
    with pytest.raises(RequestError) as caught:
        check_definition("sunny", "calm, 90-110", {})
    assert caught.value.start == len("calm, 90-110")


def test_energy_along_the_arc():
    request = parse("calm, build to energetic, then calm")
    assert [request.energy_at(p) for p in (0, 0.25, 0.5, 0.75, 1)] == pytest.approx([0.15, 0.5, 0.85, 0.5, 0.15])
    assert [request.energy_at(-1), request.energy_at(2)] == pytest.approx([0.15, 0.15])
    assert parse("medium").energy_at(0.7) == 0.5 and parse("100 bpm").energy_at(0.5) is None


def test_a_word_that_only_moves_continues_from_the_level_of_the_request():
    """'calm, party' with party = 'build to energetic' climbs, as 'calm, build to energetic' does (OCR on #69)."""
    assert parse("calm, party", party="build to energetic").arc == (0.15, 0.85)
    assert parse("party, intense", party="wind down to calm").arc == (0.95, 0.15)
    assert parse("calm, party", party="build to energetic, over 120 bpm").min_bpm == 120
    message, where = error("intense, party", party="build to energetic")
    assert "não combina" in message and where == "party"
    assert parse("calm, build to upbeat, party", party="build to energetic").arc == (0.15, 0.70)  # the request's own arc wins
    assert parse("upbeat, evening", evening="calm, build to energetic").arc == (0.70,)  # a word with its own start yields
