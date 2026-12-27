# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

## [0.4.0] - 2026-12-27
### Added
- Mood Curator (Front 4, ADR 0023, ADR 0024, #10), offline and without an AI model:
  - `/curate <request> [--append]` builds a set from your library, for example `/curate calm, 90-110 bpm, build to energetic over 40 min`, and puts it in the play queue. The set keeps to the duration (± 2 min), the tempo range and the energy arc, at least 90% of neighbouring tracks have compatible keys, and no recording repeats; an independent checker verifies each set. When the library cannot satisfy a request, it says which part to loosen and suggests what to type.
  - `/define <word> = <constraints>` saves words of your own for requests; `/define` lists them.
  - `/why <id | search>` explains why a track is, or is not, in the last set, also after a restart.
  - The curator favours tracks you finish over those you skip, and lets tracks heard in the last week rest. It also prefers neighbours with close tempos, so that the Mixer can align their beats.
  - A 40-minute set from 10,000 tracks takes about half a second (synthetic library).
- Mixer (Front 7, ADR 0025, #45): `/queue-mix [on|off]` plays the queue like a DJ. One sound device stays open, so there is no silence between tracks, and the beats of both songs are aligned through each transition while the tempo glides from one to the other, without changing the pitch. Songs whose keys clash overlap for one bar only; songs without a steady beat or with tempos too far apart are crossfaded. The mode is kept across restarts and shown in `/queue` and at startup. It needs no new measurement of the library and no new dependency. Off by default. Limits: see "Known limits" in the README.
- Energy score of every analysed track, relative to your library, shown by `/analyze show <id>`. `scripts/rate_energy.py` plays excerpts of your tracks and collects your ratings in an anonymous CSV (it also runs with 0.3.3), and `scripts/calibrate_energy.py` compares them with the score and suggests weights. The default weights were compared with 40 tracks rated by ear and kept.
- The play history records how each play ended (finished, skipped, stopped), also for plays too short to count. Play counters are unchanged.
- `/version` and `musicmatch --version` (#73): the version, where this copy was installed from (the GitHub tag, branch or commit given to `install.ps1 -Ref`, a VCS commit or a local checkout, read from the package's install record) and the Python version. A build installed from a branch or commit reports the same version number as the last release; its source tells them apart.

### Changed
- The acoustic analysis also measures rhythmic density, brightness, curve fullness and the loudness of the start and the end (analysis version 2). **Run `/analyze` once after upgrading**: every track is measured again (you can interrupt and resume it). Existing results, duplicates included, keep working meanwhile.
- The test suite is faster (shorter synthetic songs, shared measurements, a quicker synthesiser); no test was removed.

### Fixed
- `/analyze show` accepts the short track IDs that `/list` and `/search` display.
- A file without a single audio sample is reported as unplayable and skipped, instead of counting as played and entering the history as heard to the end.

## [0.3.4] - 2026-12-20
### Added
- `imageio-ffmpeg` in the `dev` extras: when FFmpeg is not on the `PATH`, `tests/conftest.py` exposes its bundled binary as `ffmpeg` for the test session, so the FFmpeg tests run without a system-wide install. Runtime dependencies and `scripts/install-constraints.txt` are unchanged.
- Dependabot (`.github/dependabot.yml`, #58): weekly updates of the `uv` lock and GitHub Actions, minor and patch bumps grouped, a 7-day cooldown, at most 5 open PRs per ecosystem, and security updates grouped into one PR. `alibaba/open-code-review` stays hand-bumped. Commits use the new `deps` scope.
- `scripts/export_constraints.py` regenerates `scripts/install-constraints.txt` from `uv.lock` and keeps its header, which `uv export -o` used to drop. Tests check the header and the stale-pin detection (#58).

### Changed
- `scripts/check.py` runs in `uv sync` environments too (#67): the dependency gate uses `pip check` when the interpreter has pip and `uv pip check` on the same interpreter otherwise, and fails with an install hint when neither is available.
- `google-genai` 2.31 → 3.7 (#64). SDK 3 defaults the Gemini Developer API to `v1`, which lacks the `-preview` models and the `*-latest` aliases that `/model` can select, so the agent pins `v1beta` as before. The SDK now uses `httpx2` instead of `httpx`.
- Dependency updates (#63): miniaudio 1.73, numpy 2.5.5, pydantic 2.14.4, send2trash 2.2.0 (fixes the path validation advisory GHSA-fgv9-r74r-hqmx), yt-dlp 2026.12.6, pytest 9.2.0, pytest-asyncio 1.5.0.
- Dependency updates (#72): google-genai 3.9.0, mediafile 0.18.0 (reads compact `YYYYMMDD` dates correctly), yt-dlp 2026.12.12.
- SDLC package updated from 1.2.0 to 1.5.0 (#56): new `sdlc-review-tour` skill, `sdlc-review-pr` reads non-trivial PRs from a local checkout with a tour, guide 07 pins AI review actions by commit SHA, and `.agents/SDLC_VERSION` now records the installed version so future installs update package-owned files in place. `project.md` declares `ai-review: on`.
- AI review workflow: Open Code Review moves from v1.12.13 to v1.14.9, pinned by commit SHA, and `ocr_version: '1.14.9'` pins the CLI the action installs, which defaulted to `latest` (#56).
- CI: `actions/checkout` and `actions/setup-python` move to v7 (#61, #62).

### Security
- Locked dependencies (`uv.lock` and `scripts/install-constraints.txt`) move `certifi` to 2026.11.20 (GHSA-6q48-6c7w-9gw2, critical: bundled emSign roots with compromised intermediate keys) and `pyasn1` to 0.6.5 (GHSA-2qm8-x737-gmw5, GHSA-mm57-4v3p-rchx, GHSA-9m75-vc3g-4x39, GHSA-fm9c-5rcf-2q5p, high: quadratic-time decoding). Run `scripts/install.ps1` again to upgrade an installed copy (#59).

## [0.3.3] - 2026-12-04
### Changed
- Settings are read through one function, `config.env_setting()`, with their fallback values in one table (`config.SETTING_DEFAULTS`), instead of each read carrying its own inline default, which content checks flag as secrets (`env_fallback`). The data-folder variables (`MUSICMATCH_HOME`, `LOCALAPPDATA`, `XDG_DATA_HOME`) go through a small helper as well. Behavior is unchanged; a test now rejects any environment read with an inline fallback in `src/` (#54).

## [0.3.2] - 2026-12-04
### Changed
- Minimum supported Python is now 3.12 (was 3.14.6); CI runs on Python 3.12, the installer accepts any Python from 3.12 to 3.14, and `/library` shows the running Python version (#50).

### Fixed
- M3U import: a rooted path without a drive (`/music/a.mp3`) in a playlist on Windows now takes the playlist's drive on every Python version; on Python 3.12 the drive was lost (#50).

## [0.3.1] - 2026-12-03
### Changed
- Direction (ADR 0023, #44): the next feature is an offline, rules-based Mood Curator (ROADMAP Front 4, #10) instead of Gemini "vibe" curation, followed by a Mixer with beat-matched transitions (#45). The Gemini agent and the web downloader are now legacy, optional features; the multi-turn Gemini session (Front 6) is deferred.
- The Gemini API key is read without a fallback default (unset means no key, as before), and a test keeps every secret-named setting that way (#42).

## [0.3.0] - 2026-12-01
### Added
- One-command Windows install (#32, ADR 0022, interim): `scripts/install.ps1` installs uv if needed, MusicMatch on its own Python 3.14 with the dependency versions locked from `uv.lock`, FFmpeg (SHA-256 verified) when it is not on PATH, and Start-menu shortcuts; running it again upgrades. `scripts/uninstall.ps1` keeps your data unless `-RemoveData` is given (then it goes to the Recycle Bin).
- First run asks for the Gemini API key (hidden input) and saves it in the per-user `.env`; it can be skipped. `musicmatch --setup` asks again; `musicmatch --paths` shows where the settings and data live.
- `MUSICMATCH_HOME` puts the `.env` and all data in one chosen folder.
- `/play <search>` finds the track by title, artist or album; when several match it lists them instead of guessing. `/resume` continues a paused track. `/status` shows what is playing, the position, the volume and the queue size (#9).
- Agent tool `play_track`: "toque Radio Ga Ga" plays a track from the catalog; when several match the agent offers the options (#9).
- Developer log (ADR 0019): unforeseen errors, including uncaught exceptions in background threads (playback, analysis) and Python warnings, are written with their traceback to `data/logs/musicmatch.log` (rotating; `LOG_LEVEL`, `MUSICMATCH_LOG_DIR`). The screen shows one line with a reference to find the entry, and the session continues; only a damaged catalog database or exhausted memory ends MusicMatch, after saving the playback state (exit code 1).
- Issue register (ADR 0019): foreseen problems with files and the environment are kept in the database, one per problem (recurrences are counted, not duplicated): unreadable, empty or corrupt files, tracks with no duration, names that are not portable to Windows or paths over 260 characters, missing or undecodable tracks during playback and analysis, incomplete playlist imports, empty playlists, files that could not go to the Recycle Bin, tags not written on promotion, no audio device, playback state not saved. Each command that registers problems ends with one summary line, and startup shows how many are open.
- `/issue [id | --dismissed | --all]`, `/issue-dismiss <id... | --all>` (stop being told; the problem stays silenced) and `/issue-delete <id... | --dismissed | --all>` (forget it; it is registered again if it recurs). Dismissed issues not seen again for 180 days (`MUSICMATCH_ISSUE_RETENTION_DAYS`) are purged at startup; open ones never are.
- Saved playlists (ADR 0018): `/playlist [name]` lists them or shows one; `/playlist-save <name>` saves the play queue; `/playlist-load <name> [--append]` fills the queue with a playlist; `/playlist-rename`; `/playlist-delete` (the tracks stay); `/playlist-delete-with-tracks` (the tracks' files go to the Recycle Bin behind the `/delete` count-verification gate). Names ignore case and accents and accept a unique prefix; replacing a playlist or a non-empty queue asks first.
- `/playlist-remove <name> <id | #position>` takes tracks out of a playlist: by ID it removes every occurrence of the track, by position only that entry.
- `/playlist-import <file> [name]` and `/playlist-export <name> [file | folder] [--relative]` exchange M3U/M3U8 playlists with other players. Import matches entries by path or, for playlists from another machine, by artist/title/duration, and lists the folders to `/scan` for files not yet in the catalog. Export writes UTF-8 `.m3u8` (default: `<library>/Playlists`) with absolute or relative paths.
- Queue playback modes (ADR 0017): `/queue-repeat [on|off]` repeats the whole queue; `/queue-consume [on|off]` removes each track from the queue once it has been played (60 s heard, or the whole track) and playback moves on, while tracks skipped early, stopped or unavailable stay. Both modes are kept across restarts, shown in `/queue` and in the startup line, and exclude each other; keeping played tracks remains the default.
- `/queue-shuffle` and `/queue-sort <title|genre|artist|album>` reorder the whole queue, also during playback: shuffle puts the current track on top with everything else after it; sort (track name; genre then track name; artist then track name; album then track number) keeps the current track playing at its new position. Sorting ignores case and accents and puts missing tags (`Unknown Artist`, …) last.
- `/queue-play` plays the queue, completing the `/queue-<action>` command family.
- Persistent play queue (ADR 0016): the queue is saved in the catalog database and keeps played tracks until you remove them (a cursor marks the next entry; `/queue` shows ▶ current and ✓ played). The same track may be queued several times; `/queue-remove #<position>` removes a single entry and `/queue-remove <id>` every copy.
- `/pause` keeps the exact position, also across restarts; leaving MusicMatch while a track plays pauses it in place (the position is autosaved every 5 seconds). `/stop` returns to the first track of the queue.
- Every start prints a one-line queue status: `Fila: N faixa(s) · Última tocada: <faixa> · Tempo: <posição>`.
- Play counting: once a track has actually been heard for 60 seconds (`MUSICMATCH_PLAY_COUNT_SECONDS`; shorter tracks when heard to the end), its play counter and the total play counter increase and a play-history entry is recorded. Counts appear in `/search`, `/queue` and `/status`.
- Audio playback on Windows, macOS and Linux (Front 3, ADR 0015): `/play <id | queue>`, `/pause` (toggle), `/stop`, `/next`, `/volume [0-100]`, and the play queue commands `/queue`, `/queue-add <id>` (plays next), `/queue-add-last <id>`, `/queue-remove <id>` and `/queue-clear`. Playback runs in the background with click-free pause/volume changes and automatic advance through the queue.
- Missing tracks are reported when played, refused when queued, flagged in `/queue` and skipped with a notice during playback. Undecodable files and missing audio devices are reported clearly.
- Track IDs can be abbreviated to any unique prefix in playback commands; `/list` and `/search` now show the short ID of each track.
- New setting `MUSICMATCH_AUDIO_BACKEND` to force an output API (for example `wasapi`, `coreaudio`, `pulseaudio`, `alsa` or `null` for machines without sound).
- Without FFmpeg, MP3, FLAC and Ogg Vorbis files can now be analysed (and played) through the decoders bundled with `miniaudio`; previously only WAV.
- Acoustic analysis pipeline (Front 2, ADR 0014): `/analyze [path] [--force] [--limit N] [--workers N]` decodes each file once (FFmpeg, with a standard-library WAV fallback) and measures integrated loudness and Loudness Range (EBU R128 / BS.1770-4), sample peak, tempo with confidence, musical key with Camelot code, an acoustic fingerprint (`mmfp1`) and a waveform summary for future GUI rendering.
- Analysis is incremental, parallel and resumable: only new, modified or outdated tracks are decoded; results are saved as they complete; Ctrl+C cancels cleanly without leaving the REPL. `/analyze status` shows coverage and `/analyze show <id>` shows every metric of a track.
- Acoustic duplicate detection: `/audit duplicates --exact` (identical fingerprint, any tags or container) and `/audit duplicates --fuzzy` (same recording across encodes and bitrates); the `/audit` dashboard reports analysis coverage and exact acoustic duplicate groups.
- `/scan` reports how many scanned tracks still await acoustic analysis; `/search` shows BPM, key (Camelot) and LUFS.
- New settings: `MUSICMATCH_FFMPEG_PATH` and `MUSICMATCH_ANALYSIS_WORKERS`.
- Roadmap shows the delivery status of each feature front, linked to its tracking issues.
- Test guard (`tests/test_docs_links.py`) that fails when project docs link to machine-local `file:` paths or to repository files that do not exist.

### Changed
- An installed copy (not a source checkout) keeps its settings and data in a per-user folder (`%LOCALAPPDATA%\MusicMatch` on Windows) instead of inside the Python environment, where an upgrade wiped them. A source checkout still uses `<repo>/.env` and `<repo>/data` (#32).
- Without a Gemini API key MusicMatch starts anyway: slash commands work and only the agent is disabled, with a hint on how to add the key (#32).
- FFmpeg is also looked up in `<data folder>/ffmpeg/bin`, where the installer puts it (#32).
- `/audit duplicates` trusts the audio over the tags: analysed tracks are grouped by acoustic similarity (the same recording across encodes and bitrates included) and only tracks without a fingerprint fall back to artist and title. `--tags` keeps the previous behaviour (#28, #30).
- Importing MusicMatch no longer opens the catalog database or creates the staging folder: the process-wide services open them on first use (ADR 0021).
- New setting `MUSICMATCH_LIBRARY_CONFIG`: where `/library set-path` persists the chosen library (default unchanged: `data/library_config.json`).
- Scan and playback messages are shorter: the file path and the advice are in the issue (`/issue`). `/scan` says how many files were not indexed instead of "files with errors ignored".
- `/play queue` is superseded by `/queue-play` (the old spelling is still accepted); `/play` is now documented as `/play [id]`.
- The end-of-queue notice now says why the queue stopped (e.g. no playable track while repeating).
- LUFS, musical key and the measured BPM (when confident) are projected onto the catalog; a BPM that came from a tag is never overwritten (`bpm_source`: `tag`, `default` or `dsp`), and the measured one is kept in the analysis and shown by `/analyze show` (#29). Projected values appear in the catalog, so searches, BPM filters and the AI agent use real values. A new `track_analysis` table stores the detailed results; existing databases are migrated automatically.
- NumPy (>= 2.0), SciPy and miniaudio are now runtime dependencies.
- Re-scanning modified files updates their catalog rows in place (upsert) instead of replacing them, so play counts and queue entries are preserved.
- Roadmap translated to English and renamed from `docs/ROADMAP_PROXIMAS_FUNCIONALIDADES.md` to `docs/ROADMAP.md`.
- Remaining Portuguese docs translated to English: `PROJECT_CONTEXT.md`, `docs/RESEARCH_INDEX.md`, `docs/DATABASE_SCALING_SQLITE_VS_POSTGRESQL.md`, ADR 0010, the `[0.1.0]` changelog section and the comments in `pyproject.toml`. The yt-dlp reports were translated and renamed to `docs/YT-DLP_TECHNICAL_REPORT.md` (with its `.json` summary) and `docs/YT-DLP_TECHNICAL_AND_SECURITY_REPORT.md`.
- README no longer hard-codes test counts or a coverage table that went stale; it lists ADRs 0010 to 0013, the roadmap and the changelog, and explains that coverage reports need `pytest-cov`, which is not in the `dev` extras.
- Machine-local `file:///c:/...` links in the docs replaced with relative repository links, or with links to the public yt-dlp repository; local clone paths in ADR 0010 replaced with a placeholder.
- CI jobs now time out: Quality Gates after 15 minutes and the AI code review after 20 (aligned with its 15-minute review task limit), instead of GitHub's 360-minute default. A test guards that every job declares a timeout.

### Fixed
- Every natural-language prompt failed before reaching Gemini: the SDK could not describe the injected `service` parameter of the agent tools. Injected parameters are now hidden from the model, and a test builds the real request.
- The test suite wrote to real data: the project's `data/musicmatch.db` and `data/staging/`, and the default Managed Library `~/Music/MusicMatch` in the user's home folder. Tests now run in a per-session sandbox, and a guard fails any test that writes outside it (ADR 0021).
- Background output (e.g. "now playing" on auto-advance) no longer interleaves with multi-line views such as `/queue`: console output is serialized.
- Files whose name is not valid UTF-8 were silently skipped by `/scan`; they are now reported.
- Unquoted Windows paths lost their backslashes in every command (`/scan C:\Music` reached the command as `C:Music`); command lines now keep backslashes literal while still honouring quotes.
- A full-text index created over pre-existing rows (very old databases) is now rebuilt; previously the first update could corrupt it.
- `/library reorganize` no longer removes moved tracks from the catalog: a stray trailing comma turned the new path into a tuple after the old record had been deleted. Moved records are now re-keyed in place, keeping their metadata and acoustic analysis.
- `scripts/check.py` no longer prints a hard-coded "197 tests" in its success summary.
- `pyproject.toml` declares the license as an SPDX expression (`license = "MIT"` plus `license-files`) and requires `setuptools>=77.0.0`, removing the setuptools deprecation warning; the old table form stops being supported after 2027-02-18. The license itself is unchanged.

---

## [0.2.0] - 2026-11-15
### Added
- Real audio ingestion: `/scan` reads tags with `mediafile` across MP3, FLAC, M4A, AAC, OGG, WAV, WMA, AIFF and Opus, and reports scan and persistence metrics.
- Idempotent re-scans (ADR 0009): stat-cache on file modification time and size skips unchanged files; track IDs are a deterministic SHA-256 of the canonical path.
- Non-destructive track lifecycle: files that disappear are marked `MISSING` instead of being deleted from the catalog.
- Web ingestion with `yt-dlp` (ADR 0010, ADR 0011): `/download <url|search> [--format mp3]` downloads into a session-based staging area, with SSRF, live-stream and duration safeguards.
- Staging and promotion: `/staging [list | show | promote | discard]` and `/promote <session_id> [--all | --track <id>]` move tracks into the managed library taxonomy (`Artists/<Artist>/<Album>`, `Artists/<Artist>/Singles`, `Various Artists/<Album>`, `Collections/<Name>`).
- Managed library location governance (ADR 0012): cross-platform default under `~/Music/MusicMatch/`, write-access probe, and refusal of system-critical paths.
- `/model [name]` shows or changes the active LLM.
- Library maintenance suite (Front 5, ADR 0013): `/audit [duplicates | prune]`, `/delete` (moves files to the OS Recycle Bin via `send2trash`), `/prune`, `/retag`, `/unindex`, and `/library [status | set-path | import | reorganize | clear]`, with confirmation and count-verification gates for batch operations.
- SDLC framework adopted (`.agents/` rules, guides and skills), with project rules in `.agents/rules/project.md`.
- Quality gates: `scripts/check.py` runs the same checks locally and in GitHub Actions CI on every push and pull request.
- Advisory AI code review on pull requests, scoped by `.github/ocr-rules.json`.
- Test guards that fail when the supported Python version drifts between `project.md`, `pyproject.toml` and CI, when egg-info is tracked, or when the package version disagrees with `pyproject.toml`.

### Changed
- Slash commands refactored into a modular command pattern with a single lookup registry.
- Minimum supported Python is now 3.14.6 (was 3.11 in packaging metadata); CI runs on Python 3.14.
- `musicmatch.__version__` is read from the installed package metadata, so `pyproject.toml` is the single source of the version.
- AI code review reads its model from the `CI_OCR_LLM_MODEL` repository variable.

### Fixed
- `/download` no longer aborts a single-track download with a false "maximum number of downloads reached" error (#4).

### Removed
- `src/musicmatch.egg-info/` build artifacts from version control; `*.egg-info/`, `build/` and `dist/` are ignored.

---

## [0.1.0] - 2026-09-06
### Added
- **Base Architecture (Walking Skeleton)**:
  - Orchestration system in Python 3.14 with separated responsibilities (Clean Architecture / DDD).
  - **Command** pattern in the interactive harness, decoupled from the presentation layer (`ConsoleUI`).
  - Command dispatcher (`CommandRegistry`) supporting the slash commands `/help`, `/status`, `/scan`, `/search`, `/list`, `/clear`, `/exit`.
  - Persistence in **SQLite with FTS5** (*Full-Text Search*) and an external-content table kept in sync by native triggers (`AFTER INSERT`, `AFTER UPDATE`, `AFTER DELETE`).
  - Hybrid search ranked by Okapi BM25 relevance combined with relational filters (BPM, genre).
  - Strongly typed domain contracts with **Pydantic V2** (`Track`, `ScanResult`).
  - Business service layer (`LibraryService`) decoupling the database from the interfaces.
  - Agent orchestration with the **Google Antigravity SDK** and integration with **Gemini 3.6 Flash** models via `google-genai`.
  - Automated test suite with `pytest` (73 unit and integration tests, 98% coverage at the time of this release).
- **Architecture Documentation**:
  - ADRs 0001 to 0009 recording every foundational decision of the system.

[Unreleased]: https://github.com/icarosaggioro/musicmatch/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/icarosaggioro/musicmatch/compare/v0.3.4...v0.4.0
[0.3.4]: https://github.com/icarosaggioro/musicmatch/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/icarosaggioro/musicmatch/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/icarosaggioro/musicmatch/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/icarosaggioro/musicmatch/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/icarosaggioro/musicmatch/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/icarosaggioro/musicmatch/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/icarosaggioro/musicmatch/releases/tag/v0.1.0
