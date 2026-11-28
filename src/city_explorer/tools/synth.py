"""Synthetic GPS tracks along road-network paths (testing, demos, simulation).

Synthetic data is clearly labelled (``device_metadata.source = "synthetic"``)
so it can never be confused with real recorded history.
"""
from __future__ import annotations

import math
import random
import uuid
from datetime import datetime, timedelta, timezone

from ..core.geo import LocalProjection, bearing_deg
from ..core.models import GPSObservation
from ..core.network import RoadNetwork


def path_coords(network: RoadNetwork, edge_ids: list[str]) -> list[tuple[float, float]]:
    """(lat, lon) points along the given edges in order."""
    pts: list[tuple[float, float]] = []
    for eid in edge_ids:
        geom = [(lat, lon) for lon, lat in network.edge(eid).geometry]
        pts.extend(geom if not pts else geom[1:])
    return pts


def synth_track(
    network: RoadNetwork,
    edge_ids: list[str],
    ride_id: str = "synthetic",
    start: datetime | None = None,
    speed_mps: float = 8.0,
    interval_s: float = 2.0,
    noise_m: float = 0.0,
    accuracy_m: float = 6.0,
    seed: int | None = 0,
    include_heading: bool = True,
) -> list[GPSObservation]:
    rng = random.Random(seed)
    start = start or datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
    pts = path_coords(network, edge_ids)
    if len(pts) < 2:
        return []
    proj = LocalProjection(*pts[0])
    xy = [proj.to_xy(*p) for p in pts]
    seg = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(xy, xy[1:])]
    total = sum(seg)
    step = speed_mps * interval_s
    out: list[GPSObservation] = []
    d, k = 0.0, 0
    while d <= total + 1e-6:
        acc = 0.0
        i = 0
        while i < len(seg) - 1 and acc + seg[i] < d:
            acc += seg[i]
            i += 1
        t = 0.0 if seg[i] == 0 else min(1.0, (d - acc) / seg[i])
        x = xy[i][0] + (xy[i + 1][0] - xy[i][0]) * t
        y = xy[i][1] + (xy[i + 1][1] - xy[i][1]) * t
        if noise_m:
            x += rng.gauss(0, noise_m)
            y += rng.gauss(0, noise_m)
        lat, lon = proj.to_latlon(x, y)
        heading = bearing_deg(*pts[i], *pts[i + 1]) if include_heading else None
        out.append(GPSObservation(
            id=str(uuid.uuid4()),
            ride_id=ride_id,
            latitude=lat,
            longitude=lon,
            recorded_at=start + timedelta(seconds=k * interval_s),
            accuracy=accuracy_m,
            speed=speed_mps,
            heading=heading,
            device_metadata={"source": "synthetic"},
        ))
        d += step
        k += 1
    return out


def to_gpx(observations: list[GPSObservation], name: str = "Synthetic ride") -> str:
    rows = "\n".join(
        f'      <trkpt lat="{o.latitude:.7f}" lon="{o.longitude:.7f}">'
        f"<time>{o.recorded_at.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}</time></trkpt>"
        for o in observations
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<gpx version="1.1" creator="City Explorer synth" xmlns="http://www.topografix.com/GPX/1/1">\n'
        f"  <trk><name>{name}</name><trkseg>\n{rows}\n  </trkseg></trk>\n</gpx>\n"
    )
