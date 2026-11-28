"""Align live observations with a stored route (spec 3.5).

For each observation the aligner produces a piece of *evidence*:

* ``ON_ROUTE``   - matched edge is on the route near current progress.
* ``NEAR_ROUTE`` - not matched to a route edge, but a route edge pointing the
  same way is within GPS error. Treated as inconclusive, which is what keeps
  parallel roads, service roads and drift from raising false alarms.
* ``OFF_ROUTE``  - clearly away from the expected part of the route.
* ``NO_INFO``    - stationary, or accuracy too poor to judge.

The decision uses the road network (matched edge, route progress, edge
direction), never straight-line distance alone.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from itertools import accumulate

from .geo import angle_diff, haversine_m
from .models import GPSObservation
from .network import RoadNetwork


class Evidence(str, Enum):
    ON_ROUTE = "ON_ROUTE"
    NEAR_ROUTE = "NEAR_ROUTE"
    OFF_ROUTE = "OFF_ROUTE"
    NO_INFO = "NO_INFO"


@dataclass
class AlignmentResult:
    evidence: Evidence
    position: int | None  # route index of the matched edge, if on route
    progress: int | None  # route index the user has reached
    progress_m: float  # distance along the route covered so far


class RouteAligner:
    def __init__(self, network: RoadNetwork, route_edge_ids: list[str], settings):
        self.network = network
        self.s = settings
        self.route = [network.index_of[e] for e in route_edge_ids if network.has_edge(e)]
        self.positions: dict[int, list[int]] = {}
        for p, idx in enumerate(self.route):
            self.positions.setdefault(idx, []).append(p)
        self.cumulative = [0.0, *accumulate(network.lengths[i] for i in self.route)]
        self.progress: int | None = None
        self._last_obs: GPSObservation | None = None

    @property
    def total_length(self) -> float:
        return self.cumulative[-1]

    def _window(self, wide: bool) -> range:
        if self.progress is None:
            return range(0, len(self.route))
        lo = max(0, self.progress - self.s.alignment_lookbehind_edges)
        hi = len(self.route) if wide else min(len(self.route), self.progress + self.s.alignment_lookahead_edges + 1)
        return range(lo, hi)

    def locate(self, edge_index: int, wide: bool = False) -> int | None:
        window = self._window(wide)
        for p in self.positions.get(edge_index, []):
            if p in window:
                return p
        return None

    def _stationary(self, obs: GPSObservation) -> bool:
        if obs.speed is not None and obs.speed < 0.5:
            return True
        last = self._last_obs
        if last is None:
            return False
        moved = haversine_m(last.latitude, last.longitude, obs.latitude, obs.longitude)
        return moved < 3.0 and (obs.speed is None or obs.speed < 1.0)

    def observe(
        self,
        obs: GPSObservation,
        matched_edge_index: int | None,
        direction: float | None,
        wide: bool = False,
    ) -> AlignmentResult:
        """Classify one observation. ``wide`` searches the whole remaining route
        (used while deviated, when the user may rejoin far ahead)."""
        if obs.accuracy is not None and obs.accuracy > self.s.max_accuracy_m:
            return self._result(Evidence.NO_INFO, None)

        if matched_edge_index is not None:
            pos = self.locate(matched_edge_index, wide)
            if pos is not None:
                if self.progress is None or pos >= self.progress:
                    self.progress = pos
                self._last_obs = obs
                return self._result(Evidence.ON_ROUTE, pos)

        stationary = self._stationary(obs)
        self._last_obs = obs
        if stationary:
            return self._result(Evidence.NO_INFO, None)

        tolerance = max(self.s.off_route_distance_m, min(obs.accuracy or 0.0, self.s.max_accuracy_m))
        window = set(self.route[p] for p in self._window(wide))
        for c in self.network.nearby_edges(obs.latitude, obs.longitude, tolerance):
            if c.edge_index in window:
                if direction is None or angle_diff(c.bearing, direction) <= 60.0:
                    return self._result(Evidence.NEAR_ROUTE, None)
        return self._result(Evidence.OFF_ROUTE, None)

    def _result(self, evidence: Evidence, position: int | None) -> AlignmentResult:
        progress_m = self.cumulative[self.progress + 1] if self.progress is not None else 0.0
        return AlignmentResult(evidence, position, self.progress, progress_m)

    def is_complete(self) -> bool:
        return self.progress is not None and self.progress >= len(self.route) - 1
