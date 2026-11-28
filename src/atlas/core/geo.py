"""Small, dependency-free geodesy helpers.

Distances use a local equirectangular projection, which is accurate to well
under a metre over city-scale distances and much cheaper than full geodesics.
"""
from __future__ import annotations

import math

EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial bearing from point 1 to point 2, degrees clockwise from north."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def angle_diff(a: float, b: float) -> float:
    """Smallest absolute difference between two bearings, 0..180."""
    d = abs(a - b) % 360.0
    return 360.0 - d if d > 180.0 else d


class LocalProjection:
    """Equirectangular projection centred on a reference latitude."""

    def __init__(self, ref_lat: float, ref_lon: float):
        self.ref_lat = ref_lat
        self.ref_lon = ref_lon
        self.kx = math.cos(math.radians(ref_lat)) * math.pi * EARTH_RADIUS_M / 180.0
        self.ky = math.pi * EARTH_RADIUS_M / 180.0

    def to_xy(self, lat: float, lon: float) -> tuple[float, float]:
        return (lon - self.ref_lon) * self.kx, (lat - self.ref_lat) * self.ky

    def to_latlon(self, x: float, y: float) -> tuple[float, float]:
        return y / self.ky + self.ref_lat, x / self.kx + self.ref_lon


def polyline_length_m(coords: list[tuple[float, float]]) -> float:
    """Length of a (lon, lat) polyline in metres."""
    return sum(
        haversine_m(a[1], a[0], b[1], b[0]) for a, b in zip(coords, coords[1:])
    )


def project_onto_segment(px, py, ax, ay, bx, by) -> tuple[float, float, float, float]:
    """Return (distance, t, qx, qy): closest point Q = A + t(B-A), t in [0,1]."""
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
    qx, qy = ax + t * dx, ay + t * dy
    return math.hypot(px - qx, py - qy), t, qx, qy
