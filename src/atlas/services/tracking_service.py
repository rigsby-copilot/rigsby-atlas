"""Ride lifecycle and live GPS processing (spec 3.2, Phase 2/3).

Live observations are persisted first (raw data is the source of truth) and
then matched incrementally for immediate feedback: current location, current
road, ride path, route recognition and navigation updates. Familiarity is
committed by the deterministic ride processor when the ride stops, and again
whenever late (buffered) observations arrive afterwards.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from ..core.geo import bearing_deg, haversine_m
from ..core.map_matching import MatchState
from ..core.models import GPSObservation, InvalidTransition, Ride, RideStatus, check_ride_transition
from ..storage.database import to_iso, utcnow


class RideNotFound(LookupError):
    pass


@dataclass
class LiveRide:
    ride_id: str
    state: MatchState = field(default_factory=MatchState)
    last_time: object = None
    recent_edges: list[str] = field(default_factory=list)
    current_edge_id: str | None = None


class TrackingService:
    def __init__(self, engine):
        self.e = engine
        self.live: dict[str, LiveRide] = {}

    # --------------------------------------------------------------- lifecycle
    def start_ride(self, ride_id: str | None = None, started_at=None, name: str | None = None,
                   source: str = "live") -> tuple[Ride, bool]:
        """Create a ride. Idempotent when the client supplies its own ride id."""
        if ride_id:
            existing = self.e.rides.get(ride_id)
            if existing:
                return existing, False
        now = utcnow()
        ride = Ride(
            id=ride_id or uuid.uuid4().hex,
            status=RideStatus.RECORDING,
            started_at=started_at or now,
            created_at=now,
            name=name,
            source=source,
        )
        self.e.rides.create(ride)
        self.live[ride.id] = LiveRide(ride.id)
        return ride, True

    def _require(self, ride_id: str) -> Ride:
        ride = self.e.rides.get(ride_id)
        if ride is None:
            raise RideNotFound(ride_id)
        return ride

    def pause(self, ride_id: str) -> Ride:
        ride = self._require(ride_id)
        check_ride_transition(ride.status, RideStatus.PAUSED)
        self.e.rides.set_status(ride_id, RideStatus.PAUSED)
        return self._require(ride_id)

    def resume(self, ride_id: str) -> Ride:
        ride = self._require(ride_id)
        check_ride_transition(ride.status, RideStatus.RECORDING)
        self.e.rides.set_status(ride_id, RideStatus.RECORDING)
        return self._require(ride_id)

    def stop(self, ride_id: str, ended_at=None) -> tuple[Ride, dict | None, list[dict]]:
        """Stop and process a ride. Stopping an already-stopped ride is a no-op."""
        ride = self._require(ride_id)
        events: list[dict] = []
        if ride.status in (RideStatus.STOPPED, RideStatus.UPLOADING, RideStatus.COMPLETED):
            return ride, None, events
        check_ride_transition(ride.status, RideStatus.STOPPED)
        self.e.rides.set_status(ride_id, RideStatus.STOPPED, ended_at=ended_at or utcnow())
        events += self.e.navigation.end_for_ride(ride_id, "ride stopped")
        self.live.pop(ride_id, None)
        summary = self.e.processor.process_ride(ride_id)
        self.e.rides.set_status(ride_id, RideStatus.COMPLETED)
        events.append({"type": "ride_status", "ride_id": ride_id, "status": RideStatus.COMPLETED.value,
                       "summary": summary})
        return self._require(ride_id), summary, events

    def delete(self, ride_id: str) -> None:
        self._require(ride_id)
        self.e.navigation.end_for_ride(ride_id, "ride deleted")
        self.live.pop(ride_id, None)
        with self.e.processing_lock:
            route_ids = self.e.routes.routes_for_ride(ride_id)
            edges = self.e.rides.delete(ride_id)
            self.e.roads.refresh_familiarity(edges, self.e.settings.recent_window_days)
            self.e.routes.refresh_route_stats(list(route_ids))
            self.e.invalidate_caches()

    # ------------------------------------------------------------ observations
    def add_observations(self, ride_id: str, observations: list[GPSObservation]) -> tuple[dict, list[dict]]:
        ride = self._require(ride_id)
        existing = self.e.gps.existing_ids([o.id for o in observations])
        conflicts = [i for i, r in existing.items() if r != ride_id]
        inserted = self.e.gps.add_many([o for o in observations if o.id not in existing])
        result = {
            "received": len(observations),
            "stored": len(inserted),
            "duplicates": len(observations) - len(inserted) - len(conflicts),
            "conflicts": conflicts,  # ids already stored under a different ride
            "status": ride.status.value,
        }
        events: list[dict] = []
        if not inserted:
            return result, events

        if ride.status in (RideStatus.RECORDING, RideStatus.PAUSED):
            with self.e.live_lock:
                events = self._live_update(ride_id, inserted)
        elif ride.status in (RideStatus.STOPPED, RideStatus.COMPLETED, RideStatus.UPLOADING):
            # Late, buffered observations: reprocess the whole ride.
            if ride.status == RideStatus.COMPLETED:
                check_ride_transition(ride.status, RideStatus.UPLOADING)
            self.e.rides.set_status(ride_id, RideStatus.UPLOADING)
            summary = self.e.processor.process_ride(ride_id)
            self.e.rides.set_status(ride_id, RideStatus.COMPLETED)
            result["status"] = RideStatus.COMPLETED.value
            result["reprocessed"] = summary
            events.append({"type": "ride_status", "ride_id": ride_id, "status": "COMPLETED", "summary": summary})
        return result, events

    def _live_update(self, ride_id: str, new: list[GPSObservation]) -> list[dict]:
        live = self.live.setdefault(ride_id, LiveRide(ride_id))
        if live.last_time is None:
            prior = self.e.gps.for_ride(ride_id)
            new_ids = {o.id for o in new}
            prior = [o for o in prior if o.id not in new_ids]
            if prior:
                live.last_time = prior[-1].recorded_at
                live.state.last_observation = prior[-1]
        ordered = sorted(new, key=lambda o: (o.recorded_at, o.id))
        # Out-of-order observations older than what we've shown are stored and
        # used at finalisation, but not replayed live.
        fresh = [o for o in ordered if live.last_time is None or o.recorded_at > live.last_time]
        events: list[dict] = []
        net = self.e.network
        for obs in fresh:
            prev = live.state.last_observation
            match, edge_index = self.e.matcher.match_one(obs, prev, None, live.state.last_edge_index)
            live.state = MatchState(edge_index if match.edge_id else live.state.last_edge_index, obs)
            live.last_time = obs.recorded_at
            direction = self._direction(prev, obs)
            road = None
            if match.edge_id:
                edge = net.edge(match.edge_id)
                road = {"edge_id": edge.edge_id, "name": edge.name, "road_type": edge.road_type,
                        "traversal_count": self.e.counts().get(edge.edge_id, 0)}
                if match.edge_id != live.current_edge_id:
                    live.current_edge_id = match.edge_id
                    if not live.recent_edges or live.recent_edges[-1] != match.edge_id:
                        live.recent_edges.append(match.edge_id)
                        live.recent_edges = live.recent_edges[-30:]
            events.append({
                "type": "location",
                "ride_id": ride_id,
                "observation_id": obs.id,
                "lat": obs.latitude, "lon": obs.longitude,
                "accuracy": obs.accuracy, "speed": obs.speed, "heading": obs.heading,
                "recorded_at": to_iso(obs.recorded_at),
                "matched_road": road,
                "unmatched_reason": match.reason,
            })
            m_index = net.index_of[match.edge_id] if match.edge_id else None
            events += self.e.navigation.on_observation(ride_id, obs, m_index, direction, live.recent_edges)
        return events

    def _direction(self, prev: GPSObservation | None, obs: GPSObservation) -> float | None:
        s = self.e.settings
        if obs.heading is not None and obs.speed is not None and obs.speed >= s.min_speed_for_heading_mps:
            return obs.heading
        if prev and haversine_m(prev.latitude, prev.longitude, obs.latitude, obs.longitude) >= 5:
            return bearing_deg(prev.latitude, prev.longitude, obs.latitude, obs.longitude)
        return None

    # ------------------------------------------------------------------ reads
    def ride_path(self, ride_id: str) -> dict:
        self._require(ride_id)
        obs = self.e.gps.for_ride(ride_id)
        matches = self.e.gps.matches_for_ride(ride_id)
        traversals = self.e.roads.ride_traversals(ride_id)
        net = self.e.network
        return {
            "ride_id": ride_id,
            "raw": {"type": "Feature", "properties": {"kind": "raw_path", "points": len(obs)},
                    "geometry": {"type": "LineString",
                                 "coordinates": [[o.longitude, o.latitude] for o in obs]}},
            "observations": [
                {"id": o.id, "lat": o.latitude, "lon": o.longitude, "recorded_at": to_iso(o.recorded_at),
                 "accuracy": o.accuracy, "edge_id": matches[o.id].edge_id if o.id in matches else None}
                for o in obs
            ],
            "matched_edges": {
                "type": "FeatureCollection",
                "features": [
                    {"type": "Feature",
                     "properties": {"edge_id": t.edge_id, "inferred": t.inferred, "seq": i,
                                    "name": net.edge(t.edge_id).name},
                     "geometry": {"type": "LineString",
                                  "coordinates": [list(c) for c in net.edge(t.edge_id).geometry]}}
                    for i, t in enumerate(traversals) if net.has_edge(t.edge_id)
                ],
            },
        }

    def ride_dict(self, ride: Ride) -> dict:
        return {
            "id": ride.id, "name": ride.name, "status": ride.status.value,
            "started_at": to_iso(ride.started_at), "ended_at": to_iso(ride.ended_at),
            "distance": ride.distance, "duration": ride.duration, "created_at": to_iso(ride.created_at),
            "source": ride.source, "processed_at": to_iso(ride.processed_at),
            "observation_count": self.e.gps.count(ride.id),
            "journeys": self.e.routes.journeys_for_ride(ride.id),
        }


__all__ = ["TrackingService", "RideNotFound", "InvalidTransition"]
