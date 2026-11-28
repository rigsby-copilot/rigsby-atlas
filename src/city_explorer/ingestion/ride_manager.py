"""Importing recorded rides (GPX) into the engine."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from ..core.models import Ride, RideStatus
from ..storage.database import utcnow
from .gpx_importer import parse_gpx_bytes


@dataclass
class ImportResult:
    ride_id: str
    duplicate: bool
    name: str | None
    summary: dict | None


def import_gpx(engine, raw: bytes, filename: str | None = None) -> ImportResult:
    ride_id = uuid.uuid4().hex
    parsed = parse_gpx_bytes(raw, ride_id, fallback_name=filename)
    existing = engine.rides.by_source_ref(f"gpx:{parsed.sha256}")
    if existing:
        return ImportResult(existing.id, True, existing.name, None)
    obs = parsed.observations
    engine.rides.create(Ride(
        id=ride_id, status=RideStatus.STOPPED, started_at=obs[0].recorded_at, created_at=utcnow(),
        ended_at=obs[-1].recorded_at, source="gpx", source_ref=f"gpx:{parsed.sha256}", name=parsed.name,
    ))
    engine.gps.add_many(obs)
    summary = engine.processor.process_ride(ride_id)
    engine.rides.set_status(ride_id, RideStatus.COMPLETED)
    if parsed.synthetic_times:
        summary["warning"] = "GPX had no timestamps; synthetic 1 s spacing used"
    return ImportResult(ride_id, False, parsed.name, summary)
