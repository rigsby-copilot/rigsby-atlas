"""FastAPI application factory."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from ..core.familiarity import levels
from ..core.models import InvalidTransition
from ..core.routing import NoRoute
from ..ingestion.gps_stream import ObservationError
from ..services.engine import Engine
from ..services.familiar_navigation import NavigationError
from ..services.routing_service import LocationNotOnNetwork
from ..services.tracking_service import RideNotFound
from . import location, navigation, rides, websocket
from .deps import EventHub, load_or_create_token, require_token

STATIC = Path(__file__).resolve().parent.parent / "visualization" / "live_map"


def create_app(engine: Engine | None = None, token: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if getattr(app.state, "engine", None) is None:
            app.state.engine = Engine.create()
        yield

    app = FastAPI(title="City Explorer", version="0.2.0", lifespan=lifespan)
    app.state.engine = engine
    app.state.hub = EventHub()
    if token is None:
        from ..config import get_settings
        token = load_or_create_token((engine.settings if engine else get_settings()).token_path)
    app.state.token = token

    errors = {
        RideNotFound: 404, NoRoute: 404, InvalidTransition: 409, ObservationError: 422,
        NavigationError: 400, LocationNotOnNetwork: 422,
    }
    for exc_type, status in errors.items():
        def handler(request: Request, exc: Exception, status=status):
            return JSONResponse({"detail": str(exc) or exc.__class__.__name__}, status_code=status)
        app.add_exception_handler(exc_type, handler)

    secured = [Depends(require_token)]
    for module in (rides, location, navigation):
        app.include_router(module.router, dependencies=secured)
    app.include_router(websocket.router)

    @app.get("/health")
    def health():
        e = app.state.engine
        return {"ok": True, "service": "city-explorer", "edges": len(e.network.edges) if e else None}

    @app.get("/config", dependencies=secured)
    def config():
        s = app.state.engine.settings
        return {
            "map_center": s.map_center,
            "levels": [vars(l) for l in levels(s.familiarity_thresholds)],
            "modes": [m.value for m in navigation.NavigationMode],
        }

    # Static pages carry no data; they ask for the token and call the API.
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/collector", include_in_schema=False)
    def collector():
        return FileResponse(STATIC / "collector.html")

    return app
