"""Version Command (/version).

Shows which copy of MusicMatch is running: its version, where it was installed from (a GitHub
tag, branch or commit, or a local checkout) and the Python it runs on (issue #73).
"""

from typing import List

from musicmatch.build_info import describe_build
from musicmatch.commands.base import Command, CommandContext


class VersionCommand(Command):
    """Mostra a versão do MusicMatch e de onde ela foi instalada."""

    def __init__(self) -> None:
        super().__init__()
        self._name = "/version"
        self._description = "Mostra a versão do MusicMatch, de onde ela foi instalada e o Python em uso."
        self._default_error_messages = {
            "usage": "Uso: /version (não requer argumentos adicionais).",
        }

    def execute(self, args: List[str], ctx: CommandContext) -> bool:
        for line in describe_build().lines():
            ctx.ui.render_info(line)
        return True


__all__ = ["VersionCommand"]
