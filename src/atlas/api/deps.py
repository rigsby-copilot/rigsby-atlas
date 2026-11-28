"""Shared API plumbing: engine access, authentication and the event hub."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

from fastapi import HTTPException, Request, WebSocket
from fastapi.concurrency import run_in_threadpool

from ..services.engine import Engine


def load_or_create_token(path: Path) -> str:
    env = os.environ.get("ATLAS_TOKEN")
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


# ---- Authentication ------------------------------------------------------------------------------
#
# Apps (the phone app, Rigsby, scripts) send `Authorization: Bearer <token>` on every request.
#
# Browsers sign in once: the page POSTs the token to /auth/login and gets a session cookie back. The
# cookie is HttpOnly (page scripts cannot read it), SameSite=Strict, host-only (sent only to this exact
# host) and, over HTTPS, Secure with the __Host- prefix. Its value is not the token but
# "<expiry>.<HMAC(token, expiry)>", so it expires by itself, needs no server-side state, and every
# session ends when the token changes. Tokens are never accepted in URLs (they end up in logs).
#
# Cookies are sent by the browser automatically, so cookie-authenticated requests get two CSRF checks:
# writes must carry the X-Atlas-Request header (another site cannot add it without a CORS preflight,
# which Atlas never allows), and WebSockets must come from this host's own pages (Origin).

SESSION_COOKIE = "atlas_session"
SECURE_SESSION_COOKIE = "__Host-atlas_session"
SESSION_SECONDS = 30 * 24 * 3600
CSRF_HEADER = "x-atlas-request"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def token_ok(expected: str, supplied: str | None) -> bool:
    return bool(supplied) and hmac.compare_digest(expected.encode(), supplied.encode())


def _bearer(headers) -> str | None:
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


def _signature(token: str, expires: int) -> str:
    return hmac.new(token.encode(), f"atlas-session\n{expires}".encode(), hashlib.sha256).hexdigest()


def new_session(token: str, now: float | None = None) -> str:
    expires = int(now if now is not None else time.time()) + SESSION_SECONDS
    return f"{expires}.{_signature(token, expires)}"


def session_ok(token: str, value: str | None, now: float | None = None) -> bool:
    if not value or "." not in value:
        return False
    expires_text, signature = value.split(".", 1)
    try:
        expires = int(expires_text)
    except ValueError:
        return False
    if expires < (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(signature.encode(), _signature(token, expires).encode())


def _session_cookie(cookies) -> str | None:
    return cookies.get(SECURE_SESSION_COOKIE) or cookies.get(SESSION_COOKIE)


def require_token(request: Request) -> None:
    token = request.app.state.token
    if token_ok(token, _bearer(request.headers)):
        return
    if session_ok(token, _session_cookie(request.cookies)):
        if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(status_code=403, detail="missing X-Atlas-Request header")
        return
    raise HTTPException(status_code=401, detail="missing or invalid API token")


def _same_origin(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin")
    if not origin:
        return False
    return urlparse(origin).netloc.lower() == ws.headers.get("host", "").lower()


def ws_authorised(ws: WebSocket) -> bool:
    token = ws.app.state.token
    if token_ok(token, _bearer(ws.headers)):
        return True
    return session_ok(token, _session_cookie(ws.cookies)) and _same_origin(ws)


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
