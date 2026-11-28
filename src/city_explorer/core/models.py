"""Plain data objects shared across the engine. No I/O happens here."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


class RideStatus(str, Enum):
    IDLE = "IDLE"
    RECORDING = "RECORDING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    UPLOADING = "UPLOADING"
    COMPLETED = "COMPLETED"


# Allowed ride lifecycle transitions. COMPLETED -> UPLOADING happens when
# buffered observations arrive after finalisation; the ride is then
# reprocessed and returns to COMPLETED.
RIDE_TRANSITIONS: dict[RideStatus, set[RideStatus]] = {
    RideStatus.IDLE: {RideStatus.RECORDING},
    RideStatus.RECORDING: {RideStatus.PAUSED, RideStatus.STOPPED},
    RideStatus.PAUSED: {RideStatus.RECORDING, RideStatus.STOPPED},
    RideStatus.STOPPED: {RideStatus.UPLOADING, RideStatus.COMPLETED},
    RideStatus.UPLOADING: {RideStatus.COMPLETED},
    RideStatus.COMPLETED: {RideStatus.UPLOADING},
}


class InvalidTransition(ValueError):
    pass


def check_ride_transition(current: RideStatus, target: RideStatus) -> None:
    if target not in RIDE_TRANSITIONS.get(current, set()):
        raise InvalidTransition(f"Cannot move ride from {current.value} to {target.value}")


@dataclass(frozen=True)
class RoadEdge:
    edge_id: str
    source_node: int
    target_node: int
    key: int
    geometry: tuple[tuple[float, float], ...]  # (lon, lat) pairs, source -> target
    length: float
    road_type: str | None = None
    name: str | None = None
    surface: str | None = None
    width: float | None = None
    max_speed: float | None = None  # km/h, only when tagged
    access: str | None = None
    oneway: bool | None = None
    lanes: int | None = None
    osm_id: str | None = None


@dataclass
class GPSObservation:
    id: str
    ride_id: str
    latitude: float
    longitude: float
    recorded_at: datetime
    received_at: datetime | None = None
    accuracy: float | None = None
    speed: float | None = None
    heading: float | None = None
    altitude: float | None = None
    device_metadata: dict | None = None


@dataclass
class Ride:
    id: str
    status: RideStatus
    started_at: datetime
    created_at: datetime
    ended_at: datetime | None = None
    distance: float | None = None
    duration: float | None = None
    source: str = "live"
    source_ref: str | None = None
    name: str | None = None
    processed_at: datetime | None = None


@dataclass(frozen=True)
class MatchResult:
    observation_id: str
    edge_id: str | None
    distance_m: float | None
    fraction: float | None = None  # position along edge, 0 = source, 1 = target
    reason: str | None = None  # why unmatched, if unmatched


@dataclass
class EdgeTraversal:
    """One journey through one directed road edge."""
    edge_id: str
    entered_at: datetime
    exited_at: datetime
    observation_count: int
    inferred: bool = False


@dataclass
class Journey:
    """A continuous stretch of travel within a ride (rides split at long stops)."""
    ride_id: str
    index: int
    started_at: datetime
    ended_at: datetime
    edge_ids: list[str]
    origin: tuple[float, float]  # lat, lon
    destination: tuple[float, float]
    length_m: float


@dataclass
class Route:
    id: str
    name: str | None
    origin: tuple[float, float]
    destination: tuple[float, float]
    ordered_edge_ids: list[str]
    traversal_count: int
    last_travelled_at: datetime | None
    created_at: datetime
    length_m: float = 0.0
    group_key: str | None = None  # shared by variants with the same O-D pattern


@dataclass
class FamiliaritySummary:
    edge_id: str
    traversal_count: int
    recent_traversal_count: int
    last_travelled_at: datetime | None
    level: str = "Unexplored"
    colour: str = "#9CA3AF"


@dataclass
class FamiliarityLevel:
    min_count: int
    label: str
    colour: str


@dataclass
class PlannedPath:
    edge_ids: list[str]
    length_m: float
    travel_time_s: float
    cost: float
    mode: str
    familiar_fraction: float = 0.0  # length share on roads travelled >= 1 time
    unexplored_fraction: float = 0.0
    notes: list[str] = field(default_factory=list)
