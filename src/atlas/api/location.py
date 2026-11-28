"""Current position, roads, familiarity, exploration stats and stored routes."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..core.models import RideStatus
from ..storage.database import to_iso, utcnow
from .deps import engine_of, run

router = APIRouter(tags=["roads & routes"])


def _bbox(raw: str | None):
    if not raw:
        return None
    try:
        parts = tuple(float(x) for x in raw.split(","))
    except ValueError as exc:
        raise HTTPException(422, "bbox must be min_lon,min_lat,max_lon,max_lat") from exc
    if len(parts) != 4:
        raise HTTPException(422, "bbox must be min_lon,min_lat,max_lon,max_lat")
    return parts


@router.get("/location/latest")
async def latest_location(request: Request):
    """The most recent GPS fix from any source, and which ride (if any) is recording now.
    Clients use it as "where the user is"; check age_s before trusting it as the current position."""
    e = engine_of(request)
    obs = await run(e.gps.latest)
    open_rides = [r for status in (RideStatus.RECORDING, RideStatus.PAUSED)
                  for r in await run(e.rides.list, status.value, 1)]
    active = max(open_rides, key=lambda r: r.started_at) if open_rides else None
    fix = None
    if obs is not None:
        fix = {
            "id": obs.id, "ride_id": obs.ride_id, "latitude": obs.latitude, "longitude": obs.longitude,
            "recorded_at": to_iso(obs.recorded_at), "accuracy": obs.accuracy, "speed": obs.speed,
            "heading": obs.heading, "age_s": round((utcnow() - obs.recorded_at).total_seconds(), 1),
        }
    return {"fix": fix, "ride_active": active is not None, "active_ride_id": active.id if active else None}


@router.get("/roads/familiarity")
async def familiarity(request: Request, bbox: str | None = None):
    return await run(engine_of(request).exploration.familiarity_geojson, _bbox(bbox))


@router.get("/roads/network")
async def network(request: Request, bbox: str, limit: int = 6000, unexplored_only: bool = True):
    box = _bbox(bbox)
    if (box[2] - box[0]) * (box[3] - box[1]) > 0.05:
        raise HTTPException(422, "bbox too large; zoom in")
    return await run(engine_of(request).exploration.network_geojson, box, min(limit, 20000), unexplored_only)


@router.get("/roads/near")
async def roads_near(request: Request, lat: float, lon: float, radius_m: float = 60):
    return {"roads": await run(engine_of(request).exploration.roads_near, lat, lon, min(radius_m, 500))}


@router.get("/roads/{edge_id}")
async def road(edge_id: str, request: Request):
    data = await run(engine_of(request).exploration.road, edge_id)
    if data is None:
        raise HTTPException(404, "road edge not found")
    return data


@router.get("/stats")
async def stats(request: Request):
    return await run(engine_of(request).exploration.stats)


@router.get("/exploration/area")
async def area(request: Request, lat: float, lon: float, radius_m: float = 1500):
    return await run(engine_of(request).exploration.area_summary, lat, lon, min(radius_m, 20000))


class RouteUpdate(BaseModel):
    name: str | None = None


@router.get("/routes")
async def routes(request: Request, familiar_only: bool = False):
    e = engine_of(request)
    items = [e.exploration.route_dict(r, with_geometry=False) for r in await run(e.routes.list_routes)]
    if familiar_only:
        items = [r for r in items if r["familiar"]]
    return {"routes": items}


@router.get("/routes/{route_id}")
async def route(route_id: str, request: Request):
    e = engine_of(request)
    r = await run(e.routes.get_route, route_id)
    if r is None:
        raise HTTPException(404, "route not found")
    return await run(e.exploration.route_dict, r)


@router.patch("/routes/{route_id}")
async def rename_route(route_id: str, body: RouteUpdate, request: Request):
    e = engine_of(request)
    if await run(e.routes.get_route, route_id) is None:
        raise HTTPException(404, "route not found")
    await run(e.routes.rename, route_id, body.name)
    e.invalidate_caches()
    return e.exploration.route_dict(e.routes.get_route(route_id), with_geometry=False)


@router.delete("/routes/{route_id}")
async def delete_route(route_id: str, request: Request):
    e = engine_of(request)
    await run(e.routes.delete_route, route_id)
    e.invalidate_caches()
    return {"deleted": route_id}


@router.post("/routes/rebuild")
async def rebuild_routes(request: Request):
    return {"routes": await run(engine_of(request).processor.rebuild_routes)}
