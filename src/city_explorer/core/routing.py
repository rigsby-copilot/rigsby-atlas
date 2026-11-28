"""Mode-aware routing over the road network (spec 3.7, 3.8).

    edge_cost = travel_time * quality_factor * narrow_factor * familiarity_factor

* ``travel_time`` uses the tagged ``maxspeed`` when present, otherwise a
  conservative urban default per road type. The default is a model
  assumption about speed, never written back as a road attribute.
* ``quality_factor`` / ``narrow_factor`` apply only when surface / width
  are actually known. Unknown attributes are neutral (spec principle 4).
* ``familiarity_factor`` depends on the navigation mode.

Exploration, familiar and balanced modes are bounded by a detour guard:
if the preferred route is too much slower than the fastest route, the
preference weight is relaxed step by step until the route is acceptable.
"""
from __future__ import annotations

from enum import Enum

import networkx as nx
import numpy as np

from .familiarity import familiarity_score
from .models import PlannedPath
from .network import RoadNetwork


class NavigationMode(str, Enum):
    FAMILIAR = "familiar"
    EXPLORATION = "exploration"
    NORMAL = "normal"
    BALANCED = "balanced"  # spec "familiarity-aware navigation"


# Urban Bengaluru defaults, km/h (assumptions for travel-time estimates).
DEFAULT_SPEED_KMH = {
    "motorway": 60, "motorway_link": 40, "trunk": 45, "trunk_link": 35,
    "primary": 35, "primary_link": 30, "secondary": 30, "secondary_link": 25,
    "tertiary": 25, "tertiary_link": 22, "unclassified": 20, "residential": 18,
    "living_street": 10, "service": 12, "road": 20,
}
UNPAVED = {"unpaved", "dirt", "gravel", "ground", "sand", "mud", "compacted", "earth", "grass", "fine_gravel"}
NO_ACCESS = {"no", "private", "military", "emergency"}

# (mode) -> (initial preference weight, detour ratio setting name)
MODE_WEIGHTS = {
    NavigationMode.NORMAL: (0.0, None),
    NavigationMode.FAMILIAR: (1.5, "familiar_max_detour_ratio"),
    NavigationMode.BALANCED: (0.5, "balanced_max_detour_ratio"),
    NavigationMode.EXPLORATION: (2.0, "exploration_max_detour_ratio"),
}


class NoRoute(Exception):
    pass


def base_arrays(network: RoadNetwork):
    """Per-edge travel time (s), quality multiplier and accessibility. Cached."""
    cached = getattr(network, "_routing_arrays", None)
    if cached is not None:
        return cached
    n = len(network.edges)
    time_s = np.empty(n)
    quality = np.ones(n)
    accessible = np.ones(n, dtype=bool)
    for i, e in enumerate(network.edges):
        default = DEFAULT_SPEED_KMH.get(e.road_type or "", 18)
        speed = min(e.max_speed * 0.75, default * 1.4) if e.max_speed else default
        time_s[i] = e.length / (max(speed, 5.0) / 3.6)
        if e.surface and e.surface.lower() in UNPAVED:
            quality[i] *= 1.5
        if e.width is not None and e.width < 4.0:
            quality[i] *= 1.15
        if e.access and e.access.lower() in NO_ACCESS:
            accessible[i] = False
    network._routing_arrays = (time_s, quality, accessible)
    return network._routing_arrays


def familiarity_array(network: RoadNetwork, counts: dict[str, int], well_known: int) -> np.ndarray:
    f = np.zeros(len(network.edges))
    for edge_id, c in counts.items():
        i = network.index_of.get(edge_id)
        if i is not None:
            f[i] = familiarity_score(c, well_known)
    return f


def edge_weights(network, mode: NavigationMode, fam: np.ndarray, weight: float | None = None) -> np.ndarray:
    time_s, quality, accessible = base_arrays(network)
    if weight is None:
        weight = MODE_WEIGHTS[mode][0]
    w = time_s * quality
    if mode in (NavigationMode.FAMILIAR, NavigationMode.BALANCED):
        w = w * (1.0 + weight * (1.0 - fam))
    elif mode == NavigationMode.EXPLORATION:
        w = w * (1.0 + weight * fam)
    return np.where(accessible, w, np.inf)


def shortest_path_nodes(network: RoadNetwork, source: int, target: int, weights: np.ndarray):
    def wfn(u, v, d):
        x = weights[d["eid"]]
        return None if not np.isfinite(x) else float(x)

    try:
        cost, nodes = nx.bidirectional_dijkstra(network.graph, source, target, weight=wfn)
    except (nx.NetworkXNoPath, nx.NodeNotFound) as exc:
        raise NoRoute(str(exc)) from exc
    return cost, nodes


def describe_path(network, edge_indices, cost, mode, fam: np.ndarray) -> PlannedPath:
    time_s, _, _ = base_arrays(network)
    length = network.path_length(edge_indices)
    familiar_len = sum(network.lengths[i] for i in edge_indices if fam[i] > 0)
    return PlannedPath(
        edge_ids=[network.edges[i].edge_id for i in edge_indices],
        length_m=round(length, 1),
        travel_time_s=round(float(sum(time_s[i] for i in edge_indices)), 1),
        cost=round(float(cost), 1),
        mode=mode.value,
        familiar_fraction=round(familiar_len / length, 3) if length else 0.0,
        unexplored_fraction=round(1 - familiar_len / length, 3) if length else 0.0,
    )


def plan_route(
    network: RoadNetwork,
    source_node: int,
    target_node: int,
    mode: NavigationMode,
    counts: dict[str, int],
    settings,
) -> PlannedPath:
    well_known = settings.familiarity_thresholds[-1]
    fam = familiarity_array(network, counts, well_known)
    time_s, _, _ = base_arrays(network)
    if source_node == target_node:
        return PlannedPath([], 0.0, 0.0, 0.0, mode.value)

    initial, ratio_name = MODE_WEIGHTS[mode]
    if ratio_name is None:
        cost, nodes = shortest_path_nodes(network, source_node, target_node, edge_weights(network, mode, fam))
        return describe_path(network, network.path_edges_from_nodes(nodes), cost, mode, fam)

    _, fastest_nodes = shortest_path_nodes(
        network, source_node, target_node, edge_weights(network, NavigationMode.NORMAL, fam))
    fastest_time = sum(time_s[i] for i in network.path_edges_from_nodes(fastest_nodes))
    max_ratio = getattr(settings, ratio_name)
    notes = []
    for weight in (initial, initial / 2, initial / 4, initial / 8):
        cost, nodes = shortest_path_nodes(
            network, source_node, target_node, edge_weights(network, mode, fam, weight))
        edges = network.path_edges_from_nodes(nodes)
        t = sum(time_s[i] for i in edges)
        if fastest_time == 0 or t <= max_ratio * fastest_time:
            path = describe_path(network, edges, cost, mode, fam)
            if weight != initial:
                notes.append(f"preference relaxed to {weight:g} to stay within {max_ratio}x of fastest time")
            path.notes = notes
            return path
    path = describe_path(network, network.path_edges_from_nodes(fastest_nodes), 0.0, mode, fam)
    path.notes = ["no preferred route within the detour limit; using the fastest route"]
    return path
