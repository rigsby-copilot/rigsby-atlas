from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from ..ingestion.gps_stream import observation_from_payload, parse_timestamp
from ..ingestion.ride_manager import import_gpx
from .deps import engine_of, run

router = APIRouter(tags=["rides"])


class StartRide(BaseModel):
    ride_id: str | None = Field(None, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
    started_at: Any = None
    name: str | None = None
    source: str = "live"


class StopRide(BaseModel):
    ended_at: Any = None


class Observations(BaseModel):
    observations: list[dict] = Field(..., max_length=5000)


class Rename(BaseModel):
    name: str | None = None


def _with_ride_id(events, ride_id):
    for ev in events:
        ev.setdefault("ride_id", ride_id)
    return events


@router.post("/rides/start")
async def start_ride(body: StartRide, request: Request):
    e = engine_of(request)
    started = parse_timestamp(body.started_at) if body.started_at is not None else None
    ride, created = await run(e.tracking.start_ride, body.ride_id, started, body.name, body.source)
    data = e.tracking.ride_dict(ride)
    if created:
        request.app.state.hub.publish([{"type": "ride_status", "ride_id": ride.id, "status": ride.status.value}])
    return {"ride": data, "created": created}


@router.post("/rides/{ride_id}/pause")
async def pause(ride_id: str, request: Request):
    e = engine_of(request)
    ride = await run(e.tracking.pause, ride_id)
    request.app.state.hub.publish([{"type": "ride_status", "ride_id": ride_id, "status": ride.status.value}])
    return {"ride": e.tracking.ride_dict(ride)}


@router.post("/rides/{ride_id}/resume")
async def resume(ride_id: str, request: Request):
    e = engine_of(request)
    ride = await run(e.tracking.resume, ride_id)
    request.app.state.hub.publish([{"type": "ride_status", "ride_id": ride_id, "status": ride.status.value}])
    return {"ride": e.tracking.ride_dict(ride)}


@router.post("/rides/{ride_id}/stop")
async def stop(ride_id: str, request: Request, body: StopRide | None = None):
    e = engine_of(request)
    ended = parse_timestamp(body.ended_at) if body and body.ended_at is not None else None
    ride, summary, events = await run(e.tracking.stop, ride_id, ended)
    request.app.state.hub.publish(_with_ride_id(events, ride_id))
    return {"ride": e.tracking.ride_dict(ride), "summary": summary}


@router.post("/rides/{ride_id}/observations")
async def add_observations(ride_id: str, body: Observations, request: Request):
    e = engine_of(request)
    obs, errors = [], []
    for i, raw in enumerate(body.observations):
        try:
            obs.append(observation_from_payload(ride_id, raw))
        except ValueError as exc:
            errors.append({"index": i, "id": raw.get("id"), "error": str(exc)})
    result, events = await run(e.tracking.add_observations, ride_id, obs) if obs else ({"stored": 0}, [])
    request.app.state.hub.publish(_with_ride_id(events, ride_id))
    result["rejected"] = errors
    return result


@router.get("/rides")
async def list_rides(request: Request, status: str | None = None, limit: int = 50):
    e = engine_of(request)
    rides = await run(e.rides.list, status, min(limit, 1000))
    return {"rides": [e.tracking.ride_dict(r) for r in rides]}


@router.get("/rides/{ride_id}")
async def get_ride(ride_id: str, request: Request):
    e = engine_of(request)
    ride = await run(e.rides.get, ride_id)
    if ride is None:
        raise HTTPException(404, "ride not found")
    return {"ride": e.tracking.ride_dict(ride)}


@router.get("/rides/{ride_id}/path")
async def ride_path(ride_id: str, request: Request):
    return await run(engine_of(request).tracking.ride_path, ride_id)


@router.patch("/rides/{ride_id}")
async def rename_ride(ride_id: str, body: Rename, request: Request):
    e = engine_of(request)
    if await run(e.rides.get, ride_id) is None:
        raise HTTPException(404, "ride not found")
    await run(e.rides.rename, ride_id, body.name)
    return {"ride": e.tracking.ride_dict(e.rides.get(ride_id))}


@router.delete("/rides/{ride_id}")
async def delete_ride(ride_id: str, request: Request):
    await run(engine_of(request).tracking.delete, ride_id)
    request.app.state.hub.publish([{"type": "ride_deleted", "ride_id": ride_id}])
    return {"deleted": ride_id}


@router.post("/imports/gpx")
async def upload_gpx(request: Request, file: UploadFile = File(...)):
    raw = await file.read()
    if len(raw) > 50 * 1024 * 1024:
        raise HTTPException(413, "GPX file too large")
    result = await run(import_gpx, engine_of(request), raw, file.filename)
    return {"ride_id": result.ride_id, "duplicate": result.duplicate, "name": result.name, "summary": result.summary}
