"""Mood Curator persistence (ADR 0024): the facts it reads and the little it keeps.

Only used from the REPL thread, on the catalog repository's own connection (see playlist_repo).
"""

import json
import sqlite3
from typing import Dict, List, Optional, Tuple

from musicmatch.domain.analysis import ANALYSIS_VERSION
from musicmatch.domain.curation import (
    CuratedPick,
    CuratedSet,
    CurationRequest,
    MoodDefinition,
    PlayedOnce,
    TrackFeatures,
)
from musicmatch.domain.tempo import catalog_tempo_is_tag
from musicmatch.domain.text import fold_text
from musicmatch.storage.sqlite_repo import ANALYSIS_IS_CURRENT, row_to_track

# Older plays weigh less than 1% in the curator's memory (half-life of 90 days) and are not read.
_HISTORY_DAYS = 630


class SQLiteCurationRepository:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    # -- what the curator knows ------------------------------------------------
    def load_features(self) -> List[TrackFeatures]:
        """Every available track with a current, successful analysis (no blobs: 10,000 rows are quick)."""
        rows = self.conn.execute(
            f"""
            SELECT t.id, t.title, t.artist, t.bpm AS catalog_bpm, t.bpm_source,
                   a.duration_seconds, a.bpm, a.bpm_confidence, a.camelot_key, a.integrated_lufs, a.loudness_range_lu,
                   a.onset_density, a.brightness_hz, a.curve_fullness, a.start_lufs, a.end_lufs, a.fingerprint_hash
            FROM tracks t JOIN track_analysis a ON a.track_id = t.id
            WHERE t.status = 'AVAILABLE' AND a.status = 'OK' AND a.duration_seconds > 0 AND ({ANALYSIS_IS_CURRENT});
            """,
            {"version": ANALYSIS_VERSION},
        ).fetchall()
        features = []
        for row in rows:
            tagged = catalog_tempo_is_tag(row["catalog_bpm"], row["bpm_source"])
            features.append(TrackFeatures(
                track_id=row["id"], title=row["title"], artist=row["artist"], seconds=row["duration_seconds"],
                bpm=row["catalog_bpm"] if tagged else row["bpm"], bpm_is_tag=tagged,
                bpm_confidence=row["bpm_confidence"] or 0.0, camelot=row["camelot_key"], lufs=row["integrated_lufs"],
                loudness_range=row["loudness_range_lu"], density=row["onset_density"], brightness=row["brightness_hz"],
                fullness=row["curve_fullness"], start_lufs=row["start_lufs"], end_lufs=row["end_lufs"],
                fingerprint_hash=row["fingerprint_hash"],
            ))
        return features

    def load_plays(self) -> Dict[str, Tuple[PlayedOnce, ...]]:
        """Play history by track. Ages are whole days, so a request repeated on the same day, with
        nothing played in between, gives the same set."""
        rows = self.conn.execute(
            """
            SELECT track_id, julianday(date('now')) - julianday(date(played_at)) AS days, listened_seconds, outcome
            FROM play_history
            WHERE track_id IS NOT NULL AND played_at >= datetime('now', ?);
            """,
            (f"-{_HISTORY_DAYS} days",),
        ).fetchall()
        plays: Dict[str, List[PlayedOnce]] = {}
        for row in rows:
            plays.setdefault(row["track_id"], []).append(PlayedOnce(row["days"], row["listened_seconds"], row["outcome"]))
        return {track_id: tuple(of_track) for track_id, of_track in plays.items()}

    def load_fingerprints(self, track_ids: List[str], algorithm: str) -> Dict[str, bytes]:
        marks = ",".join("?" * len(track_ids))
        rows = self.conn.execute(
            f"SELECT track_id, fingerprint FROM track_analysis WHERE track_id IN ({marks}) AND fingerprint_algorithm = ?;",
            (*track_ids, algorithm),
        ).fetchall()
        return {row["track_id"]: row["fingerprint"] for row in rows if row["fingerprint"]}

    # -- the user's words --------------------------------------------------------
    def list_definitions(self) -> List[MoodDefinition]:
        rows = self.conn.execute("SELECT word, constraints, updated_at FROM mood_definitions ORDER BY word_key;").fetchall()
        return [MoodDefinition(**dict(row)) for row in rows]

    def save_definition(self, word: str, constraints: str) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO mood_definitions (word_key, word, constraints) VALUES (?, ?, ?)
                ON CONFLICT(word_key) DO UPDATE SET
                    word = excluded.word, constraints = excluded.constraints, updated_at = datetime('now');
                """,
                (fold_text(word), word, constraints),
            )

    def delete_definition(self, word: str) -> bool:
        with self.conn:
            return self.conn.execute("DELETE FROM mood_definitions WHERE word_key = ?;", (fold_text(word),)).rowcount > 0

    # -- the last set --------------------------------------------------------------
    def save_last_set(self, request: CurationRequest, picks: List[CuratedPick]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM curated_picks;")
            self.conn.execute(
                "INSERT OR REPLACE INTO curated_set (id, request) VALUES (1, ?);", (request.model_dump_json(),)
            )
            self.conn.executemany(
                "INSERT INTO curated_picks (position, track_id, facts) VALUES (?, ?, ?);",
                [(n, pick.track.id, pick.model_dump_json(exclude={"track"})) for n, pick in enumerate(picks, start=1)],
            )

    def load_last_set(self) -> Optional[CuratedSet]:
        head = self.conn.execute("SELECT request, created_at FROM curated_set WHERE id = 1;").fetchone()
        if head is None:
            return None
        rows = self.conn.execute(
            "SELECT p.facts, t.* FROM curated_picks p JOIN tracks t ON t.id = p.track_id ORDER BY p.position;"
        ).fetchall()
        return CuratedSet(
            request=CurationRequest.model_validate_json(head["request"]),
            picks=[CuratedPick.model_validate({**json.loads(row["facts"]), "track": row_to_track(row)}) for row in rows],
            created_at=head["created_at"],
        )
