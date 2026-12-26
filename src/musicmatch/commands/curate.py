"""Mood Curator Commands (ADR 0023, ADR 0024).

    /curate <request> [--append]    Builds a set from the library and fills the play queue with it:
                                    replaces the queue (asks first when it has tracks) or, with
                                    --append, adds to its end. '/curate' alone shows the vocabulary.
    /define                         Lists the words you defined.
    /define <word>                  Shows one.
    /define <word> = <constraints>  Saves a word to use in requests ('/define foco = relaxed, 90-110 bpm').
    /define <word> =                Removes it.
    /why <id or search>             Explains why a track is, or is not, in the last set.

Requests are written in a small English vocabulary, described in musicmatch.curator.request, for
example: /curate calm, 90-110 bpm, build to energetic over 40 min
"""

from typing import List

from musicmatch.commands.base import Command, CommandContext
from musicmatch.commands.player import _player
from musicmatch.commands.playlist import _confirm, _plural
from musicmatch.services.track_lookup import find_track


def _service(ctx: CommandContext):
    # Imported lazily: NumPy/SciPy are only loaded when the curator is used (as in /analyze).
    from musicmatch.services.curator import CuratorService

    return CuratorService(ctx.db)


class _CuratorCommand(Command):
    usage = ""

    def __init__(self, name: str, description: str) -> None:
        super().__init__()
        self._name = name
        self._description = description
        self._default_error_messages = {"usage": f"Uso: {self.usage}"}


class CurateCommand(_CuratorCommand):
    usage = "/curate <pedido> [--append]   ex.: /curate calm, 90-110 bpm, build to energetic over 40 min"

    def __init__(self) -> None:
        super().__init__("/curate", "Monta um set da sua biblioteca a partir de um pedido: /curate <pedido> [--append]")

    def execute(self, args: List[str], ctx: CommandContext) -> bool:
        from musicmatch.curator.request import RequestError

        append = any(a.lower() == "--append" for a in args)
        unknown = [a for a in args if a.startswith("--") and a.lower() != "--append"]
        if unknown:
            ctx.ui.render_error(f"Opção desconhecida: {', '.join(unknown)}.")
            ctx.ui.render_info(self.get_default_error_messages()["usage"])
            return True
        text = " ".join(a for a in args if not a.startswith("--"))
        if not text:
            self._show_vocabulary(ctx)
            return True
        service = _service(ctx)
        try:
            result = service.curate(text)
        except RequestError as exc:
            ctx.ui.render_request_error(text, exc)
            return True
        if result.picks:
            ctx.ui.render_curated_set(result)
            if self._fill_queue(result, append, ctx):
                service.remember_set(result)
        elif result.candidates == 0 and result.pending_analysis:
            ctx.ui.render_warning("Nenhuma faixa que sirva para este pedido tem a análise acústica atual.")
        else:
            ctx.ui.render_no_set(result)
        if result.missing_files:
            ctx.ui.render_warning(f"{_plural(result.missing_files)} ficaram de fora porque o arquivo não está no disco.")
        if result.pending_analysis:
            ctx.ui.render_info(f"{_plural(result.pending_analysis)} ainda sem a análise atual ficaram de fora: rode /analyze.")
        return True

    def _show_vocabulary(self, ctx: CommandContext) -> None:
        from musicmatch.curator.request import LEVELS

        levels = ", ".join(f"{word} ({level * 100:.0f})" for word, level in LEVELS.items())
        ctx.ui.render_info(self.get_default_error_messages()["usage"])
        ctx.ui.render_info(f"Energia: {levels} ou energy 0-100.")
        ctx.ui.render_info("Arco: build to <energia>, fall to <energia>, then <energia>.")
        ctx.ui.render_info("Andamento: 90-110 bpm, 100 bpm, under 100 bpm, over 120 bpm.")
        ctx.ui.render_info("Duração: over 40 min, 1h30 (padrão: 60 min). Outros: any key, variation 2.")
        ctx.ui.render_info("Suas próprias palavras: /define <palavra> = <pedido>.")

    @staticmethod
    def _fill_queue(result, append: bool, ctx: CommandContext) -> bool:
        """Returns False when the user prefers to keep the queue as it is."""
        from musicmatch.domain.player import PlayerState

        player = _player(ctx)
        tracks = result.tracks
        queue = player.status().queue
        same = [t.id for t in queue] == [t.id for t in tracks]
        if not append and queue and not same and not _confirm(
            f"A fila atual ({_plural(len(queue))}) será substituída por este set ({_plural(len(tracks))}). "
            "Para guardá-la antes, use /playlist-save <nome>. Continuar?"
        ):
            ctx.ui.render_info("A fila não foi alterada.")
            return False
        player.queue_load(tracks, replace=not append, source=f"set '{result.request.text}'")
        if append:
            return True
        if player.state == PlayerState.STOPPED:
            ctx.ui.render_info("Use /queue-play para tocar, /why <id> para entender uma escolha e /playlist-save <nome> para guardar.")
        else:
            ctx.ui.render_info("A faixa atual continua; o set começa em seguida.")
        if not player.mix:
            ctx.ui.render_info("Use /queue-mix on para emendar as faixas sem silêncio, com as batidas alinhadas.")
        return True


class DefineCommand(_CuratorCommand):
    usage = "/define <palavra> = <pedido>   (sem '=': mostra; '/define <palavra> =': remove; sozinho: lista)"

    def __init__(self) -> None:
        super().__init__("/define", "Cria uma palavra sua para os pedidos de /curate: /define <palavra> = <pedido>")

    def execute(self, args: List[str], ctx: CommandContext) -> bool:
        from musicmatch.curator.request import RequestError
        from musicmatch.domain.text import fold_text

        service = _service(ctx)
        word, equals, constraints = (part.strip() for part in " ".join(args).partition("="))
        if not word and not equals:
            ctx.ui.render_mood_definitions(service.definitions())
            return True
        if not word:
            ctx.ui.render_error(self.get_default_error_messages()["usage"])
            return True
        if not equals:
            found = [d for d in service.definitions() if fold_text(d.word) == fold_text(word)]
            if found:
                ctx.ui.render_mood_definitions(found)
            else:
                ctx.ui.render_warning(f"Você não definiu '{word}'.")
                ctx.ui.render_info(self.get_default_error_messages()["usage"])
            return True
        if not constraints:
            if service.undefine(word):
                ctx.ui.render_success(f"'{word}' foi removida.")
            else:
                ctx.ui.render_warning(f"Você não definiu '{word}'.")
            return True
        try:
            service.define(word, constraints)
        except RequestError as exc:
            ctx.ui.render_request_error(constraints, exc)
            return True
        ctx.ui.render_success(f"Pronto: '{word}' agora significa '{constraints}'.")
        return True


class WhyCommand(_CuratorCommand):
    usage = "/why <id ou busca>   (sobre o último set montado com /curate)"

    def __init__(self) -> None:
        super().__init__("/why", "Explica por que uma faixa está (ou não) no último set: /why <id ou busca>")

    def execute(self, args: List[str], ctx: CommandContext) -> bool:
        if not args:
            ctx.ui.render_error(self.get_default_error_messages()["usage"])
            return True
        service = _service(ctx)
        last = service.last_set()
        if last is None:
            ctx.ui.render_warning("Nenhum set foi montado ainda. Comece com /curate <pedido>.")
            return True
        ref = " ".join(args)
        found = find_track(ctx.db, ref)
        positions = {pick.track.id: n for n, pick in enumerate(last.picks, start=1)}
        track = found.track
        if track is None:  # several tracks match: the one in the set is the one meant
            in_set = [t for t in found.candidates if t.id in positions]
            track = in_set[0] if len(in_set) == 1 else None
        if track is not None and track.id in positions:
            ctx.ui.render_pick_explanation(last, positions[track.id])
        elif track is not None:
            ctx.ui.render_not_picked(track, last, service.why_not(track, last))
        elif found.candidates:
            ctx.ui.render_warning(f"Mais de uma faixa corresponde a '{ref}'. Escolha com /why <id>:")
            ctx.ui.render_search_results(found.candidates)
        else:
            ctx.ui.render_error(f"Faixa '{ref}' não encontrada no catálogo.")
        return True


CURATOR_COMMANDS = [CurateCommand, DefineCommand, WhyCommand]

__all__ = [cls.__name__ for cls in CURATOR_COMMANDS] + ["CURATOR_COMMANDS"]
