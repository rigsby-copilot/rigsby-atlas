from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ..core.routing import NavigationMode
from .deps import engine_of, run

router = APIRouter(tags=["navigation"])


class Point(BaseModel):
    lat: float
    lon: float

    def t(self):
        return (self.lat, self.lon)


class PlanRequest(BaseModel):
    origin: Point
    destination: Point
    mode: NavigationMode = NavigationMode.NORMAL


class StartNavigation(BaseModel):
    mode: NavigationMode = NavigationMode.FAMILIAR
    destination: Point | None = None
    origin: Point | None = None
    route_id: str | None = None
    ride_id: str | None = None


class SessionRef(BaseModel):
    session_id: str


@router.post("/routing/plan")
async def plan(body: PlanRequest, request: Request):
    e = engine_of(request)
    path = await run(e.routing.plan, body.origin.t(), body.destination.t(), body.mode)
    return e.routing.path_dict(path)


@router.post("/routing/compare")
async def compare(body: PlanRequest, request: Request):
    return await run(engine_of(request).routing.compare, body.origin.t(), body.destination.t())


@router.post("/navigation/start")
async def start(body: StartNavigation, request: Request):
    e = engine_of(request)
    session, events = await run(
        e.navigation.start, body.mode,
        body.destination.t() if body.destination else None,
        body.origin.t() if body.origin else None,
        body.route_id, body.ride_id,
    )
    for ev in events:
        ev.setdefault("ride_id", session.ride_id)
    request.app.state.hub.publish(events)
    return {"session": e.navigation.session_dict(session), "events": events}


@router.post("/navigation/stop")
async def stop(body: SessionRef, request: Request):
    e = engine_of(request)
    session = e.navigation.get(body.session_id)
    events = await run(e.navigation.stop, body.session_id)
    for ev in events:
        ev.setdefault("ride_id", session.ride_id)
    request.app.state.hub.publish(events)
    return {"session": e.navigation.session_dict(session)}


@router.post("/navigation/{session_id}/cancel-reentry")
async def cancel(session_id: str, request: Request):
    e = engine_of(request)
    session = e.navigation.get(session_id)
    events = await run(e.navigation.cancel, session_id)
    for ev in events:
        ev.setdefault("ride_id", session.ride_id)
    request.app.state.hub.publish(events)
    return {"session": e.navigation.session_dict(session)}


@router.post("/navigation/{session_id}/continue-alternative")
async def continue_alternative(session_id: str, request: Request):
    e = engine_of(request)
    session = e.navigation.get(session_id)
    events = await run(e.navigation.continue_alternative, session_id)
    for ev in events:
        ev.setdefault("ride_id", session.ride_id)
    request.app.state.hub.publish(events)
    return {"session": e.navigation.session_dict(session)}


@router.get("/navigation")
async def active(request: Request):
    e = engine_of(request)
    return {"sessions": [e.navigation.session_dict(s) for s in e.navigation.sessions.values() if s.active]}


@router.get("/navigation/{session_id}")
async def get(session_id: str, request: Request):
    e = engine_of(request)
    return {"session": e.navigation.session_dict(e.navigation.get(session_id))}
