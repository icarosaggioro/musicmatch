# 0023. An Offline, Rules-Based Mood Curator Instead of LLM Curation

**Status:** Accepted. The definitions it left open, and three corrections, are in [ADR 0024](0024-mood-curator-definitions-outcomes-energy-search-and-memory.md).

## Context
The roadmap planned Front 4 as "vibe" curation with Gemini: the model would read a request such as *"upbeat 80s songs for coding"*, fill a `mood` field for every track and assemble playlists ([issue #10](https://github.com/icarosaggioro/musicmatch/issues/10)). That design has three problems:
- **It needs internet and a paid API.** MusicMatch is meant to run on a home PC with no network, and every curation would depend on a remote model.
- **The result cannot be checked.** "Songs that fit my mood" has no right answer to test against, and the model's choices change between runs.
- **It ignores what MusicMatch already measures.** Since 0.3.0 the acoustic analysis ([ADR 0014](0014-acoustic-analysis-pipeline-and-fingerprint-deduplication.md)) stores tempo, key (Camelot), loudness, loudness range, peak level, duration and a loudness curve for every track, all computed locally.

The owner's longer-term goal is a DJ program that takes an idea, picks the tracks and mixes them. Picking and ordering the tracks has to exist before mixing.

## Decision
1. **Front 4 becomes the Mood Curator, built without an AI model.** It has four parts:
   - **A small request language** with a hand-written grammar, for example `calm, 90-110 bpm, build to energetic over 40 min`. A parser turns a request into constraints and reports errors with their position.
   - **An energy score** for every track, computed from MusicMatch's own analysis: tempo, loudness, dynamics and the loudness curve, plus two cheap new measurements taken in the same decode pass (rhythmic density and spectral brightness). Each measurement is ranked against the user's own library on a 0 to 1 scale and combined with documented weights. Major and minor key is left out, because it relates to valence (happy or sad), not energy.
   - **The curator,** which picks tracks and orders them to follow the requested arc and duration, keeps adjacent keys compatible and avoids repeats. Choosing and ordering is a constrained search, solved with deterministic heuristics (no randomness unless asked).
   - **Memory as rules over listening history,** not a learned model. Every play is logged as finished, skipped or stopped. Each track gets a time-decayed score with smoothing, so one skip does not bury it. Words the user defines (`define calm = ...`) are saved. `/why <track>` explains every pick.
2. **Success bar.** For `calm, 90-110 bpm, build to energetic over 40 min` on a 10,000-track library, the curator returns a playlist within 5 seconds. The playlist runs 40 ± 2 minutes, every track is in the tempo range, the energy follows the requested arc within a stated tolerance, at least 90% of adjacent pairs are Camelot-compatible, and nothing repeats. An independent checker verifies these properties. An unsatisfiable request names the constraint to loosen. The 10,000-track library in tests is synthetic feature data, not audio files.
3. **The Mixer (beat-matched transitions) comes after the curator,** as a separate module that plays the curator's output ([issue #45](https://github.com/icarosaggioro/musicmatch/issues/45)).
4. **The Gemini agent and the web downloader stay in the code as legacy, optional features.** They keep working when a key and a network are available, but no planned work builds on them. Front 6 (a multi-turn Gemini session) is deferred.

## Consequences
- Curation works offline, gives the same answer for the same library and request, and is tested by property checks instead of judgement.
- The hard parts are real engineering: a parser, a feature definition, a constrained search and a history model, each testable on its own.
- The user must learn a small request language instead of typing free text. Its vocabulary can grow with saved definitions.
- The energy score is a hand-made definition; it will disagree with some listeners. It is calibrated against a few dozen tracks the owner rates by hand, and the weights stay documented.
  > *Done in [ADR 0024](0024-mood-curator-definitions-outcomes-energy-search-and-memory.md)*: 40 ratings, an agreement of 0.52, and no other weights that fit clearly better.
- Tempo half/double errors (a known limitation of ADR 0014) affect tempo ranges: the curator treats half and double tempo as compatible when the tempo confidence is low.
  > *Amended by [ADR 0024](0024-mood-curator-definitions-outcomes-energy-search-and-memory.md)*: confidence does not reveal these errors. The number of onsets per beat does, and doubtful tracks are used only when a set cannot be filled without them.
- Play history before this change has no skips, so memory starts learning from the first release that logs them.
- `google-genai` and `yt-dlp` stay as dependencies until the legacy features are removed or moved behind an optional extra.

## Alternatives considered
- **Keep Gemini curation (the old Front 4):** needs internet and an API key, and its results cannot be checked.
- **A local language model:** heavy to ship and run on a home PC, and still not checkable.
- **Learned recommendations (collaborative filtering):** need many users or a lot of history; a single user's library is too small.
- **Mixer first:** without a curator, there is nothing to decide what to mix next.
