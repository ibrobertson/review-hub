"""In-app notifications: the bell (roadmap item 5).

Notifications are stored per user and created at the moment something happens
(a reply, a mention, a new review...). Each person chooses which kinds they get
in the bell's settings, or turns notifications off altogether; turning a kind off
stops new ones of that kind, and nothing is created for it meanwhile.

Only signed-in people get notifications. Agents and share-link guests don't.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from auth import Actor, require_authenticated, resolve_actor
from db import get_conn, utc_now

router = APIRouter()

# key -> (label, description). Order is the order shown in settings.
KINDS: dict[str, tuple[str, str]] = {
    "mention": ("Mentions", "Someone writes @your-name in a reply."),
    "reply": ("Replies", "Someone replies to your feedback, redline or idea, or in a conversation you're part of."),
    "new_review": ("New reviews", "A new review on a game shared with you, or from your agents on your own games."),
    "new_round": ("New rounds", "A new round of something you gave feedback on."),
    "friend_activity": ("Friends' feedback", "A friend leaves feedback, a redline or an idea on one of your games."),
    "sent_to_agent": ("Sent to agents", "A game's creator sends your feedback, redline, idea or reply to their agents."),
}

KEEP_DAYS = 90
KEEP_MAX = 300

# app.py plugs in a function that pings the given users' open browsers.
_push: Callable[[set[int]], None] = lambda _uids: None


def set_pusher(fn: Callable[[set[int]], None]) -> None:
    global _push
    _push = fn


def push(uids: Iterable[int]) -> None:
    """Tell the users' open browsers to refresh their bell. Call after the transaction commits."""
    s = {u for u in uids if u}
    if s:
        _push(s)


# ---- Preferences ----

def default_prefs() -> dict[str, Any]:
    return {"enabled": True, "kinds": {k: True for k in KINDS}}


def get_prefs(conn: sqlite3.Connection, user_id: int) -> dict[str, Any]:
    prefs = default_prefs()
    row = conn.execute("SELECT prefs_json FROM notification_prefs WHERE user_id = ?", (user_id,)).fetchone()
    if row:
        try:
            saved = json.loads(row["prefs_json"] or "{}")
        except ValueError:
            saved = {}
        if isinstance(saved.get("enabled"), bool):
            prefs["enabled"] = saved["enabled"]
        for k, v in (saved.get("kinds") or {}).items():
            if k in KINDS and isinstance(v, bool):
                prefs["kinds"][k] = v
    return prefs


def wants(conn: sqlite3.Connection, user_id: int, kind: str) -> bool:
    p = get_prefs(conn, user_id)
    return bool(p["enabled"] and p["kinds"].get(kind, True))


# ---- Who can see what ----

def review_audience(conn: sqlite3.Connection, review: sqlite3.Row | dict[str, Any]) -> set[int]:
    """Active users who can open the review: the game's owner and everyone with a grant covering it."""
    ids: set[int] = set()
    prow = conn.execute("SELECT owner_user_id FROM projects WHERE slug = ?", (review["project_slug"],)).fetchone()
    if prow and prow["owner_user_id"]:
        ids.add(prow["owner_user_id"])
    tk = review["thread_key"] or ""
    rows = conn.execute(
        """SELECT user_id FROM user_grants
           WHERE (scope_type = 'project' AND scope_value = ?)
              OR (scope_type = 'thread' AND project_slug = ? AND scope_value = ? AND ? != '')
              OR (scope_type = 'review' AND scope_value = ?)""",
        (review["project_slug"], review["project_slug"], tk, tk, review["id"]),
    ).fetchall()
    ids.update(r["user_id"] for r in rows)
    return _active(conn, ids)


def _active(conn: sqlite3.Connection, ids: Iterable[int]) -> set[int]:
    ids = {i for i in ids if i}
    if not ids:
        return set()
    ph = ",".join("?" for _ in ids)
    return {r["id"] for r in conn.execute(f"SELECT id FROM users WHERE active = 1 AND id IN ({ph})", tuple(ids))}


# ---- Creating ----

def notify(
    conn: sqlite3.Connection,
    user_ids: Iterable[int | None],
    kind: str,
    *,
    title: str,
    body: str = "",
    actor_user_id: int | None = None,
    actor_name: str = "",
    project_slug: str = "",
    review_id: str = "",
    target_type: str = "",
    target_id: str = "",
) -> set[int]:
    """Store a notification for each user who wants this kind. Never notifies the person who acted.

    Returns the users notified; pass them to push() once the transaction has committed.
    """
    if kind not in KINDS:
        raise ValueError(f"unknown notification kind {kind!r}")
    now = utc_now()
    sent: set[int] = set()
    for uid in _active(conn, (u for u in user_ids if u and u != actor_user_id)):
        if not wants(conn, uid, kind):
            continue
        conn.execute(
            """INSERT INTO notifications
               (user_id, kind, title, body, actor_name, project_slug, review_id, target_type, target_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (uid, kind, title[:200], body[:280], actor_name[:80], project_slug, review_id, target_type, str(target_id), now),
        )
        _prune(conn, uid)
        sent.add(uid)
    return sent


def _prune(conn: sqlite3.Connection, uid: int) -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("DELETE FROM notifications WHERE user_id = ? AND created_at < ?", (uid, cutoff))
    conn.execute(
        """DELETE FROM notifications WHERE user_id = ? AND id NOT IN
           (SELECT id FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT ?)""",
        (uid, uid, KEEP_MAX),
    )


def preview(text: str, n: int = 140) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


# ---- API ----

def _person(request: Request, conn: sqlite3.Connection) -> Actor:
    actor = resolve_actor(request, conn)
    require_authenticated(actor)
    if not actor.user_id or actor.kind not in ("owner", "friend"):
        raise HTTPException(403, "Notifications are for signed-in people, not agent keys or share links.")
    return actor


def _serialize(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"],
        "kind": r["kind"],
        "title": r["title"],
        "body": r["body"],
        "actor_name": r["actor_name"],
        "project_slug": r["project_slug"],
        "review_id": r["review_id"],
        "target_type": r["target_type"],
        "target_id": r["target_id"],
        "created_at": r["created_at"],
        "read": r["read_at"] is not None,
    }


@router.get("/api/notifications")
def list_notifications(request: Request, limit: int = 40) -> dict[str, Any]:
    limit = max(1, min(limit, 100))
    with get_conn() as conn:
        actor = _person(request, conn)
        rows = conn.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT ?", (actor.user_id, limit)
        ).fetchall()
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL", (actor.user_id,)
        ).fetchone()[0]
        enabled = get_prefs(conn, actor.user_id)["enabled"]
    return {"notifications": [_serialize(r) for r in rows], "unread": unread, "enabled": enabled}


class ReadIn(BaseModel):
    ids: list[int] = Field(default_factory=list)
    all: bool = False


@router.post("/api/notifications/read")
def mark_read(body: ReadIn, request: Request) -> dict[str, Any]:
    now = utc_now()
    with get_conn() as conn:
        actor = _person(request, conn)
        if body.all:
            conn.execute(
                "UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL", (now, actor.user_id)
            )
        for nid in body.ids:
            conn.execute(
                "UPDATE notifications SET read_at = ? WHERE id = ? AND user_id = ? AND read_at IS NULL",
                (now, nid, actor.user_id),
            )
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL", (actor.user_id,)
        ).fetchone()[0]
    return {"ok": True, "unread": unread}


def _prefs_out(prefs: dict[str, Any]) -> dict[str, Any]:
    return {
        "enabled": prefs["enabled"],
        "kinds": [
            {"key": k, "label": label, "description": desc, "on": prefs["kinds"][k]} for k, (label, desc) in KINDS.items()
        ],
    }


@router.get("/api/notifications/prefs")
def read_prefs(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = _person(request, conn)
        return _prefs_out(get_prefs(conn, actor.user_id))


class PrefsIn(BaseModel):
    enabled: bool | None = None
    kinds: dict[str, bool] = Field(default_factory=dict)


@router.put("/api/notifications/prefs")
def save_prefs(body: PrefsIn, request: Request) -> dict[str, Any]:
    unknown = [k for k in body.kinds if k not in KINDS]
    if unknown:
        raise HTTPException(400, f"Unknown notification kinds: {', '.join(unknown)}")
    with get_conn() as conn:
        actor = _person(request, conn)
        prefs = get_prefs(conn, actor.user_id)
        if body.enabled is not None:
            prefs["enabled"] = body.enabled
        prefs["kinds"].update(body.kinds)
        conn.execute(
            """INSERT INTO notification_prefs (user_id, prefs_json, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET prefs_json = excluded.prefs_json, updated_at = excluded.updated_at""",
            (actor.user_id, json.dumps(prefs), utc_now()),
        )
        return _prefs_out(prefs)
