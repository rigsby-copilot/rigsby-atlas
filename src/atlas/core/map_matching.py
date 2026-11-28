"""Map matching: associate GPS observations with directed road edges.

MVP algorithm (spec 3.3): nearest-edge matching, improved with three cheap
signals so that it behaves sensibly on real data:

* **GPS accuracy** widens or rejects the search radius.
* **Direction of travel** (device heading, or the bearing between the previous
  and next observations) penalises edges pointing the wrong way. This is what
  lets two-way streets, which OSM models as two directed edges with identical
  geometry, be matched to the correct direction.
* **Continuity** gives a small bonus to staying on the previous edge or moving
  onto an edge connected to it, which reduces flicker between parallel roads.

Unmatched observations stay unmatched with a reason; no road is invented.
The matcher is deterministic and stateless between calls apart from the
explicit ``MatchState``, so matching can always be repeated from raw data.
"""
from __future__ import annotations

from dataclasses import dataclass

from .geo import bearing_deg, haversine_m
from .models import GPSObservation, MatchResult
from .network import RoadNetwork

MATCHER_VERSION = "nearest-directional-v1"


@dataclass
class MatchState:
    last_edge_index: int | None = None
    last_observation: GPSObservation | None = None


class MapMatcher:
    def __init__(self, network: RoadNetwork, settings):
        self.network = network
        self.s = settings

    def _direction(self, prev, obs, nxt) -> float | None:
        if (
            obs.heading is not None
            and obs.speed is not None
            and obs.speed >= self.s.min_speed_for_heading_mps
        ):
            return obs.heading % 360.0
        a = prev or obs
        b = nxt or obs
        if a is b:
            return None
        if haversine_m(a.latitude, a.longitude, b.latitude, b.longitude) < 5.0:
            return None
        return bearing_deg(a.latitude, a.longitude, b.latitude, b.longitude)

    def match_one(
        self,
        obs: GPSObservation,
        prev: GPSObservation | None,
        nxt: GPSObservation | None,
        last_edge_index: int | None,
    ) -> tuple[MatchResult, int | None]:
        if obs.accuracy is not None and obs.accuracy > self.s.max_accuracy_m:
            return MatchResult(obs.id, None, None, reason="poor_accuracy"), last_edge_index
        radius = self.s.max_snap_distance_m
        if obs.accuracy is not None:
            radius = max(radius, min(obs.accuracy, self.s.max_accuracy_m))
        candidates = self.network.nearby_edges(obs.latitude, obs.longitude, radius)
        if not candidates:
            return MatchResult(obs.id, None, None, reason="no_road_nearby"), last_edge_index

        direction = self._direction(prev, obs, nxt)
        connected: set[int] = set()
        if last_edge_index is not None:
            connected = set(self.network.successors(last_edge_index))

        best, best_score = None, float("inf")
        for c in candidates:
            score = c.distance_m
            if c.fraction >= 0.995:
                # A point on an intersection belongs to the edge leaving it,
                # unless continuity says we are still finishing the last edge.
                score += 1.0
            if direction is not None:
                score += self.s.heading_penalty_m * self.network.heading_agreement(c.bearing, direction)
            if c.edge_index == last_edge_index:
                score -= self.s.continuity_bonus_m
            elif c.edge_index in connected:
                score -= self.s.continuity_bonus_m / 2
            if score < best_score:
                best, best_score = c, score
        edge = self.network.edges[best.edge_index]
        return (
            MatchResult(obs.id, edge.edge_id, round(best.distance_m, 2), round(best.fraction, 4)),
            best.edge_index,
        )

    def match_sequence(
        self, observations: list[GPSObservation], state: MatchState | None = None
    ) -> tuple[list[MatchResult], MatchState]:
        """Match observations already sorted by ``recorded_at``."""
        state = state or MatchState()
        results: list[MatchResult] = []
        last_edge = state.last_edge_index
        prev = state.last_observation
        for i, obs in enumerate(observations):
            nxt = observations[i + 1] if i + 1 < len(observations) else None
            result, last_edge = self.match_one(obs, prev, nxt, last_edge)
            results.append(result)
            prev = obs
        return results, MatchState(last_edge, prev)
