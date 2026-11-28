"""Choose where and how to rejoin a familiar route (spec 3.6).

Candidates are route nodes *ahead* of the user's progress. One directed
Dijkstra search from the user's position (starting at the far end of the
edge they are on, so no mid-block U-turn is assumed) gives the reachable
cost to every candidate. Each candidate is scored as

    offroute_weight * time_to_candidate + remaining_route_time_from_candidate

i.e. the expected time to the destination when finishing on the familiar
route, with time spent off it weighted up slightly. Unreachable candidates
are discarded, so a point is never chosen just because it is geographically
close.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import networkx as nx
import numpy as np

from .network import RoadNetwork
from .routing import base_arrays


@dataclass
class ReentryPlan:
    path_edge_ids: list[str]
    reentry_position: int  # index into the route where the user rejoins
    reentry_point: tuple[float, float]  # lat, lon
    time_to_reentry_s: float
    distance_to_reentry_m: float
    remaining_route_time_s: float
    score: float
    candidates_evaluated: int
    candidates_unreachable: int
    alternatives: list[dict] = field(default_factory=list)


def plan_reentry(
    network: RoadNetwork,
    route: list[int],
    progress: int | None,
    current_edge_index: int | None,
    current_latlon: tuple[float, float],
    settings,
    max_search_s: float = 1800.0,
) -> ReentryPlan | None:
    if not route:
        return None
    time_s, quality, accessible = base_arrays(network)
    weights = np.where(accessible, time_s * quality, np.inf)

    if current_edge_index is not None:
        source = network.edges[current_edge_index].target_node
    else:
        source = network.nearest_node(*current_latlon)
        if source is None:
            return None

    # Remaining route time from the *start* of each route position to the end.
    route_times = [float(time_s[i]) for i in route]
    remaining = np.cumsum(route_times[::-1])[::-1].tolist() + [0.0]
    start = 0 if progress is None else progress + 1
    cum_len = 0.0
    positions: list[int] = []
    for p in range(start, len(route)):
        positions.append(p)
        cum_len += network.lengths[route[p]]
        if cum_len > settings.reentry_lookahead_m:
            break
    if start < len(route):
        positions.append(len(route))  # the route's final node (destination)
    if not positions:
        return None
    if len(positions) > settings.reentry_max_candidates:
        step = len(positions) / settings.reentry_max_candidates
        sampled = sorted({positions[int(k * step)] for k in range(settings.reentry_max_candidates)})
        positions = sorted(set(sampled) | {positions[-1]})

    def node_at(p: int) -> int:
        return network.edges[route[p]].source_node if p < len(route) else network.edges[route[-1]].target_node

    def wfn(u, v, d):
        x = weights[d["eid"]]
        return None if not np.isfinite(x) else float(x)

    dist, paths = nx.single_source_dijkstra(network.graph, source, cutoff=max_search_s, weight=wfn)

    scored = []
    unreachable = 0
    for p in positions:
        node = node_at(p)
        if node not in dist:
            unreachable += 1
            continue
        t = dist[node]
        score = settings.reentry_offroute_weight * t + remaining[p]
        scored.append((score, p, node, t))
    if not scored:
        return None
    scored.sort()
    score, p, node, t = scored[0]
    path = network.path_edges_from_nodes(paths[node])
    lat, lon = network.node_coords[node]
    return ReentryPlan(
        path_edge_ids=[network.edges[i].edge_id for i in path],
        reentry_position=p,
        reentry_point=(lat, lon),
        time_to_reentry_s=round(t, 1),
        distance_to_reentry_m=round(network.path_length(path), 1),
        remaining_route_time_s=round(remaining[p], 1),
        score=round(score, 1),
        candidates_evaluated=len(positions),
        candidates_unreachable=unreachable,
        alternatives=[
            {"position": q, "time_to_reentry_s": round(tq, 1), "score": round(sq, 1)}
            for sq, q, _, tq in scored[1:4]
        ],
    )
