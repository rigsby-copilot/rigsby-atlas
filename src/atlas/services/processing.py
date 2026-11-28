"""Ride processing: raw observations -> matches -> traversals -> familiarity
-> journeys -> route memory. Fully idempotent: processing a ride twice gives
the same result as processing it once."""
from __future__ import annotations

from ..core import route_memory as rm
from ..core.map_matching import MATCHER_VERSION
from ..core.models import Journey
from ..core.traversals import extract_traversals, ride_distance_m, split_journeys


class RideProcessor:
    def __init__(self, engine):
        self.e = engine

    def process_ride(self, ride_id: str) -> dict:
        e = self.e
        with e.processing_lock:
            observations = e.gps.for_ride(ride_id)
            matches, _ = e.matcher.match_sequence(observations)
            e.gps.replace_matches(ride_id, matches, MATCHER_VERSION)
            traversals = extract_traversals(e.network, observations, matches, e.settings)
            affected = e.roads.replace_ride_traversals(ride_id, traversals)
            e.roads.refresh_familiarity(affected, e.settings.recent_window_days)

            distance = ride_distance_m(observations, e.settings.max_accuracy_m)
            duration = (
                (observations[-1].recorded_at - observations[0].recorded_at).total_seconds()
                if len(observations) >= 2 else 0.0
            )
            e.rides.set_processed(
                ride_id, round(distance, 1), duration, MATCHER_VERSION,
                started_at=observations[0].recorded_at if observations else None,
                ended_at=observations[-1].recorded_at if observations else None,
            )
            journeys = split_journeys(e.network, ride_id, observations, traversals, e.settings)
            route_results = self.apply_route_memory(ride_id, journeys)
            e.invalidate_caches()
            matched = sum(1 for m in matches if m.edge_id)
            return {
                "ride_id": ride_id,
                "observations": len(observations),
                "matched": matched,
                "unmatched": len(observations) - matched,
                "traversals": len(traversals),
                "inferred_traversals": sum(1 for t in traversals if t.inferred),
                "edges_affected": len(affected),
                "distance_m": round(distance, 1),
                "duration_s": duration,
                "journeys": len(journeys),
                "routes": route_results,
            }

    # ------------------------------------------------------------ route memory
    def apply_route_memory(self, ride_id: str, journeys: list[Journey]) -> list[dict]:
        e, s = self.e, self.e.settings
        previously = e.routes.routes_for_ride(ride_id)
        stored = e.routes.replace_ride_journeys(ride_id, journeys)
        results: list[dict] = []
        touched = set(previously)
        for jid, journey in stored:
            if journey.length_m < s.route_min_journey_m:
                continue
            outcome = self._assign_journey(ride_id, jid, journey)
            if outcome:
                results.append(outcome)
                touched.add(outcome["route_id"])
        e.routes.refresh_route_stats(list(touched))
        return results

    def _assign_journey(self, ride_id: str, jid: str, journey: Journey) -> dict | None:
        e, s, net = self.e, self.e.settings, self.e.network
        best = None
        for route in e.routes.list_routes():
            o = rm.overlap(net, journey.edge_ids, route.ordered_edge_ids)
            if rm.is_same_route(o, s):
                status = "complete"
            elif rm.is_partial(o, s):
                status = "partial"
            else:
                continue
            rank = (status == "complete", o.coverage * o.precision)
            if best is None or rank > best[0]:
                best = (rank, route, status, o)
        if best:
            _, route, status, o = best
            e.routes.add_traversal(route.id, ride_id, jid, journey, status, o.coverage)
            return {"journey_id": jid, "route_id": route.id, "status": status, "coverage": round(o.coverage, 3)}

        # No existing route: does this journey repeat earlier unassigned ones?
        similar = [
            (oid, other) for oid, other in e.routes.unassigned_journeys(exclude_ride=ride_id)
            if other.length_m >= s.route_min_journey_m
            and rm.mutually_similar(net, journey.edge_ids, other.edge_ids, s)
        ]
        if len(similar) + 1 < s.route_min_repeats:
            return None
        members = [*similar, (jid, journey)]
        edges = rm.consensus_sequence(net, [j.edge_ids for _, j in members])
        first, last = net.edge(edges[0]), net.edge(edges[-1])
        origin = (first.geometry[0][1], first.geometry[0][0])
        dest = (last.geometry[-1][1], last.geometry[-1][0])
        group = None
        for route in e.routes.list_routes():
            if rm.endpoints_close(origin, dest, route.origin, route.destination, s.route_endpoint_radius_m):
                group = route.group_key  # a variant of an existing origin-destination pattern
                break
        route_id = e.routes.create_route(
            edges, origin, dest, sum(net.edge(x).length for x in edges), group_key=group)
        for mid, member in members:
            o = rm.overlap(net, member.edge_ids, edges)
            e.routes.add_traversal(route_id, member.ride_id, mid, member, "complete", o.coverage)
        return {"journey_id": jid, "route_id": route_id, "status": "created", "coverage": 1.0}

    def rebuild_routes(self) -> int:
        """Forget all routes and replay every journey chronologically."""
        e = self.e
        with e.processing_lock:
            e.routes.clear_all()
            rides = sorted(e.rides.list(limit=1_000_000), key=lambda r: r.started_at)
            for ride in rides:
                with e.db.connect() as c:
                    rows = c.execute("SELECT * FROM journeys WHERE ride_id = ? ORDER BY idx", (ride.id,)).fetchall()
                for r in rows:
                    j = e.routes._row_to_journey(r)
                    with e.db.connect() as c:
                        assigned = c.execute("SELECT route_id FROM journeys WHERE id = ?", (r["id"],)).fetchone()[0]
                    if assigned is None and j.length_m >= e.settings.route_min_journey_m:
                        self._assign_journey(ride.id, r["id"], j)
            e.routes.refresh_route_stats()
            e.invalidate_caches()
            return len(e.routes.list_routes())

    def reprocess_all(self) -> int:
        e = self.e
        rides = sorted(e.rides.list(limit=1_000_000), key=lambda r: r.started_at)
        with e.processing_lock:
            e.routes.clear_all()
            for ride in rides:
                self.process_ride(ride.id)
            e.roads.refresh_familiarity(None, e.settings.recent_window_days)
        return len(rides)
