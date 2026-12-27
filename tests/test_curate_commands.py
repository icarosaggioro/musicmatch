"""/curate, /define, /why and the energy line of /analyze show, typed as a user would (ADR 0024)."""

from unittest.mock import MagicMock, patch

import pytest

from curation_library import plain_track
from musicmatch.commands.base import CommandContext
from musicmatch.commands.registry import CommandRegistry
from musicmatch.domain.player import PlayerState, PlayerStatus
from musicmatch.services.curator import CuratorService
from musicmatch.services.player import PlayerService
from musicmatch.ui.renderer import ConsoleUI
from test_curator_service import add, db_path, repo  # noqa: F401 (fixtures)


@pytest.fixture
def player():
    service = PlayerService(output=MagicMock())
    with patch("musicmatch.services.player.get_player_service", return_value=service):
        yield service
    service.shutdown()


@pytest.fixture
def run(repo, player, capsys):  # noqa: F811
    registry = CommandRegistry()
    ctx = CommandContext(ui=ConsoleUI(), agent=None, db=repo, registry=registry)

    def dispatch(line):
        capsys.readouterr()
        assert registry.dispatch(line, ctx) is True
        return capsys.readouterr().out

    return dispatch


@pytest.fixture
def answer(monkeypatch):
    questions = []

    def reply(text):
        monkeypatch.setattr("builtins.input", lambda question="": questions.append(question) or text)
        return questions

    reply("n")
    return reply


def queue_ids(player):
    return [t.id for t in player.status().queue]


def test_curate_shows_the_set_and_fills_the_queue_without_playing(run, player, add, repo):  # noqa: F811
    add([plain_track(n) for n in range(60)])
    out = run("/curate calm, 90-110 bpm, build to energetic over 40 min")
    assert "Entendi: energia 15 → 85 · 90-110 BPM · 40 min · tonalidades compatíveis" in out
    assert "10 faixas · 40.0 min" in out and "100% das passagens" in out
    assert len(queue_ids(player)) == 10 and player.state == PlayerState.STOPPED and "/queue-play" in out
    assert [p.track.id for p in CuratorService(repo).last_set().picks] == queue_ids(player)


def test_a_queue_with_tracks_is_only_replaced_after_asking(run, player, add, answer):  # noqa: F811
    entries = add([plain_track(n) for n in range(60)])
    player.queue_add_last(entries[0])
    questions = answer("n")
    out = run("/curate 100 bpm, 20 min")
    assert "1 faixa)" in questions[0] and "não foi alterada" in out and queue_ids(player) == [entries[0].id]
    run("/curate 100 bpm, 20 min --append")
    assert len(questions) == 1 and len(queue_ids(player)) == 6 and queue_ids(player)[0] == entries[0].id
    answer("s")
    run("/curate 100 bpm, 20 min")
    assert len(queue_ids(player)) == 5


def test_why_keeps_talking_about_the_set_in_the_queue(run, player, add, answer):  # noqa: F811
    add([plain_track(n) for n in range(60)])
    run("/curate calm, 20 min")
    answer("n")
    run("/curate intense, 20 min")  # shown, but declined
    assert "no set: calm, 20 min" in run(f"/why {player.status().queue[0].id}")


def test_errors_point_at_the_word(run, player):
    lines = run("/curate calm, 90-110 bpm,  bild to energetic").splitlines()
    text = next(i for i, line in enumerate(lines) if "bild" in line)
    marker = lines[text + 1]
    assert lines[text][marker.index("^"):marker.rindex("^") + 1] == "bild"
    assert "Você quis dizer 'build'?" in lines[text + 2] and queue_ids(player) == []


def test_curate_alone_teaches_the_vocabulary(run):
    out = run("/curate")
    assert "build to energetic" in out and "calm (15)" in out and "/define" in out
    assert "Opção desconhecida: --shuffle" in run("/curate calm --shuffle")


def test_an_impossible_request_says_what_to_loosen(run, player, add):  # noqa: F811
    add([plain_track(n) for n in range(20)])
    out = run("/curate 120-140 bpm, 40 min")
    assert "Nenhum set atende" in out and "Experimente: 100-160 bpm" in out and queue_ids(player) == []


def test_a_library_without_analysis_is_told_to_run_it(run, repo, add):  # noqa: F811
    add([plain_track(n) for n in range(20)])
    repo.conn.execute("UPDATE track_analysis SET analysis_version = 1")
    out = run("/curate calm, 40 min")
    assert "Nenhuma faixa" in out and "20 faixas ainda sem a análise atual" in out and "/analyze" in out


def test_define_lists_shows_saves_and_removes(run, add):  # noqa: F811
    add([plain_track(n) for n in range(20)])
    assert "Nenhuma ainda" in run("/define")
    assert "'foco' agora significa '100 bpm, 20 min'" in run("/define foco = 100 bpm, 20 min")
    assert "foco = 100 bpm, 20 min" in run("/define") and "foco = 100 bpm" in run("/define FOCO")
    assert "5 faixas · 20.0 min" in run("/curate foco")
    assert "removida" in run("/define foco =") and "não definiu" in run("/define foco =")
    assert "não definiu" in run("/define foco") and "Uso: /define" in run("/define = calm")
    assert "^^^^" in run("/define foco = clam") and "Nenhuma ainda" in run("/define")


def test_why_explains_picks_and_absences(run, player, add):  # noqa: F811
    assert "Nenhum set foi montado" in run("/why trk_0000")
    entries = add([plain_track(n, title=f"Song{n:02d}") for n in range(60)])
    run("/curate calm, build to energetic, 90-110 bpm, 40 min")
    first, second = player.status().queue[:2]
    out = run(f"/why {first.id}")
    assert "Posição 1 de 10" in out and "o arco pedia" in out and "dentro do pedido" in out and "neutro" in out
    assert "volume" in out and "Posição 2 de 10" in run(f"/why {second.title}")
    assert "combina com 8A da faixa anterior" in run(f"/why {second.id}")
    outside = next(e for e in entries if e.id not in queue_ids(player))
    assert "não está no último set" in run(f"/why {outside.title}")
    assert "não encontrada" in run("/why zzzz") and "Uso: /why" in run("/why")
    assert "Mais de uma faixa" in run("/why Artist")


def test_analyze_show_accepts_short_ids_and_tells_the_energy(run, repo, add):  # noqa: F811
    entry = add([plain_track(n, track_id=f"trk_{n:02d}ab" + "0" * 60) for n in range(11)])[10]
    with patch("musicmatch.services.analysis.acoustic_analysis_service") as analysis:
        analysis.get_analysis.side_effect = repo.get_analysis
        out = run(f"/analyze show {entry.id[:12]}")
    assert "Densidade rítmica  : 3.3 ataques/s" in out and "Brilho" in out
    assert "Energia: 100 de 100" in out
    assert "não encontrada" in run("/analyze show trk_ffff")



def test_why_leaves_out_the_line_of_ranks_when_none_is_known(capsys):
    from musicmatch.domain.curation import CuratedPick, CuratedSet, CurationRequest
    from musicmatch.domain.models import Track
    from musicmatch.ui.renderer import ConsoleUI

    track = Track(id="trk_x", title="x", artist="y", album="", genre="", duration_seconds=200, bitrate_kbps=1, bpm=100, file_path="x")
    curated = CuratedSet(request=CurationRequest(text="calm"), picks=[CuratedPick(track=track, seconds=200, energy=0.2)],
                         created_at="2026-12-21")
    ConsoleUI().render_pick_explanation(curated, 1)
    assert not [line for line in capsys.readouterr().out.splitlines() if line.strip() in ("", "·") and line]
