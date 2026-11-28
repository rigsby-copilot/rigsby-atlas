"""Shared fixtures: a small synthetic street grid near Bengaluru, so tests
never need OpenStreetMap or the network."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import networkx as nx
import pytest

from city_explorer.config import Settings
from city_explorer.core.network import RoadNetwork, make_edge_id
from city_explorer.services.engine import Engine
from city_explorer.storage.database import Database
from city_explorer.tools.synth import synth_track

BASE_LAT, BASE_LON = 12.95, 77.58
STEP = 0.001  # ~110 m between intersections
N = 8  # 8x8 intersections


def node(i: int, j: int) -> int:
    """i = row (north), j = column (east)."""
    return i * 100 + j


def build_grid(n: int = N) -> nx.MultiDiGraph:
    g = nx.MultiDiGraph()
    for i in range(n):
        for j in range(n):
            g.add_node(node(i, j), y=BASE_LAT + i * STEP, x=BASE_LON + j * STEP)
    for i in range(n):
        for j in range(n):
            for di, dj in ((0, 1), (1, 0)):
                ii, jj = i + di, j + dj
                if ii < n and jj < n:
                    road = "primary" if i == 0 or j == 0 else "residential"
                    for a, b in ((node(i, j), node(ii, jj)), (node(ii, jj), node(i, j))):
                        g.add_edge(a, b, key=0, highway=road, name=f"Road {i}-{j}-{di}{dj}")
    return g


def eid(a: tuple[int, int], b: tuple[int, int]) -> str:
    return make_edge_id(node(*a), node(*b), 0)


def path_edges(*cells: tuple[int, int]) -> list[str]:
    """Edge ids along straight grid moves between the given intersections."""
    out = []
    for (i1, j1), (i2, j2) in zip(cells, cells[1:]):
        assert i1 == i2 or j1 == j2, "only straight segments"
        di = (i2 > i1) - (i2 < i1)
        dj = (j2 > j1) - (j2 < j1)
        i, j = i1, j1
        while (i, j) != (i2, j2):
            out.append(eid((i, j), (i + di, j + dj)))
            i, j = i + di, j + dj
    return out


@pytest.fixture(scope="session")
def network() -> RoadNetwork:
    return RoadNetwork.from_networkx(build_grid())


@pytest.fixture()
def settings(tmp_path) -> Settings:
    s = Settings()
    s.db_path = tmp_path / "test.db"
    s.route_min_journey_m = 300.0
    s.recent_window_days = 100_000  # synthetic rides are dated 2026; keep them "recent"
    return s


@pytest.fixture()
def engine(network, settings) -> Engine:
    return Engine(network, settings, Database(settings.db_path))


@pytest.fixture()
def make_track(network):
    def _make(edges, ride_id="r", start=None, **kw):
        return synth_track(network, edges, ride_id=ride_id,
                           start=start or datetime(2026, 11, 20, 9, tzinfo=timezone.utc), **kw)
    return _make


def day(n: int) -> datetime:
    return datetime(2026, 11, 1, 9, tzinfo=timezone.utc) + timedelta(days=n)
