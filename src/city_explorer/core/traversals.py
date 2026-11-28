"""Turn a matched observation sequence into edge traversals and journeys.

A traversal is one pass through a directed edge, not one GPS observation:
consecutive observations on the same edge collapse into a single traversal,
while leaving an edge and coming back later counts again.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import networkx as nx

from .geo import haversine_m
from .models import EdgeTraversal, GPSObservation, Journey, MatchResult
from .network import RoadNetwork


@dataclass
class _Visit:
    edge_index: int
    first: GPSObservation
    last: GPSObservation
    count: int
    inferred: bool = False


def _runs(network, observations, matches, max_gap_s):
    """Split matched points into runs that break on long gaps."""
    runs: list[list[tuple[int, GPSObservation]]] = []
    current: list[tuple[int, GPSObservation]] = []
    last_time: datetime | None = None
    for obs, m in zip(observations, matches):
        if m.edge_id is None or not network.has_edge(m.edge_id):
            continue
        if last_time is not None and (obs.recorded_at - last_time).total_seconds() > max_gap_s:
            if current:
                runs.append(current)
            current = []
        current.append((network.index_of[m.edge_id], obs))
        last_time = obs.recorded_at
    if current:
        runs.append(current)
    return runs


def _compress(run) -> list[_Visit]:
    visits: list[_Visit] = []
    for idx, obs in run:
        if visits and visits[-1].edge_index == idx:
            visits[-1].last = obs
            visits[-1].count += 1
        else:
            visits.append(_Visit(idx, obs, obs, 1))
    return visits


def _denoise(network: RoadNetwork, visits: list[_Visit]) -> list[_Visit]:
    """Remove single-observation blips that GPS drift produces."""
    changed = True
    while changed and len(visits) >= 3:
        changed = False
        out: list[_Visit] = [visits[0]]
        i = 1
        while i < len(visits) - 1:
            prev, cur, nxt = out[-1], visits[i], visits[i + 1]
            if cur.count == 1 and prev.edge_index == nxt.edge_index:
                # A, X, A  ->  A
                prev.last = nxt.last
                prev.count += cur.count + nxt.count
                i += 2
                changed = True
                continue
            if (
                cur.count == 1
                and not network.is_connected(prev.edge_index, cur.edge_index)
                and not network.is_connected(cur.edge_index, nxt.edge_index)
                and network.is_connected(prev.edge_index, nxt.edge_index)
            ):
                i += 1  # disconnected blip between two connected edges
                changed = True
                continue
            out.append(cur)
            i += 1
        out.extend(visits[i:])
        visits = out
    return visits


def _fill_gaps(network: RoadNetwork, visits: list[_Visit], settings) -> list[_Visit]:
    """Insert short network paths between consecutive non-adjacent edges.

    At typical 1 Hz sampling a vehicle can cross a short edge (e.g. an
    intersection stub) without any observation landing on it. Gaps are filled
    only when a short, plausible path exists; otherwise the run stays broken.
    """
    if not settings.gap_fill_enabled or len(visits) < 2:
        return visits
    out = [visits[0]]
    for nxt in visits[1:]:
        prev = out[-1]
        pe, ne = network.edges[prev.edge_index], network.edges[nxt.edge_index]
        if pe.target_node != ne.source_node:
            straight = haversine_m(
                prev.last.latitude, prev.last.longitude, nxt.first.latitude, nxt.first.longitude
            )
            limit = min(settings.gap_fill_max_m, settings.gap_fill_max_ratio * straight + 50.0)
            try:
                length, nodes = nx.single_source_dijkstra(
                    network.graph, pe.target_node, ne.source_node, cutoff=limit,
                    weight=lambda u, v, d: network.lengths[d["eid"]],
                )
            except (nx.NetworkXNoPath, nx.NodeNotFound):
                nodes = None
            if nodes and len(nodes) >= 2:
                path = network.path_edges_from_nodes(nodes)
                t0, t1 = prev.last.recorded_at, nxt.first.recorded_at
                for k, idx in enumerate(path):
                    frac = (k + 1) / (len(path) + 1)
                    synthetic = GPSObservation(
                        id="", ride_id=prev.last.ride_id, latitude=0.0, longitude=0.0,
                        recorded_at=t0 + (t1 - t0) * frac,
                    )
                    out.append(_Visit(idx, synthetic, synthetic, 0, inferred=True))
        out.append(nxt)
    return out


def extract_traversals(
    network: RoadNetwork,
    observations: list[GPSObservation],
    matches: list[MatchResult],
    settings,
) -> list[EdgeTraversal]:
    traversals: list[EdgeTraversal] = []
    for run in _runs(network, observations, matches, settings.max_gap_seconds):
        visits = _fill_gaps(network, _denoise(network, _compress(run)), settings)
        for v in visits:
            traversals.append(EdgeTraversal(
                edge_id=network.edges[v.edge_index].edge_id,
                entered_at=v.first.recorded_at,
                exited_at=v.last.recorded_at,
                observation_count=v.count,
                inferred=v.inferred,
            ))
    return traversals


def find_stops(observations: list[GPSObservation], radius_m: float, min_duration_s: float):
    """Return (start, end) times of stretches where the user stayed in place."""
    stops = []
    i = 0
    n = len(observations)
    while i < n:
        anchor = observations[i]
        j = i
        while (
            j + 1 < n
            and haversine_m(anchor.latitude, anchor.longitude,
                            observations[j + 1].latitude, observations[j + 1].longitude) <= radius_m
        ):
            j += 1
        if (observations[j].recorded_at - anchor.recorded_at).total_seconds() >= min_duration_s:
            stops.append((anchor.recorded_at, observations[j].recorded_at))
            i = j + 1
        else:
            i += 1
    return stops


def split_journeys(
    network: RoadNetwork,
    ride_id: str,
    observations: list[GPSObservation],
    traversals: list[EdgeTraversal],
    settings,
) -> list[Journey]:
    """Split a ride's traversals at long stops and long recording gaps."""
    if not traversals:
        return []
    boundaries = [start for start, _ in find_stops(
        observations, 60.0, settings.journey_split_stop_seconds)]
    groups: list[list[EdgeTraversal]] = [[]]
    b = 0
    prev: EdgeTraversal | None = None
    for t in traversals:
        new_group = False
        while b < len(boundaries) and t.entered_at >= boundaries[b]:
            b += 1
            new_group = True
        if prev is not None and (t.entered_at - prev.exited_at) > timedelta(
            seconds=settings.journey_split_stop_seconds
        ):
            new_group = True
        if new_group and groups[-1]:
            groups.append([])
        groups[-1].append(t)
        prev = t
    journeys = []
    for i, group in enumerate(g for g in groups if g):
        # Collapse immediate repeats of the same edge (stop on an edge, resume).
        edge_ids: list[str] = []
        for t in group:
            if not edge_ids or edge_ids[-1] != t.edge_id:
                edge_ids.append(t.edge_id)
        first, last = network.edge(edge_ids[0]), network.edge(edge_ids[-1])
        journeys.append(Journey(
            ride_id=ride_id,
            index=i,
            started_at=group[0].entered_at,
            ended_at=group[-1].exited_at,
            edge_ids=edge_ids,
            origin=(first.geometry[0][1], first.geometry[0][0]),
            destination=(last.geometry[-1][1], last.geometry[-1][0]),
            length_m=sum(network.edge(e).length for e in edge_ids),
        ))
    return journeys


def ride_distance_m(observations: list[GPSObservation], max_accuracy_m: float) -> float:
    pts = [o for o in observations if o.accuracy is None or o.accuracy <= max_accuracy_m]
    return sum(
        haversine_m(a.latitude, a.longitude, b.latitude, b.longitude) for a, b in zip(pts, pts[1:])
    )
