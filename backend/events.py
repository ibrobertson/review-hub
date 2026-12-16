"""Thread-safe in-process SSE event broker for Review Hub.

Note: SSE queues live in-process; run uvicorn with a single worker (`--workers 1`).
"""
from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from auth import accessible_project_slugs, require_authenticated, resolve_actor
from db import get_conn, utc_now

MAX_SUBSCRIBERS_PER_USER = 16
MAX_TOTAL_SUBSCRIBERS = 500


@dataclass
class _Subscriber:
    queue: asyncio.Queue[str]
    loop: asyncio.AbstractEventLoop
    kind: str
    is_site_admin: bool
    user_id: int | None
    allowed_projects: set[str] | None  # None means all projects (setup_open)
    share_id: int | None = None


_lock = threading.Lock()
_subscribers: list[_Subscriber] = []


def _enqueue_safe(sub: _Subscriber, msg: str) -> bool:
    """Thread-safely enqueue a message onto the subscriber's event loop."""
    if sub.loop.is_closed():
        return False

    def _put() -> None:
        try:
            sub.queue.put_nowait(msg)
        except asyncio.QueueFull:
            pass

    try:
        sub.loop.call_soon_threadsafe(_put)
        return True
    except RuntimeError:
        return False


def broadcast_event(
    event_type: str,
    payload: dict[str, Any],
    owner_user_id: int | None = None,
) -> None:
    """Push an SSE update only to clients authorized to see that project."""
    msg = json.dumps({"type": event_type, "ts": utc_now(), **payload})
    proj = str(payload.get("project_slug") or "").strip()
    dead: list[_Subscriber] = []
    with _lock:
        subs = list(_subscribers)
    for sub in subs:
        if sub.allowed_projects is not None:
            if proj:
                if proj not in sub.allowed_projects and not (
                    owner_user_id is not None and sub.user_id == owner_user_id
                ):
                    continue
            else:
                if not sub.is_site_admin and (owner_user_id is None or sub.user_id != owner_user_id):
                    continue
        if not _enqueue_safe(sub, msg):
            dead.append(sub)
    if dead:
        with _lock:
            for d in dead:
                if d in _subscribers:
                    _subscribers.remove(d)


def broadcast_to_members(event_type: str, payload: dict[str, Any]) -> None:
    """Push an SSE update to signed-in members (used by the Community Hub; never share links)."""
    msg = json.dumps({"type": event_type, "ts": utc_now(), **payload})
    dead: list[_Subscriber] = []
    with _lock:
        subs = list(_subscribers)
    for sub in subs:
        if sub.kind == "share":
            continue
        if not _enqueue_safe(sub, msg):
            dead.append(sub)
    if dead:
        with _lock:
            for d in dead:
                if d in _subscribers:
                    _subscribers.remove(d)


def push_notification_ping(user_ids: set[int]) -> None:
    """Wake the notification bell for specific users (no payload details over the wire)."""
    if not user_ids:
        return
    msg = json.dumps({"type": "notification", "ts": utc_now()})
    dead: list[_Subscriber] = []
    with _lock:
        subs = list(_subscribers)
    for sub in subs:
        if sub.kind == "share" or sub.user_id not in user_ids:
            continue
        if not _enqueue_safe(sub, msg):
            dead.append(sub)
    if dead:
        with _lock:
            for d in dead:
                if d in _subscribers:
                    _subscribers.remove(d)


def evict_user_subscribers(user_id: int) -> None:
    """Drop active SSE streams for a user whose session/access was revoked."""
    with _lock:
        for sub in list(_subscribers):
            if sub.user_id == user_id:
                _subscribers.remove(sub)
                _enqueue_safe(sub, "__close__")


def evict_share_subscribers(share_id: int) -> None:
    with _lock:
        for sub in list(_subscribers):
            if sub.share_id == share_id:
                _subscribers.remove(sub)
                _enqueue_safe(sub, "__close__")


router = APIRouter()


@router.get("/api/events")
async def sse_events(request: Request) -> StreamingResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        allowed: set[str] | None = (
            None if actor.kind == "setup_open" else accessible_project_slugs(actor, conn)
        )

    loop = asyncio.get_running_loop()
    q: asyncio.Queue[str] = asyncio.Queue(maxsize=128)
    sub = _Subscriber(
        queue=q,
        loop=loop,
        kind=actor.kind,
        is_site_admin=actor.is_site_admin,
        user_id=actor.user_id,
        allowed_projects=allowed,
        share_id=actor.share_id,
    )
    with _lock:
        if len(_subscribers) >= MAX_TOTAL_SUBSCRIBERS:
            raise HTTPException(503, "Too many active event streams")
        if actor.user_id is not None:
            user_count = sum(1 for s in _subscribers if s.user_id == actor.user_id)
            if user_count >= MAX_SUBSCRIBERS_PER_USER:
                # Evict oldest connection for this user to prevent tab leaks from locking them out
                for s in list(_subscribers):
                    if s.user_id == actor.user_id:
                        _subscribers.remove(s)
                        _enqueue_safe(s, "__close__")
                        break
        _subscribers.append(sub)

    async def gen():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'ts': utc_now()})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=25.0)
                    if msg == "__close__":
                        break
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            with _lock:
                if sub in _subscribers:
                    _subscribers.remove(sub)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
