"""SQLite database: schema and connection handling.

Design rules:
* Raw GPS observations are never modified by processing. Everything derived
  (matches, traversals, familiarity, journeys, route traversals) can be
  deleted and rebuilt from them.
* Observation ids are client-generated UUIDs, so duplicate uploads are
  harmless (INSERT OR IGNORE).
* Deleting a ride cascades to all of its derived data.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS rides (
    id TEXT PRIMARY KEY,
    name TEXT,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    distance REAL,
    duration REAL,
    created_at TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'live',
    source_ref TEXT UNIQUE,
    processed_at TEXT,
    matcher_version TEXT
);

CREATE TABLE IF NOT EXISTS gps_observations (
    id TEXT PRIMARY KEY,
    ride_id TEXT NOT NULL REFERENCES rides(id) ON DELETE CASCADE,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    recorded_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    accuracy REAL,
    speed REAL,
    heading REAL,
    altitude REAL,
    device_metadata TEXT
);
CREATE INDEX IF NOT EXISTS idx_obs_ride_time ON gps_observations(ride_id, recorded_at);
CREATE INDEX IF NOT EXISTS idx_obs_time ON gps_observations(recorded_at);

CREATE TABLE IF NOT EXISTS observation_matches (
    observation_id TEXT PRIMARY KEY REFERENCES gps_observations(id) ON DELETE CASCADE,
    ride_id TEXT NOT NULL REFERENCES rides(id) ON DELETE CASCADE,
    edge_id TEXT,
    distance_m REAL,
    fraction REAL,
    reason TEXT,
    matcher_version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_matches_ride ON observation_matches(ride_id);

CREATE TABLE IF NOT EXISTS road_edges (
    edge_id TEXT PRIMARY KEY,
    source_node INTEGER NOT NULL,
    target_node INTEGER NOT NULL,
    key INTEGER NOT NULL,
    geometry TEXT NOT NULL,
    length REAL NOT NULL,
    road_type TEXT,
    name TEXT,
    surface TEXT,
    width REAL,
    max_speed REAL,
    access TEXT,
    oneway INTEGER,
    lanes INTEGER,
    metadata TEXT
);

CREATE TABLE IF NOT EXISTS edge_traversals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ride_id TEXT NOT NULL REFERENCES rides(id) ON DELETE CASCADE,
    edge_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    entered_at TEXT NOT NULL,
    exited_at TEXT NOT NULL,
    observation_count INTEGER NOT NULL,
    inferred INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_trav_edge ON edge_traversals(edge_id);
CREATE INDEX IF NOT EXISTS idx_trav_ride ON edge_traversals(ride_id, seq);

CREATE TABLE IF NOT EXISTS road_familiarity (
    edge_id TEXT PRIMARY KEY,
    traversal_count INTEGER NOT NULL,
    recent_traversal_count INTEGER NOT NULL,
    last_travelled_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS journeys (
    id TEXT PRIMARY KEY,
    ride_id TEXT NOT NULL REFERENCES rides(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    edge_ids TEXT NOT NULL,
    origin_lat REAL, origin_lon REAL,
    dest_lat REAL, dest_lon REAL,
    length_m REAL NOT NULL,
    route_id TEXT REFERENCES routes(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_journeys_route ON journeys(route_id);

CREATE TABLE IF NOT EXISTS routes (
    id TEXT PRIMARY KEY,
    name TEXT,
    origin_lat REAL, origin_lon REAL,
    dest_lat REAL, dest_lon REAL,
    ordered_edge_ids TEXT NOT NULL,
    traversal_count INTEGER NOT NULL DEFAULT 0,
    last_travelled_at TEXT,
    created_at TEXT NOT NULL,
    length_m REAL NOT NULL DEFAULT 0,
    group_key TEXT
);

CREATE TABLE IF NOT EXISTS route_traversals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id TEXT NOT NULL REFERENCES routes(id) ON DELETE CASCADE,
    ride_id TEXT NOT NULL REFERENCES rides(id) ON DELETE CASCADE,
    journey_id TEXT REFERENCES journeys(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    completion_status TEXT NOT NULL,
    coverage REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rtrav_route ON route_traversals(route_id);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")


def from_iso(value: str | None) -> datetime | None:
    if value is None:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # One writer at a time; SQLite serialises anyway, this avoids
        # "database is locked" between the API thread pool and background work.
        self.write_lock = threading.RLock()
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def transaction(self):
        with self.write_lock, self.connect() as conn:
            yield conn
