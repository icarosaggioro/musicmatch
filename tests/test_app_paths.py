"""Where the .env and the data folder live (ADR 0022, issue #32)."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

from musicmatch import config
from musicmatch.config import is_source_checkout, resolve_app_paths, user_data_dir


def make_checkout(root: Path) -> Path:
    package = root / "src" / "musicmatch"
    package.mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname = 'musicmatch'\n")
    return package


def make_installed(site_packages: Path) -> Path:
    package = site_packages / "musicmatch"
    package.mkdir(parents=True)
    return package


def test_a_source_checkout_keeps_the_repository_data_folder_and_env(tmp_path):
    package = make_checkout(tmp_path / "repo")
    paths = resolve_app_paths(env={}, package_dir=package, platform="win32", home=tmp_path / "home")
    assert paths.source_checkout
    assert paths.env_file == tmp_path / "repo" / ".env"
    assert paths.data_dir == tmp_path / "repo" / "data"


def test_an_installed_copy_on_windows_uses_localappdata(tmp_path):
    """The regression: a non-editable install put the database in <venv>/Lib/data."""
    package = make_installed(tmp_path / "venv" / "Lib" / "site-packages")
    env = {"LOCALAPPDATA": str(tmp_path / "Local")}
    paths = resolve_app_paths(env=env, package_dir=package, platform="win32", home=tmp_path / "home")
    assert not paths.source_checkout
    assert paths.data_dir == tmp_path / "Local" / "MusicMatch"
    assert paths.env_file == tmp_path / "Local" / "MusicMatch" / ".env"
    assert paths.ffmpeg_dir == tmp_path / "Local" / "MusicMatch" / "ffmpeg"
    assert not paths.data_dir.is_relative_to(tmp_path / "venv")


def test_windows_without_localappdata_falls_back_to_the_profile(tmp_path):
    assert user_data_dir({}, "win32", tmp_path) == tmp_path / "AppData" / "Local" / "MusicMatch"


def test_macos_and_linux_follow_their_conventions(tmp_path):
    assert user_data_dir({}, "darwin", tmp_path) == tmp_path / "Library" / "Application Support" / "MusicMatch"
    assert user_data_dir({}, "linux", tmp_path) == tmp_path / ".local" / "share" / "musicmatch"
    xdg = {"XDG_DATA_HOME": str(tmp_path / "xdg")}
    assert user_data_dir(xdg, "linux", tmp_path) == tmp_path / "xdg" / "musicmatch"


def test_musicmatch_home_overrides_checkout_and_installed(tmp_path):
    env = {"MUSICMATCH_HOME": str(tmp_path / "custom")}
    for package in (make_checkout(tmp_path / "repo"), make_installed(tmp_path / "site")):
        paths = resolve_app_paths(env=env, package_dir=package, platform="win32", home=tmp_path)
        assert paths.data_dir == tmp_path / "custom"
        assert paths.env_file == tmp_path / "custom" / ".env"


def test_a_src_folder_without_pyproject_is_not_a_checkout(tmp_path):
    package = tmp_path / "somewhere" / "src" / "musicmatch"
    package.mkdir(parents=True)
    assert not is_source_checkout(package)


def test_this_repository_is_detected_as_a_checkout():
    assert is_source_checkout(config.PACKAGE_DIR)


def test_settings_follow_the_data_folder_and_per_path_variables_still_win(tmp_path):
    """A fresh interpreter: the .env of MUSICMATCH_HOME is read and the defaults land in it."""
    home = tmp_path / "mm-home"
    home.mkdir()
    (home / ".env").write_text("GEMINI_MODEL=model-from-dotenv\nDATABASE_PATH=" + str(tmp_path / "x.db") + "\n")
    env = {k: v for k, v in os.environ.items() if k not in {
        "DATABASE_PATH", "MUSICMATCH_STAGING_DIR", "MUSICMATCH_LOG_DIR", "MUSICMATCH_LIBRARY_CONFIG", "GEMINI_MODEL"}}
    env["MUSICMATCH_HOME"] = str(home)
    script = textwrap.dedent("""
        import json
        from musicmatch.config import settings
        print(json.dumps([settings.GEMINI_MODEL, settings.DATABASE_PATH, settings.STAGING_DIR,
                          settings.LOG_DIR, settings.LIBRARY_CONFIG_PATH]))
    """)
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    import json

    model, database, staging, logs, library_config = json.loads(result.stdout)
    assert model == "model-from-dotenv"
    assert Path(database) == tmp_path / "x.db"  # a per-path variable wins over the data folder
    assert Path(staging) == home / "staging"
    assert Path(logs) == home / "logs"
    assert Path(library_config) == home / "library_config.json"
    assert not (home / "staging").exists()  # resolving paths creates nothing
