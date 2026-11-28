"""Road edges, edge traversals and the materialised road familiarity table."""
from __future__ import annotations

import json
from datetime import timedelta

from ..core.familiarity import level_for
from ..core.models import EdgeTraversal, FamiliaritySummary, RoadEdge
from .database import Database, from_iso, to_iso, utcnow


class RoadRepository:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------------------------------------------- edges
    def edge_count(self) -> int:
        with self.db.connect() as c:
            return c.execute("SELECT COUNT(*) FROM road_edges").fetchone()[0]

    def sync_edges(self, edges: list[RoadEdge]) -> int:
        """Store the road network's edges (replacing any previous copy)."""
        with self.db.transaction() as c:
            c.execute("DELETE FROM road_edges")
            c.executemany(
                """INSERT INTO road_edges (edge_id, source_node, target_node, key, geometry, length,
                   road_type, name, surface, width, max_speed, access, oneway, lanes, metadata)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(e.edge_id, e.source_node, e.target_node, e.key, json.dumps(e.geometry), e.length,
                  e.road_type, e.name, e.surface, e.width, e.max_speed, e.access,
                  None if e.oneway is None else int(e.oneway), e.lanes,
                  json.dumps({"osm_id": e.osm_id}) if e.osm_id else None)
                 for e in edges],
            )
        return len(edges)

    # ----------------------------------------------------------- traversals
    def replace_ride_traversals(self, ride_id: str, traversals: list[EdgeTraversal]) -> set[str]:
        """Swap a ride's traversals atomically. Returns every edge id affected."""
        with self.db.transaction() as c:
            old = {r[0] for r in c.execute(
                "SELECT DISTINCT edge_id FROM edge_traversals WHERE ride_id = ?", (ride_id,))}
            c.execute("DELETE FROM edge_traversals WHERE ride_id = ?", (ride_id,))
            c.executemany(
                """INSERT INTO edge_traversals
                   (ride_id, edge_id, seq, entered_at, exited_at, observation_count, inferred)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                [(ride_id, t.edge_id, i, to_iso(t.entered_at), to_iso(t.exited_at),
                  t.observation_count, int(t.inferred)) for i, t in enumerate(traversals)],
            )
        return old | {t.edge_id for t in traversals}

    def ride_traversals(self, ride_id: str) -> list[EdgeTraversal]:
        with self.db.connect() as c:
            rows = c.execute(
                "SELECT * FROM edge_traversals WHERE ride_id = ? ORDER BY seq", (ride_id,)).fetchall()
        return [EdgeTraversal(r["edge_id"], from_iso(r["entered_at"]), from_iso(r["exited_at"]),
                              r["observation_count"], bool(r["inferred"])) for r in rows]

    def edge_history(self, edge_id: str, limit: int = 50) -> list[dict]:
        with self.db.connect() as c:
            rows = c.execute(
                """SELECT ride_id, entered_at, exited_at, inferred FROM edge_traversals
                   WHERE edge_id = ? ORDER BY entered_at DESC LIMIT ?""", (edge_id, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------- familiarity
    def refresh_familiarity(self, edge_ids=None, recent_days: int = 90) -> None:
        """Recompute road_familiarity from edge_traversals (all edges, or a subset)."""
        cutoff = to_iso(utcnow() - timedelta(days=recent_days))
        now = to_iso(utcnow())
        with self.db.transaction() as c:
            if edge_ids is None:
                c.execute("DELETE FROM road_familiarity")
                where, args = "", []
                targets = None
            else:
                targets = list(edge_ids)
                if not targets:
                    return
                for i in range(0, len(targets), 500):
                    chunk = targets[i:i + 500]
                    c.execute(f"DELETE FROM road_familiarity WHERE edge_id IN ({','.join('?' * len(chunk))})", chunk)
            chunks = [None] if targets is None else [targets[i:i + 500] for i in range(0, len(targets), 500)]
            for chunk in chunks:
                where = "" if chunk is None else f"WHERE edge_id IN ({','.join('?' * len(chunk))})"
                args = [] if chunk is None else chunk
                c.execute(
                    f"""INSERT INTO road_familiarity
                        (edge_id, traversal_count, recent_traversal_count, last_travelled_at, updated_at)
                        SELECT edge_id, COUNT(*), SUM(CASE WHEN entered_at >= ? THEN 1 ELSE 0 END),
                               MAX(exited_at), ?
                        FROM edge_traversals {where} GROUP BY edge_id""",
                    [cutoff, now, *args],
                )

    def counts(self) -> dict[str, int]:
        with self.db.connect() as c:
            return {r[0]: r[1] for r in c.execute("SELECT edge_id, traversal_count FROM road_familiarity")}

    def familiarity(self, edge_ids=None, thresholds=(1, 3, 6, 10)) -> list[FamiliaritySummary]:
        with self.db.connect() as c:
            if edge_ids is None:
                rows = c.execute("SELECT * FROM road_familiarity").fetchall()
            else:
                ids = list(edge_ids)
                rows = []
                for i in range(0, len(ids), 500):
                    chunk = ids[i:i + 500]
                    rows += c.execute(
                        f"SELECT * FROM road_familiarity WHERE edge_id IN ({','.join('?' * len(chunk))})",
                        chunk).fetchall()
        out = []
        for r in rows:
            lvl = level_for(r["traversal_count"], thresholds)
            out.append(FamiliaritySummary(
                r["edge_id"], r["traversal_count"], r["recent_traversal_count"],
                from_iso(r["last_travelled_at"]), lvl.label, lvl.colour))
        return out

    def totals(self) -> dict:
        with self.db.connect() as c:
            r = c.execute(
                """SELECT COUNT(*) AS edges, COALESCE(SUM(traversal_count), 0) AS passes,
                   COALESCE(SUM(CASE WHEN traversal_count >= 10 THEN 1 ELSE 0 END), 0) AS well_known
                   FROM road_familiarity""").fetchone()
        return dict(r)
