#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2.0.0", "scipy>=1.14.0", "miniaudio>=1.61"]
# ///
"""Rate about 40 of your tracks by ear, to calibrate MusicMatch's energy score (ADR 0024).

    python rate_energy.py [energy-ratings.csv] [--db path/to/musicmatch.db]

Plays 20 seconds from the middle of each track and asks how energetic it feels, from 1 (very calm) to
5 (very energetic). It does not say what is playing, so that the name does not influence you. Go by how
energetic it feels, not by how much you like it, and leave the volume alone once you have started.

This file works on its own with MusicMatch 0.3.3 or later. It needs a library already measured by
/analyze, and the numpy, scipy and miniaudio that MusicMatch installs. It uses no internet, only reads
the catalog and never touches your music.

The CSV holds seven numbers per track: six measurements and your rating. No titles, artists, paths or
IDs, and its rows are sorted by loudness, not in the order you heard them. It is saved after every
rating: stop whenever you like and run the same command again to continue.
"""

import argparse
import csv
import os
import random
import shutil
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

try:
    import miniaudio
    import numpy as np
    from scipy.ndimage import uniform_filter1d
    from scipy.signal import find_peaks, get_window, resample_poly
    from scipy.stats import rankdata
except ImportError as exc:
    sys.exit(f"'{exc.name}' is missing: run this file with the Python that runs MusicMatch, or with 'uv run'.")

COLUMNS = ["loudness_lufs", "loudness_range_lu", "bpm", "onset_density", "brightness_hz", "curve_fullness", "rating"]
CATALOG_COLUMNS = [0, 1, 2, 5]  # known before listening; they tell which tracks an unfinished file already covers
PLAY_SECONDS = 20.0
FADE_SECONDS = 0.3
MEASURE_SECONDS = 240.0  # MusicMatch measures density and brightness on the first 4 minutes
MIN_SECONDS, MAX_SECONDS = 60.0, 900.0  # the curator uses no shorter or longer tracks
DEFAULT_BPM = 120.0  # the catalog's placeholder for "no BPM tag"
FFMPEG_RATE = 44100


# ----------------------------------------------------------------------
# The two new measurements. They repeat musicmatch.dsp on purpose, so that this file needs none of
# it; tests/test_rate_energy_script.py fails if the two ever disagree.
# ----------------------------------------------------------------------

RATE = 11025
FRAME, HOP = 1024, 128


def to_low_rate(mono: np.ndarray, rate: int) -> np.ndarray:
    if rate == RATE:
        return mono.astype(np.float32)
    common = int(np.gcd(rate, RATE))
    return resample_poly(mono.astype(np.float32), RATE // common, rate // common).astype(np.float32)


def onset_density(x: np.ndarray) -> Optional[float]:
    """Onsets per second of a signal at RATE; 0 without attacks, None when silent or too short."""
    rms = float(np.sqrt(np.mean(x * x))) if x.size else 0.0
    if x.size < 8 * RATE or rms < 1e-4:
        return None
    x = x * np.float32(0.05 / rms)
    window = get_window("hann", FRAME).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, FRAME)[::HOP]
    flux = np.zeros(frames.shape[0])
    previous = None
    for start in range(0, frames.shape[0], 2048):
        spectrum = np.log1p(100.0 * np.abs(np.fft.rfft(frames[start:start + 2048] * window, axis=1)))
        joined = spectrum if previous is None else np.vstack([previous, spectrum])
        rise = np.maximum(0.0, np.diff(joined, axis=0)).sum(axis=1)
        first = start + 1 if previous is None else start
        flux[first:first + rise.size] = rise
        previous = spectrum[-1:]
    envelope = np.maximum(0.0, flux - uniform_filter1d(flux, size=int(RATE / HOP), mode="nearest"))
    if not np.any(envelope > 0):
        return None
    centred = envelope - envelope.mean()
    if float(np.mean(centred ** 4)) / float(np.mean(centred * centred)) ** 2 < 6.0:
        return 0.0
    peaks, _ = find_peaks(envelope, height=float(envelope.mean() + 0.5 * envelope.std()), distance=round(0.045 * RATE / HOP))
    return round(peaks.size * (RATE / HOP) / envelope.size, 2)


def brightness(x: np.ndarray) -> Optional[float]:
    """Spectral centroid in Hz of a signal at RATE, weighted by level; None when silent."""
    count = x.size // FRAME
    if count == 0 or float(np.sqrt(np.mean(x * x))) < 1e-4:
        return None
    window = get_window("hann", FRAME).astype(np.float32)
    magnitude = np.abs(np.fft.rfft(x[: count * FRAME].reshape(count, FRAME) * window, axis=1)).sum(axis=0)
    magnitude[0] = 0.0
    total = float(magnitude.sum())
    return round(float(np.fft.rfftfreq(FRAME, 1.0 / RATE) @ magnitude) / total, 1) if total > 0 else None


def fullness(rms_blob: Optional[bytes]) -> Optional[float]:
    """Mean of the stored loudness curve over its 95th percentile."""
    curve = np.frombuffer(rms_blob or b"", dtype=np.uint8) / 255.0
    loud = float(np.percentile(curve, 95.0)) if curve.size else 0.0
    return round(min(1.0, float(curve.mean()) / loud), 3) if loud > 0 else None


# ----------------------------------------------------------------------
# The catalog (read only)
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    path: str
    seconds: float
    known: Tuple[str, ...]  # the CATALOG_COLUMNS, as written in the CSV
    energy: float  # provisional, from what the catalog knows: only used to spread the choice


def catalog_places() -> List[Path]:
    """Where a catalog may be: the same folders as MusicMatch (ADR 0022)."""
    places: List[Path] = []
    if os.environ.get("DATABASE_PATH"):
        places.append(Path(os.environ["DATABASE_PATH"]))
    folders = [Path(os.environ["MUSICMATCH_HOME"])] if os.environ.get("MUSICMATCH_HOME") else []
    folders += [Path(__file__).resolve().parent.parent / "data", Path.cwd() / "data"]
    if sys.platform == "win32":
        folders.append(Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "MusicMatch")
    elif sys.platform == "darwin":
        folders.append(Path.home() / "Library" / "Application Support" / "MusicMatch")
    else:
        folders.append(Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "musicmatch")
    places += [folder / "musicmatch.db" for folder in folders]
    return [p for p in dict.fromkeys(p.expanduser().resolve() for p in places) if p.is_file()]


def choose_catalog() -> Optional[Tuple[Path, List[sqlite3.Row]]]:
    """The catalog with the most analysed tracks (a source checkout and an installed copy have one each)."""
    readable = []
    for db in catalog_places():
        try:
            readable.append((db, read_catalog(db)))
        except sqlite3.Error:
            continue  # older than /analyze, or damaged: not the one to rate
    return max(readable, key=lambda item: len(item[1]), default=None)


def read_catalog(db: Path) -> List[sqlite3.Row]:
    """Available tracks whose analysis belongs to the present file, one per recording."""
    # With MusicMatch closed there is no write-ahead log: 'immutable' then keeps SQLite from leaving its
    # own helper files beside the catalog. With it open, the log holds the latest changes and is read too.
    mode = "mode=ro" if Path(f"{db}-wal").exists() else "mode=ro&immutable=1"
    connection = sqlite3.connect(f"{db.resolve().as_uri()}?{mode}", uri=True, timeout=10.0)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(
            """
            SELECT MIN(t.id), t.file_path, t.bpm AS catalog_bpm, t.bpm_source, a.bpm, a.duration_seconds AS seconds,
                   a.integrated_lufs AS lufs, a.loudness_range_lu AS loudness_range, a.waveform_rms
            FROM tracks t JOIN track_analysis a ON a.track_id = t.id
            WHERE t.status = 'AVAILABLE' AND a.status = 'OK' AND a.integrated_lufs IS NOT NULL
              AND a.source_mtime IS t.file_mtime AND a.source_size IS t.file_size
              AND a.duration_seconds BETWEEN ? AND ?
            GROUP BY COALESCE(a.fingerprint_hash, t.id)
            ORDER BY t.id;
            """,
            (MIN_SECONDS, MAX_SECONDS),
        ).fetchall()
    finally:
        connection.close()


def _number(value: Optional[float], digits: int) -> str:
    return "" if value is None else f"{value:.{digits}f}"


def _rank(values: List[Optional[float]]) -> np.ndarray:
    column = np.array(values, dtype=np.float64)
    ranks = np.full(column.size, 0.5)  # unknown: in the middle
    known = ~np.isnan(column)
    if known.sum() > 1:
        ranks[known] = (rankdata(column[known]) - 1) / (known.sum() - 1)
    return ranks


def candidates(rows: List[sqlite3.Row]) -> List[Candidate]:
    """Every usable track with a provisional energy: the score without its two new measurements."""
    bpms: List[Optional[float]] = []
    for row in rows:  # a BPM tag wins over the measured tempo, as in the curator
        tagged = row["bpm_source"] == "tag" or (row["bpm_source"] is None and row["catalog_bpm"] != DEFAULT_BPM)
        bpms.append(row["catalog_bpm"] if tagged else row["bpm"])
    full = [fullness(row["waveform_rms"]) for row in rows]
    ranges = [row["loudness_range"] for row in rows]
    energy = (0.30 * _rank([row["lufs"] for row in rows]) + 0.15 * _rank(bpms)
              + 0.075 * _rank([None if r is None else -r for r in ranges]) + 0.075 * _rank(full))
    return [
        Candidate(row["file_path"], row["seconds"],
                  (_number(row["lufs"], 2), _number(ranges[i], 2), _number(bpms[i], 1), _number(full[i], 3)), float(energy[i]))
        for i, row in enumerate(rows)
    ]


def spread(tracks: List[Candidate], count: int) -> List[List[Candidate]]:
    """`count` groups from calm to energetic, in a shuffled order that is the same on every run. One
    track of each group is rated; the others stand in when its file is missing or it is skipped."""
    ranked = sorted(tracks, key=lambda t: t.energy)  # stable: ties stay in the order of the catalog
    shuffle = random.Random(2024)
    groups = [[ranked[i] for i in part] for part in np.array_split(np.arange(len(ranked)), min(count, len(ranked)))]
    for group in groups:
        shuffle.shuffle(group)
    shuffle.shuffle(groups)
    return groups


# ----------------------------------------------------------------------
# Audio
# ----------------------------------------------------------------------


class Unplayable(Exception):
    """The file cannot be decoded: another track takes its place."""


def find_ffmpeg(db: Path) -> Optional[str]:
    configured = os.environ.get("MUSICMATCH_FFMPEG_PATH")
    private = db.parent / "ffmpeg" / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")  # from the installer
    return configured or shutil.which("ffmpeg") or (str(private) if private.is_file() else None)


def decode(path: str, ffmpeg: Optional[str], start: float, seconds: float) -> Tuple[np.ndarray, int]:
    """(samples shaped (frames, 1 or 2), sample rate), decoded as MusicMatch does."""
    if ffmpeg is None:
        return _decode_with_miniaudio(path, start, seconds)
    command = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-i", f"file:{path}",
        "-t", f"{seconds:.3f}", "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-af", "aformat=sample_fmts=flt:channel_layouts=mono|stereo", "-ar", str(FFMPEG_RATE),
        "-c:a", "pcm_f32le", "-f", "wav", "-bitexact", "-",
    ]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unplayable(type(exc).__name__) from exc
    data = done.stdout.find(b"data", 12)
    if done.returncode != 0 or data < 0:
        raise Unplayable("FFmpeg could not decode it")
    channels = int.from_bytes(done.stdout[22:24], "little")
    if channels not in (1, 2) or data + 8 > len(done.stdout):  # always 1 or 2: aformat asks for mono|stereo
        raise Unplayable("FFmpeg output was not a readable WAV")
    samples = np.frombuffer(done.stdout, dtype="<f4", offset=data + 8, count=(len(done.stdout) - data - 8) // 4)
    return samples[: samples.size // channels * channels].reshape(-1, channels), FFMPEG_RATE


def _decode_with_miniaudio(path: str, start: float, seconds: float) -> Tuple[np.ndarray, int]:
    """Without FFmpeg: MP3, FLAC, Ogg Vorbis and WAV."""
    try:
        info = miniaudio.get_file_info(path)
        channels, rate, wanted = min(2, info.nchannels), info.sample_rate, int(seconds * info.sample_rate)
        stream = miniaudio.stream_file(path, output_format=miniaudio.SampleFormat.FLOAT32, nchannels=channels,
                                       sample_rate=rate, frames_to_read=rate, seek_frame=int(start * rate))
    except (miniaudio.MiniaudioError, OSError, ValueError) as exc:
        raise Unplayable(type(exc).__name__) from exc
    blocks: List[np.ndarray] = []
    try:
        while wanted > 0 and (block := next(stream, None)) is not None:
            blocks.append(np.array(block, dtype=np.float32).reshape(-1, channels)[:wanted])
            wanted -= blocks[-1].shape[0]
    except (miniaudio.MiniaudioError, OSError, ValueError) as exc:
        raise Unplayable(type(exc).__name__) from exc
    finally:
        stream.close()  # the stream holds the file open until it is closed
    if not blocks:
        raise Unplayable("no audio")
    return np.concatenate(blocks), rate


def measure(path: str, ffmpeg: Optional[str]) -> Tuple[float, float]:
    """(onset density, brightness) of a file."""
    samples, rate = decode(path, ffmpeg, 0.0, MEASURE_SECONDS)
    low = to_low_rate(samples.mean(axis=1), rate)
    density, bright = onset_density(low), brightness(low)
    if density is None or bright is None:
        raise Unplayable("silence")
    return density, bright


def excerpt(track: Candidate, ffmpeg: Optional[str]) -> Tuple[np.ndarray, int]:
    """The 20 seconds in the middle, at their own loudness, with soft edges."""
    samples, rate = decode(track.path, ffmpeg, max(0.0, (track.seconds - PLAY_SECONDS) / 2), PLAY_SECONDS)
    if samples.shape[0] < rate:
        raise Unplayable("too short")
    samples = np.clip(samples, -1.0, 1.0)
    fade = np.linspace(0.0, 1.0, int(FADE_SECONDS * rate), dtype=np.float32)[:, None]
    samples[: fade.size] *= fade
    samples[-fade.size:] *= fade[::-1]
    return samples, rate


def _feed(samples: np.ndarray) -> Iterator[bytes]:
    """Gives the audio device what it asks for, then silence until it is closed."""
    position = 0
    wanted = yield b""
    while True:
        block = samples[position:position + wanted]
        position += wanted
        silence = np.zeros((wanted - block.shape[0], samples.shape[1]), dtype=np.float32)
        wanted = yield np.concatenate([block, silence]).tobytes()


class Playing:
    """Plays samples in the background while the rating is typed: with Playing(...): input(...)"""

    def __init__(self, samples: np.ndarray, rate: int) -> None:
        backend = (os.environ.get("MUSICMATCH_AUDIO_BACKEND") or "").strip().upper()  # as in MusicMatch
        self._device = miniaudio.PlaybackDevice(
            output_format=miniaudio.SampleFormat.FLOAT32, nchannels=samples.shape[1], sample_rate=rate,
            backends=[miniaudio.Backend[backend]] if backend else None, app_name="MusicMatch",
        )
        self._feed = _feed(samples)
        next(self._feed)

    def __enter__(self) -> "Playing":
        self._device.start(self._feed)
        return self

    def __exit__(self, *_exc) -> None:
        self._device.close()


# ----------------------------------------------------------------------
# The CSV
# ----------------------------------------------------------------------


def load(path: Path) -> List[List[str]]:
    """The rows of an unfinished file. Raises ValueError when the file is something else."""
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.reader(handle) if row]
    if not rows or rows[0] != COLUMNS or any(len(row) != len(COLUMNS) for row in rows):
        raise ValueError(f"{path} exists and was not written by this script: choose another name.")
    return rows[1:]


def save(path: Path, rows: List[List[str]]) -> None:
    """Writes the whole file beside the old one and swaps them, so a crash never loses ratings."""
    partial = path.with_name(path.name + ".part")
    while True:
        try:
            with partial.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(COLUMNS)
                writer.writerows(sorted(rows, key=lambda row: [float(cell or 0) for cell in row]))
            os.replace(partial, path)
            return
        except OSError as exc:
            input(f"  Could not save {path} ({exc.strerror}). If it is open in another program, close it and press Enter. ")


# ----------------------------------------------------------------------
# The session
# ----------------------------------------------------------------------


def ask(track: Candidate, ffmpeg: Optional[str], label: str) -> str:
    """Plays the excerpt until it is answered: '1' to '5', 's' (skip), 'b' (back) or 'q' (quit)."""
    samples, rate = excerpt(track, ffmpeg)
    while True:
        with Playing(samples, rate):
            answer = input(f"  {label}  energy 1-5: ").strip().lower()
            while answer and answer not in ("1", "2", "3", "4", "5", "s", "b", "q"):
                answer = input("  1 = very calm ... 5 = very energetic, Enter = again, s = skip, b = back, q = quit: ").strip().lower()
        if answer:
            return answer


def in_background(function, *args) -> Future:
    """Runs `function` in a thread of its own. A result nobody waits for any more (the track was skipped,
    or the session ended) holds nothing up: the next measurement does not queue behind it, and quitting
    does not wait for it to finish."""
    future: Future = Future()

    def run() -> None:
        future.set_running_or_notify_cancel()
        try:
            future.set_result(function(*args))
        except BaseException as exc:  # handed to whoever calls result()
            future.set_exception(exc)

    threading.Thread(target=run, daemon=True).start()
    return future


def rate_tracks(groups: List[List[Candidate]], rows: List[List[str]], output: Path, ffmpeg: Optional[str]) -> int:
    """Asks for one rating per group; returns how many files could not be used."""
    done = {tuple(row[i] for i in CATALOG_COLUMNS) for row in rows}
    waiting = [group for group in groups if not any(track.known in done for track in group)]
    total, unusable, position = len(rows) + len(waiting), 0, 0
    history: List[Tuple[int, List[str]]] = []  # (position, row) of this session, to go back
    turn: Dict[int, int] = {}  # the track of each group that is up; the earlier ones were skipped or unusable
    while position < len(waiting):
        group, at = waiting[position], turn.get(position, 0)
        if at >= len(group):
            position += 1
            continue
        track = group[at]
        turn[position] = at + 1
        if not os.path.isfile(track.path):
            unusable += 1
            continue
        measuring = in_background(measure, track.path, ffmpeg)  # while you listen
        try:
            answer = ask(track, ffmpeg, f"{len(rows) + 1:>2}/{total}")
            if answer == "q":
                break
            if answer == "b":
                turn[position] = at
                if history:
                    position, row = history.pop()
                    rows.remove(row)
                    save(output, rows)
                    turn[position] -= 1
                else:
                    print("  There is nothing to go back to in this session.")
                continue
            if answer == "s":
                continue
            density, bright = measuring.result()
        except Unplayable:
            print("  That file could not be read: here is another one.")
            unusable += 1
            continue
        lufs, loudness_range, bpm, full = track.known
        row = [lufs, loudness_range, bpm, _number(density, 2), _number(bright, 1), full, answer]
        rows.append(row)
        save(output, rows)
        history.append((position, row))
        position += 1
    return unusable


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", nargs="?", type=Path, default=Path("energy-ratings.csv"), help="the CSV to write")
    parser.add_argument("--db", type=Path, help="the catalog ('musicmatch --paths' shows it); found by itself otherwise")
    parser.add_argument("--count", type=int, default=40, help="how many tracks to rate (default: 40)")
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--count must be at least 1")

    try:
        rows = load(args.output)
        found = (args.db, read_catalog(args.db)) if args.db else choose_catalog()
    except ValueError as exc:
        print(exc)
        return 1
    except sqlite3.Error as exc:
        print(f"Could not read the catalog: {exc}. Point to the right one with --db ('musicmatch --paths' shows it).")
        return 1
    if found is None:
        print("No MusicMatch catalog found. Point to it with --db ('musicmatch --paths' shows it).")
        return 1
    db, catalog = found
    print(f"Catalog: {db} ({len(catalog)} analysed tracks of 1 to 15 minutes)")
    if len(catalog) < args.count:
        print(f"That is fewer than the {args.count} to rate. Run /scan and /analyze in MusicMatch first, or use --db.")
        return 1

    print("20 seconds from the middle of each track. Answer whenever you are ready, even before it ends:")
    print("  1 = very calm ... 5 = very energetic, Enter = hear it again, s = skip, b = back to the last one, q = quit\n")
    try:
        unusable = rate_tracks(spread(candidates(catalog), args.count), rows, args.output, find_ffmpeg(db))
    except (KeyboardInterrupt, EOFError):
        unusable = 0
        print()
    except (miniaudio.MiniaudioError, KeyError) as exc:
        print(f"No sound output is available ({exc}). Check your speakers, or MUSICMATCH_AUDIO_BACKEND.")
        return 1
    if unusable:
        print(f"\n{unusable} file(s) could not be used (missing, unreadable or silent).")
    if not rows:
        print("\nNothing was rated.")
        return 1
    missing = args.count - len(rows)
    state = "All done." if missing <= 0 else f"{missing} to go: run the same command again to continue."
    print(f"\n{len(rows)} ratings saved in {args.output.resolve()}. {state}\nThis is everything in the file:\n")
    print(args.output.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
