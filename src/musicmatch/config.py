"""Módulo de Configuração e Variáveis de Ambiente.

Where the data lives (ADR 0022):
- Source checkout (the package sits in ``<repo>/src/musicmatch`` next to ``pyproject.toml``,
  editable install or not): ``.env`` at the repository root and data in ``<repo>/data``, as
  always.
- Installed copy (e.g. ``uv tool install`` / ``pip install``): one per-user folder outside the
  package, so reinstalling or upgrading never wipes the catalog — ``%LOCALAPPDATA%\\MusicMatch``
  on Windows, ``~/Library/Application Support/MusicMatch`` on macOS and
  ``$XDG_DATA_HOME/musicmatch`` (``~/.local/share/musicmatch``) elsewhere.
- ``MUSICMATCH_HOME`` (process environment only, not ``.env``) overrides both: ``.env`` and data
  go to that folder. The per-path variables (``DATABASE_PATH``, ``MUSICMATCH_LOG_DIR``, ...) still
  win over all of these.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from dotenv import load_dotenv

PACKAGE_DIR = Path(__file__).resolve().parent
# Repository root in a source checkout; meaningless (but harmless) in an installed copy.
PROJECT_ROOT = PACKAGE_DIR.parent.parent

APP_DIR_NAME = "MusicMatch"


@dataclass(frozen=True)
class AppPaths:
    """Where the configuration file and the data folder of this copy of MusicMatch live."""

    env_file: Path
    data_dir: Path
    source_checkout: bool

    @property
    def ffmpeg_dir(self) -> Path:
        """Where the installer puts a private FFmpeg build (found without editing .env)."""
        return self.data_dir / "ffmpeg"


def is_source_checkout(package_dir: Path) -> bool:
    """True when the package runs from ``<repo>/src/musicmatch`` of a checkout with pyproject.toml."""
    root = package_dir.parent.parent
    return package_dir.parent.name == "src" and (root / "pyproject.toml").is_file()


def user_data_dir(env: Mapping[str, str], platform: str, home: Path) -> Path:
    """The per-user data folder of an installed copy, following each OS's convention."""
    if platform == "win32":
        local = (env.get("LOCALAPPDATA") or "").strip()
        return (Path(local) if local else home / "AppData" / "Local") / APP_DIR_NAME
    if platform == "darwin":
        return home / "Library" / "Application Support" / APP_DIR_NAME
    xdg = (env.get("XDG_DATA_HOME") or "").strip()
    return (Path(xdg) if xdg else home / ".local" / "share") / APP_DIR_NAME.lower()


def resolve_app_paths(
    env: Optional[Mapping[str, str]] = None,
    package_dir: Optional[Path] = None,
    platform: Optional[str] = None,
    home: Optional[Path] = None,
) -> AppPaths:
    """Resolves the .env file and data folder (pure: every input can be injected by tests)."""
    env = os.environ if env is None else env
    package_dir = PACKAGE_DIR if package_dir is None else package_dir
    platform = sys.platform if platform is None else platform
    home = Path.home() if home is None else home

    override = (env.get("MUSICMATCH_HOME") or "").strip()
    if override:
        base = Path(override).expanduser()
        return AppPaths(env_file=base / ".env", data_dir=base, source_checkout=False)
    if is_source_checkout(package_dir):
        root = package_dir.parent.parent
        return AppPaths(env_file=root / ".env", data_dir=root / "data", source_checkout=True)
    base = user_data_dir(env, platform, home)
    return AppPaths(env_file=base / ".env", data_dir=base, source_checkout=False)


APP_PATHS = resolve_app_paths()
DATA_DIR = APP_PATHS.data_dir
ENV_FILE = APP_PATHS.env_file
load_dotenv(ENV_FILE)


class Settings:
    """Configurações globais da aplicação."""

    # No default: an unset key is None, and the agent is then disabled (issue #32).
    GEMINI_API_KEY: Optional[str] = os.getenv("GEMINI_API_KEY")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
    # Developer log (ADR 0019): unforeseen errors with tracebacks, rotating text file.
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    LOG_DIR: str = os.getenv("MUSICMATCH_LOG_DIR", "").strip() or str(DATA_DIR / "logs")
    DATABASE_PATH: str = os.getenv("DATABASE_PATH", str(DATA_DIR / "musicmatch.db"))
    STAGING_DIR: str = os.getenv("MUSICMATCH_STAGING_DIR", str(DATA_DIR / "staging"))
    MANAGED_LIBRARY_DIR: str = os.getenv("MUSICMATCH_LIBRARY_DIR", "")
    # Where /library set-path persists the chosen Managed Library Directory (ADR 0012).
    LIBRARY_CONFIG_PATH: str = os.getenv("MUSICMATCH_LIBRARY_CONFIG", "").strip() or str(
        DATA_DIR / "library_config.json"
    )
    DOWNLOAD_DEFAULT_FORMAT: str = os.getenv("DOWNLOAD_DEFAULT_FORMAT", "native")
    DOWNLOAD_MAX_DURATION_SECONDS: int = int(os.getenv("DOWNLOAD_MAX_DURATION_SECONDS", "1800"))
    DOWNLOAD_PLAYLIST_MAX_TRACKS: int = int(os.getenv("DOWNLOAD_PLAYLIST_MAX_TRACKS", "50"))
    # Acoustic analysis (ADR 0014): explicit FFmpeg binary (empty = discover on PATH, then the
    # private build the installer puts in <data folder>/ffmpeg, ADR 0022) and parallel worker
    # count (0 = automatic, based on CPU count).
    FFMPEG_PATH: str = os.getenv("MUSICMATCH_FFMPEG_PATH", "")
    ANALYSIS_WORKERS: int = int(os.getenv("MUSICMATCH_ANALYSIS_WORKERS", "0"))
    # Playback (ADR 0015): force a miniaudio output backend (wasapi, dsound, winmm, coreaudio,
    # pulseaudio, alsa, jack, null); empty = automatic selection for the platform.
    AUDIO_BACKEND: str = os.getenv("MUSICMATCH_AUDIO_BACKEND", "")
    # Play counting (ADR 0016): a play counts after this many seconds of actual listening
    # (shorter tracks count when heard to the end).
    PLAY_COUNT_SECONDS: float = float(os.getenv("MUSICMATCH_PLAY_COUNT_SECONDS", "60"))
    # Issues (ADR 0019): dismissed issues not seen again for this many days are purged at startup.
    ISSUE_RETENTION_DAYS: int = int(os.getenv("MUSICMATCH_ISSUE_RETENTION_DAYS", "180"))

settings = Settings()
