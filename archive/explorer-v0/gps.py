from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import hashlib

import gpxpy


@dataclass(frozen=True)
class TrackPoint:
    latitude: float
    longitude: float
    timestamp: datetime | None
    segment_index: int


@dataclass(frozen=True)
class ParsedTrack:
    file_path: Path
    sha256: str
    points: tuple[TrackPoint, ...]


def parse_gpx(path: str | Path) -> ParsedTrack:
    path = Path(path)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    gpx = gpxpy.parse(raw.decode("utf-8-sig"))

    points: list[TrackPoint] = []
    segment_index = 0

    for track in gpx.tracks:
        for segment in track.segments:
            for point in segment.points:
                if point.latitude is None or point.longitude is None:
                    continue
                timestamp = point.time
                if timestamp is not None and timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                points.append(TrackPoint(
                    latitude=float(point.latitude),
                    longitude=float(point.longitude),
                    timestamp=timestamp,
                    segment_index=segment_index,
                ))
            # Increment even for empty segments: segment boundaries must never
            # be treated as continuous travel.
            segment_index += 1

    if len(points) < 2:
        raise ValueError(f"{path} contains fewer than two usable track points")

    return ParsedTrack(path, digest, tuple(points))
