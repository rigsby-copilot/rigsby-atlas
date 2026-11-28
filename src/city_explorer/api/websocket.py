from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .deps import ws_authorised

router = APIRouter()


async def _pump(ws: WebSocket, topic: str) -> None:
    if not ws_authorised(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    hub = ws.app.state.hub
    queue = hub.subscribe(topic)
    try:
        await ws.send_json({"type": "subscribed", "topic": topic})
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=25)
                await ws.send_json(event)
            except asyncio.TimeoutError:
                await ws.send_json({"type": "ping"})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        hub.unsubscribe(topic, queue)


@router.websocket("/ws/rides/{ride_id}")
async def ride_updates(ws: WebSocket, ride_id: str):
    """Live updates for one ride: location, matched road, navigation state,
    deviation and re-entry events."""
    await _pump(ws, f"ride:{ride_id}")


@router.websocket("/ws/live")
async def all_updates(ws: WebSocket):
    """Every event (used by the map to follow whichever ride is active)."""
    await _pump(ws, "*")
