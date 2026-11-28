import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .config import DB_PATH


def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize(db_path: Path = DB_PATH) -> None:
    with connect(db_path) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS imported_tracks (
            sha256 TEXT PRIMARY KEY,
            filename TEXT NOT NULL,
            imported_at TEXT NOT NULL,
            matched_points INTEGER NOT NULL,
            ignored_points INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS edge_familiarity (
            u INTEGER NOT NULL,
            v INTEGER NOT NULL,
            key INTEGER NOT NULL,
            traversal_count INTEGER NOT NULL DEFAULT 0,
            first_traversed_at TEXT,
            last_traversed_at TEXT,
            PRIMARY KEY (u, v, key)
        );
        """)


def already_imported(sha256: str, db_path: Path = DB_PATH) -> bool:
    with connect(db_path) as db:
        return db.execute(
            "SELECT 1 FROM imported_tracks WHERE sha256 = ?", (sha256,)
        ).fetchone() is not None


def record_track(
    sha256: str,
    filename: str,
    edge_counts: dict[tuple[int, int, int], int],
    matched_points: int,
    ignored_points: int,
    db_path: Path = DB_PATH,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with connect(db_path) as db:
        # A track is recorded atomically: either all its edge counts and its
        # import marker are committed, or none are.
        for (u, v, key), count in edge_counts.items():
            db.execute("""
                INSERT INTO edge_familiarity
                    (u, v, key, traversal_count, first_traversed_at, last_traversed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(u, v, key) DO UPDATE SET
                    traversal_count = traversal_count + excluded.traversal_count,
                    last_traversed_at = excluded.last_traversed_at
            """, (u, v, key, count, now, now))

        db.execute("""
            INSERT INTO imported_tracks
                (sha256, filename, imported_at, matched_points, ignored_points)
            VALUES (?, ?, ?, ?, ?)
        """, (sha256, filename, now, matched_points, ignored_points))


def get_edge_counts(db_path: Path = DB_PATH) -> dict[tuple[int, int, int], int]:
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT u, v, key, traversal_count FROM edge_familiarity"
        ).fetchall()
    return {(row["u"], row["v"], row["key"]): row["traversal_count"] for row in rows}


def get_stats(db_path: Path = DB_PATH) -> dict[str, int]:
    with connect(db_path) as db:
        tracks = db.execute("SELECT COUNT(*) FROM imported_tracks").fetchone()[0]
        edges = db.execute("SELECT COUNT(*) FROM edge_familiarity").fetchone()[0]
        traversals = db.execute(
            "SELECT COALESCE(SUM(traversal_count), 0) FROM edge_familiarity"
        ).fetchone()[0]
        familiar = db.execute(
            "SELECT COUNT(*) FROM edge_familiarity WHERE traversal_count >= 10"
        ).fetchone()[0]
    return {
        "tracks_imported": tracks,
        "roads_traversed": edges,
        "total_edge_traversals": traversals,
        "well_known_edges": familiar,
    }
