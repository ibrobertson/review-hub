"""Replies under friends' feedback, redlines and ideas (roadmap item 4).

A reply belongs to one item: a feedback entry, a redline or a ticket (idea).
Whoever can see the item can read its replies. Who can write one:
  - feedback and redlines: the game's owner (and their agent keys), and anyone with
    commenter or trusted access to the review (which includes the item's author);
  - tickets: the game's owner (and their agent keys) and the ticket's author.
@username mentions are matched against people who can see the item.
Replies never reach the agent inbox unless the game's owner forwards one.
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from auth import (
    Actor,
    can_comment,
    can_decide,
    has_project_team_access,
    owns_project,
    permission_for_project,
    permission_for_review,
    require_authenticated,
    resolve_actor,
)
from db import get_conn, utc_now
import notifications

router = APIRouter()

TARGET_TYPES = ("feedback", "redline", "ticket")
MAX_REPLY_CHARS = 4000
MENTION_RE = re.compile(r"(?<![\w@.])@([a-z0-9][a-z0-9._-]{1,31})", re.IGNORECASE)


# (event_type, payload, owner_user_id); app.py plugs in its SSE broadcaster.
_broadcast: Callable[[str, dict[str, Any], int | None], None] = lambda *_: None


def set_broadcaster(fn: Callable[[str, dict[str, Any], int | None], None]) -> None:
    global _broadcast
    _broadcast = fn


class ReplyIn(BaseModel):
    target_type: str
    target_id: str
    body: str = Field(min_length=1, max_length=MAX_REPLY_CHARS)
    # Only used for guests on a share link, who have no account name.
    author_name: str = Field(default="", max_length=60)


def _owner_id(conn: sqlite3.Connection, slug: str) -> int | None:
    row = conn.execute("SELECT owner_user_id FROM projects WHERE slug = ?", (slug,)).fetchone()
    return row["owner_user_id"] if row else None


def _load_target(conn: sqlite3.Connection, target_type: str, target_id: str) -> dict[str, Any]:
    """The item replied to, with its project, review and author. 404 if it doesn't exist."""
    if target_type not in TARGET_TYPES:
        raise HTTPException(400, f"target_type must be one of: {', '.join(TARGET_TYPES)}")
    if target_type == "ticket":
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (target_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Idea not found")
        d = dict(row)
        return {
            "type": "ticket",
            "id": d["id"],
            "project_slug": d["project_slug"],
            "review_id": d.get("review_id") or "",
            "review": None,
            "author_user_id": d.get("author_user_id"),
            "title": d["title"],
        }
    table = "feedback_entries" if target_type == "feedback" else "redlines"
    try:
        num = int(target_id)
    except ValueError:
        raise HTTPException(404, "Item not found")
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (num,)).fetchone()
    if not row:
        raise HTTPException(404, "Item not found")
    d = dict(row)
    rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (d["review_id"],)).fetchone()
    if not rev:
        raise HTTPException(404, "Item not found")
    return {
        "type": target_type,
        "id": str(num),
        "project_slug": rev["project_slug"],
        "review_id": rev["id"],
        "review": rev,
        "author_user_id": d.get("author_user_id"),
        "title": rev["title"],
    }


def can_read(actor: Actor, target: dict[str, Any]) -> bool:
    if owns_project(actor, target["project_slug"]):
        return True
    if target["type"] == "ticket":
        if has_project_team_access(actor, target["project_slug"], "contributor"):
            return True
        return actor.user_id is not None and actor.user_id == target["author_user_id"] and actor.kind != "agent"
    return permission_for_review(actor, target["review"]) is not None


def can_write(actor: Actor, target: dict[str, Any]) -> bool:
    if owns_project(actor, target["project_slug"]):
        return True
    if target["type"] == "ticket":
        if has_project_team_access(actor, target["project_slug"], "contributor"):
            return True
        if actor.kind == "agent":
            return False
        return actor.user_id is not None and actor.user_id == target["author_user_id"]
    return can_comment(permission_for_review(actor, target["review"]))


def mentionable_users(conn: sqlite3.Connection, target: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """username -> user row, for active accounts that can see the item."""
    ids: set[int] = set()
    owner = _owner_id(conn, target["project_slug"])
    if owner:
        ids.add(owner)
    if target["type"] == "ticket":
        if target["author_user_id"]:
            ids.add(target["author_user_id"])
        team_rows = conn.execute(
            """SELECT user_id FROM user_grants
               WHERE permission IN ('contributor', 'lead', 'co_owner')
                 AND ((scope_type = 'project' AND scope_value = ?)
                   OR (scope_type = 'dept' AND project_slug = ?))""",
            (target["project_slug"], target["project_slug"]),
        ).fetchall()
        ids.update(r["user_id"] for r in team_rows)
    else:
        rev = target["review"]
        rows = conn.execute(
            """SELECT user_id FROM user_grants
               WHERE (scope_type = 'project' AND scope_value = ?)
                  OR (scope_type = 'dept' AND project_slug = ? AND LOWER(scope_value) = LOWER(?) AND ? != '')
                  OR (scope_type = 'thread' AND project_slug = ? AND scope_value = ? AND ? != '')
                  OR (scope_type = 'review' AND scope_value = ?)""",
            (
                rev["project_slug"],
                rev["project_slug"],
                rev["dept"] or "",
                rev["dept"] or "",
                rev["project_slug"],
                rev["thread_key"] or "",
                rev["thread_key"] or "",
                rev["id"],
            ),
        ).fetchall()
        ids.update(r["user_id"] for r in rows)
    if not ids:
        return {}
    ph = ",".join("?" for _ in ids)
    users = conn.execute(
        f"SELECT id, username, display_name FROM users WHERE active = 1 AND id IN ({ph})", tuple(ids)
    ).fetchall()
    return {u["username"]: dict(u) for u in users}


def find_mentions(conn: sqlite3.Connection, target: dict[str, Any], body: str) -> list[str]:
    people = mentionable_users(conn, target)
    found: list[str] = []
    for m in MENTION_RE.finditer(body):
        name = m.group(1).lower().rstrip(".-")
        if name in people and name not in found:
            found.append(name)
    return found


def serialize_reply(r: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(r)
    return {
        "id": d["id"],
        "target_type": d["target_type"],
        "target_id": d["target_id"],
        "project_slug": d["project_slug"],
        "review_id": d["review_id"],
        "body": d["body"],
        "mentions": json.loads(d.get("mentions_json") or "[]"),
        "author_name": d["author_name"],
        "author_username": d["author_username"],
        "author_user_id": d["author_user_id"],
        "author_role": d["author_role"],
        "forwarded_at": d.get("forwarded_at"),
        "collected_at": d.get("collected_at"),
        "collected_by": d.get("collected_by") or "",
        "created_at": d["created_at"],
    }


def replies_for(conn: sqlite3.Connection, target_type: str, target_ids: list[Any]) -> dict[str, list[dict[str, Any]]]:
    """Replies grouped by target id (as a string), oldest first. Callers check access to the targets."""
    ids = [str(i) for i in target_ids]
    if not ids:
        return {}
    out: dict[str, list[dict[str, Any]]] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        ph = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"""SELECT * FROM replies WHERE target_type = ? AND target_id IN ({ph})
                ORDER BY created_at ASC, id ASC""",
            (target_type, *chunk),
        ).fetchall()
        for r in rows:
            out.setdefault(r["target_id"], []).append(serialize_reply(r))
    return out


def _author(actor: Actor, body: ReplyIn, is_owner: bool) -> tuple[str, str, str]:
    """(author_name, author_username, author_role)"""
    if actor.kind == "agent":
        return (actor.api_key_name or "Agent", actor.username or "", "agent")
    if actor.kind in ("owner", "friend") and actor.username:
        return (actor.display_name or actor.username, actor.username, "owner" if is_owner else "friend")
    if actor.kind == "share":
        return ((body.author_name.strip() or actor.share_label or "Guest")[:60], "", "guest")
    return (actor.display_name or "Owner", actor.username or "", "owner" if is_owner else "friend")


@router.get("/api/replies")
def list_replies(target_type: str, target_id: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        target = _load_target(conn, target_type, target_id)
        if not can_read(actor, target):
            raise HTTPException(403, "You can't see this item")
        replies = replies_for(conn, target["type"], [target["id"]]).get(target["id"], [])
        return {"replies": replies, "can_reply": can_write(actor, target)}


@router.post("/api/replies")
def create_reply(body: ReplyIn, request: Request) -> dict[str, Any]:
    text = body.body.strip()
    if not text:
        raise HTTPException(400, "Write something first.")
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        target = _load_target(conn, body.target_type, body.target_id)
        if not can_read(actor, target):
            raise HTTPException(403, "You can't see this item")
        if not can_write(actor, target):
            raise HTTPException(403, "You can read this conversation but not reply to it")
        is_lead = (
            can_decide(permission_for_review(actor, target["review"]))
            if target["type"] != "ticket"
            else has_project_team_access(actor, target["project_slug"], "lead")
        )
        name, username, role = _author(actor, body, is_lead)
        mentions = find_mentions(conn, target, text)
        cur = conn.execute(
            """INSERT INTO replies (target_type, target_id, project_slug, review_id, body, mentions_json,
                                    author_name, author_username, author_user_id, author_role, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                target["type"],
                target["id"],
                target["project_slug"],
                target["review_id"],
                text,
                json.dumps(mentions),
                name,
                username,
                actor.user_id if actor.kind != "share" else None,
                role,
                utc_now(),
            ),
        )
        row = conn.execute("SELECT * FROM replies WHERE id = ?", (cur.lastrowid,)).fetchone()
        owner_uid = _owner_id(conn, target["project_slug"])
        notified = _notify_reply(conn, actor, target, row, mentions, owner_uid)
    reply = serialize_reply(row)
    _broadcast(
        "reply_added",
        {
            "project_slug": target["project_slug"],
            "review_id": target["review_id"],
            "target_type": target["type"],
            "target_id": target["id"],
            "reply_id": reply["id"],
            "author_name": name,
            "mentions": mentions,
        },
        owner_uid,
    )
    notifications.push(notified)
    return {"reply": reply}


def _notify_reply(
    conn: sqlite3.Connection,
    actor: Actor,
    target: dict[str, Any],
    row: sqlite3.Row,
    mentions: list[str],
    owner_uid: int | None,
) -> set[int]:
    """Mentioned people get a mention; the item's author, earlier repliers and the owner get a reply."""
    people = mentionable_users(conn, target)
    mentioned = {people[m]["id"] for m in mentions if m in people}
    earlier = {
        r["author_user_id"]
        for r in conn.execute(
            "SELECT DISTINCT author_user_id FROM replies WHERE target_type = ? AND target_id = ? AND id != ?",
            (target["type"], target["id"], row["id"]),
        )
        if r["author_user_id"]
    }
    # Only people who can still see the item hear about it (grants can be removed).
    visible = {u["id"] for u in people.values()}
    participants = ({target["author_user_id"], owner_uid} | earlier) & visible
    # An agent's reply is written with its owner's account: the owner still wants to hear about it.
    actor_uid = None if actor.kind == "agent" else actor.user_id
    what = {"feedback": "feedback", "redline": "redline", "ticket": "idea"}[target["type"]]
    common: dict[str, Any] = dict(
        body=notifications.preview(row["body"]),
        actor_user_id=actor_uid,
        actor_name=row["author_name"],
        project_slug=target["project_slug"],
        review_id=target["review_id"],
        target_type=target["type"],
        target_id=target["id"],
    )
    sent = notifications.notify(
        conn, mentioned, "mention", title=f"{row['author_name']} mentioned you on “{target['title']}”", **common
    )
    sent |= notifications.notify(
        conn,
        participants - mentioned,
        "reply",
        title=f"{row['author_name']} replied on the {what} on “{target['title']}”",
        **common,
    )
    return sent


def _can_moderate_reply(conn: sqlite3.Connection, actor: Actor, row: sqlite3.Row) -> bool:
    if owns_project(actor, row["project_slug"]) or can_decide(permission_for_project(actor, row["project_slug"])):
        return True
    if row["review_id"]:
        rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (row["review_id"],)).fetchone()
        if rev and can_decide(permission_for_review(actor, rev)):
            return True
    return has_project_team_access(actor, row["project_slug"], "lead") if row["target_type"] == "ticket" else False


@router.delete("/api/replies/{reply_id}")
def delete_reply(reply_id: int, request: Request) -> dict[str, Any]:
    """The reply's author, or a game lead/owner, can delete a reply."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM replies WHERE id = ?", (reply_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Reply not found")
        is_mod = _can_moderate_reply(conn, actor, row)
        is_author = (
            actor.user_id is not None
            and actor.kind in ("owner", "friend")
            and row["author_user_id"] == actor.user_id
            and row["author_role"] != "agent"
        )
        if not (is_mod or is_author):
            raise HTTPException(403, "You can only delete your own replies")
        conn.execute("DELETE FROM replies WHERE id = ?", (reply_id,))
        owner_uid = _owner_id(conn, row["project_slug"])
    _broadcast(
        "reply_deleted",
        {"project_slug": row["project_slug"], "review_id": row["review_id"], "reply_id": reply_id},
        owner_uid,
    )
    return {"deleted": reply_id}


@router.post("/api/replies/{reply_id}/forward")
def forward_reply(reply_id: int, request: Request) -> dict[str, Any]:
    """A game lead/owner sends a reply to agents' /api/inbox."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM replies WHERE id = ?", (reply_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Reply not found")
        if not _can_moderate_reply(conn, actor, row):
            raise HTTPException(403, f"Lead or owner permission required for '{row['project_slug']}'")
        conn.execute(
            "UPDATE replies SET forwarded_at = ?, collected_at = NULL, collected_by = '' WHERE id = ?",
            (utc_now(), reply_id),
        )
        row = conn.execute("SELECT * FROM replies WHERE id = ?", (reply_id,)).fetchone()
        owner_uid = _owner_id(conn, row["project_slug"])
        notified = notifications.notify(
            conn,
            [row["author_user_id"]],
            "sent_to_agent",
            title="Your reply was sent to the creator's agents",
            body=notifications.preview(row["body"]),
            actor_user_id=actor.user_id,
            actor_name=actor.display_name or "",
            project_slug=row["project_slug"],
            review_id=row["review_id"],
            target_type=row["target_type"],
            target_id=row["target_id"],
        )
    notifications.push(notified)
    _broadcast(
        "reply_forwarded",
        {"project_slug": row["project_slug"], "review_id": row["review_id"], "reply_id": reply_id},
        owner_uid,
    )
    return {"reply": serialize_reply(row)}


def inbox_replies(conn: sqlite3.Connection, slugs: list[str], include_collected: bool) -> list[dict[str, Any]]:
    """Forwarded replies for the agent inbox, each with a short note of what it answers."""
    if not slugs:
        return []
    ph = ",".join("?" for _ in slugs)
    col = "" if include_collected else "AND collected_at IS NULL"
    rows = conn.execute(
        f"""SELECT * FROM replies WHERE project_slug IN ({ph}) AND forwarded_at IS NOT NULL {col}
            ORDER BY created_at ASC""",
        tuple(slugs),
    ).fetchall()
    items = []
    for r in rows:
        item = serialize_reply(r)
        what = {"feedback": "feedback entry", "redline": "redline", "ticket": "idea"}[r["target_type"]]
        item["markdown"] = (
            f"# Reply from {r['author_name']} on {what} {r['target_id']}"
            + (f" (review {r['review_id']})" if r["review_id"] else "")
            + f"\n\n{r['body']}\n"
        )
        item["suggested_filename"] = f"reply_{r['id']}_{r['target_type']}_{r['target_id']}.md"
        items.append(item)
    return items


def ack_replies(conn: sqlite3.Connection, slugs: list[str], reply_ids: list[int], collected_by: str, now: str) -> None:
    if not slugs:
        return
    ph = ",".join("?" for _ in slugs)
    for rid in reply_ids:
        conn.execute(
            f"UPDATE replies SET collected_at = ?, collected_by = ? WHERE id = ? AND project_slug IN ({ph})",
            (now, collected_by, rid, *slugs),
        )
