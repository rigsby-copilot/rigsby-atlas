"""Shared API plumbing: engine access, authentication and the event hub."""
from __future__ import annotations

import asyncio
import hmac
import os
import secrets
from collections import defaultdict
from pathlib import Path

from fastapi import HTTPException, Request, WebSocket
from fastapi.concurrency import run_in_threadpool

from ..services.engine import Engine


def load_or_create_token(path: Path) -> str:
    env = os.environ.get("CITY_EXPLORER_TOKEN")
    if env:
        return env
    if path.exists():
        return path.read_text().strip()
    token = secrets.token_urlsafe(24)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(token + "\n")
    return token


def _token_ok(expected: str, supplied: str | None) -> bool:
    return bool(supplied) and hmac.compare_digest(expected.encode(), supplied.encode())


def _extract(headers, query) -> str | None:
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return query.get("token")


def require_token(request: Request) -> None:
    if not _token_ok(request.app.state.token, _extract(request.headers, request.query_params)):
        raise HTTPException(status_code=401, detail="missing or invalid API token")


def ws_authorised(ws: WebSocket) -> bool:
    return _token_ok(ws.app.state.token, _extract(ws.headers, ws.query_params))


def engine_of(request: Request) -> Engine:
    return request.app.state.engine


async def run(fn, *args, **kwargs):
    return await run_in_threadpool(fn, *args, **kwargs)


class EventHub:
    """In-process pub/sub for WebSocket clients. Topics: ``ride:<id>`` and ``*``.

    Each subscriber queue remembers its event loop, and events are delivered
    with ``call_soon_threadsafe``, so publishing is safe from any thread/loop.
    """

    def __init__(self):
        self._subs: dict[str, dict[asyncio.Queue, asyncio.AbstractEventLoop]] = defaultdict(dict)

    def subscribe(self, topic: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subs[topic][q] = asyncio.get_running_loop()
        return q

    def unsubscribe(self, topic: str, q: asyncio.Queue) -> None:
        self._subs[topic].pop(q, None)

    @staticmethod
    def _deliver(q: asyncio.Queue, ev: dict) -> None:
        if q.full():
            try:
                q.get_nowait()  # drop the oldest rather than block producers
            except asyncio.QueueEmpty:
                pass
        q.put_nowait(ev)

    def publish(self, events: list[dict]) -> None:
        for ev in events:
            topics = ["*"]
            if ev.get("ride_id"):
                topics.append(f"ride:{ev['ride_id']}")
            for t in topics:
                for q, loop in list(self._subs.get(t, {}).items()):
                    try:
                        loop.call_soon_threadsafe(self._deliver, q, ev)
                    except RuntimeError:  # loop closed
                        self._subs[t].pop(q, None)
