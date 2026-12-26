"""The request language of the Mood Curator: a small hand-written grammar (ADR 0024).

    request    = clause { "," clause }
    clause     = mood | tempo | duration | "any" "key" | "variation" NUMBER | a defined word
    mood       = [ "from" ] level { move }  |  move { move }
    move       = ( "build" | "rise" | "climb" | "fall" | "drop" | "wind" "down" | "cool" "down" ) "to" level
               | "then" [ move-words "to" ] level  |  "to" level
    level      = "calm" | "relaxed" | "medium" | "upbeat" | "energetic" | "intense"
               | "energy" NUMBER (0 to 100)  |  a defined word that sets an energy
    tempo      = NUMBER "-" NUMBER "bpm" | NUMBER "bpm" | ( "under" | "below" | "over" | "above" ) NUMBER "bpm"
    duration   = [ "over" | "for" | "about" | "in" ] ( NUMBER unit [ NUMBER unit ] | "1h30" )

A mood may be followed by its duration in the same clause ("build to energetic over 40 min").
Order does not matter, and moves continue across commas: "calm, 90-110 bpm, build to energetic
over 40 min" starts calm and climbs. Case and accents are ignored.

Words saved with /define stand for clauses. What the request says itself wins over what a word
brings along. Every error carries the position of the text it is about.
"""

import difflib
import re
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from musicmatch.domain.curation import (
    DEFAULT_DURATION_MINUTES,
    MAX_DURATION_MINUTES,
    MIN_DURATION_MINUTES,
    CurationRequest,
)
from musicmatch.domain.text import fold_text

# Energy of each word: its place in the user's own library (0.85 = above 85% of it).
LEVELS: Dict[str, float] = {
    "calm": 0.15,
    "relaxed": 0.30,
    "medium": 0.50,
    "upbeat": 0.70,
    "energetic": 0.85,
    "intense": 0.95,
}
SINGLE_BPM_MARGIN = 5.0  # "100 bpm" means 95 to 105
_LOWEST_BPM, _HIGHEST_BPM = 20.0, 400.0

_RISING = {"build", "rise", "climb"}
_FALLING = {"fall", "drop"}
_FALLING_DOWN = {"wind", "cool"}  # "wind down to", "cool down to"
_UNDER, _OVER = {"under", "below"}, {"over", "above"}
_DURATION_LEAD = {"over", "for", "about", "in"}
_HOURS = {"h", "hr", "hrs", "hour", "hours"}
_MINUTES = {"m", "min", "mins", "minute", "minutes"}
# Words of the grammar cannot be redefined; the energy levels can ("define calm = ...", ADR 0023).
RESERVED_WORDS = (
    _RISING | _FALLING | _FALLING_DOWN | _UNDER | _OVER | _DURATION_LEAD | _HOURS | _MINUTES
    | {"down", "to", "from", "then", "bpm", "energy", "any", "key", "variation"}
)

_TOKEN = re.compile(r"(?P<space>\s+)|(?P<number>\d+(?:\.\d+)?)|(?P<word>(?<=\d)[hH](?=\d)|[^\W\d_][\w'-]*)|(?P<symbol>[,\-–—=%])|(?P<bad>.)")
WORD_PATTERN = re.compile(r"[^\W\d_][\w'-]*")


class RequestError(ValueError):
    """A request that cannot be understood, with the position of the problem in the text."""

    def __init__(self, message: str, start: int = 0, end: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.start = start
        self.end = max(end, start + 1)


@dataclass(frozen=True)
class _Token:
    kind: str  # 'number' | 'word' | 'symbol' | 'end'
    text: str
    start: int
    end: int

    @property
    def key(self) -> str:
        return fold_text(self.text)


@dataclass
class _Constraints:
    """What a text asks for; None / empty = it says nothing about it."""

    start: Optional[float] = None
    moves: List[float] = field(default_factory=list)
    first_move: int = 0  # +1 when the first move climbs, -1 when it falls (without a start level)
    tempo: Optional[Tuple[Optional[float], Optional[float]]] = None
    minutes: Optional[float] = None
    harmonic: Optional[bool] = None
    variation: Optional[int] = None


def _tokenize(text: str) -> List[_Token]:
    tokens: List[_Token] = []
    for match in _TOKEN.finditer(text):
        kind = match.lastgroup
        if kind == "space":
            continue
        if kind == "bad":
            raise RequestError(f"Não entendi '{match.group()}'.", match.start(), match.end())
        tokens.append(_Token(kind, match.group(), match.start(), match.end()))
    tokens.append(_Token("end", "", len(text), len(text)))
    return tokens


def _number(value: float) -> str:
    return f"{value:g}"


class _Parser:
    def __init__(self, text: str, definitions: Mapping[str, str], expanding: Sequence[str] = ()) -> None:
        self.text = text
        self.definitions = definitions  # folded word -> constraints
        self.expanding = tuple(expanding)  # words being expanded: inside its own definition a word is the built-in one
        self.tokens = _tokenize(text)
        self.at = 0
        self.own = _Constraints()  # said by the text itself
        self.inherited: List[Tuple[_Token, _Constraints]] = []  # brought along by defined words

    # -- token helpers --------------------------------------------------------
    def _peek(self, ahead: int = 0) -> _Token:
        return self.tokens[min(self.at + ahead, len(self.tokens) - 1)]

    def _take(self) -> _Token:
        token = self._peek()
        if token.kind != "end":
            self.at += 1
        return token

    def _is_word(self, words, ahead: int = 0) -> bool:
        token = self._peek(ahead)
        return token.kind == "word" and token.key in words

    def _is_symbol(self, symbols: str, ahead: int = 0) -> bool:
        token = self._peek(ahead)
        return token.kind == "symbol" and token.text in symbols

    def _expect_word(self, word: str, after: str) -> _Token:
        if not self._is_word({word}):
            token = self._peek()
            raise RequestError(f"Esperava '{word}' depois de '{after}'.", token.start, token.end)
        return self._take()

    def _expect_number(self, after: str) -> Tuple[float, _Token]:
        token = self._peek()
        if token.kind != "number":
            raise RequestError(f"Esperava um número depois de '{after}'.", token.start, token.end)
        return float(self._take().text), token

    # -- grammar --------------------------------------------------------------
    def parse(self) -> "_Parser":
        if self._peek().kind == "end":
            raise RequestError("O pedido está vazio.", 0, 1)
        while True:
            token = self._peek()
            if token.kind == "end" or self._is_symbol(","):
                raise RequestError("Falta um trecho do pedido aqui.", token.start, token.end)
            self._clause()
            if self._peek().kind == "end":
                return self
            if self._is_symbol(","):
                self._take()
            # Without a comma the next clause simply starts ("build to energetic over 40 min").

    def _clause(self) -> None:
        token = self._peek()
        if token.kind == "number":
            self._quantity(lead=None)
        elif token.kind != "word":
            raise RequestError(f"Não entendi '{token.text}' aqui.", token.start, token.end)
        elif token.key in _UNDER | _OVER | _DURATION_LEAD:
            self._quantity(lead=self._take())
        elif token.key == "any":
            self._take()
            end = self._expect_word("key", token.text)
            self._set("harmonic", False, token, end)
        elif token.key == "variation":
            self._take()
            value, number = self._expect_number(token.text)
            if not value.is_integer() or not 1 <= value <= 9999:
                raise RequestError("A variação é um número inteiro de 1 a 9999.", number.start, number.end)
            self._set("variation", int(value), token, number)
        elif token.key in _RISING | _FALLING | _FALLING_DOWN | {"then", "to"}:
            self._move()
        elif token.key == "from":
            self._take()
            self._start_level(token)
        elif token.key in self.definitions and token.key not in self.expanding:
            self._defined_word(self._take())
        elif token.key in LEVELS or token.key == "energy":
            self._start_level(token)
        else:
            self._unknown_word(token)

    def _set(self, name: str, value, start: _Token, end: Optional[_Token] = None) -> None:
        if getattr(self.own, name) is not None:
            what = {"start": "a energia inicial", "tempo": "o andamento", "minutes": "a duração",
                    "harmonic": "a regra de tonalidade", "variation": "a variação"}[name]
            raise RequestError(f"O pedido já define {what}.", start.start, (end or start).end)
        setattr(self.own, name, value)

    # -- energy ---------------------------------------------------------------
    def _start_level(self, first: _Token) -> None:
        level, last = self._level(first.text)
        if self.own.moves:
            raise RequestError("A energia inicial vem antes de 'build to', 'fall to' ou 'then'.", first.start, last.end)
        if self.own.start is not None:
            raise RequestError(
                "O pedido já tem uma energia inicial. Para mudar de energia ao longo do set, use 'then', "
                "'build to' ou 'fall to'.", first.start, last.end,
            )
        self.own.start = level

    def _level(self, after: str) -> Tuple[float, _Token]:
        token = self._peek()
        if token.kind == "word" and token.key == "energy":
            self._take()
            value, last = self._expect_number(token.text)
            if value > 100:
                raise RequestError("A energia vai de 0 a 100.", last.start, last.end)
            if self._is_symbol("%"):
                last = self._take()
            return value / 100.0, last
        if token.kind == "word" and token.key in self.definitions and token.key not in self.expanding:
            level = self._expand(token).level_of_word()
            if level is None:
                raise RequestError(f"'{token.text}' não define uma energia: não serve de nível aqui.", token.start, token.end)
            return level, self._take()
        if token.kind == "word" and token.key in LEVELS:
            return LEVELS[token.key], self._take()
        if token.kind == "word" and token.key not in RESERVED_WORDS:
            self._unknown_word(token)
        raise RequestError(f"Esperava um nível de energia depois de '{after}' ({', '.join(LEVELS)} ou energy 0-100).",
                           token.start, token.end)

    def _move(self) -> None:
        first = self._take()
        direction, last_word = 0, first
        if first.key == "then":
            if self._is_word(_RISING | _FALLING | _FALLING_DOWN):
                self._move()
                return
            if self._is_word({"to"}):
                last_word = self._take()
        elif first.key != "to":
            direction = 1 if first.key in _RISING else -1
            if first.key in _FALLING_DOWN:
                last_word = self._expect_word("down", first.text)
            last_word = self._expect_word("to", last_word.text)
        level, last = self._level(last_word.text)
        previous = self.own.moves[-1] if self.own.moves else self.own.start
        if previous is None:  # "party, then calm": the level the defined word ends on
            previous = next((c.moves[-1] if c.moves else c.start for _, c in self.inherited if c.moves or c.start is not None), None)
        if previous is None:
            if not direction:
                raise RequestError(f"'{first.text}' precisa de uma energia antes dele.", first.start, last.end)
            self.own.first_move = direction
        elif direction and (level - previous) * direction <= 0:
            verb = "subir" if direction > 0 else "descer"
            raise RequestError(
                f"Não dá para {verb} de {previous * 100:.0f} para {level * 100:.0f} de energia.", first.start, last.end
            )
        self.own.moves.append(level)

    # -- tempo and duration -----------------------------------------------------
    def _quantity(self, lead: Optional[_Token]) -> None:
        """A number with a unit: a tempo or a duration."""
        first = lead or self._peek()
        value, number = self._expect_number(first.text if lead else "o início")
        if self._is_symbol("-–—"):
            self._take()
            high, high_token = self._expect_number("-")
            end = self._expect_word("bpm", high_token.text)
            if lead is not None:
                raise RequestError(f"Use '{lead.text}' com um só número, ou a faixa sozinha.", first.start, end.end)
            if high < value:
                raise RequestError(f"A faixa de andamento está invertida: {_number(high)}-{_number(value)} bpm?",
                                   number.start, end.end)
            self._tempo(value, high, first, end)
        elif self._is_word({"bpm"}):
            end = self._take()
            if lead is None:
                self._tempo(value - SINGLE_BPM_MARGIN, value + SINGLE_BPM_MARGIN, first, end, typed=(value,))
            elif lead.key in _UNDER:
                self._tempo(None, value, first, end)
            elif lead.key in _OVER:
                self._tempo(value, None, first, end)
            else:
                raise RequestError(f"'{lead.text}' indica a duração; para o andamento use '90-110 bpm', 'under' ou 'over'.",
                                   first.start, end.end)
        elif self._is_word(_HOURS | _MINUTES):
            if lead is not None and lead.key not in _DURATION_LEAD:
                raise RequestError(f"'{lead.text}' vale para o andamento; para a duração use 'over 40 min'.",
                                   lead.start, lead.end)
            self._duration(value, first)
        else:
            token = self._peek()
            shown = f"{lead.text} {number.text}" if lead else number.text
            raise RequestError(f"Falta a unidade depois de '{shown}': bpm, min ou h.", number.start, max(number.end, token.start))

    def _tempo(self, low: Optional[float], high: Optional[float], start: _Token, end: _Token,
               typed: Optional[Tuple[float, ...]] = None) -> None:
        for value in typed or (low, high):
            if value is not None and not _LOWEST_BPM <= value <= _HIGHEST_BPM:
                raise RequestError(f"O andamento vai de {_number(_LOWEST_BPM)} a {_number(_HIGHEST_BPM)} bpm.", start.start, end.end)
        self._set("tempo", (low, high), start, end)

    def _duration(self, value: float, first: _Token) -> None:
        unit = self._take()
        last, minutes = unit, value
        if unit.key in _HOURS:
            minutes = value * 60.0
            if self._peek().kind == "number":  # "1h30", "1 h 30 min"; "1 h 90-110 bpm" is another clause
                if self._is_word(_MINUTES, 1):
                    minutes += float(self._take().text)
                    last = self._take()
                elif not self._is_word({"bpm"} | _HOURS, 1) and not self._is_symbol("-–—", 1):
                    last = self._take()
                    minutes += float(last.text)
        if not MIN_DURATION_MINUTES <= minutes <= MAX_DURATION_MINUTES:
            raise RequestError(
                f"A duração vai de {_number(MIN_DURATION_MINUTES)} min a {_number(MAX_DURATION_MINUTES / 60)} h.",
                first.start, last.end,
            )
        self._set("minutes", minutes, first, last)

    # -- defined words ----------------------------------------------------------
    def _expand(self, token: _Token) -> "_Parser":
        try:
            return _Parser(self.definitions[token.key], self.definitions, (*self.expanding, token.key)).parse()
        except RequestError as exc:
            raise RequestError(f"A definição de '{token.text}' não funciona: {exc.message}", token.start, token.end) from exc

    def _defined_word(self, token: _Token) -> None:
        self.inherited.append((token, self._expand(token).merged()))

    def _unknown_word(self, token: _Token) -> None:
        if token.key in self.expanding:
            raise RequestError(f"'{token.text}' é definida por ela mesma.", token.start, token.end)
        known = sorted({*LEVELS, *self.definitions, *RESERVED_WORDS})
        close = difflib.get_close_matches(token.key, known, n=1, cutoff=0.7)
        hint = f" Você quis dizer '{close[0]}'?" if close else " Use /define para criar suas próprias palavras."
        raise RequestError(f"Não conheço a palavra '{token.text}'.{hint}", token.start, token.end)

    # -- result -----------------------------------------------------------------
    def merged(self) -> _Constraints:
        """The text's own constraints, completed by its defined words (which must agree among themselves)."""
        result = _Constraints(**{**self.own.__dict__, "moves": list(self.own.moves)})
        sources: Dict[str, str] = {}
        for token, brought in self.inherited:
            if (brought.start is not None or brought.moves) and self.own.start is None:
                if "energy" in sources:
                    raise RequestError(f"'{sources['energy']}' e '{token.text}' definem energias diferentes.", token.start, token.end)
                sources["energy"] = token.text
                result.start, result.first_move = brought.start, brought.first_move or self.own.first_move
                result.moves = brought.moves + self.own.moves
                if brought.start is not None and self.own.first_move and (self.own.moves[0] - brought.start) * self.own.first_move <= 0:
                    raise RequestError(f"O arco não combina com a energia de '{token.text}' ({brought.start * 100:.0f}).",
                                       token.start, token.end)
            elif brought.start is None and brought.moves and self.own.start is not None and not self.own.moves:
                # 'calm, party' with party = 'build to energetic': the word's arc goes on from the request's level.
                if "energy" in sources:
                    raise RequestError(f"'{sources['energy']}' e '{token.text}' definem energias diferentes.", token.start, token.end)
                sources["energy"] = token.text
                if brought.first_move and (brought.moves[0] - self.own.start) * brought.first_move <= 0:
                    raise RequestError(f"O arco de '{token.text}' não combina com a energia do pedido ({self.own.start * 100:.0f}).",
                                       token.start, token.end)
                result.moves, result.first_move = list(brought.moves), brought.first_move
            for name in ("tempo", "minutes", "harmonic", "variation"):
                value = getattr(brought, name)
                if value is None or getattr(self.own, name) is not None:
                    continue
                if name in sources and getattr(result, name) != value:
                    raise RequestError(f"'{sources[name]}' e '{token.text}' se contradizem.", token.start, token.end)
                sources[name] = token.text
                setattr(result, name, value)
        return result

    def level_of_word(self) -> Optional[float]:
        """The energy of a defined word used as a level ('build to party'): only its energy counts there."""
        constraints = self.merged()
        return constraints.start if constraints.start is not None else (constraints.moves[-1] if constraints.moves else None)


def _arc(constraints: _Constraints) -> Tuple[float, ...]:
    if constraints.start is not None:
        return (constraints.start, *constraints.moves)
    if constraints.moves:
        # "build to energetic" alone: from the other end of the scale, unless the target is already there.
        first = constraints.moves[0]
        start = min(LEVELS["calm"], first / 2) if constraints.first_move > 0 else max(LEVELS["energetic"], (1 + first) / 2)
        return (start, *constraints.moves)
    return ()


def parse_request(text: str, definitions: Optional[Mapping[str, str]] = None) -> CurationRequest:
    """Parses a request; `definitions` maps folded words to their constraints. Raises RequestError."""
    constraints = _Parser(text, definitions or {}).parse().merged()
    low, high = constraints.tempo or (None, None)
    return CurationRequest(
        text=text.strip(),
        arc=_arc(constraints),
        min_bpm=low,
        max_bpm=high,
        minutes=constraints.minutes if constraints.minutes is not None else DEFAULT_DURATION_MINUTES,
        harmonic=constraints.harmonic if constraints.harmonic is not None else True,
        variation=constraints.variation or 0,
    )


def check_definition(word: str, constraints: str, definitions: Mapping[str, str]) -> None:
    """Raises RequestError when '/define word = constraints' would not work (the position refers to
    `constraints`, except for problems with the word itself)."""
    key = fold_text(word)
    if not WORD_PATTERN.fullmatch(word.strip()):
        raise RequestError(f"'{word}' não serve como nome: use uma só palavra, começando por letra.")
    if key in RESERVED_WORDS:
        raise RequestError(f"'{word}' faz parte da linguagem dos pedidos e não pode ser redefinida.")
    # Parsed as the definition would be: inside it, the word itself has its built-in meaning. Words
    # that use this one are expanded too, so a circle (a = b, b = a) is found here, not later.
    _Parser(constraints, {**definitions, key: constraints}, (key,)).parse().merged()
