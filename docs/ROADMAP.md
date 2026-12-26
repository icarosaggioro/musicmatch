# Functional Roadmap: Next Real Features

> **Project**: MusicMatch
> **Formalized**: September 2026 (status last updated December 2026)
> **Status**: Approved for planning
> **Architectural reference**: Builds on ADRs 0001 to 0025 and the engineering studies in `docs/`

---

## 1. Overview and Evolution Context

**MusicMatch** consolidated its technical foundation in version `0.2.0`:
- **Clean Architecture & DDD**: Strict separation between Presentation (`ConsoleUI`), Commands (`CommandRegistry`), Application Services (`LibraryService`), Domain (`Track`, `ScanResult` in Pydantic V2) and Persistence (`SQLiteTrackRepository` with SQLite FTS5).
- **Idempotent Scanning & Stat-Cache ([ADR 0009](adr/0009-library-idempotency-stat-cache-and-lifecycle-policy.md))**: Canonical SHA-256 key (`trk_<hash>`), instant $O(1)$ validation by `mtime` and byte size, and a non-destructive lifecycle policy (`AVAILABLE` vs `MISSING`).
- **Automated Test Suite**: Unit and integration tests covering happy and failure paths, run by `scripts/check.py` locally and in CI.

With the data, persistence and harness foundations validated, this document defines the **7 feature fronts** that turn MusicMatch into an offline music manager, curator and player. Since [ADR 0023](adr/0023-offline-rules-based-mood-curator-instead-of-llm-curation.md), curation is rules-based and needs no AI model or internet; the Gemini agent and the web downloader remain as legacy, optional features.

---

## 2. Status at a Glance

| Front | Status | Tracking |
| :--- | :--- | :--- |
| **Front 1: Web Ingestion & Safe Download (`yt-dlp`)** | ✅ Delivered in 0.2.0 (`/download`, `/staging`, `/promote`); legacy since ADR 0023 (needs internet) | PRs #1, #2 · leftovers (`/inspect-url`, `download_track` agent tool): issue #13 |
| **Front 2: Acoustic DSP Engine & Real Fingerprinting** | ✅ Delivered in 0.3.0 (`/analyze`, `/audit duplicates` by audio, LUFS/BPM/key) | [ADR 0014](adr/0014-acoustic-analysis-pipeline-and-fingerprint-deduplication.md) · issues #28, #29, #30 (epic #11) |
| **Front 3: Terminal Audio Playback (Player Engine)** | ✅ Delivered in 0.3.0 (`/play`, queue, playlists); seek: issue #39 | [ADR 0015](adr/0015-cross-platform-audio-playback-engine-and-play-queue.md) to [0018](adr/0018-saved-playlists-m3u-import-export-and-playlist-commands.md) · issue #9 |
| **Front 4: Mood Curator (offline, rules-based)** | ✅ Implemented, not yet released (`/curate`, `/define`, `/why`) | [ADR 0023](adr/0023-offline-rules-based-mood-curator-instead-of-llm-curation.md), [ADR 0024](adr/0024-mood-curator-definitions-outcomes-energy-search-and-memory.md) · issue #10 |
| **Front 5: Library Auditor, Consolidation & Safe Deletion** | ✅ Delivered in 0.2.0 (`/audit`, `/delete`, `/prune`, `/retag`, `/unindex`, `/library import \| reorganize`) | ADR 0013 |
| **Front 6: Multi-Turn Conversational Session & Subagents (Gemini)** | ⏸ Deferred (ADR 0023) | Issue #12 |
| **Front 7: Mixer (beat-matched transitions)** | ✅ Implemented, not yet released (`/queue-mix`) | [ADR 0025](adr/0025-mixer-beat-matched-transitions-prepared-ahead-of-time.md) · issue #45 |

Issue and PR numbers refer to `icarosaggioro/musicmatch` on GitHub.

---

## 3. Strategic Map of the Feature Fronts

```mermaid
flowchart TD
    subgraph Fase1 ["Phase I: Immediate Operation & Practical Utility"]
        F1["Front 1: Web Ingestion & Safe Download (yt-dlp)"]
        F3["Front 3: Terminal Audio Playback (Player Engine)"]
    end

    subgraph Fase2 ["Phase II: Musical & Acoustic Intelligence"]
        F2["Front 2: Acoustic DSP Engine & Real Fingerprinting"]
        F4["Front 4: Mood Curator (offline, rules-based)"]
        F7["Front 7: Mixer (beat-matched transitions)"]
    end

    subgraph Fase3 ["Phase III: Resilience & Advanced Agents"]
        F5["Front 5: Library Auditor & Safe Purge (ADR 0009)"]
        F6["Front 6: Multi-Turn Session & Subagents (deferred)"]
    end

    F1 --> F2
    F3 --> F4
    F2 --> F5
    F4 --> F7
```

---

## 4. Technical Detail of the 7 Fronts

---

### Front 1: Web Ingestion and Safe Download with `yt-dlp`

**Status:** ✅ Delivered in 0.2.0. Not yet delivered: `/inspect-url` and the `download_track` agent tool (issue #13). Legacy since ADR 0023: it needs internet, stays optional, and no planned work builds on it.

#### Goal
Let the user and the AI agent bring new music directly from web platforms (YouTube, SoundCloud, Bandcamp) into the local library, with instant cataloging in the database.

#### Technical Rationale
As described in the reports [`docs/YT-DLP_TECHNICAL_REPORT.md`](YT-DLP_TECHNICAL_REPORT.md) and [`docs/YT-DLP_TECHNICAL_AND_SECURITY_REPORT.md`](YT-DLP_TECHNICAL_AND_SECURITY_REPORT.md), [ADR 0010 - yt-dlp Integration Strategy](adr/0010-yt-dlp-integration-and-packaging-strategy.md), [ADR 0011 - Web Ingestion Pipeline, Two-Stage Staging Architecture, and Managed Library Taxonomy](adr/0011-web-ingestion-two-stage-staging-and-managed-library-taxonomy.md) and [ADR 0012 - Managed Library Governance and Resolution](adr/0012-managed-library-governance-resolution-and-safeguards.md), the web ingestion architecture follows a two-stage model with a canonical taxonomy:
1. **SSRF and Resource Hardening**: `enable_file_urls: False`, a `match_filter` that rejects endless live streams (`!is_live`), and a maximum duration limit (e.g. 30 minutes).
2. **Path Traversal Protection**: Strict use of `prepare_filename` or canonical IDs, so malicious web titles cannot become file paths.
3. **Audio Post-Processing**: Transparent conversion via `FFmpegExtractAudio` to MP3/FLAC in a dedicated directory (`data/downloads` or a folder configured in `.env`).
4. **Code Isolation and CI/CD**: `yt-dlp` code kept out of `src/`; local development links to a local `yt-dlp` clone via `pip install -e`, and GitHub Actions resolves it automatically.
5. **Native Audio Preservation**: Extracts the best stream without transcoding loss (`.m4a`/`.opus`), with optional on-demand conversion to 320 kbps MP3 (`--format mp3`).
6. **Staging Isolation & Canonical Taxonomy**: Ingestion partitioned into sessions with `session.json` manifests, non-destructive promotion, and a physical layout of `Artists/<Artist>/<Album>`, `Artists/<Artist>/Singles`, `Various Artists/<Album>` and `Collections/<Name>`.
7. **Cross-Platform Library Governance**: Canonical resolution to `~/Music/MusicMatch/` (Windows, macOS, Linux), an atomic write check (`.musicmatch_probe`), and rejection of operating-system critical paths.

#### Components to Create / Modify
* **`musicmatch.services.downloader` (`AudioDownloaderService`)**:
  - Wraps `YoutubeDL` calls, run off the REPL main thread via `asyncio.to_thread` / `run_in_executor`.
  - Emits download progress events (percentage, speed, ETA) to the interface.
* **Agent tool (`musicmatch.tools.downloader`)**:
  - `download_track(url: str, target_genre: Optional[str] = None) -> dict`: Inspects online metadata, confirms validity and ingests the track.
* **CLI commands**:
  - `/download <url>`: Starts the download in the terminal with a text progress bar.
  - `/inspect-url <url>`: Queries remote metadata without downloading the file (`skip_download=True`).
* **`LibraryService` integration**:
  - When download and tag conversion finish, triggers the `AudioScanner` on the downloaded file, inserting it immediately into `tracks` and `tracks_fts`.

---

### Front 2: Acoustic DSP Engine and Real Fingerprinting

**Status:** ✅ Delivered in 0.3.0 (issues #28, #29 and #30; epic #11). Analysis is a separate `/analyze` step and detailed results live in the `track_analysis` table ([ADR 0014](adr/0014-acoustic-analysis-pipeline-and-fingerprint-deduplication.md)).

#### Goal
Replace provisional audio metrics with real analysis of the audio signal, enabling acoustic deduplication and recommendations grounded in the physics of sound.

#### Technical Rationale
Today `bpm` depends on manual ID3 tags (or defaults to `120.0`) and `lufs` (loudness) stays `None`. Real acoustic analysis raises catalog quality:
1. **Acoustic Fingerprinting (Chromaprint / AcoustID)**:
   - Extracts the fingerprint vector from the decoded bitstream via `pyacoustid` / `fpcalc`.
   - Matches tracks whose file names or tags differ but whose recording is the same.
2. **Integrated Loudness Measurement (EBU R128 / LUFS)**:
   - Measures perceived loudness per the international EBU R128 standard (momentary, short-term and integrated windows).
   - The basis for gain normalization (*ReplayGain*) without digital clipping.
3. **Acoustic BPM and Beat Grid Detection**:
   - Energy-transient detection and rhythmic correlation to find the track's exact tempo.
4. **Harmonic Analysis and Musical Key (*Camelot Wheel*)**:
   - Identifies the tonic and mode (e.g. 8A / A minor, 11B / A major) to enable harmonic mixing and transitions.
5. **Mini-Waveform Cache**:
   - Generates condensed peak vectors (RMS/Peak) stored as binary or light JSON in the database for instant visual rendering.

#### Components to Create / Modify
* **`musicmatch.services.dsp` (`AudioDSPService`)**:
  - Pipeline computing LUFS, BPM and fingerprint.
  - Ready for later integration with the compiled Rust library (`musicmatch_core` via PyO3).
* **Database migration**:
  - New structured columns on the `tracks` table: `fingerprint TEXT`, `musical_key TEXT`, `waveform_peaks BLOB/TEXT`.

---

### Front 3: Integrated Terminal Audio Playback (Player Engine)

**Status:** ✅ Delivered in 0.3.0 (issue #9; seek follows in #39). Output through `miniaudio` ([ADR 0015](adr/0015-cross-platform-audio-playback-engine-and-play-queue.md)); persistent queue (ADR 0016), queue modes (ADR 0017) and saved playlists (ADR 0018) are in place.

#### Goal
Let the user play tracks directly from the MusicMatch interface, with transport controls, a play queue and a visual progress indicator.

#### Technical Rationale
The application manages local audio libraries but still depends on external players. A built-in player completes the user experience:
1. **Lightweight, Concurrent Audio Engine**:
   - Decodes and sends PCM to the operating system's audio driver without blocking the terminal command loop.
   - Backend options: `miniaudio`, `pygame.mixer` or `sounddevice`.
2. **Playback State Control**:
   - States: `STOPPED`, `PLAYING`, `PAUSED`.
   - Continuous tracking of the current position (`current_time_seconds`) against the total duration.

#### Components to Create / Modify
* **`musicmatch.services.player` (`AudioPlayerService`)**:
  - Singleton controlling playback, volume, play, pause, resume, seek and the play queue.
* **`ConsoleUI` presentation**:
  - Mini-player in the terminal footer or on demand: `[▶ Playing] Queen - Bohemian Rhapsody [02:14 / 05:55] [██████░░░░]`.
* **CLI commands**:
  - `/play <id | search term>`: Finds the track via FTS5 and starts playback immediately.
  - `/pause`: Pauses playback.
  - `/resume`: Resumes playback.
  - `/stop`: Stops playback and resets the position.
  - `/volume <0-100>`: Sets the output volume.
  - `/queue`: Shows and manages the upcoming tracks.
* **Agent tool**:
  - `play_track(query_or_id: str)`: Lets natural-language requests (e.g. *"Play a calm jazz track"*) start playback directly.

---

### Front 4: Mood Curator (Offline, Rules-Based)

**Status:** ✅ Implemented, not yet released (issue #10). Definitions and corrections to this plan: [ADR 0024](adr/0024-mood-curator-definitions-outcomes-energy-search-and-memory.md). The energy weights were compared with 40 tracks rated by the owner and kept; the calm end of the score is its weak side. Replaces the earlier plan of Gemini "vibe" curation: [ADR 0023](adr/0023-offline-rules-based-mood-curator-instead-of-llm-curation.md) explains why curation is built without an AI model.

#### Goal
Let the user describe a mood and its shape in a few words, for example `calm, 90-110 bpm, build to energetic over 40 min`, and get back a set from their own library that follows that shape. Everything runs on the user's machine, without internet.

#### Technical Rationale
Since 0.3.0 the acoustic analysis (Front 2) stores tempo, key (Camelot), loudness, loudness range, peak level, duration and a loudness curve for every track. The curator builds on that data:
1. **Request language:** a small language with a hand-written grammar. A parser turns a request into constraints (tempo range, energy arc, duration, key rules) and reports errors with their position.
2. **Energy score:** how energetic a track feels, from MusicMatch's own measurements: tempo, loudness, dynamics and the loudness curve, plus two cheap measurements taken in the same decode pass (rhythmic density and spectral brightness). Each measurement is ranked against the user's library on a 0 to 1 scale and combined with documented weights. The loudness curve also gives each track's start and end energy, which helps chain tracks into a rising or falling arc.
3. **Curator:** picks tracks and orders them to follow the requested arc and duration, keeps adjacent keys compatible and avoids repeats. It is a constrained search solved with deterministic heuristics, checked by an independent checker.
4. **Memory from listening history:** every play is logged as finished, skipped or stopped (today only counted plays are logged). Each track gets a time-decayed score with smoothing, so one skip does not bury it. Words the user defines are saved, and every pick can be explained.

#### Success bar
For `calm, 90-110 bpm, build to energetic over 40 min` on a 10,000-track library (synthetic feature data in tests, not audio files), the curator returns a playlist within 5 seconds. It runs 40 ± 2 minutes, every track is in the tempo range, the energy follows the requested arc within a stated tolerance, at least 90% of adjacent pairs are Camelot-compatible, and nothing repeats. An unsatisfiable request names the constraint to loosen. Tempo half/double errors are handled: a tempo that does not suit the number of onsets per beat is doubtful, and doubtful tracks are used only when a set cannot be filled without them. The energy tolerance is 0.10 on average and 0.20 for any track, on the 0 to 1 scale.

#### Suggested order of work
1. Log play outcomes (finished, skipped, stopped) in `play_history`.
2. Energy score: the two new measurements (a new analysis version, re-analysed incrementally) and the combined score, calibrated against a few dozen tracks rated by hand.
3. Request language and parser.
4. Curator and the independent checker, with the 10,000-track performance test.
5. Memory rules, saved definitions and explanations.

#### Components to Create / Modify
* **`musicmatch.curator`**: the request language (parser and constraints), the curator search and the checker.
* **`musicmatch.dsp`**: rhythmic density and spectral brightness, in the existing single decode pass.
* **Storage**: an outcome column on `play_history`; the energy inputs on `track_analysis`; saved definitions.
* **CLI commands**:
  - `/curate <request>`: builds the set and fills the play queue.
  - `/define <word> = <constraints>`: saves a word of the user's own vocabulary.
  - `/why <id>`: explains why a track was picked.

---

### Front 5: Library Auditor, Consolidation & Safe Deletion (ADR 0009 & ADR 0013)

**Status:** ✅ Delivered in 0.2.0.

#### Goal
Implement full governance of physical and logical library maintenance: consolidating external directories, unindexing from the database, safe physical deletion through the OS Recycle Bin, analytic auditing and direct tag editing.

#### Technical Rationale
As specified in [ADR 0009](adr/0009-library-idempotency-stat-cache-and-lifecycle-policy.md) and [ADR 0013](adr/0013-library-maintenance-consolidation-and-deletion-safeguards.md):
1. **Strict Separation between Unindexing and Deleting**:
   - `/unindex`: Removes only the metadata and FTS5 index entries from SQLite, keeping the file on disk.
   - `/delete`: Moves the physical file to the operating system's Recycle Bin (`send2trash`) and purges the database records.
2. **Two-Level Safeguards**:
   - **Single track**: Interactive confirmation showing metadata, with a highlighted `External Storage Warning` when the track lives outside the `Managed Library Directory`.
   - **Batches / sets**: Require the *Count-Verification Gate*, making the user type the exact number of affected files before anything is discarded.
3. **Physical Consolidation via `/library import`**:
   - Imports external folders into the standard taxonomy (`Artists/<Artist>/<Album>/`) via `--copy` or `--move`.
   - In `--move` mode, applies *Per-Item Pre-Flight Isolation*, testing read and delete permission at the source file by file (locked files stay untouched in the source folder).
4. **Diagnostic Dashboard and Deduplication (`/audit`)**:
   - Dashboard with total `AVAILABLE` vs `MISSING` tracks, duplicates, untagged tracks and low bitrates (< 128 kbps).
   - `/audit duplicates`: Guided resolution with a heuristic that recommends keeping the highest-fidelity recording.
5. **Physical Tag Editing and Reorganization**:
   - `/retag`: Writes metadata directly to the file via `mediafile` and updates the database instantly.
   - `/library reorganize`: Realigns the `Managed Library` folder structure to reflect corrected tags.

#### Components to Create / Modify
* **`musicmatch.commands.unindex` (`UnindexCommand`)**:
  - `/unindex <id | query | --missing>`: Surgical unindexing in the database.
* **`musicmatch.commands.delete` (`DeleteCommand`)**:
  - `/delete <id | query | --missing>`: Deletion through `send2trash`, with an external-folder warning and the *Count-Verification Gate*.
* **`musicmatch.commands.audit` (`AuditCommand`)**:
  - `/audit`: General dashboard.
  - `/audit duplicates`: Smart duplicate comparison and resolution.
  - `/audit prune`: Purges `MISSING` tracks.
* **`musicmatch.commands.retag` (`RetagCommand`)**:
  - `/retag <id> [--artist] [--title] [--album] [--genre]`.
* **`LibraryCommand` subcommands**:
  - `/library import <path> [--copy | --move]` and `/library reorganize`.
* **Domain services**:
  - `LibraryMaintenanceService`: Encapsulates safe import, pre-flight checks, unindex and delete with `send2trash`.

---

### Front 6: Multi-Turn Conversational Session in the REPL

**Status:** ⏸ Deferred (issue #12). It builds on Gemini, which ADR 0023 takes off the main path; the rest of this section is kept as the original plan.

#### Goal
Evolve the single-turn agent ([ADR 0003](adr/0003-didactic-incremental-evolution.md)) into a continuous conversational assistant with context history and support for orchestrating subagents.

#### Technical Rationale
1. **Dynamic Conversation History**:
   - Keeps context across the interactive session through the chat API (`client.chats.create` in the `google-genai` SDK).
   - Enables chained dialogs such as:
     - *User*: "Find classic rock tracks."
     - *Agent*: "I found 5 tracks: Queen, Led Zeppelin..."
     - *User*: "Play the second one." (the agent infers Led Zeppelin).
2. **Specialized Subagents**:
   - Prepare the ecosystem for autonomous subagents following the Google Antigravity SDK pattern:
     - `LibrarianAgent`: Folder organization, downloads and reconciliation.
     - `CuratorAgent`: Specialist in harmony, mood and assembling music sets.
     - `AuditorAgent`: Integrity diagnostics and background repairs.

#### Components to Create / Modify
* **`musicmatch.agent.session` (`MultiTurnAgentSession`)**:
  - Manages turn history, short-term memory and the integrated ReAct cycle.
* **`Harness` adaptation**:
  - Routes the continuous conversational flow to the active agent session.

---

### Front 7: Mixer (Beat-Matched Transitions)

**Status:** ✅ Implemented, not yet released (issue #45). Definitions, measurements and limits: [ADR 0025](adr/0025-mixer-beat-matched-transitions-prepared-ahead-of-time.md). Still open: judging it by ear on real music.

#### Goal
Play the curator's set like a DJ: no silence between songs, beats aligned through each transition and keys kept compatible.

#### What was built
1. **Beat grid:** beats and bar starts of the two passages about to meet, found while music plays. Nothing is stored and no library has to be measured again (the earlier idea was a stored grid for every track).
2. **Tempo matching:** both songs are stretched during the transition, without changing their pitch, while the tempo glides from one to the other. Songs whose keys clash overlap for one bar only; shifting a song to another key is not done.
3. **Transition point:** from the loudness of the passages themselves: before the final silence or the deep part of a fade-out of one song, and from the first bar of the next.
4. **Real time:** the transition is rendered ahead of time on a background thread, so the player ([ADR 0015](adr/0015-cross-platform-audio-playback-engine-and-play-queue.md)) only copies samples. It costs about 1.5 s of processor time per transition in Python: the Rust engine was not needed.

#### Components
* **`musicmatch.dsp.beats`** and **`musicmatch.dsp.mixing`**: the grid, the plan and the audio of a transition (pure NumPy/SciPy).
* **`musicmatch.services.mixer`**: prepares the next track while one plays; **`musicmatch.services.player`** hands the open device over.
* **CLI command**: `/queue-mix [on|off]`.

---

## 5. Prioritization Matrix and Recommended Schedule

| Order | Feature Front | User Impact | Complexity | Main Dependencies | Status |
| :---: | :--- | :---: | :---: | :--- | :--- |
| **1** | **Front 1: Web Ingestion (`yt-dlp`)** | 🟢 High | 🟡 Medium | `yt-dlp`, `ffmpeg` | ✅ Delivered |
| **2** | **Front 3: Audio Playback (Player)** | 🟢 High | 🟡 Medium | `miniaudio` / sound backend | ✅ Delivered in 0.3.0 |
| **3** | **Front 5: Auditor & Purge (ADR 0009)** | 🟡 Medium | 🟢 Low | SQLite / existing schema | ✅ Delivered |
| **4** | **Front 4: Mood Curator** | 🟢 High | 🔴 High | Front 2 analysis, play history (no network) | ✅ Implemented, not yet released |
| **5** | **Front 2: DSP Engine & Fingerprint** | 🟢 High | 🔴 High | `pyacoustid`, audio libraries | ✅ Delivered in 0.3.0 |
| **6** | **Front 6: Multi-Turn Session & Subagents** | 🟡 Medium | 🟡 Medium | `google-genai` chats / SDK | ⏸ Deferred |
| **7** | **Front 7: Mixer** | 🟢 High | 🔴 High | Beat grid, time-stretching, Front 4 | ✅ Implemented, not yet released |

---

## 6. Quality Guidelines for Execution

1. **Test-Driven Development (TDD)**: Every new tool, command or service ships with unit tests using proper mocks (no real network calls and no dependency on sound devices in CI tests).
2. **Security Isolation**: Strictly follow the SSRF, DoS and parameter-injection hardening rules documented for `yt-dlp`.
3. **Cross-Platform Compatibility**: File paths and audio decoders must work correctly on native Windows/NTFS.
4. **Language Conventions**: Follow `.agents/rules/instructions.md`: everything stored in the repository (code, commits, docs) is in English; conversation with the user follows the user's language.
