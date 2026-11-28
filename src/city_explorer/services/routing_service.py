from __future__ import annotations

from ..core.models import PlannedPath
from ..core.routing import NavigationMode, NoRoute, plan_route


class LocationNotOnNetwork(ValueError):
    pass


class RoutingService:
    def __init__(self, engine):
        self.e = engine

    def node_for(self, lat: float, lon: float, radius_m: float = 400.0) -> int:
        node = self.e.network.nearest_node(lat, lon, radius_m)
        if node is None:
            raise LocationNotOnNetwork(f"no road within {radius_m:.0f} m of the given point")
        return node

    def plan(self, origin: tuple[float, float], destination: tuple[float, float], mode: NavigationMode,
             source_node: int | None = None) -> PlannedPath:
        src = source_node if source_node is not None else self.node_for(*origin)
        dst = self.node_for(*destination)
        return plan_route(self.e.network, src, dst, mode, self.e.counts(), self.e.settings)

    def compare(self, origin, destination) -> dict[str, dict]:
        out = {}
        for mode in NavigationMode:
            try:
                out[mode.value] = self.path_dict(self.plan(origin, destination, mode))
            except NoRoute as exc:
                out[mode.value] = {"error": str(exc)}
        return out

    def path_dict(self, path: PlannedPath, with_geometry: bool = True) -> dict:
        net = self.e.network
        d = {
            "mode": path.mode,
            "edge_ids": path.edge_ids,
            "length_m": path.length_m,
            "travel_time_s": path.travel_time_s,
            "familiar_fraction": path.familiar_fraction,
            "unexplored_fraction": path.unexplored_fraction,
            "notes": path.notes,
        }
        if with_geometry:
            d["geometry"] = self.edges_geometry(path.edge_ids)
        return d

    def edges_geometry(self, edge_ids: list[str]) -> dict:
        net = self.e.network
        coords: list[list[float]] = []
        for eid in edge_ids:
            if not net.has_edge(eid):
                continue
            pts = [list(c) for c in net.edge(eid).geometry]
            coords.extend(pts if not coords else pts[1:])
        return {"type": "LineString", "coordinates": coords}


__all__ = ["RoutingService", "LocationNotOnNetwork", "NoRoute"]
