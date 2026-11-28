"""Journeys, routes and route traversals."""
from __future__ import annotations

import json
import uuid

from ..core.models import Journey, Route
from .database import Database, from_iso, to_iso, utcnow


def _row_to_route(r) -> Route:
    return Route(
        id=r["id"],
        name=r["name"],
        origin=(r["origin_lat"], r["origin_lon"]),
        destination=(r["dest_lat"], r["dest_lon"]),
        ordered_edge_ids=json.loads(r["ordered_edge_ids"]),
        traversal_count=r["traversal_count"],
        last_travelled_at=from_iso(r["last_travelled_at"]),
        created_at=from_iso(r["created_at"]),
        length_m=r["length_m"],
        group_key=r["group_key"],
    )


class RouteRepository:
    def __init__(self, db: Database):
        self.db = db

    # -------------------------------------------------------------- journeys
    def replace_ride_journeys(self, ride_id: str, journeys: list[Journey]) -> list[tuple[str, Journey]]:
        """Replace a ride's journeys (and their route traversals). Returns (id, journey)."""
        stored = []
        with self.db.transaction() as c:
            c.execute("DELETE FROM route_traversals WHERE ride_id = ?", (ride_id,))
            c.execute("DELETE FROM journeys WHERE ride_id = ?", (ride_id,))
            for j in journeys:
                jid = f"{ride_id}:{j.index}"
                c.execute(
                    """INSERT INTO journeys (id, ride_id, idx, started_at, ended_at, edge_ids,
                       origin_lat, origin_lon, dest_lat, dest_lon, length_m)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (jid, ride_id, j.index, to_iso(j.started_at), to_iso(j.ended_at), json.dumps(j.edge_ids),
                     j.origin[0], j.origin[1], j.destination[0], j.destination[1], j.length_m),
                )
                stored.append((jid, j))
        return stored

    def unassigned_journeys(self, exclude_ride: str | None = None) -> list[tuple[str, Journey]]:
        with self.db.connect() as c:
            rows = c.execute(
                "SELECT * FROM journeys WHERE route_id IS NULL AND ride_id != ? ORDER BY started_at",
                (exclude_ride or "",)).fetchall()
        return [(r["id"], self._row_to_journey(r)) for r in rows]

    @staticmethod
    def _row_to_journey(r) -> Journey:
        return Journey(
            ride_id=r["ride_id"], index=r["idx"], started_at=from_iso(r["started_at"]),
            ended_at=from_iso(r["ended_at"]), edge_ids=json.loads(r["edge_ids"]),
            origin=(r["origin_lat"], r["origin_lon"]), destination=(r["dest_lat"], r["dest_lon"]),
            length_m=r["length_m"],
        )

    def journeys_for_ride(self, ride_id: str) -> list[dict]:
        with self.db.connect() as c:
            rows = c.execute(
                "SELECT id, idx, started_at, ended_at, length_m, route_id FROM journeys WHERE ride_id = ? ORDER BY idx",
                (ride_id,)).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- routes
    def create_route(self, edge_ids, origin, destination, length_m, group_key=None, name=None) -> str:
        rid = uuid.uuid4().hex[:12]
        with self.db.transaction() as c:
            c.execute(
                """INSERT INTO routes (id, name, origin_lat, origin_lon, dest_lat, dest_lon, ordered_edge_ids,
                   traversal_count, created_at, length_m, group_key) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)""",
                (rid, name, origin[0], origin[1], destination[0], destination[1], json.dumps(edge_ids),
                 to_iso(utcnow()), length_m, group_key or rid),
            )
        return rid

    def list_routes(self) -> list[Route]:
        with self.db.connect() as c:
            rows = c.execute("SELECT * FROM routes ORDER BY traversal_count DESC, last_travelled_at DESC").fetchall()
        return [_row_to_route(r) for r in rows]

    def get_route(self, route_id: str) -> Route | None:
        with self.db.connect() as c:
            r = c.execute("SELECT * FROM routes WHERE id = ?", (route_id,)).fetchone()
        return _row_to_route(r) if r else None

    def rename(self, route_id: str, name: str | None) -> None:
        with self.db.transaction() as c:
            c.execute("UPDATE routes SET name = ? WHERE id = ?", (name, route_id))

    def delete_route(self, route_id: str) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM routes WHERE id = ?", (route_id,))

    def add_traversal(self, route_id, ride_id, journey_id, journey: Journey, status: str, coverage: float) -> None:
        with self.db.transaction() as c:
            c.execute(
                """INSERT INTO route_traversals (route_id, ride_id, journey_id, started_at, ended_at,
                   completion_status, coverage) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (route_id, ride_id, journey_id, to_iso(journey.started_at), to_iso(journey.ended_at),
                 status, round(coverage, 4)),
            )
            c.execute("UPDATE journeys SET route_id = ? WHERE id = ?", (route_id, journey_id))

    def refresh_route_stats(self, route_ids=None) -> None:
        """traversal_count / last_travelled_at are derived from completed traversals."""
        with self.db.transaction() as c:
            ids = route_ids if route_ids is not None else [r[0] for r in c.execute("SELECT id FROM routes")]
            for rid in ids:
                r = c.execute(
                    """SELECT COUNT(*), MAX(ended_at) FROM route_traversals
                       WHERE route_id = ? AND completion_status = 'complete'""", (rid,)).fetchone()
                c.execute("UPDATE routes SET traversal_count = ?, last_travelled_at = ? WHERE id = ?",
                          (r[0], r[1], rid))

    def route_traversals(self, route_id: str) -> list[dict]:
        with self.db.connect() as c:
            rows = c.execute(
                """SELECT ride_id, journey_id, started_at, ended_at, completion_status, coverage
                   FROM route_traversals WHERE route_id = ? ORDER BY started_at DESC""", (route_id,)).fetchall()
        return [dict(r) for r in rows]

    def routes_for_ride(self, ride_id: str) -> set[str]:
        with self.db.connect() as c:
            return {r[0] for r in c.execute("SELECT DISTINCT route_id FROM route_traversals WHERE ride_id = ?", (ride_id,))}

    def clear_all(self) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM route_traversals")
            c.execute("UPDATE journeys SET route_id = NULL")
            c.execute("DELETE FROM routes")
