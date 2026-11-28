"""Validation of incoming live GPS observation payloads."""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone

from ..core.models import GPSObservation


class ObservationError(ValueError):
    pass


def _opt_float(value, name, lo=None, hi=None):
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise ObservationError(f"{name} must be a number") from exc
    if math.isnan(v) or math.isinf(v):
        return None
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ObservationError(f"{name} out of range")
    return v


def parse_timestamp(value) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        # Epoch milliseconds (Android) or seconds.
        dt = datetime.fromtimestamp(value / 1000 if value > 1e11 else value, tz=timezone.utc)
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ObservationError(f"invalid timestamp {value!r}") from exc
    else:
        raise ObservationError("recorded_at is required")
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def observation_from_payload(ride_id: str, data: dict) -> GPSObservation:
    obs_id = data.get("id")
    if not obs_id or not isinstance(obs_id, str) or len(obs_id) > 128:
        raise ObservationError("every observation needs a unique string id (e.g. a UUID)")
    lat = _opt_float(data.get("latitude"), "latitude", -90, 90)
    lon = _opt_float(data.get("longitude"), "longitude", -180, 180)
    if lat is None or lon is None:
        raise ObservationError("latitude and longitude are required")
    heading = _opt_float(data.get("heading"), "heading")
    meta = data.get("device_metadata")
    return GPSObservation(
        id=obs_id,
        ride_id=ride_id,
        latitude=lat,
        longitude=lon,
        recorded_at=parse_timestamp(data.get("recorded_at")),
        accuracy=_opt_float(data.get("accuracy"), "accuracy", 0),
        speed=_opt_float(data.get("speed"), "speed", 0),
        heading=heading % 360.0 if heading is not None else None,
        altitude=_opt_float(data.get("altitude"), "altitude"),
        device_metadata=meta if isinstance(meta, dict) else None,
    )


def new_observation_id() -> str:
    return str(uuid.uuid4())
