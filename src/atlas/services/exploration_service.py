"""Read models for the exploration map and for consumers like Rigsby."""
from __future__ import annotations

import math

from ..core.exploration import exploration_summary
from ..core.familiarity import level_for, levels
from ..core.geo import haversine_m
from ..storage.database import to_iso


class ExplorationService:
    def __init__(self, engine):
        self.e = engine

    def _feature(self, idx: int, fam=None) -> dict:
        e = self.e.network.edges[idx]
        count = fam.traversal_count if fam else 0
        lvl = level_for(count, self.e.settings.familiarity_thresholds)
        return {
            "type": "Feature",
            "properties": {
                "edge_id": e.edge_id,
                "name": e.name,
                "road_type": e.road_type,
                "traversal_count": count,
                "recent_traversal_count": fam.recent_traversal_count if fam else 0,
                "last_travelled_at": to_iso(fam.last_travelled_at) if fam else None,
                "level": lvl.label,
                "colour": lvl.colour,
            },
            "geometry": {"type": "LineString", "coordinates": [list(c) for c in e.geometry]},
        }

    def familiarity_geojson(self, bbox=None) -> dict:
        """Every travelled edge (optionally within a bbox)."""
        net = self.e.network
        fams = self.e.roads.familiarity(thresholds=self.e.settings.familiarity_thresholds)
        feats = []
        for f in fams:
            idx = net.index_of.get(f.edge_id)
            if idx is None:
                continue
            if bbox:
                b = net.edge_bbox[idx]
                if b[2] < bbox[0] or b[0] > bbox[2] or b[3] < bbox[1] or b[1] > bbox[3]:
                    continue
            feats.append(self._feature(idx, f))
        return {"type": "FeatureCollection", "features": feats}

    def network_geojson(self, bbox, limit: int = 6000, unexplored_only: bool = True) -> dict:
        net = self.e.network
        counts = self.e.counts()
        idxs = net.edges_in_bbox(*bbox, limit=limit)
        feats = [
            self._feature(i) for i in idxs
            if not (unexplored_only and counts.get(net.edges[i].edge_id, 0) > 0)
        ]
        return {"type": "FeatureCollection", "features": feats, "truncated": len(idxs) >= limit}

    def road(self, edge_id: str) -> dict | None:
        net = self.e.network
        if not net.has_edge(edge_id):
            return None
        e = net.edge(edge_id)
        fam = next(iter(self.e.roads.familiarity([edge_id], self.e.settings.familiarity_thresholds)), None)
        rev = net.reverse_of(net.index_of[edge_id])
        rev_count = self.e.counts().get(net.edges[rev].edge_id, 0) if rev is not None else None
        feature = self._feature(net.index_of[edge_id], fam)
        feature["properties"].update({
            "source_node": e.source_node, "target_node": e.target_node, "length": round(e.length, 1),
            # Unknown attributes stay null (spec principle 4).
            "surface": e.surface, "width": e.width, "max_speed": e.max_speed, "access": e.access,
            "oneway": e.oneway, "lanes": e.lanes, "osm_id": e.osm_id,
            "reverse_edge_id": net.edges[rev].edge_id if rev is not None else None,
            "reverse_traversal_count": rev_count,
            "history": self.e.roads.edge_history(edge_id, 20),
        })
        return feature

    def roads_near(self, lat: float, lon: float, radius_m: float = 60) -> list[dict]:
        net = self.e.network
        counts = self.e.counts()
        return [
            {"edge_id": net.edges[c.edge_index].edge_id, "name": net.edges[c.edge_index].name,
             "distance_m": round(c.distance_m, 1), "traversal_count": counts.get(net.edges[c.edge_index].edge_id, 0)}
            for c in net.nearby_edges(lat, lon, radius_m)[:10]
        ]

    def area_summary(self, lat: float, lon: float, radius_m: float) -> dict:
        dlat = radius_m / 111_320
        dlon = radius_m / (111_320 * max(0.2, abs(math.cos(math.radians(lat)))))
        bbox = (lon - dlon, lat - dlat, lon + dlon, lat + dlat)
        summary = exploration_summary(self.e.network, self.e.counts(), self.e.settings.familiarity_thresholds, bbox)
        summary["area"] = {"lat": lat, "lon": lon, "radius_m": radius_m, "shape": "bounding box"}
        return summary

    def stats(self) -> dict:
        e = self.e
        totals = e.roads.totals()
        counts = e.counts()
        # City-wide coverage walks every edge; reuse it until familiarity changes.
        cached = getattr(self, "_summary_cache", None)
        if cached is not None and cached[0] is counts:
            summary = cached[1]
        else:
            summary = exploration_summary(e.network, counts, e.settings.familiarity_thresholds)
            self._summary_cache = (counts, summary)
        routes = e.routes.list_routes()
        return {
            "rides": len(e.rides.list(limit=1_000_000)),
            "observations": e.gps.count(),
            "edges_travelled": totals["edges"],
            "edge_traversals": totals["passes"],
            "well_known_edges": totals["well_known"],
            "routes": len(routes),
            "familiar_routes": sum(1 for r in routes if r.traversal_count >= e.settings.route_familiar_threshold),
            "coverage": summary,
            "levels": [vars(l) for l in levels(e.settings.familiarity_thresholds)],
        }

    def route_dict(self, route, with_geometry: bool = True) -> dict:
        s = self.e.settings
        d = {
            "id": route.id,
            "name": route.name,
            "origin": {"lat": route.origin[0], "lon": route.origin[1]},
            "destination": {"lat": route.destination[0], "lon": route.destination[1]},
            "edge_count": len(route.ordered_edge_ids),
            "length_m": round(route.length_m, 1),
            "traversal_count": route.traversal_count,
            "familiar": route.traversal_count >= s.route_familiar_threshold,
            "last_travelled_at": to_iso(route.last_travelled_at),
            "created_at": to_iso(route.created_at),
            "group_key": route.group_key,
            "straight_line_m": round(haversine_m(*route.origin, *route.destination)),
        }
        if with_geometry:
            d["ordered_edge_ids"] = route.ordered_edge_ids
            d["geometry"] = self.e.routing.edges_geometry(route.ordered_edge_ids)
            d["traversals"] = self.e.routes.route_traversals(route.id)
        return d
