from __future__ import annotations

import json

from ..core.models import GPSObservation, MatchResult
from .database import Database, from_iso, to_iso, utcnow


def _row_to_obs(r) -> GPSObservation:
    return GPSObservation(
        id=r["id"],
        ride_id=r["ride_id"],
        latitude=r["latitude"],
        longitude=r["longitude"],
        recorded_at=from_iso(r["recorded_at"]),
        received_at=from_iso(r["received_at"]),
        accuracy=r["accuracy"],
        speed=r["speed"],
        heading=r["heading"],
        altitude=r["altitude"],
        device_metadata=json.loads(r["device_metadata"]) if r["device_metadata"] else None,
    )


class GPSRepository:
    def __init__(self, db: Database):
        self.db = db

    def add_many(self, observations: list[GPSObservation]) -> list[GPSObservation]:
        """Insert observations idempotently. Returns only the newly stored ones."""
        received = utcnow()
        inserted: list[GPSObservation] = []
        with self.db.transaction() as c:
            for o in observations:
                o.received_at = o.received_at or received
                cur = c.execute(
                    """INSERT OR IGNORE INTO gps_observations
                       (id, ride_id, latitude, longitude, recorded_at, received_at,
                        accuracy, speed, heading, altitude, device_metadata)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (o.id, o.ride_id, o.latitude, o.longitude, to_iso(o.recorded_at), to_iso(o.received_at),
                     o.accuracy, o.speed, o.heading, o.altitude,
                     json.dumps(o.device_metadata) if o.device_metadata else None),
                )
                if cur.rowcount:
                    inserted.append(o)
        return inserted

    def existing_ids(self, ids: list[str]) -> dict[str, str]:
        """Map of already-stored observation id -> ride_id."""
        out: dict[str, str] = {}
        with self.db.connect() as c:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = f"SELECT id, ride_id FROM gps_observations WHERE id IN ({','.join('?' * len(chunk))})"
                out.update({r[0]: r[1] for r in c.execute(q, chunk)})
        return out

    def for_ride(self, ride_id: str, since=None) -> list[GPSObservation]:
        q = "SELECT * FROM gps_observations WHERE ride_id = ?"
        args: list = [ride_id]
        if since is not None:
            q += " AND recorded_at > ?"
            args.append(to_iso(since))
        q += " ORDER BY recorded_at, id"
        with self.db.connect() as c:
            return [_row_to_obs(r) for r in c.execute(q, args).fetchall()]

    def latest(self) -> GPSObservation | None:
        """The most recently recorded observation across all rides, or None."""
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM gps_observations ORDER BY recorded_at DESC, id DESC LIMIT 1").fetchone()
        return _row_to_obs(r) if r else None

    def count(self, ride_id: str | None = None) -> int:
        with self.db.connect() as c:
            if ride_id:
                return c.execute("SELECT COUNT(*) FROM gps_observations WHERE ride_id = ?", (ride_id,)).fetchone()[0]
            return c.execute("SELECT COUNT(*) FROM gps_observations").fetchone()[0]

    def replace_matches(self, ride_id: str, matches: list[MatchResult], matcher_version: str) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM observation_matches WHERE ride_id = ?", (ride_id,))
            c.executemany(
                """INSERT INTO observation_matches
                   (observation_id, ride_id, edge_id, distance_m, fraction, reason, matcher_version)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [(m.observation_id, ride_id, m.edge_id, m.distance_m, m.fraction, m.reason, matcher_version)
                 for m in matches],
            )

    def matches_for_ride(self, ride_id: str) -> dict[str, MatchResult]:
        with self.db.connect() as c:
            rows = c.execute("SELECT * FROM observation_matches WHERE ride_id = ?", (ride_id,)).fetchall()
        return {r["observation_id"]: MatchResult(r["observation_id"], r["edge_id"], r["distance_m"],
                                                  r["fraction"], r["reason"]) for r in rows}
