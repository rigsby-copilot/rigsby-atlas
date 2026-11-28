from __future__ import annotations

from ..core.models import Ride, RideStatus
from .database import Database, from_iso, to_iso, utcnow


def _row_to_ride(r) -> Ride:
    return Ride(
        id=r["id"],
        status=RideStatus(r["status"]),
        started_at=from_iso(r["started_at"]),
        created_at=from_iso(r["created_at"]),
        ended_at=from_iso(r["ended_at"]),
        distance=r["distance"],
        duration=r["duration"],
        source=r["source"],
        source_ref=r["source_ref"],
        name=r["name"],
        processed_at=from_iso(r["processed_at"]),
    )


class RideRepository:
    def __init__(self, db: Database):
        self.db = db

    def create(self, ride: Ride) -> Ride:
        with self.db.transaction() as c:
            c.execute(
                """INSERT INTO rides (id, name, status, started_at, ended_at, created_at, source, source_ref)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (ride.id, ride.name, ride.status.value, to_iso(ride.started_at), to_iso(ride.ended_at),
                 to_iso(ride.created_at), ride.source, ride.source_ref),
            )
        return ride

    def get(self, ride_id: str) -> Ride | None:
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM rides WHERE id = ?", (ride_id,)).fetchone()
        return _row_to_ride(r) if r else None

    def by_source_ref(self, source_ref: str) -> Ride | None:
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM rides WHERE source_ref = ?", (source_ref,)).fetchone()
        return _row_to_ride(r) if r else None

    def list(self, status: str | None = None, limit: int = 100) -> list[Ride]:
        q, args = "SELECT * FROM rides", []
        if status:
            q += " WHERE status = ?"
            args.append(status)
        q += " ORDER BY started_at DESC LIMIT ?"
        args.append(limit)
        with self.db.connect() as c:
            return [_row_to_ride(r) for r in c.execute(q, args).fetchall()]

    def set_status(self, ride_id: str, status: RideStatus, ended_at=None) -> None:
        with self.db.transaction() as c:
            if ended_at is not None:
                c.execute("UPDATE rides SET status = ?, ended_at = ? WHERE id = ?",
                          (status.value, to_iso(ended_at), ride_id))
            else:
                c.execute("UPDATE rides SET status = ? WHERE id = ?", (status.value, ride_id))

    def set_processed(self, ride_id, distance, duration, matcher_version, started_at=None, ended_at=None):
        with self.db.transaction() as c:
            c.execute(
                """UPDATE rides SET distance = ?, duration = ?, processed_at = ?, matcher_version = ?,
                   started_at = COALESCE(?, started_at), ended_at = COALESCE(?, ended_at) WHERE id = ?""",
                (distance, duration, to_iso(utcnow()), matcher_version,
                 to_iso(started_at), to_iso(ended_at), ride_id),
            )

    def rename(self, ride_id: str, name: str | None) -> None:
        with self.db.transaction() as c:
            c.execute("UPDATE rides SET name = ? WHERE id = ?", (name, ride_id))

    def delete(self, ride_id: str) -> list[str]:
        """Delete a ride and everything derived from it. Returns affected edge ids."""
        with self.db.transaction() as c:
            edges = [r[0] for r in c.execute(
                "SELECT DISTINCT edge_id FROM edge_traversals WHERE ride_id = ?", (ride_id,))]
            c.execute("DELETE FROM rides WHERE id = ?", (ride_id,))
        return edges
