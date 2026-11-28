"""GPX parsing. A GPX file becomes one ride whose observations get
deterministic ids (derived from the file hash), so re-importing the same file
is a no-op."""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import gpxpy

from ..core.models import GPSObservation

_NAMESPACE = uuid.UUID("6f1c3c1e-6c39-4d5e-9a49-2f3f7f4e0c11")


@dataclass
class ParsedGPX:
    sha256: str
    name: str | None
    observations: list[GPSObservation]
    synthetic_times: bool


def parse_gpx_bytes(raw: bytes, ride_id: str, fallback_name: str | None = None) -> ParsedGPX:
    digest = hashlib.sha256(raw).hexdigest()
    gpx = gpxpy.parse(raw.decode("utf-8-sig"))
    points = []
    for track in gpx.tracks:
        for segment in track.segments:
            points.extend(segment.points)
    if not points:
        for route in gpx.routes:
            points.extend(route.points)
    points = [p for p in points if p.latitude is not None and p.longitude is not None]
    if len(points) < 2:
        raise ValueError("GPX contains fewer than two usable points")

    synthetic = any(p.time is None for p in points)
    base = datetime(2000, 1, 1, tzinfo=timezone.utc)
    observations = []
    for i, p in enumerate(points):
        if synthetic:
            # Without timestamps, preserve order at 1 s spacing; flagged as synthetic.
            ts = base + timedelta(seconds=i)
        else:
            ts = p.time if p.time.tzinfo else p.time.replace(tzinfo=timezone.utc)
        speed = getattr(p, "speed", None)
        heading = getattr(p, "course", None)
        accuracy = p.horizontal_dilution * 5.0 if p.horizontal_dilution else None
        observations.append(GPSObservation(
            id=str(uuid.uuid5(_NAMESPACE, f"{digest}:{i}")),
            ride_id=ride_id,
            latitude=float(p.latitude),
            longitude=float(p.longitude),
            recorded_at=ts,
            accuracy=accuracy,
            speed=float(speed) if speed is not None else None,
            heading=float(heading) if heading is not None else None,
            altitude=float(p.elevation) if p.elevation is not None else None,
            device_metadata={"source": "gpx", "synthetic_time": True} if synthetic else {"source": "gpx"},
        ))
    name = (gpx.tracks[0].name if gpx.tracks and gpx.tracks[0].name else None) or gpx.name or fallback_name
    return ParsedGPX(digest, name, observations, synthetic)


def parse_gpx_file(path: str | Path, ride_id: str) -> ParsedGPX:
    path = Path(path)
    return parse_gpx_bytes(path.read_bytes(), ride_id, fallback_name=path.stem)
