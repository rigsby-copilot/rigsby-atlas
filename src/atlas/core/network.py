"""Provider-independent road network with a fast spatial index.

``RoadNetwork`` is the engine's only view of the road graph. It can be built
from any NetworkX MultiDiGraph that follows the OSMnx conventions (nodes carry
``x``/``y`` in lon/lat, edges carry ``length`` and optionally ``geometry``), so
tests can use tiny synthetic graphs and production can use OpenStreetMap.
"""
from __future__ import annotations

import math
import pickle
import re
from dataclasses import dataclass
from pathlib import Path

import networkx as nx
import numpy as np

from .geo import LocalProjection, angle_diff, bearing_deg, polyline_length_m
from .models import RoadEdge

CELL_M = 100.0  # spatial index cell size; segments are split to <= this length
CACHE_VERSION = 3


def make_edge_id(u: int, v: int, key: int) -> str:
    return f"{u}-{v}-{key}"


def _first(value):
    if isinstance(value, (list, tuple)):
        return value[0] if value else None
    return value


def _as_str(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    if isinstance(value, float) and math.isnan(value):
        return None
    return str(value)


def _parse_float(value) -> float | None:
    """Parse OSM numeric tags like '12', '12 m', '3.5'. Unknown -> None."""
    value = _first(value)
    if value is None:
        return None
    match = re.search(r"\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None


def _parse_speed(value) -> float | None:
    value = _first(value)
    if value is None:
        return None
    text = str(value).lower()
    number = _parse_float(text)
    if number is None:
        return None
    return number * 1.609344 if "mph" in text else number


def _parse_bool(value) -> bool | None:
    value = _first(value)
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    return str(value).lower() in ("true", "yes", "1", "-1")


@dataclass
class NearbyEdge:
    edge_index: int
    distance_m: float
    fraction: float  # position along the whole edge, 0..1
    bearing: float  # bearing of the edge at the closest point
    point: tuple[float, float]  # closest point (lat, lon)


class RoadNetwork:
    def __init__(self, edges: list[RoadEdge], node_coords: dict[int, tuple[float, float]]):
        self.edges = edges
        self.node_coords = node_coords  # node -> (lat, lon)
        self.index_of = {e.edge_id: i for i, e in enumerate(edges)}
        lats = [c[0] for c in node_coords.values()] or [0.0]
        lons = [c[1] for c in node_coords.values()] or [0.0]
        self.proj = LocalProjection(sum(lats) / len(lats), sum(lons) / len(lons))
        self._build_graph()
        self._build_spatial_index()

    # ------------------------------------------------------------------ build
    @classmethod
    def from_networkx(cls, graph: nx.MultiDiGraph) -> "RoadNetwork":
        node_coords = {
            int(n): (float(d["y"]), float(d["x"])) for n, d in graph.nodes(data=True)
        }
        edges: list[RoadEdge] = []
        for u, v, k, d in graph.edges(keys=True, data=True):
            u, v, k = int(u), int(v), int(k)
            geom = d.get("geometry")
            if geom is not None and hasattr(geom, "coords"):
                coords = tuple((float(x), float(y)) for x, y in geom.coords)
            elif isinstance(geom, (list, tuple)) and geom:
                coords = tuple((float(x), float(y)) for x, y in geom)
            else:
                (ulat, ulon), (vlat, vlon) = node_coords[u], node_coords[v]
                coords = ((ulon, ulat), (vlon, vlat))
            length = d.get("length")
            length = float(length) if length is not None else polyline_length_m(list(coords))
            lanes = _parse_float(d.get("lanes"))
            edges.append(RoadEdge(
                edge_id=make_edge_id(u, v, k),
                source_node=u,
                target_node=v,
                key=k,
                geometry=coords,
                length=length,
                road_type=_as_str(_first(d.get("highway"))),
                name=_as_str(d.get("name")),
                surface=_as_str(_first(d.get("surface"))),
                width=_parse_float(d.get("width")),
                max_speed=_parse_speed(d.get("maxspeed")),
                access=_as_str(_first(d.get("access"))),
                oneway=_parse_bool(d.get("oneway")),
                lanes=int(lanes) if lanes is not None else None,
                osm_id=_as_str(d.get("osmid")),
            ))
        return cls(edges, node_coords)

    def _build_graph(self) -> None:
        """A lean DiGraph for routing: one edge per (u, v), the shortest one."""
        g = nx.DiGraph()
        g.add_nodes_from(self.node_coords)
        self.out_edges: dict[int, list[int]] = {}
        self.in_edges: dict[int, list[int]] = {}
        best: dict[tuple[int, int], int] = {}
        for i, e in enumerate(self.edges):
            self.out_edges.setdefault(e.source_node, []).append(i)
            self.in_edges.setdefault(e.target_node, []).append(i)
            pair = (e.source_node, e.target_node)
            if pair not in best or e.length < self.edges[best[pair]].length:
                best[pair] = i
        for (u, v), i in best.items():
            g.add_edge(u, v, eid=i)
        self.graph = g
        self.lengths = np.array([e.length for e in self.edges], dtype=float)

    def _build_spatial_index(self) -> None:
        ax, ay, bx, by, owner, start_frac, end_frac = [], [], [], [], [], [], []
        bbox = np.empty((len(self.edges), 4), dtype=float)
        to_xy = self.proj.to_xy
        for i, e in enumerate(self.edges):
            pts = [to_xy(lat, lon) for lon, lat in e.geometry]
            lons = [c[0] for c in e.geometry]
            lats = [c[1] for c in e.geometry]
            bbox[i] = (min(lons), min(lats), max(lons), max(lats))
            seg_lengths = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]
            total = sum(seg_lengths) or 1.0
            acc = 0.0
            for (x1, y1), (x2, y2), seg_len in zip(pts, pts[1:], seg_lengths):
                pieces = max(1, math.ceil(seg_len / CELL_M))
                for p in range(pieces):
                    t1, t2 = p / pieces, (p + 1) / pieces
                    ax.append(x1 + (x2 - x1) * t1)
                    ay.append(y1 + (y2 - y1) * t1)
                    bx.append(x1 + (x2 - x1) * t2)
                    by.append(y1 + (y2 - y1) * t2)
                    owner.append(i)
                    start_frac.append((acc + seg_len * t1) / total)
                    end_frac.append((acc + seg_len * t2) / total)
                acc += seg_len
        self.edge_bbox = bbox
        self.seg_ax = np.array(ax)
        self.seg_ay = np.array(ay)
        self.seg_bx = np.array(bx)
        self.seg_by = np.array(by)
        self.seg_owner = np.array(owner, dtype=np.int64)
        self.seg_f0 = np.array(start_frac)
        self.seg_f1 = np.array(end_frac)
        mx = (self.seg_ax + self.seg_bx) / 2
        my = (self.seg_ay + self.seg_by) / 2
        keys = self._cell_key(np.floor(mx / CELL_M), np.floor(my / CELL_M))
        order = np.argsort(keys, kind="stable")
        self.cell_keys = keys[order]
        self.cell_order = order

    @staticmethod
    def _cell_key(cx, cy):
        return (np.asarray(cx, dtype=np.int64) + 1_000_000) * 2_000_003 + (
            np.asarray(cy, dtype=np.int64) + 1_000_000
        )

    # ---------------------------------------------------------------- caching
    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as fh:
            pickle.dump((CACHE_VERSION, self), fh, protocol=pickle.HIGHEST_PROTOCOL)

    @staticmethod
    def load(path: Path) -> "RoadNetwork | None":
        try:
            with open(path, "rb") as fh:
                version, network = pickle.load(fh)
        except (OSError, EOFError, pickle.UnpicklingError, ValueError, AttributeError, ImportError):
            return None
        return network if version == CACHE_VERSION else None

    # ---------------------------------------------------------------- queries
    def edge(self, edge_id: str) -> RoadEdge:
        return self.edges[self.index_of[edge_id]]

    def has_edge(self, edge_id: str) -> bool:
        return edge_id in self.index_of

    def nearby_edges(self, lat: float, lon: float, radius_m: float) -> list[NearbyEdge]:
        """All edges within ``radius_m``, closest first (one entry per edge)."""
        px, py = self.proj.to_xy(lat, lon)
        reach = radius_m + CELL_M / 2
        cx0, cx1 = math.floor((px - reach) / CELL_M), math.floor((px + reach) / CELL_M)
        cy0, cy1 = math.floor((py - reach) / CELL_M), math.floor((py + reach) / CELL_M)
        chunks = []
        for cx in range(cx0, cx1 + 1):
            ky = self._cell_key(np.full(cy1 - cy0 + 1, cx), np.arange(cy0, cy1 + 1))
            lo = np.searchsorted(self.cell_keys, ky, side="left")
            hi = np.searchsorted(self.cell_keys, ky, side="right")
            for a, b in zip(lo, hi):
                if b > a:
                    chunks.append(self.cell_order[a:b])
        if not chunks:
            return []
        idx = np.concatenate(chunks)
        ax, ay, bx, by = self.seg_ax[idx], self.seg_ay[idx], self.seg_bx[idx], self.seg_by[idx]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        with np.errstate(invalid="ignore", divide="ignore"):
            t = np.where(seg2 > 0, ((px - ax) * dx + (py - ay) * dy) / seg2, 0.0)
        t = np.clip(t, 0.0, 1.0)
        qx, qy = ax + t * dx, ay + t * dy
        dist = np.hypot(px - qx, py - qy)
        keep = dist <= radius_m
        if not keep.any():
            return []
        idx, dist, t, qx, qy, dx, dy = idx[keep], dist[keep], t[keep], qx[keep], qy[keep], dx[keep], dy[keep]
        order = np.argsort(dist, kind="stable")
        seen: set[int] = set()
        result: list[NearbyEdge] = []
        for j in order:
            e = int(self.seg_owner[idx[j]])
            if e in seen:
                continue
            seen.add(e)
            frac = self.seg_f0[idx[j]] + (self.seg_f1[idx[j]] - self.seg_f0[idx[j]]) * t[j]
            bearing = (math.degrees(math.atan2(dx[j], dy[j])) + 360.0) % 360.0
            result.append(NearbyEdge(
                edge_index=e,
                distance_m=float(dist[j]),
                fraction=float(frac),
                bearing=bearing,
                point=self.proj.to_latlon(float(qx[j]), float(qy[j])),
            ))
        return result

    def edges_in_bbox(self, min_lon, min_lat, max_lon, max_lat, limit: int | None = None) -> list[int]:
        b = self.edge_bbox
        mask = (b[:, 2] >= min_lon) & (b[:, 0] <= max_lon) & (b[:, 3] >= min_lat) & (b[:, 1] <= max_lat)
        idx = np.nonzero(mask)[0]
        if limit is not None and len(idx) > limit:
            # Prefer major roads when the viewport holds too many edges.
            idx = sorted(idx, key=lambda i: _ROAD_RANK.get(self.edges[i].road_type or "", 9))[:limit]
        return [int(i) for i in idx]

    def nearest_node(self, lat: float, lon: float, radius_m: float = 500.0) -> int | None:
        near = self.nearby_edges(lat, lon, radius_m)
        if not near:
            return None
        e = self.edges[near[0].edge_index]
        return e.target_node if near[0].fraction >= 0.5 else e.source_node

    def edge_bearing(self, edge_index: int) -> float:
        g = self.edges[edge_index].geometry
        return bearing_deg(g[0][1], g[0][0], g[-1][1], g[-1][0])

    def heading_agreement(self, edge_bearing: float, heading: float) -> float:
        """0 when aligned, 1 when opposite."""
        return angle_diff(edge_bearing, heading) / 180.0

    def successors(self, edge_index: int) -> list[int]:
        return self.out_edges.get(self.edges[edge_index].target_node, [])

    def is_connected(self, from_index: int, to_index: int) -> bool:
        return self.edges[from_index].target_node == self.edges[to_index].source_node

    def reverse_of(self, edge_index: int) -> int | None:
        e = self.edges[edge_index]
        for j in self.out_edges.get(e.target_node, []):
            if self.edges[j].target_node == e.source_node:
                return j
        return None

    def path_edges_from_nodes(self, nodes: list[int]) -> list[int]:
        return [self.graph[u][v]["eid"] for u, v in zip(nodes, nodes[1:])]

    def path_length(self, edge_indices) -> float:
        return float(sum(self.lengths[i] for i in edge_indices))

    def point_at(self, edge_index: int, fraction: float) -> tuple[float, float]:
        """(lat, lon) at a fraction of the way along an edge."""
        geom = self.edges[edge_index].geometry
        if len(geom) == 1 or fraction <= 0:
            return geom[0][1], geom[0][0]
        if fraction >= 1:
            return geom[-1][1], geom[-1][0]
        pts = [self.proj.to_xy(lat, lon) for lon, lat in geom]
        segs = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]
        target = sum(segs) * fraction
        for (a, b), s in zip(zip(pts, pts[1:]), segs):
            if target <= s and s > 0:
                t = target / s
                return self.proj.to_latlon(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            target -= s
        return geom[-1][1], geom[-1][0]


_ROAD_RANK = {
    "motorway": 0, "trunk": 0, "primary": 1, "motorway_link": 1, "trunk_link": 1,
    "secondary": 2, "primary_link": 2, "tertiary": 3, "secondary_link": 3,
    "tertiary_link": 4, "unclassified": 5, "residential": 6, "living_street": 7,
    "service": 8,
}


def load_network(settings, refresh: bool = False, verbose: bool = True) -> RoadNetwork:
    """Load the cached network, converting/downloading the OSM graph if needed."""
    log = print if verbose else (lambda *a, **k: None)
    if not refresh:
        network = RoadNetwork.load(settings.network_cache_path)
        if network is not None:
            log(f"Loaded road network cache ({len(network.edges):,} edges)")
            return network

    import osmnx as ox  # heavy import, only needed when building

    if settings.graphml_path.exists() and not refresh:
        log(f"Reading OSM graph {settings.graphml_path} ...")
        graph = ox.load_graphml(settings.graphml_path)
    else:
        log(f"Downloading {settings.network_type} network for {settings.city} from OpenStreetMap ...")
        ox.settings.use_cache = True
        ox.settings.log_console = verbose
        tags = set(ox.settings.useful_tags_way) | {"surface", "smoothness", "width", "access", "maxspeed"}
        ox.settings.useful_tags_way = list(tags)
        graph = ox.graph_from_place(settings.city, network_type=settings.network_type, simplify=True)
        settings.graphml_path.parent.mkdir(parents=True, exist_ok=True)
        ox.save_graphml(graph, settings.graphml_path)

    log("Building road index ...")
    network = RoadNetwork.from_networkx(graph)
    network.save(settings.network_cache_path)
    log(f"Road network ready: {len(network.node_coords):,} nodes, {len(network.edges):,} directed edges")
    return network
