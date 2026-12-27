# 🎵 MusicMatch

> **Offline Local Music Management, Curation & DSP Playback System**  
> A hands-on, educational engineering laboratory exploring Digital Signal Processing (DSP), music curation and Modern Systems Architecture.

[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![CI](https://github.com/icarosaggioro/musicmatch/actions/workflows/ci.yml/badge.svg)](https://github.com/icarosaggioro/musicmatch/actions/workflows/ci.yml)
[![Architecture](https://img.shields.io/badge/architecture-Harness%20%7C%20Pydantic%20V2-orange.svg)]()
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## 🎯 Project Purpose

**MusicMatch** is conceived under the unified lens of two specialized engineering disciplines:
1. **Modern Software Engineering**: Battle-tested design patterns (*Command Pattern*, *Event Loop Boundaries*, *Clean Architecture*, *Single Responsibility Principle*), strict runtime data validation via **Pydantic V2**, and high-performance native interoperability with **Rust (PyO3/Maturin)**.
2. **Sound Engineering & DSP / Music AI**: Audio signal processing, psychoacoustics, MPEG audio standards (CBR/VBR bitrates, MDCT filterbanks, bit reservoir, ID3 tags), integrated perceptual loudness measurement (**LUFS / EBU R128**), BPM/harmony detection, acoustic fingerprinting, and rules-based curation built on those measurements.

The overarching goal is to deliver an application running **100% locally on Windows**, engineered to index, audit, curate, and search massive audio collections (10,000 to 100,000+ tracks) with instant search and complete user privacy, without needing internet.

### Direction
The **Mood Curator** ([ADR 0023](docs/adr/0023-offline-rules-based-mood-curator-instead-of-llm-curation.md), [ADR 0024](docs/adr/0024-mood-curator-definitions-outcomes-energy-search-and-memory.md)) builds a set from your library: you describe a mood and its shape in a small request language, for example `calm, 90-110 bpm, build to energetic over 40 min`, and it picks and orders the tracks using MusicMatch's own acoustic analysis and your listening history. It runs offline and uses no AI model; see [Curating a set](#curating-a-set). The **Mixer** ([ADR 0025](docs/adr/0025-mixer-beat-matched-transitions-prepared-ahead-of-time.md)) plays it like a DJ, with no silence between songs and the beats aligned; see [Mixing](#mixing).

Two older features are **legacy and optional**: the Gemini natural-language agent (needs an API key and internet) and the web downloader (`/download`, needs internet). They still work when those are available, but no planned work builds on them.

---

## 🏛️ System Architecture

The project follows a didactic, incremental **Walking Skeleton** strategy: establishing high-level Python orchestration with typed contracts, simulated stubs, and an interactive harness before introducing low-level native Rust parsing and SQLite vector storage.

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                             MUSICMATCH ARCHITECTURE                          │
├──────────────────────────────────────────────────────────────────────────────┤
│  [ Interface / Harness ]                                                     │
│    ├── ConsoleUI (Decoupled View: Banners, ReAct Observability, Diagnostics) │
│    ├── Command Registry (Slash Commands: /help, /status, /scan, /clear, /exit)│
│    └── Event Loop (Routing: Harness Commands vs Natural Language Prompts)    │
│                             │ (Direct In-Process or WebSockets / REST IPC)   │
│                             ▼                                                │
│  [ Orchestration & AI Layer - Python 3.12+ ]                                 │
│    ├── Google GenAI SDK: Gemini agent (legacy, optional, ADR 0023)           │
│    ├── Pydantic V2 (Domain Models, Runtime Validation & JSON Schemas)        │
│    ├── SingleTurnAgent (ReAct reasoning loop with live observability)        │
│    │                                                                         │
│    │  import musicmatch_core (PyO3 / Maturin Bridge - Roadmap)               │
│    ▼                                                                         │
│  [ High-Performance DSP & Storage Layer - Rust ] (Roadmap)                  │
│    ├── Multi-threaded File Scanner (Rayon for 100k+ tracks)                  │
│    ├── Tag & Bitstream Parser (lofty / symphonia)                            │
│    ├── DSP Engine (BPM, LUFS EBU R128, Mini-Waveforms with SIMD)             │
│    └── Zero-GIL Batch Ingestion (SQLite + FTS5 + sqlite-vec)                 │
└──────────────────────────────────────────────────────────────────────────────┘
```

---

## 🛠️ Technology Stack

- **Language & Runtime**: Python 3.12 or higher (CI runs on 3.12)
- **Diagnostics (ADR 0019)**: unforeseen errors from any thread are written with their traceback to a rotating developer log (`data/logs/musicmatch.log`) and shown as one line with a reference, and the session continues (only a damaged database or exhausted memory ends it, gracefully); foreseen resource problems go to a persistent, de-duplicated Issue register fed through a single, non-blocking writer thread
- **Playback Persistence & Play Counts (ADR 0016)**: the queue (played tracks included), the paused position and the volume survive restarts; per-track and total play counters increase once a track has actually been heard for 60 seconds
- **Audio Playback (ADR 0015)**: `miniaudio` output (WASAPI/DirectSound on Windows, Core Audio on macOS, PulseAudio/ALSA/JACK on Linux) fed by the FFmpeg decoding pipeline, with an in-memory play queue
- **Acoustic Analysis (ADR 0014)**: `numpy` + `scipy` DSP engine (EBU R128 loudness, tempo, musical key, acoustic fingerprint) fed by a single streaming FFmpeg decode per file
- **Audio Metadata & Ingestion**: `mediafile` (unified tag parsing across MP3, FLAC, M4A, OGG, WAV) and `pyacoustid` (Chromaprint acoustic fingerprinting)
- **AI SDK (legacy, optional)**: `google-genai` (Gemini 3.6 Flash with Function Calling) for the natural-language agent; not used by the curator (ADR 0023)
- **Domain Modeling & Contracts**: `pydantic` V2 (strict runtime data integrity and automatic JSON Schema generation)
- **Persistence & Search Engine**: Embedded SQLite with **FTS5** (*Full-Text Search*) inverted index, external content synchronization triggers, and BM25 relevance scoring
- **Business Service Layer**: `LibraryService` & `AudioScanner` encapsulating idempotent scanning, stat-cache, and hybrid search
- **Harness & Interface**: Decoupled Event Loop with Command Pattern and `ConsoleUI` renderer
- **Testing & Quality Assurance**: `pytest` and `pytest-asyncio`, run by `scripts/check.py` locally and in CI
- **Native High-Performance DSP Engine (Roadmap)**: Rust compiled via `PyO3` e `Maturin`

---

## 🚀 Getting Started

### Install on Windows (one command)
Works on 64-bit Windows 10 and 11, on a normal user account (no administrator rights, no Python needed beforehand). Open **PowerShell** (Start menu → type `PowerShell`) and paste:
```powershell
powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/icarosaggioro/musicmatch/main/scripts/install.ps1 | iex"
```
The installer ([`scripts/install.ps1`](scripts/install.ps1)) takes a few minutes the first time. It:
1. installs [uv](https://docs.astral.sh/uv/), the Python package manager, if it is missing;
2. installs MusicMatch with its own Python and the tested dependency versions;
3. downloads FFmpeg (needed for M4A/AAC, Opus, WMA and AIFF files) unless you already have it;
4. adds a **MusicMatch** shortcut to the Start menu and the `musicmatch` command to new terminal windows.

**First start.** MusicMatch asks for a **Gemini API key** for its optional (legacy) AI agent. Create one for free at [aistudio.google.com/apikey](https://aistudio.google.com/apikey) and paste it; it is not shown on screen. You can press Enter to skip: every slash command (`/scan`, `/play`, `/help`, …) works without a key, and `musicmatch --setup` asks again later.

**Upgrade.** Run the same command again. Your catalog, playlists and settings are kept.

**Uninstall.** Start menu → **Uninstall MusicMatch**. It removes the app and keeps your data. To delete the data too (it goes to the Recycle Bin), run:
```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\MusicMatch\uninstall.ps1" -RemoveData
```
Your music files are never touched. uv and its Python stay installed for other tools.

**Installing a branch or tag** (for testing before a merge):
```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/icarosaggioro/musicmatch/main/scripts/install.ps1))) -Ref feat/32-windows-install
```
This installer is an interim solution ([ADR 0022](docs/adr/0022-per-user-data-folder-and-interim-windows-install-script.md)); a full setup wizard is planned in [issue #33](https://github.com/icarosaggioro/musicmatch/issues/33).

### Where your data lives
| Copy of MusicMatch | Settings (`.env`) and data (catalog, logs, staging, library choice) |
| --- | --- |
| Installed (the installer, `uv tool install`, `pip install`) | `%LOCALAPPDATA%\MusicMatch` on Windows · `~/Library/Application Support/MusicMatch` on macOS · `~/.local/share/musicmatch` on Linux |
| Source checkout (development) | `<repo>/.env` and `<repo>/data` |
| Either, with `MUSICMATCH_HOME` set in the environment | that folder |

`musicmatch --paths` prints the folders in use. Reinstalling or upgrading never touches them. `musicmatch --version` (or `/version` inside the app) shows which copy is installed: a build installed with `-Ref <branch or commit>` reports the same version number as the last release, and only its source tells them apart.

**Moving an existing catalog** from a git clone (for example after `uv tool install --editable`) into an installed copy: close MusicMatch, install with the command above, then copy the clone's `data` folder contents and its `.env` into the per-user folder:
```powershell
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\MusicMatch" | Out-Null
Copy-Item -Recurse "<clone>\data\*" "$env:LOCALAPPDATA\MusicMatch\"
Copy-Item "<clone>\.env" "$env:LOCALAPPDATA\MusicMatch\.env"
```
Check with `musicmatch --paths` and `/library` before deleting the clone. A `.env` that sets `DATABASE_PATH` or other paths still wins: remove those lines to use the per-user folder.

### Configuration
Optional settings go in the `.env` file shown by `musicmatch --paths` (see [`.env.example`](.env.example)):
```env
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.6-flash
LOG_LEVEL=INFO
```
- **FFmpeg** is looked up in `MUSICMATCH_FFMPEG_PATH`, then on `PATH`, then in the installer's private copy (`<data folder>\ffmpeg`). Without it, MP3, FLAC, OGG (Vorbis) and WAV still play and are analysed through the decoders bundled with `miniaudio`.
- **Audio output** needs no extra libraries on Windows, macOS or Linux. On headless machines, set `MUSICMATCH_AUDIO_BACKEND=null` to run playback without sound.

### For developers (source checkout)
Prerequisites: **Python 3.12 or higher**, git, and optionally FFmpeg on the `PATH`.
The `dev` extras include `imageio-ffmpeg`, a bundled FFmpeg binary that the test suite puts on its own `PATH` when no system FFmpeg is found, so the FFmpeg tests also run without installing FFmpeg on the machine.
```powershell
git clone https://github.com/icarosaggioro/musicmatch.git
cd musicmatch
python -m venv .ve
.\.ve\Scripts\Activate.ps1
pip install -e ".[dev]"
cp .env.example .env   # then add GEMINI_API_KEY, or let the first run ask for it
```
A checkout keeps its `.env` and `data/` inside the repository, so development data never mixes with an installed copy. To try the installer from a checkout, run `powershell -ExecutionPolicy Bypass -File scripts\install.ps1 -Source .`. After any change to `uv.lock`, regenerate the installer's locked versions (a test fails until you do):
```powershell
python scripts/export_constraints.py
```

#### Dependency updates
Dependabot (`.github/dependabot.yml`) keeps dependencies current:
- **Weekly version updates**, Monday mornings: one PR per ecosystem for minor and patch bumps of the `uv` lock and of GitHub Actions, and a separate PR for each major bump. A release must be 7 days old before Dependabot proposes it, and each ecosystem has at most 5 open PRs.
- **Security updates** arrive as soon as a Dependabot alert opens, grouped into one PR, with no cooldown or PR cap.
- **Hand-bumped:** `alibaba/open-code-review`, whose commit SHA and `ocr_version` in `ci-codereview.yml` must change together.

Handle each Dependabot PR with the `sdlc-update-dependencies` skill. The AI review skips bot PRs.
1. If the PR changes `uv.lock`, check it out, run `python scripts/export_constraints.py`, and commit the result. Dependabot does not update `scripts/install-constraints.txt`, and the `test_installer_constraints_match_uv_lock` test stays red until it matches.
2. If a security PR changed only `scripts/install-constraints.txt`, as in #59, the alert stays open. Lock the fix itself with `uv lock --upgrade-package <name>`, then regenerate.
3. Merge when CI is green. Read the release notes for major bumps.

Triage every Dependabot alert (the repository's Security tab) within a week: fix it through its PR or a manual bump, or dismiss it on GitHub with a reason. A critical alert on reachable code is a hotfix (`sdlc-hotfix`).

---

## 🎮 Usage Guide (Interactive Harness)

Launch MusicMatch directly from your terminal:
```powershell
musicmatch
```
*(Or alternatively: `python -m musicmatch.cli`)*

### A. Administrative Harness Commands (Slash Commands)
MusicMatch features fast administrative commands prefixed with `/` that execute system tasks deterministically without consuming LLM tokens:

| Command | Description |
| :--- | :--- |
| `/help` | Displays the complete list of commands and usage instructions. |
| `/status` | Shows the active Gemini model, total indexed tracks, and SQLite storage stats. |
| `/version` | Shows the MusicMatch version, where this copy was installed from (the GitHub tag, branch or commit given to the installer, or a local checkout) and the Python it runs on. `musicmatch --version` prints the same without starting the app. |
| `/list [n]` | Lists tracks from the library with 20 items/page and interactive cancellation. |
| `/search <query>` | Performs instantaneous full-text search across the library using SQLite FTS5. |
| `/scan <path>` | Triggers the audio scanner directly (e.g., `/scan C:/Music`). Metadata only — fast and idempotent. |
| `/analyze [path] [--force] [--limit N] [--workers N]` | Measures loudness (LUFS/LRA), BPM, musical key (Camelot) and the acoustic fingerprint of pending tracks; incremental and resumable (`Ctrl+C` keeps finished work). `/analyze status` and `/analyze show <id>` inspect results, including the energy of a track. |
| `/play [id \| search]` | Plays a track now, by ID or by searching title, artist and album (several matches are listed to choose from). `/play` alone continues a paused track, even after restarting MusicMatch, or plays the queue. IDs can be shortened to a unique prefix, e.g. `/play 3fa2b9`; `/list` and `/search` show them. |
| `/pause` · `/resume` · `/stop` · `/next` · `/volume [0-100]` | `/pause` keeps the exact position, also across restarts (run it again or `/play` to continue); `/stop` returns to the first track of the queue; `/next` skips; volume uses a cubic taper and shows the current value without an argument. |
| `/queue` · `/queue-play` · `/queue-add <id>` · `/queue-add-last <id>` · `/queue-remove <id \| #pos>` · `/queue-clear` | Persistent play queue: show it (▶ current, ✓ already played), play it, add a track to play next, append to the end, remove every copy of a track or one entry by position, clear. Played tracks stay in the queue until you remove them, and the same track may be queued several times. Unavailable files are flagged and skipped with a notice. Every start prints a one-line queue status. Every queue command is named `/queue-<action>` (`/play queue` still works as the former spelling of `/queue-play`). |
| `/queue-repeat [on\|off]` · `/queue-consume [on\|off]` | Queue modes (ADR 0017), kept across restarts; no argument toggles. Repeat plays the whole queue again after the last track. Consume removes each track from the queue once it has been played (same rule as the play counter: 60 s heard, or the whole track) and playback moves on; tracks skipped early, stopped or unavailable stay. The two modes exclude each other. |
| `/queue-mix [on\|off]` | Mix mode (ADR 0025), kept across restarts; no argument toggles. Each track flows into the next without a gap, with the beats aligned when both tracks allow it. See [Mixing](#mixing). |
| `/queue-shuffle` · `/queue-sort <title\|genre\|artist\|album>` | Reorder the whole queue, also during playback: shuffle (the current track goes to the top and everything else follows), or sort by track name, genre then track name, artist then track name, or album then track number (the current track keeps playing at its new position). `/queue` always shows the real play order. |
| `/playlist [name]` · `/playlist-save <name>` · `/playlist-load <name> [--append]` · `/playlist-rename <name> <new name>` | Saved playlists (ADR 0018): list them or show one; save the play queue as a playlist; fill the queue with a playlist (replaces the queue after asking, or `--append`s to it); rename. Names ignore case and accents and can be shortened to a unique prefix. |
| `/playlist-remove <name> <id \| #pos>` | Take tracks out of a playlist: `<id>` removes every occurrence of the track, `#<position>` only the entry at that position (as numbered by `/playlist <name>`). The tracks stay in the library. |
| `/playlist-delete <name>` · `/playlist-delete-with-tracks <name>` | Delete a playlist and keep its tracks, or delete it and move its tracks' files to the Recycle Bin (unindexing them) behind the same count-verification gate as `/delete`. |
| `/playlist-import <file.m3u\|.m3u8> [name]` · `/playlist-export <name> [file \| folder] [--relative]` | Exchange playlists with other players as M3U/M3U8. Import matches entries by path, or by artist/title/duration for playlists from another machine, and tells you which folders to `/scan` for the rest. Export writes UTF-8 `.m3u8` to `<library>/Playlists` by default, with absolute or relative paths. |
| `/curate <request> [--append]` · `/define [word] [= constraints]` · `/why <id \| search>` | Mood Curator (ADR 0024): build a set from a request and put it in the play queue (asks before replacing one with tracks); save words of your own for requests; explain why a track is, or is not, in the last set. See [Curating a set](#curating-a-set). |
| `/issue [id \| --dismissed \| --all]` · `/issue-dismiss <id... \| --all>` · `/issue-delete <id... \| --dismissed \| --all>` | Issue register (ADR 0019): problems found with your files and environment (corrupt, empty or unreadable files, names that break on Windows, missing tracks, empty playlists, no audio device…) are kept in the database, one per problem, and announced with a single summary line. List them, inspect one, dismiss (stop being told; stays silenced) or delete (forgotten; comes back if it happens again). |
| `/audit duplicates [--tags \| --exact \| --fuzzy]` | Finds duplicates: by default, the same recording (across encodes and bitrates) for analysed tracks and tags for the others; `--tags` forces tags, `--exact` identical audio and `--fuzzy` similar audio only. Recommends the highest-fidelity copy. |
| `/clear` | Clears the terminal screen. |
| `/exit` | Exits the application (*ergonomic aliases*: `sair`, `exit`, `quit`, `q`). |

#### Curating a set
```text
MusicMatch > /curate calm, 90-110 bpm, build to energetic over 40 min
```
The set goes to the play queue: `/queue-play` plays it, `/playlist-save <name>` keeps it, `/why <id>` explains a choice. Tracks need a current analysis, so run `/analyze` first (also once after upgrading from 0.3.3 or earlier, which did not measure everything the curator needs).

| You can ask for | Examples |
| :--- | :--- |
| Energy, relative to your own library | `calm` (15), `relaxed` (30), `medium` (50), `upbeat` (70), `energetic` (85), `intense` (95), or `energy 40` |
| Its shape | `build to energetic`, `fall to calm`, `wind down to relaxed`, `calm then upbeat then calm` |
| Tempo | `90-110 bpm`, `100 bpm` (95 to 105), `under 100 bpm`, `over 120 bpm` |
| Duration (60 min if you don't say; 10 min to 6 h) | `over 40 min`, `1h30`, `2 hours` |
| Any key (neighbouring tracks have compatible keys otherwise) | `any key` |
| Another set for the same request | `variation 2` |

Your own words: `/define foco = relaxed, 90-110 bpm`, then `/curate foco, 2 hours`. `/define` lists them and `/define foco =` removes one. When your library cannot satisfy a request, MusicMatch says which part to loosen and suggests what to type.

The curator learns from what you finish and skip, and lets tracks you heard in the last week rest. To check its idea of energy against your own ears, rate 40 of your tracks (about 15 minutes) and compare:
```bash
python scripts/rate_energy.py energy-ratings.csv       # plays 20 s of each; the CSV has no titles, paths or IDs
python scripts/calibrate_energy.py energy-ratings.csv  # suggests other weights if they fit you clearly better
```

#### Mixing
```text
MusicMatch > /queue-mix on
MusicMatch > /queue-play
```
Each track of the queue flows into the next one, whether the queue is a curated set, a playlist or your own choice:
- **Both have a steady beat and their tempos are within 10%:** the beats of both songs fall together for 16 beats while the tempo glides from one to the other. The pitch does not change.
- **Their keys clash:** the same, but for one bar only.
- **No steady beat, or tempos too far apart:** a short crossfade.

Silences at the start and end of files are left out, so a mixed set is a little shorter than the sum of its tracks. There is nothing to measure first: the transition is prepared while the current track plays. `/next` and `/play <id>` still switch at once. Leave the mode off for albums that already flow from track to track.

#### Known limits
- **Judged on synthetic music.** The Mixer, the doubtful tempos and the speed of `/curate` were measured on generated songs and libraries, not on a real collection. The Mixer has not been tried on Windows yet.
- **Calm music is the weak end of the energy score.** It agrees with the owner's ears 0.52 (1 would be perfect): a "calm" set may contain a track that does not feel calm.
- **Some tempos are read at half or double speed.** Most are recognised and avoided, not all. A BPM tag in the file always wins.
- **The Mixer assumes four beats to a bar.** In a waltz the beats meet but the bars do not. Swing, live and free-tempo recordings often get a crossfade instead.
- **It does not recognise voices or phrases**, so two singers may overlap for up to four bars, and it does not even out the loudness of the tracks.
- **A mixed set is shorter than you asked for**, by up to about 10 s per transition: `/curate` counts whole tracks.
- **A short gap remains** when the next file cannot be played, and at the first change of tracks if you turn the mode on while a mono file plays.

The reasons and the numbers are in [ADR 0024](docs/adr/0024-mood-curator-definitions-outcomes-energy-search-and-memory.md) and [ADR 0025](docs/adr/0025-mixer-beat-matched-transitions-prepared-ahead-of-time.md).

### B. Interacting with the Intelligent ReAct Agent (legacy, optional)
Needs a Gemini API key and internet; see [Direction](#direction).

Any user input that does not start with `/` is automatically routed to the AI Agent, which executes a transparent ReAct cycle with real-time observability logs:

- **Tool Execution (Function Calling)**:
  ```text
  MusicMatch > Please index the audio files in C:/Music/Collection
  ```
  *The agent detects user intent, invokes `scan_library`, validates ingested tracks through Pydantic, populates the database, and synthesizes a friendly summary.*

- **Fast Full-Text & Hybrid Search**:
  ```text
  MusicMatch > Find any Queen tracks with BPM above 110
  ```
  *The agent invokes the `search_tracks` tool, querying the local SQLite FTS5 index and returning exact domain matches without hallucination.*

- **Direct Audio & DSP Queries**:
  ```text
  MusicMatch > What is LUFS and how is the EBU R128 recommendation applied in audio normalization?
  MusicMatch > How does the MP3 bit reservoir affect audio cutting and seeking?
  ```
  *The agent answers directly with sound engineering domain knowledge without triggering unnecessary tool calls.*

---

## 🧪 Automated Testing & Coverage

The automated test suite covers the agent ReAct loop with deterministic mocks (zero API token cost), Pydantic runtime validations, harness routing, interactive `/list` pagination with cancellation, SQLite FTS5 triggers and search ranking, library services, web ingestion and promotion, library maintenance safeguards, the Mood Curator (every set is judged by an independent checker), the Mixer (measured in the audio the player sends to the device), and UI rendering. Current results are shown by the CI badge above.

```bash
# Run every quality gate (syntax, dependency health, test suite), exactly as CI does
python scripts/check.py

# Same, in an environment created by `uv sync --extra dev`
uv run python scripts/check.py

# Run only the tests
pytest
```

The dependency gate runs `pip check` when the environment has pip (CI does) and `uv pip check` on the same interpreter when it does not, as in a `uv sync` environment; with neither it fails and says what to install.

For a line-by-line coverage report, install `pytest-cov` (not part of the `dev` extras) and run:

```bash
pip install pytest-cov
pytest --cov=musicmatch --cov-report=term-missing
```

**Tests never touch real data (ADR 0021).** Each session runs in a temporary sandbox (catalog database, staging area, logs, library config and home folder, so `~/Music/MusicMatch` too), whatever your `.env` says. A guard fails any test that writes to the project tree, to your real `~/Music/MusicMatch`, or to the default catalog instead of its own in-memory database or `tmp_path`, and names the files it touched.

---

## 📚 Documentation & Architecture Decision Records (ADRs)

All architectural decisions and research references are persisted and versioned in the repository:
- [CONTEXT.md](CONTEXT.md): Ubiquitous Language dictionary defining strict domain terminology and terms to avoid.
- [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md): System guidelines, engineering personas, and architectural roadmap.
- [docs/RESEARCH_INDEX.md](docs/RESEARCH_INDEX.md): Research map covering MPEG-1/2 Layer III specs, disk I/O strategies, SQLite FTS5/vector indexing, and agent framework comparisons.
- [docs/ROADMAP.md](docs/ROADMAP.md): Functional roadmap with the status of each feature front and links to its issues.
- [CHANGELOG.md](CHANGELOG.md): Release history.
- [docs/DATABASE_SCALING_SQLITE_VS_POSTGRESQL.md](docs/DATABASE_SCALING_SQLITE_VS_POSTGRESQL.md): Comparative benchmark and scaling architecture for 1M+ audio tracks (SQLite vs. PostgreSQL + pgvector).
- **Architecture Decision Records (ADRs)**:
  - [ADR 0001](docs/adr/0001-top-down-walking-skeleton-with-stubs.md): Top-Down Development via Walking Skeleton and Typed Tool Contracts.
  - [ADR 0002](docs/adr/0002-orchestrator-cli-repl.md): Orchestrator Architecture and CLI Observability REPL.
  - [ADR 0003](docs/adr/0003-didactic-incremental-evolution.md): Didactic Incremental Evolution Strategy.
  - [ADR 0004](docs/adr/0004-data-lifecycle-and-first-tool-selection.md): Data Lifecycle and First Tool Selection (`scan_library`).
  - [ADR 0005](docs/adr/0005-structured-cli-harness-and-commands.md): Structured CLI Harness with Command Registry and View Separation.
  - [ADR 0006](docs/adr/0006-domain-modeling-and-runtime-validation-with-pydantic.md): Domain Modeling and Runtime Validation with Pydantic.
  - [ADR 0007](docs/adr/0007-sqlite-persistence-with-fts5-and-service-layer.md): SQLite Persistence with FTS5 and Domain Service Layer.
  - [ADR 0008](docs/adr/0008-database-scaling-and-postgresql-migration-roadmap.md): Database Scaling Strategy and PostgreSQL Migration Roadmap.
  - [ADR 0009](docs/adr/0009-library-idempotency-stat-cache-and-lifecycle-policy.md): Library Idempotency, Track Identity via Full SHA-256 Path Hash, Stat-Cache, and Non-Destructive Lifecycle Policy.
  - [ADR 0010](docs/adr/0010-yt-dlp-integration-and-packaging-strategy.md): yt-dlp Integration, Dependency Management, and CI/CD Packaging Strategy.
  - [ADR 0011](docs/adr/0011-web-ingestion-two-stage-staging-and-managed-library-taxonomy.md): Web Ingestion Pipeline, Two-Stage Staging Architecture, and Managed Library Taxonomy.
  - [ADR 0012](docs/adr/0012-managed-library-governance-resolution-and-safeguards.md): Managed Library Location Governance, Cross-Platform Resolution, and Write-Access Safeguards.
  - [ADR 0013](docs/adr/0013-library-maintenance-consolidation-and-deletion-safeguards.md): Library Maintenance, Consolidation Imports, and Two-Tier Deletion Safeguards.
  - [ADR 0014](docs/adr/0014-acoustic-analysis-pipeline-and-fingerprint-deduplication.md): Acoustic Analysis Pipeline, Real Signal Metrics, and Fingerprint-Based Duplicate Detection.
  - [ADR 0015](docs/adr/0015-cross-platform-audio-playback-engine-and-play-queue.md): Cross-Platform Audio Playback Engine, Output Library Selection, and Play Queue.
  - [ADR 0016](docs/adr/0016-persistent-play-queue-resume-and-play-counting.md): Persistent Play Queue, Resume Point, and Play Counting.
  - [ADR 0017](docs/adr/0017-queue-playback-modes-repeat-consume-shuffle-and-sort.md): Queue Playback Modes (Repeat, Consume, Shuffle, Sort) and the `/queue-<action>` Command Family.
  - [ADR 0018](docs/adr/0018-saved-playlists-m3u-import-export-and-playlist-commands.md): Saved Playlists, M3U Import/Export, and the `/playlist-<action>` Command Family.
  - [ADR 0019](docs/adr/0019-diagnostics-developer-log-issue-register-and-thread-safe-reporting.md): Diagnostics: Developer Log, Issue Register, and Thread-Safe Reporting.
  - [ADR 0020](docs/adr/0020-issue-auto-resolution-and-remedies.md): Issue Auto-Resolution and Remedies (proposed).
  - [ADR 0021](docs/adr/0021-test-isolation-session-sandbox-and-filesystem-guard.md): Test Isolation: Session Sandbox, Side-Effect-Free Imports, and a Filesystem Guard.
  - [ADR 0022](docs/adr/0022-per-user-data-folder-and-interim-windows-install-script.md): Per-User Data Folder and an Interim Windows Install Script (proposed, interim).
  - [ADR 0023](docs/adr/0023-offline-rules-based-mood-curator-instead-of-llm-curation.md): An Offline, Rules-Based Mood Curator Instead of LLM Curation.
  - [ADR 0024](docs/adr/0024-mood-curator-definitions-outcomes-energy-search-and-memory.md): Mood Curator Definitions: Play Outcomes, Energy Score, Request Language, Search and Memory.
  - [ADR 0025](docs/adr/0025-mixer-beat-matched-transitions-prepared-ahead-of-time.md): Mixer: Beat-Matched Transitions Prepared Ahead of Time.

---

## 📄 License

This project is licensed under the terms of the **MIT License** — see the [LICENSE](LICENSE) file for details.  
Copyright (c) 2026 Ícaro Saggioro.

