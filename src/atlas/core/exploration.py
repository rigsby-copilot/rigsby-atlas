"""City exploration summaries (spec 3.1)."""
from __future__ import annotations

from collections import defaultdict

from .familiarity import level_for
from .network import RoadNetwork


def _undirected_key(network: RoadNetwork, idx: int) -> tuple:
    e = network.edges[idx]
    a, b = sorted((e.source_node, e.target_node))
    return a, b


def exploration_summary(
    network: RoadNetwork,
    counts: dict[str, int],
    thresholds=(1, 3, 6, 10),
    bbox: tuple[float, float, float, float] | None = None,
) -> dict:
    """Coverage of the road network, overall and per road type.

    Coverage is measured on *undirected* road length so that travelling a
    two-way street in one direction counts the street as explored, while the
    per-edge traversal counts stay directional.
    """
    indices = network.edges_in_bbox(*bbox) if bbox else range(len(network.edges))
    road_len: dict[tuple, float] = {}
    road_type: dict[tuple, str] = {}
    explored: set[tuple] = set()
    levels_len: dict[str, float] = defaultdict(float)
    best_count: dict[tuple, int] = defaultdict(int)
    for i in indices:
        key = _undirected_key(network, i)
        e = network.edges[i]
        road_len[key] = max(road_len.get(key, 0.0), e.length)
        road_type[key] = e.road_type or "unknown"
        c = counts.get(e.edge_id, 0)
        if c > 0:
            explored.add(key)
            best_count[key] = max(best_count[key], c)
    total = sum(road_len.values())
    explored_len = sum(road_len[k] for k in explored)
    by_type: dict[str, dict[str, float]] = defaultdict(lambda: {"total_km": 0.0, "explored_km": 0.0})
    for k, length in road_len.items():
        by_type[road_type[k]]["total_km"] += length / 1000
        if k in explored:
            by_type[road_type[k]]["explored_km"] += length / 1000
        levels_len[level_for(best_count.get(k, 0), thresholds).label] += length / 1000
    return {
        "total_road_km": round(total / 1000, 2),
        "explored_road_km": round(explored_len / 1000, 2),
        "explored_fraction": round(explored_len / total, 5) if total else 0.0,
        "roads_explored": len(explored),
        "roads_total": len(road_len),
        "by_road_type": {
            t: {
                "total_km": round(v["total_km"], 2),
                "explored_km": round(v["explored_km"], 2),
                "explored_fraction": round(v["explored_km"] / v["total_km"], 5) if v["total_km"] else 0.0,
            }
            for t, v in sorted(by_type.items(), key=lambda kv: -kv[1]["total_km"])
        },
        "km_by_familiarity": {k: round(v, 2) for k, v in levels_len.items()},
    }
