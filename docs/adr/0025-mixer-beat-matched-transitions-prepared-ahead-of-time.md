# 0025. Mixer: Beat-Matched Transitions Prepared Ahead of Time

**Status:** Accepted.

## Context
Front 7 of the [roadmap](../ROADMAP.md) asks to play the curator's set like a DJ: no silence between songs, beats aligned through each transition and keys kept compatible. The owner added four conditions: prove the transitions by rendering and measuring them (there is no sound device or real music in the development environment), stay in Python unless a measurement shows a real need for Rust, do not make him measure his library again, and justify any new dependency.

What was measured before designing:
- **The gap.** Each track opened its own device ([ADR 0015](0015-cross-platform-audio-playback-engine-and-play-queue.md)). On miniaudio's null device that left about 350 ms of silence between tracks.
- **Seeking.** FFmpeg lands on the exact sample in FLAC, MP3 (CBR, VBR, and VBR without a header), M4A, Ogg Vorbis and Opus, so the end of a file can be read by itself and still be joined to what is playing.
- **Tempos of a curated set.** The curator ([ADR 0024](0024-mood-curator-definitions-outcomes-energy-search-and-memory.md)) ignored the tempo of neighbours. Without a tempo range in the request, only 39 to 49% of them were within 10% of each other.

## Decision

### 1. Nothing is measured in advance and nothing is stored
The Mixer needs the beats of two passages: the last minute of the track that plays and the first 45 seconds of the next. It finds them while the first track plays, so it works for any file that plays, analysed or not. There is no beat table, `ANALYSIS_VERSION` does not change, and no library has to be measured again. The catalog's tempo and key are used as hints.

The alternative, a beat grid of every track stored by `/analyze` (the roadmap's first idea), would cost hours on a large library and save about half a second of work per transition.

### 2. A transition is a finished piece of audio
A background thread starts 90 s before the end of a track. It decodes the two passages, finds the beats, plans the meeting and **renders the clip**. The player copies the outgoing track up to a frame, then the clip, then the incoming track from a frame. The audio callback does no signal processing, and nothing outside the clip is touched.

### 3. Beat grid (`dsp.beats`)
Onset strength in three bands, the period from the autocorrelation (near the catalog's tempo when the passage has that pulse), beats by dynamic programming (Ellis 2007), and each beat moved to the line through its three neighbours on each side. Bars start where the harmony changes most. A grid is refused unless at least 70% of the clear onsets fall on its beats, halves or quarters and its jitter is small: free-tempo piano, pads and noise get none.

### 4. The meeting (`dsp.mixing`)

| Situation | Transition |
| :--- | :--- |
| Beats in both, tempos within 10% (half and double count as equal), compatible keys | 16 beats, bar on bar (8 or 4 when there is no room) |
| The same, but keys that clash or are unknown | 4 beats |
| No beats in one of them | crossfade of 6 s (2.5 s when the keys clash) |
| Beats in both, but tempos further apart | crossfade of 2.5 s |
| No room for that | cut of 50 ms, from the last sound to the first |

- **Tempo.** Both songs are stretched so that beat falls on beat while the tempo glides from one to the other. Each is stretched most when it is almost silent, at most 5% halfway, and not at all at its seam.
- **Stretching** is WSOLA: short overlapping grains moved to where they fit the waveform. It does not change the pitch. The 24 ms before and 50 ms after each beat are copied as they are, so attacks stay sharp and exactly in place.
- **Sound.** An equal-power crossfade, with the bass (below 180 Hz) changing hands within one beat in the middle. A look-ahead limiter keeps the sum within full scale.
- **Where.** As late as possible in the outgoing track, before its final silence or the deep part of a fade-out, but never leaving out more than 15 s of sound. The incoming track starts at its first bar after any silence. A grid continues up to 16 beats into an intro or ending without drums.

**Keys.** "Kept compatible" means two things: stretching never changes a key, and songs whose keys do not go together overlap for one bar only. The curator already puts compatible neighbours together. Pitch-shifting a song to force a match was on the roadmap as optional and is not done: it would have to last for the whole song or glide back audibly.

### 5. One device across tracks
A `_Line` is the open device and the session it takes samples from. Mix mode prepares the next track as a second `_Session` and, at the right sample, the first one hands the line over **inside the audio callback**, in the middle of a block. The player's state (current entry, counts, outcomes, events) follows on a helper thread. Every command first catches up with the device (`_settle`), so `/next` or `/pause` in the same instant act on the track that is really playing.

- The next track becomes "now playing" when the transition **starts**. The one before it counts as finished.
- Changing the queue or a mode replaces a prepared transition at once. One that has begun is not interrupted.
- The seam is checked 3 to 4 s ahead against what is really decoded there. A seek that is a few samples off is corrected. One that landed elsewhere in the file makes the next track follow the last sample directly.
- `/next` and `/play <id>` still switch at once, without mixing.
- Whatever fails makes the transition simpler, down to the behaviour without mix mode. It never stops the music.

### 6. `/queue-mix [on|off]`
A persistent queue mode like repeat and consume ([ADR 0017](0017-queue-playback-modes-repeat-consume-shuffle-and-sort.md)), in `player_session.mix_mode`. It goes together with both. Off by default: albums keep their own transitions.

### 7. The curator prefers neighbours with close tempos
The search has one more cost, for tempos more than 4% apart, rising to 10% (half and double count as equal). It is mild and no promise of ADR 0024 changed: neighbours within 10% went from 49 to 100% on 10,000 synthetic tracks and from 39 to 100% on 500, with the mean distance from the energy arc still at 0.02 or less. **Sets for the same request are therefore different from before.**

## Proof
Every test measures audio, not the Mixer's own opinion of it.
- **The ruler.** Synthetic songs carry a very quiet tone above 12 kHz on each beat, a different one per song. The beat finder only looks below 5.5 kHz, so the tones cannot help it, but a filter finds them in the final mix to within 0.3 ms. A control test shows that the ruler reports unaligned beats.
- **Beats.** In 60 random pairs (5 drum patterns, 70 to 150 BPM, tempos up to 8.5% apart, half and double tempo, drummers that drift, fade-outs), 58 gave a beat-matched transition. Over 806 beats the distance between the two songs was 1.5 ms in the median, under 9 ms in 99% and 14 ms at worst. Two drum hits are heard as one below about 20 ms.
- **A whole set** of five songs is played by the real player into a recording device: one device, not a single silent 10 ms although the files contain seconds of silence, no sample over full scale, and every sample outside the transitions identical to the file.
- **Real time.** On miniaudio's null device, which asks for samples at the pace of a sound card, no block was ever silent. The callback took at most 11 ms of its 100 ms while the mixer worked.
- **Stress.** Random commands during mixing (next, pause, queue edits, mode changes) left no second device, thread or FFmpeg process behind.

## Consequences
- **Rust is not needed.** A transition costs about 1.5 s of processor time on a background thread and takes 3.5 to 10 s in all, mostly waiting for FFmpeg, with 90 s available. It was measured in the development environment (4 cores).
- **No new dependency.** NumPy and SciPy were already there.
- **A set gets shorter when it is mixed:** by the length of each transition, up to about 10 s, and by the silences left out. A set of 40 minutes with 11 tracks plays for about 38.
- Track counts and play history work as before.

### Known limitations
- Everything was measured on synthetic music. How it sounds, and how often real songs get a grid, has to be judged by ear. Swing, triplets and live recordings are the likely weak spots: a doubtful grid gives a crossfade, not a bad mix.
- Bars are assumed to have four beats. In a waltz the beats are aligned and the bars are not.
- Phrases and voices are not recognised: two singers may overlap for up to four bars.
- Loudness is not evened out between tracks, in mix mode or without it (ADR 0015).
- Less than 10 s before the end (a track resumed there, or a duration in the catalog that is far too long) there is no time to prepare: the next track follows without a gap, but without a transition.
- A next track that cannot be decoded is only skipped when its turn comes, with the old gap. So is the first change after turning the mode on while a mono file plays, and, without FFmpeg, a change between files of different sample rates.
