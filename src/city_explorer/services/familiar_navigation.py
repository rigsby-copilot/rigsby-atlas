"""Navigation sessions: explicit (user started) and automatic (a familiar
route recognised during a ride)."""
from __future__ import annotations

from ..core import route_memory as rm
from ..core.deviation_detector import NavState
from ..core.geo import haversine_m
from ..core.models import GPSObservation
from ..core.navigation import NavigationSession
from ..core.routing import NavigationMode


class NavigationError(ValueError):
    pass


class NavigationService:
    def __init__(self, engine):
        self.e = engine
        self.sessions: dict[str, NavigationSession] = {}
        self.by_ride: dict[str, str] = {}
        self._routes_cache = None
        self._declined: dict[str, set[str]] = {}  # ride -> route ids not to auto-start again

    def invalidate_routes(self) -> None:
        self._routes_cache = None

    def _familiar_routes(self):
        if self._routes_cache is None:
            self._routes_cache = [
                r for r in self.e.routes.list_routes()
                if r.traversal_count >= self.e.settings.route_familiar_threshold
            ]
        return self._routes_cache

    # ------------------------------------------------------------------ start
    def start(
        self,
        mode: NavigationMode,
        destination: tuple[float, float] | None = None,
        origin: tuple[float, float] | None = None,
        route_id: str | None = None,
        ride_id: str | None = None,
    ) -> tuple[NavigationSession, list[dict]]:
        e = self.e
        if ride_id is None:
            active = [r for r in e.rides.list(status="RECORDING", limit=2)]
            ride_id = active[0].id if len(active) == 1 else None
        last_obs = e.gps.for_ride(ride_id)[-1:] if ride_id else []
        if origin is None and last_obs:
            origin = (last_obs[0].latitude, last_obs[0].longitude)

        route = None
        if route_id:
            route = e.routes.get_route(route_id)
            if route is None:
                raise NavigationError(f"route {route_id} not found")
            mode = NavigationMode.FAMILIAR
        elif mode == NavigationMode.FAMILIAR and destination is not None:
            route = self.find_route_to(destination, origin)

        notes: list[str] = []
        if route is not None:
            edges = route.ordered_edge_ids
            destination = destination or route.destination
        else:
            if destination is None or origin is None:
                raise NavigationError("destination and a current position (origin or an active ride) are required")
            path = e.routing.plan(origin, destination, mode)
            edges = path.edge_ids
            notes = path.notes
            if mode == NavigationMode.FAMILIAR:
                notes.append("no stored familiar route to this destination; using familiar-road routing")
        if not edges:
            raise NavigationError("planned route is empty (origin and destination are the same place?)")

        if ride_id and ride_id in self.by_ride:
            self._end(self.by_ride[ride_id], "replaced by a new navigation session")
        session = NavigationSession(
            e.network, e.settings, edges, mode.value, ride_id=ride_id,
            route_id=route.id if route else None, destination=destination)
        self.sessions[session.id] = session
        if ride_id:
            self.by_ride[ride_id] = session.id
        events = [{"type": "navigation_started", "session": self.session_dict(session), "notes": notes}]
        if last_obs:
            o = last_obs[0]
            near = e.network.nearby_edges(o.latitude, o.longitude, e.settings.max_snap_distance_m)
            idx = near[0].edge_index if near else None
            events += [ev.as_dict() for ev in session.update(o, idx, o.heading)]
        return session, events

    def find_route_to(self, destination, origin=None):
        s = self.e.settings
        best = None
        for r in self.e.routes.list_routes():
            if haversine_m(*r.destination, *destination) > s.route_endpoint_radius_m * 2:
                continue
            if origin is not None and haversine_m(*r.origin, *origin) > 2000:
                continue
            if best is None or r.traversal_count > best.traversal_count:
                best = r
        return best

    # ------------------------------------------------------------ live updates
    def on_observation(self, ride_id, obs: GPSObservation, edge_index, direction, recent_edges) -> list[dict]:
        sid = self.by_ride.get(ride_id)
        events: list[dict] = []
        if sid is None and self.e.settings.auto_recognize_routes:
            events += self._try_recognise(ride_id, recent_edges)
            sid = self.by_ride.get(ride_id)
            if sid:
                return events  # session already positioned on the recognised edge
        if sid is None:
            return events
        session = self.sessions[sid]
        events += [ev.as_dict() for ev in session.update(obs, edge_index, direction)]
        if not session.active:
            self.by_ride.pop(ride_id, None)
        return events

    def _try_recognise(self, ride_id: str, recent: list[str]) -> list[dict]:
        s = self.e.settings
        k = s.route_recognition_min_edges
        if len(recent) < k:
            return []
        tail = recent[-k:]
        tail_len = sum(self.e.network.edge(x).length for x in tail)
        if tail_len < s.route_recognition_min_m:
            return []
        declined = self._declined.get(ride_id, set())
        for route in self._familiar_routes():
            if route.id in declined:
                continue
            pos = rm.find_contiguous_match(route.ordered_edge_ids, tail)
            if pos is None or pos >= len(route.ordered_edge_ids) - 1:
                continue
            first = route.ordered_edge_ids.index(tail[0])
            if pos - first > 3 * k:  # matched edges too scattered along the route
                continue
            session = NavigationSession(
                self.e.network, self.e.settings, route.ordered_edge_ids, NavigationMode.FAMILIAR.value,
                ride_id=ride_id, route_id=route.id, destination=route.destination, auto_started=True)
            session.aligner.progress = pos
            session.detector.state = NavState.FOLLOWING_FAMILIAR_ROUTE
            self.sessions[session.id] = session
            self.by_ride[ride_id] = session.id
            return [{"type": "route_recognized", "ride_id": ride_id, "route_id": route.id,
                     "route_name": route.name, "traversal_count": route.traversal_count,
                     "session": self.session_dict(session)}]
        return []

    # ------------------------------------------------------------ user actions
    def get(self, session_id: str) -> NavigationSession:
        s = self.sessions.get(session_id)
        if s is None:
            raise NavigationError(f"navigation session {session_id} not found")
        return s

    def cancel(self, session_id: str) -> list[dict]:
        session = self.get(session_id)
        events = [ev.as_dict() for ev in session.cancel()]
        self._detach(session)
        return events

    def continue_alternative(self, session_id: str) -> list[dict]:
        return [ev.as_dict() for ev in self.get(session_id).continue_alternative()]

    def stop(self, session_id: str) -> list[dict]:
        return self._end(session_id, "navigation stopped")

    def end_for_ride(self, ride_id: str, reason: str) -> list[dict]:
        sid = self.by_ride.get(ride_id)
        return self._end(sid, reason) if sid else []

    def _end(self, session_id: str, reason: str) -> list[dict]:
        session = self.get(session_id)
        events = [ev.as_dict() for ev in session.cancel()]
        for ev in events:
            ev["reason"] = reason
        self._detach(session)
        return events

    def _detach(self, session: NavigationSession) -> None:
        if session.ride_id and self.by_ride.get(session.ride_id) == session.id:
            self.by_ride.pop(session.ride_id)
            if session.auto_started and session.route_id:
                self._declined.setdefault(session.ride_id, set()).add(session.route_id)

    def session_dict(self, session: NavigationSession) -> dict:
        d = session.snapshot()
        d["route_geometry"] = self.e.routing.edges_geometry(session.route_edge_ids)
        if session.reentry:
            d["reentry"]["geometry"] = self.e.routing.edges_geometry(session.reentry.path_edge_ids)
        return d
