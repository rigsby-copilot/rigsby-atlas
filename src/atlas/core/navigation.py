"""A navigation session: follow a planned/familiar route, detect deviations,
plan re-entry and resume. Pure engine object; persistence and transport live
in the services layer.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .deviation_detector import DeviationDetector, NavState, TERMINAL_STATES
from .models import GPSObservation
from .network import RoadNetwork
from .reentry_planner import ReentryPlan, plan_reentry
from .route_alignment import RouteAligner


@dataclass
class NavigationEvent:
    type: str
    data: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"type": self.type, **self.data}


class NavigationSession:
    def __init__(
        self,
        network: RoadNetwork,
        settings,
        route_edge_ids: list[str],
        mode: str,
        ride_id: str | None = None,
        route_id: str | None = None,
        destination: tuple[float, float] | None = None,
        session_id: str | None = None,
        auto_started: bool = False,
    ):
        self.id = session_id or uuid.uuid4().hex
        self.network = network
        self.settings = settings
        self.mode = mode
        self.ride_id = ride_id
        self.route_id = route_id
        self.destination = destination
        self.auto_started = auto_started
        self.route_edge_ids = [e for e in route_edge_ids if network.has_edge(e)]
        self.aligner = RouteAligner(network, self.route_edge_ids, settings)
        self.detector = DeviationDetector(settings)
        self.reentry: ReentryPlan | None = None
        self._reentry_set: set[int] = set()
        self.created_at = datetime.now(timezone.utc)
        self.last_position: tuple[float, float] | None = None
        self.last_edge_id: str | None = None

    @property
    def state(self) -> NavState:
        return self.detector.state

    @property
    def active(self) -> bool:
        return self.state not in TERMINAL_STATES

    def update(
        self, obs: GPSObservation, matched_edge_index: int | None, direction: float | None
    ) -> list[NavigationEvent]:
        if not self.active:
            return []
        events: list[NavigationEvent] = []
        self.last_position = (obs.latitude, obs.longitude)
        if matched_edge_index is not None:
            self.last_edge_id = self.network.edges[matched_edge_index].edge_id
        alignment = self.aligner.observe(
            obs, matched_edge_index, direction, wide=self.detector.wants_wide_search())
        on_reentry = matched_edge_index is not None and matched_edge_index in self._reentry_set
        transition = self.detector.update(obs, alignment, self.aligner.is_complete(), on_reentry)
        if transition:
            events.append(self._state_event(transition.reason))
            if transition.current == NavState.FOLLOWING_FAMILIAR_ROUTE and self.reentry:
                self.reentry, self._reentry_set = None, set()
        if self.detector.needs_reentry_plan:
            events.extend(self._plan(matched_edge_index, (obs.latitude, obs.longitude)))
        if alignment.progress is not None:
            events.append(NavigationEvent("navigation_progress", {
                "session_id": self.id,
                "progress_index": alignment.progress,
                "progress_m": round(alignment.progress_m, 1),
                "route_length_m": round(self.aligner.total_length, 1),
                "evidence": alignment.evidence.value,
            }))
        return events

    def _plan(self, edge_index, latlon) -> list[NavigationEvent]:
        plan = plan_reentry(
            self.network, self.aligner.route, self.aligner.progress, edge_index, latlon, self.settings)
        if plan is None:
            t = self.detector.reentry_planned(False)
            self.reentry, self._reentry_set = None, set()
        else:
            self.reentry = plan
            self._reentry_set = {self.network.index_of[e] for e in plan.path_edge_ids}
            if edge_index is not None:
                # The edge the user is on leads into the path; it isn't "off" it.
                self._reentry_set.add(edge_index)
            t = self.detector.reentry_planned(
                True, f"rejoin the route in {plan.distance_to_reentry_m:.0f} m (~{plan.time_to_reentry_s / 60:.1f} min)")
        events = [self._state_event(t.reason)] if t else []
        events.append(NavigationEvent("reentry", {"session_id": self.id, "plan": self.reentry_dict()}))
        return events

    def cancel(self) -> list[NavigationEvent]:
        t = self.detector.cancel()
        self.reentry, self._reentry_set = None, set()
        return [self._state_event(t.reason)] if t else []

    def continue_alternative(self) -> list[NavigationEvent]:
        t = self.detector.continue_alternative()
        self.reentry, self._reentry_set = None, set()
        return [self._state_event(t.reason)] if t else []

    def _state_event(self, reason: str) -> NavigationEvent:
        return NavigationEvent("navigation_state", {
            "session_id": self.id, "state": self.state.value, "reason": reason})

    def reentry_dict(self) -> dict | None:
        p = self.reentry
        if p is None:
            return None
        return {
            "path_edge_ids": p.path_edge_ids,
            "reentry_position": p.reentry_position,
            "reentry_point": {"lat": p.reentry_point[0], "lon": p.reentry_point[1]},
            "time_to_reentry_s": p.time_to_reentry_s,
            "distance_to_reentry_m": p.distance_to_reentry_m,
            "remaining_route_time_s": p.remaining_route_time_s,
            "candidates_evaluated": p.candidates_evaluated,
            "candidates_unreachable": p.candidates_unreachable,
            "alternatives": p.alternatives,
        }

    def snapshot(self) -> dict:
        return {
            "session_id": self.id,
            "mode": self.mode,
            "state": self.state.value,
            "ride_id": self.ride_id,
            "route_id": self.route_id,
            "auto_started": self.auto_started,
            "destination": {"lat": self.destination[0], "lon": self.destination[1]} if self.destination else None,
            "route_edge_ids": self.route_edge_ids,
            "route_length_m": round(self.aligner.total_length, 1),
            "progress_index": self.aligner.progress,
            "reentry": self.reentry_dict(),
            "history": [
                {"from": t.previous.value, "to": t.current.value, "reason": t.reason}
                for t in self.detector.history[-20:]
            ],
            "created_at": self.created_at.isoformat(),
        }
