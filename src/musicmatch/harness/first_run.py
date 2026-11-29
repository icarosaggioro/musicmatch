"""First-run setup: asks for the Gemini API key and stores it in the per-user .env (issue #32).

The key is read without echo (getpass) and written only to the .env file of this copy of
MusicMatch (ADR 0022 says where that is). It is never printed or logged: the screen shows only
the file it went to. Skipping is allowed — the app then starts with the agent disabled.
"""

import getpass
import os
import re
from pathlib import Path
from typing import Callable, Optional

from musicmatch.config import ENV_FILE, settings

KEY_NAME = "GEMINI_API_KEY"
KEY_URL = "https://aistudio.google.com/apikey"
_KEY_LINE = re.compile(rf"^\s*#?\s*{KEY_NAME}\s*=")
_ENV_HEADER = (
    "# MusicMatch configuration, created on first run.\n"
    "# Every setting is optional; see the README (Configuration) for the full list.\n"
)


def needs_first_run(env_file: Path = ENV_FILE, api_key: Optional[str] = None) -> bool:
    """True on a real first run: no key configured anywhere and no .env written yet."""
    key = settings.GEMINI_API_KEY if api_key is None else api_key
    return not key and not env_file.exists()


def save_api_key(env_file: Path, key: Optional[str]) -> None:
    """Writes (or, with ``key=None``, leaves commented out) the key line, keeping other lines."""
    line = f"{KEY_NAME}={key}" if key else f"# {KEY_NAME}="
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else _ENV_HEADER.splitlines()
    for index, existing in enumerate(lines):
        if _KEY_LINE.match(existing):
            if key or existing.lstrip().startswith("#"):
                lines[index] = line
            break  # an active key is never replaced by a skip
    else:
        lines.append(line)
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_setup(
    env_file: Path = ENV_FILE,
    read_secret: Callable[[str], str] = getpass.getpass,
    write: Callable[[str], None] = print,
) -> bool:
    """Asks for the key; returns True when one was saved. Empty input skips (nothing is lost)."""
    write("")
    write("🔑 Configuração do MusicMatch")
    write("   O agente de IA usa o Google Gemini e precisa de uma chave da API (gratuita).")
    write(f"   Crie uma em {KEY_URL} e cole aqui. Ela não aparece na tela.")
    write("   Deixe vazio e tecle Enter para pular: os comandos de barra (/help) funcionam sem ela.")
    try:
        key = read_secret("   Chave da API Gemini: ").strip()
    except (EOFError, KeyboardInterrupt):
        key = ""
    if key and not re.fullmatch(r"[A-Za-z0-9_\-]{20,}", key):
        write("   ⚠️ Isso não parece uma chave da API Gemini (só letras, números, '-' e '_'). Nada foi salvo.")
        key = ""
    if not key:
        save_api_key(env_file, None)
        write(f"   Pulado. Para configurar depois: musicmatch --setup (ou edite {env_file}).")
        return False
    save_api_key(env_file, key)
    os.environ[KEY_NAME] = key
    settings.GEMINI_API_KEY = key
    write(f"   ✅ Chave salva em {env_file}")
    return True
