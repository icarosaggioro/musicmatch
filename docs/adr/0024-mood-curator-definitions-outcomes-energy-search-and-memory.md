# 0024. Mood Curator Definitions: Play Outcomes, Energy Score, Request Language, Search and Memory

**Status:** Accepted. The energy score was calibrated in December 2026 against 40 tracks rated by the owner: the weights stay as they were (section 2).

## Context
[ADR 0023](0023-offline-rules-based-mood-curator-instead-of-llm-curation.md) decided what the Mood Curator is and how it is judged. Building it meant fixing what that decision left open, and correcting three things that did not hold up when measured:

1. **Low tempo confidence does not reveal half/double tempo errors.** The rule of ADR 0023 ("half and double tempo count as compatible when the confidence is low") misses the tracks it was written for. On 234 synthetic songs (9 drum patterns, 62 to 190 BPM), tempos read at the wrong level had a confidence of 0.56 to 0.93, and right ones 0.33 to 0.86: the wrong level is just as periodic. A 180 BPM track read as a confident 90 would land in a "calm, 90-110 bpm" set.
2. **A weighted mean of ranks leaves the ends of the scale empty.** Averages crowd around 0.5: in a simulation of 10,000 tracks, at most 2 of those between 90 and 110 BPM reached 0.8, so "build to energetic" had nothing to build to.
3. **Memory alone would narrow the choice.** The same request gives the same set, and finishing a set raises the score of its tracks, so nothing ever pushes towards other music.

## Decision

### 1. Play outcomes
`play_history` has one row per **play-through** and a column `outcome`:

| Outcome | When |
| :--- | :--- |
| `FINISHED` | The track played to its end. |
| `SKIPPED` | The user moved on: `/next`, `/play <another track>`, `/queue-play` while something else played. |
| `STOPPED` | `/stop`, or starting the same track again. It says nothing about the track. |
| `NULL` | Still open (a counted play that is playing or paused), the file broke while playing, or the play was logged before outcomes existed. |

- Plays left **before** they count (60 s, [ADR 0016](0016-persistent-play-queue-resume-and-play-counting.md)) are logged too. Play counters do not change: they still mean "heard for a minute".
- A counted play gets its row when it counts, as before, and the row is **closed** with the outcome and the time really heard. `player_session.history_id` remembers the open row of a paused track, so a play-through stays one row across pauses, restarts and crashes.

### 2. Energy score
Analysis version 2 adds five measurements, taken in the existing single decode pass: **onset density** (onsets per second, at a fixed reference level so mastering does not matter), **brightness** (spectral centroid below 5.5 kHz, the range every encoder keeps), **curve fullness** (mean of the loudness curve over its loud parts) and the loudness of the first and last 15 audible seconds. Existing catalogs become pending and are measured again by `/analyze`; duplicates keep working meanwhile. Only tracks with a current analysis take part in curation.

1. Each measurement is ranked against the library, from 0 to 1.
2. The ranks are averaged with these weights (`curator.energy.WEIGHTS`); a missing measurement leaves its weight to the others:

   | Loudness | Onset density | Tempo | Brightness | Small loudness range | Curve fullness |
   | :---: | :---: | :---: | :---: | :---: | :---: |
   | 0.30 | 0.25 | 0.15 | 0.15 | 0.075 | 0.075 |

3. **The average is ranked once more.** Energy 0.85 means "more energetic than 85% of your library".

Start and end energy are the energy the track would have if it were as loud throughout as it is at that end.

**The weights were reasoned first and then compared with the ears of the owner.** Two scripts do that:
- `scripts/rate_energy.py` runs on the owner's machine with MusicMatch 0.3.3 or later and none of the new code. It plays 20 seconds from the middle of 40 tracks spread over the library (by the measurements the catalog already has), asks for a rating from 1 to 5 and writes a CSV with the six measurements and the rating: no titles, artists, paths or IDs. It repeats the two new measurements; a test keeps both copies identical.
- `scripts/calibrate_energy.py` compares that CSV with the score and suggests weights, judged on tracks left out of the fit. **Rule, fixed before any rating existed:** the weights change only if the suggested ones agree with the ratings (Spearman) by at least 0.03 more than the current ones. In simulations with 40 noisy ratings this changed weights that were already right in 0 to 3% of the cases, and noticed a listener with clearly different ears in 42 to 77%.

**Result (December 2026, 40 tracks, `tests/energy_ratings.csv`): the weights stay.** The current ones agree with the ratings 0.52, the suggested ones 0.54 on tracks left out of the fit: a gain of 0.02, under the 0.03 of the rule. Refitting on 30 random tracks and testing on the other 10 made the new weights better in 57% of the draws and worse in 35%, so the difference is noise.

| | Loudness | Onset density | Tempo | Brightness | Small loudness range | Curve fullness |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Agreement with the ratings | 0.22 | 0.23 | 0.50 | 0.42 | 0.32 | 0.22 |

What the ratings say about the score:
- Of two tracks rated two or more points apart, it puts the right one first in 82% of the pairs.
- It recognises energetic music better than calm music: the top third of the score was rated 4.0 on average, the middle third 3.1 and the lowest third 2.8. Four of the 14 tracks it finds calmest were rated 4 or 5.
- 40 ratings leave a wide margin (the agreement is between 0.24 and 0.74 with 95% confidence). They are enough to rule out that the score is unrelated to the ear, not to tune six weights.
- Tempo and brightness agree best and loudness and density least, the opposite of their weights. If more ratings confirm it, that is where to look. `rate_energy.py --count 80` on the same file adds about 40.
- Leaving doubtful tempos out of the score, or using their alternative, was tried on the same ratings and agreed less (0.48 and 0.42).

### 3. Tempo
- A BPM **tag** wins over the measurement and is never doubted. A track without a known tempo is never in a tempo range.
- A **measured** tempo is doubtful when the onsets per beat do not suit it: 2.4 or more (it may be double) or 1.2 or less (it may be half), or when its confidence is under 0.2 (either). On the same synthetic songs this flags 69 of the 76 tempos read too slow, 28 of the 45 read too fast and 24 of the 113 right ones.
- A doubtful track fits a range when its reading **or** its alternative does, but it is the **last resort**: the curator uses one only when no set exists without them, says so, and counts them in the report.

### 4. Request language
A hand-written recursive-descent parser (`curator.request`, grammar in its docstring). Requests are in English; messages are in the interface language and point at the part of the text they are about.

| Part | Examples | When missing |
| :--- | :--- | :--- |
| Energy | `calm` 15, `relaxed` 30, `medium` 50, `upbeat` 70, `energetic` 85, `intense` 95, `energy 0-100` | any energy |
| Arc | `build to energetic`, `fall to calm`, `wind down to relaxed`, `then medium` | steady |
| Tempo | `90-110 bpm`, `100 bpm` (± 5), `under 100 bpm`, `over 120 bpm` | any tempo |
| Duration | `over 40 min`, `1h30`, `2 hours` (10 min to 6 h) | 60 min |
| Key | `any key` | adjacent keys compatible |
| Variation | `variation 3`: another good set, always the same for the same number | the best set |

The levels of an arc are evenly spaced in time. `/define <word> = <constraints>` saves a word. The built-in energy words may be redefined, also in terms of themselves (`calm = calm, under 95 bpm`); words of the grammar may not. What a request says itself wins over what a word brings along, and a word used as a target (`build to party`) contributes only its energy.

### 5. Search
A **beam search** (`curator.search`) grows sets track by track and keeps the 48 best by average cost per minute. It looks at every candidate at every step with NumPy. Limits are never traded for cost:

- 40 ± 2 minutes, tempo range, nothing repeated;
- energy within **0.20** of the arc for every track and within **0.10** on average, measured at the middle of each track;
- at least 90% of adjacent pairs compatible on the Camelot wheel (same code, ± 1, relative major/minor). An unknown key is compatible with nothing;
- tracks of 1 minute up to a quarter of the set (6 to 15 minutes), because an arc needs several tracks.

Costs cover distance from the arc, key clashes, the same artist within three tracks, leaps between the end of a track and the start of the next, memory and doubtful tempos. There is no randomness; ties go to the lowest track ID. When a library is stubborn the search runs again with a beam of 240 and aims at the ends of the duration tolerance.

**Repeats are recordings, not files.** Identical audio and the same artist and title are known beforehand. Copies that only their fingerprints reveal are found by comparing the tracks of the finished set ([ADR 0014](0014-acoustic-analysis-pipeline-and-fingerprint-deduplication.md)) and planning again.

> *Amended by [ADR 0025](0025-mixer-beat-matched-transitions-prepared-ahead-of-time.md)*: the search also prefers neighbours whose tempos the Mixer can align.

**Checker.** `curator.checker` measures the finished set again without sharing code with the search. A set that breaks a promise is never shown: it is a bug and goes to the developer log.

**Impossible requests.** The curator loosens tempo, energy, key and duration one at a time, and reports the ones that lead to a set, with request text that works.

### 6. Memory
Per track, from the play history (`curator.memory`):
- **Affinity** (-1 to 1): finished +1; skipped from -1 (at once) through 0 (half heard) to almost +1 (at the end); stopped nothing; plays without an outcome +0.5. Plays lose half of their weight every 90 days, and the average starts from three imaginary neutral plays: one early skip gives -0.25.
- **Rest:** a track heard in the last 7 days is less likely, fading from the day it was heard. It is never banned.

Ages are whole days (UTC): the same request on the same day, with nothing played in between, gives the same set.

### 7. Commands and storage
`/curate` shows the set, asks before replacing a queue with tracks and does not start playing, like `/playlist-load`. `/why` explains any track against the last set that went to the queue, which is kept in `curated_set` and `curated_picks` and follows moved tracks. Words are kept in `mood_definitions`. `musicmatch.curator` is pure (no database, files or console); `services.curator` puts it together.

## Consequences
- The request of the success bar takes 0.44 s on 10,000 synthetic tracks (median of 25 runs on 5 libraries, the slowest 0.79 s), including reading the database and the preference for close tempos of ADR 0025; the limit is 5 seconds. A 6-hour set takes a few seconds.
- On 250 tiny random libraries, where every ordering can be tried, the search found a set in all 108 cases where one exists and none where none does. A smaller version of this comparison is in the test suite.
- Upgrading needs one full `/analyze` run, which can be interrupted and resumed.

### Known limitations
- The energy score has a weak calm end (see the ratings above): a "calm" set may contain a track that does not feel calm.
- The thresholds for doubtful tempos come from synthetic audio. On the 40 rated tracks they flag 7 of the 8 read below 90 BPM and 5 of the other 32, which is plausible, but nobody has checked those tempos by ear. The search was measured on synthetic feature data.
- Onsets per beat cannot reveal every error: an 80 BPM groove with sixteenth notes read as 160 looks like ordinary eighth notes, and music with few attacks gives little to count.
- Music without clear attacks (dense walls of sound, noise) has density 0 and scores lower than it feels.
- Energy is relative to the analysed library, so it shifts a little as the library grows.
- Rhythmic density, brightness, tempo and key come from the first 4 minutes of a track (ADR 0014).
