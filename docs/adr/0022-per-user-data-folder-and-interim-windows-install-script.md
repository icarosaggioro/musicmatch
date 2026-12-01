# 0022. Per-User Data Folder and an Interim Windows Install Script

**Status:** Proposed. The install script is an **interim** solution: the owner prefers a fuller installer, which [issue #33](https://github.com/icarosaggioro/musicmatch/issues/33) will revisit soon. The data-folder rule (decision 1) is meant to outlive it.

## Context
MusicMatch was only ever run from a source checkout. Installing it on a second Windows PC took Python 3.14.6, uv, a git clone, hand-editing `.env` and installing FFmpeg ([issue #32](https://github.com/icarosaggioro/musicmatch/issues/32)). Two defects blocked any real install:
- `config.py` derived every data path from `__file__` (`<repo>/data/...` and `<repo>/.env`). In a non-editable install that resolves inside the Python environment, for example `<venv>\Lib\data\musicmatch.db`. A reinstall or upgrade would wipe the catalog, the play history, the playlists and the API key.
- Without `GEMINI_API_KEY` the app refused to start, although every slash command works without the agent.

Native wheels (`numpy`, `scipy`, `miniaudio` with WASAPI output) must keep working, and FFmpeg is optional but needed for M4A/AAC, Opus, WMA, AIFF and some OGG files.

## Decision
1. **Where the data lives.** `musicmatch.config.resolve_app_paths` chooses one folder for the `.env` and the data (database, `logs/`, `staging/`, `library_config.json`, the private `ffmpeg/`):
   - `MUSICMATCH_HOME`, when set in the process environment (not in `.env`), wins;
   - a **source checkout** (the package is `<repo>/src/musicmatch` next to `pyproject.toml`, editable install or not) keeps `<repo>/.env` and `<repo>/data`, so development is unchanged;
   - an **installed copy** uses a per-user folder outside the package: `%LOCALAPPDATA%\MusicMatch` on Windows (local, not roaming: the catalog and the staging area are large and machine-specific), `~/Library/Application Support/MusicMatch` on macOS, `$XDG_DATA_HOME/musicmatch` (default `~/.local/share/musicmatch`) elsewhere.

   The per-path variables (`DATABASE_PATH`, `MUSICMATCH_LOG_DIR`, `MUSICMATCH_STAGING_DIR`, `MUSICMATCH_LIBRARY_CONFIG`) still override the folder. `musicmatch --paths` prints the result. The test sandbox ([ADR 0021](0021-test-isolation-session-sandbox-and-filesystem-guard.md)) sets `MUSICMATCH_HOME`, so no `.env` is read during tests.
2. **No key, no agent, still an app.** Without a key the Harness starts with a `DisabledAgent` (a null object): slash commands work, and a natural-language prompt explains how to enable the agent. On a real first run (no key and no `.env` yet, in a terminal) the CLI asks for the key with hidden input and writes it to that folder's `.env`. Skipping writes a commented-out line, so the question is not repeated; `musicmatch --setup` asks again. The key is never printed or logged.
3. **FFmpeg lookup** adds a last step: after `MUSICMATCH_FFMPEG_PATH` and `PATH`, the private build in `<data folder>/ffmpeg/bin`.
4. **Interim installer: `scripts/install.ps1`** (per-user, no administrator rights). It installs uv (pinned version) if missing, then runs `uv tool install` on a uv-managed Python 3.14 with the versions locked in `scripts/install-constraints.txt` (exported from `uv.lock`). It downloads the gyan.dev FFmpeg "release essentials" build into the data folder after checking the published SHA-256, unless `ffmpeg` is already on `PATH`, and creates Start-menu shortcuts. Running it again upgrades in place. `scripts/uninstall.ps1` removes the command, the shortcuts and the private FFmpeg, and keeps the data; with `-RemoveData` and a typed confirmation it sends the data folder to the Recycle Bin.

## Consequences
- Upgrading or reinstalling can no longer destroy user data, and a clean Windows account needs one command to install the app.
- The installed copy runs the same official wheels as development (no freezing), so `numpy`, `scipy` and miniaudio's WASAPI output behave as they do in the tests. This was checked from an installed copy on Windows 10 (WASAPI playback device started).
- **Why it is not ideal:** the installer needs internet access, runs a downloaded PowerShell script (and, without uv, uv's own installer), shows a console instead of a setup wizard, has no entry in Windows "Installed apps", is unsigned, and depends on astral.sh, GitHub, PyPI and gyan.dev being reachable. The FFmpeg checksum is published on the same host as the archive, so it detects a corrupted download, not a compromised host; archive paths are checked before extraction (zip-slip). Locked versions are only as fresh as `uv.lock` (yt-dlp in particular needs regular updates).
- Existing data in a checkout's `data/` folder is **not** migrated automatically: copying it into the per-user folder is a manual step documented in the README. Automating it would mean guessing which checkout is "the" data.
- Two `.env` locations now exist (checkout and per-user). `musicmatch --paths` removes the guesswork.

## Alternatives considered
- **PyInstaller or Nuitka bundle plus Inno Setup:** offline `setup.exe` and an uninstall entry, but freezing numpy, scipy, miniaudio, google-genai and yt-dlp is fragile, each build is about 150 to 250 MB, and an unsigned exe triggers SmartScreen and antivirus warnings. Deferred to issue #33, which the owner prefers in the long run.
- **MSIX:** clean install and updates, but needs a code-signing certificate (a self-signed one must be imported by an administrator), virtualizes `AppData` writes, and is a poor fit for a console app.
- **winget for FFmpeg:** official and upgradable, but changes the user `PATH` (visible only in new terminals) and leaves FFmpeg outside the uninstaller's control.
- **Roaming `%APPDATA%`:** would sync a large catalog and staging area across machines with a roaming profile; local is the right scope for this data.
