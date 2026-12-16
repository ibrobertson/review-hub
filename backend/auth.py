"""Authentication, session management, scoped API keys, project ownership & share links for Review Hub."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, Request, Response

import db
from db import utc_now
from security import _parse_ip, is_trusted_proxy_peer

SESSION_COOKIE = "rh_session"
SHARE_COOKIE = "rh_share"
SESSION_DAYS = 30
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")




@dataclass
class Grant:
    scope_type: str  # 'project' | 'dept' | 'thread' | 'review'
    project_slug: str
    scope_value: str
    permission: str  # 'viewer' | 'commenter' | 'trusted' | 'contributor' | 'lead' | 'co_owner'


@dataclass
class Actor:
    kind: str  # 'owner' | 'agent' | 'friend' | 'share' | 'setup_open' | 'anonymous'
    user_id: int | None = None
    username: str = ""
    display_name: str = ""
    creator_role: str = ""  # for agents: 'owner' | 'friend'
    can_create_projects: bool = False
    scoped_project_slug: str = ""  # for project-locked API keys
    api_key_id: int | None = None
    api_key_name: str = ""
    share_id: int | None = None
    share_token: str = ""
    share_label: str = ""
    grants: list[Grant] = field(default_factory=list)
    owned_projects: set[str] = field(default_factory=set)
    must_change_password: bool = False

    @property
    def is_site_admin(self) -> bool:
        return self.kind in ("owner", "setup_open")

    @property
    def is_admin_agent(self) -> bool:
        return self.kind == "agent" and self.creator_role == "owner" and not self.scoped_project_slug

    @property
    def is_authenticated(self) -> bool:
        return self.kind != "anonymous"


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def normalize_username(raw: str) -> str:
    u = raw.strip().lower()
    if not USERNAME_RE.match(u):
        raise HTTPException(
            400,
            "Username must be 2–32 characters using lowercase letters, numbers, '.', '_' or '-'.",
        )
    return u


def get_client_ip(request: Request) -> str:
    """Proxy-aware client IP for login rate limiting.

    Proxy headers (X-Forwarded-For / CF-Connecting-IP) are only honored when the
    direct TCP peer is a trusted proxy (localhost, private/tailnet, or
    REVIEW_HUB_TRUSTED_NETWORKS) and REVIEW_HUB_TRUST_PROXY != 'false'.
    """
    peer = request.client.host if request.client else "unknown"
    trust_proxy = os.environ.get("REVIEW_HUB_TRUST_PROXY", "auto").strip().lower()
    if trust_proxy != "false" and is_trusted_proxy_peer(peer):
        if trust_proxy == "cloudflare":
            cf_ip = request.headers.get("cf-connecting-ip", "").strip()
            if cf_ip and _parse_ip(cf_ip) is not None:
                return cf_ip
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            # Walk right-to-left, picking the nearest valid IP entry added by the proxy
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            for entry in reversed(parts):
                if _parse_ip(entry) is not None:
                    return entry
    return peer


def is_https_request(request: Request) -> bool:
    override = os.environ.get("REVIEW_HUB_COOKIE_SECURE", "auto").strip().lower()
    if override == "true":
        return True
    if override == "false":
        return False
    if request.url.scheme == "https":
        return True
    peer = request.client.host if request.client else ""
    trust_proxy = os.environ.get("REVIEW_HUB_TRUST_PROXY", "auto").strip().lower()
    if trust_proxy != "false" and is_trusted_proxy_peer(peer):
        xff_proto = request.headers.get("x-forwarded-proto", "").strip()
        if xff_proto:
            # Rightmost value is set by the nearest trusted proxy
            proto = xff_proto.split(",")[-1].strip().lower()
            return proto == "https"
    return False


def set_session_cookie(response: Response, request: Request, raw_token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=raw_token,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
        path="/",
    )


def set_share_cookie(response: Response, request: Request, share_token: str) -> None:
    response.set_cookie(
        key=SHARE_COOKIE,
        value=share_token,
        max_age=7 * 86400,
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
        path="/",
    )


def clear_auth_cookies(response: Response, request: Request | None = None) -> None:
    secure = is_https_request(request) if request is not None else False
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="lax", secure=secure)
    response.delete_cookie(SHARE_COOKIE, path="/", httponly=True, samesite="lax", secure=secure)


# How often a session's "last active" time and address are refreshed (avoids a write on every request).
SESSION_TOUCH_SECONDS = 300


def create_session(conn: sqlite3.Connection, user_id: int, request: Request | None = None) -> str:
    raw = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    exp = (now + timedelta(days=SESSION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    user_agent = request.headers.get("user-agent", "")[:400] if request else ""
    ip = get_client_ip(request)[:64] if request else ""
    conn.execute(
        """INSERT INTO sessions (token_hash, user_id, expires_at, created_at, public_id, user_agent, ip, last_seen_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (sha256_hex(raw), user_id, exp, stamp, secrets.token_urlsafe(9), user_agent, ip, stamp),
    )
    return raw


def touch_session(conn: sqlite3.Connection, token_hash: str, last_seen_at: str | None, request: Request) -> None:
    """Record that a session was just used, at most every SESSION_TOUCH_SECONDS."""
    now = datetime.now(timezone.utc)
    threshold = (now - timedelta(seconds=SESSION_TOUCH_SECONDS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if last_seen_at and last_seen_at > threshold:
        return
    conn.execute(
        "UPDATE sessions SET last_seen_at = ?, ip = ?, user_agent = ? WHERE token_hash = ?",
        (
            now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            get_client_ip(request)[:64],
            request.headers.get("user-agent", "")[:400],
            token_hash,
        ),
    )


def create_api_key(
    conn: sqlite3.Connection,
    name: str,
    created_by: int | None = None,
    project_slug: str = "",
    expires_in_days: int | None = None,
) -> tuple[str, sqlite3.Row]:
    raw = f"rhk_{secrets.token_urlsafe(28)}"
    prefix = raw[:12]
    expires_at = ""
    if expires_in_days is not None:
        if expires_in_days <= 0:
            raise HTTPException(400, "expires_in_days must be a positive number of days")
        expires_at = (datetime.now(timezone.utc) + timedelta(days=expires_in_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur = conn.execute(
        """INSERT INTO api_keys (name, key_prefix, key_hash, created_by, project_slug, created_at, expires_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (name.strip() or "Agent Key", prefix, sha256_hex(raw), created_by, project_slug.strip(), utc_now(), expires_at),
    )
    row = conn.execute("SELECT * FROM api_keys WHERE id = ?", (cur.lastrowid,)).fetchone()
    return raw, row


def has_any_users(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def _load_user_grants(conn: sqlite3.Connection, user_id: int) -> list[Grant]:
    rows = conn.execute(
        "SELECT scope_type, project_slug, scope_value, permission FROM user_grants WHERE user_id = ?",
        (user_id,),
    ).fetchall()
    return [
        Grant(
            scope_type=r["scope_type"],
            project_slug=r["project_slug"],
            scope_value=r["scope_value"],
            permission=r["permission"],
        )
        for r in rows
    ]


def _load_owned_projects(conn: sqlite3.Connection, user_id: int | None, include_unowned: bool = False) -> set[str]:
    if user_id is None and not include_unowned:
        return set()
    if include_unowned and user_id is not None:
        rows = conn.execute(
            "SELECT slug FROM projects WHERE owner_user_id = ? OR owner_user_id IS NULL",
            (user_id,),
        ).fetchall()
    elif include_unowned:
        rows = conn.execute("SELECT slug FROM projects WHERE owner_user_id IS NULL").fetchall()
    else:
        rows = conn.execute("SELECT slug FROM projects WHERE owner_user_id = ?", (user_id,)).fetchall()
    return {r["slug"] for r in rows}


def _resolve_share_link(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    if not token:
        return None
    row = conn.execute(
        "SELECT * FROM share_links WHERE token = ? AND revoked = 0",
        (token,),
    ).fetchone()
    if not row:
        return None
    if row["expires_at"] and row["expires_at"] <= utc_now():
        return None
    return row


def build_user_actor(conn: sqlite3.Connection, user_row: sqlite3.Row) -> Actor:
    is_admin = user_row["role"] == "owner"
    grants = _load_user_grants(conn, user_row["id"])
    owned = _load_owned_projects(conn, user_row["id"], include_unowned=is_admin)
    can_create = bool(is_admin or dict(user_row).get("can_create_projects", 0))
    return Actor(
        kind="owner" if is_admin else "friend",
        user_id=user_row["id"],
        username=user_row["username"],
        display_name=user_row["display_name"],
        creator_role=user_row["role"],
        can_create_projects=can_create,
        grants=grants,
        owned_projects=owned,
        must_change_password=bool(dict(user_row).get("must_change_password", 0)),
    )


def resolve_actor(request: Request, conn: sqlite3.Connection) -> Actor:
    # 1. Agent API Key (X-API-Key or Authorization: Bearer rhk_...)
    api_key = request.headers.get("x-api-key", "").strip()
    if not api_key:
        auth_hdr = request.headers.get("authorization", "").strip()
        if auth_hdr.lower().startswith("bearer "):
            cand = auth_hdr[7:].strip()
            if cand.startswith("rhk_"):
                api_key = cand
    if api_key:
        row = conn.execute(
            "SELECT * FROM api_keys WHERE key_hash = ? AND revoked = 0",
            (sha256_hex(api_key),),
        ).fetchone()
        if not row:
            raise HTTPException(401, "Invalid or revoked API key")
        if row["expires_at"] and row["expires_at"] <= utc_now():
            raise HTTPException(401, f"This API key expired on {row['expires_at'][:10]}. Ask its owner for a new one.")
        drow = dict(row)
        created_by = drow.get("created_by")
        scoped_slug = (drow.get("project_slug") or "").strip()
        if created_by is None:
            raise HTTPException(401, "API key owner account is disabled or deleted")
        creator = conn.execute("SELECT * FROM users WHERE id = ?", (created_by,)).fetchone()
        if not creator or not creator["active"]:
            raise HTTPException(401, "API key owner account is disabled or deleted")
        creator_role = creator["role"]
        creator_username = creator["username"]
        can_create = bool(creator_role == "owner" or dict(creator).get("can_create_projects", 0))
        owned = _load_owned_projects(conn, created_by, include_unowned=(creator_role == "owner"))
        agent_grants = [g for g in _load_user_grants(conn, created_by) if can_contribute(g.permission)]
        if scoped_slug:
            owned = {s for s in owned if s == scoped_slug}
            agent_grants = [
                g for g in agent_grants
                if (g.scope_type == "project" and g.scope_value == scoped_slug)
                or (g.scope_type != "project" and g.project_slug == scoped_slug)
            ]
        # Throttle last_used_at writes (same 5-min window as touch_session) to avoid write locks on every GET
        now_dt = datetime.now(timezone.utc)
        now_str = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        threshold = (now_dt - timedelta(seconds=SESSION_TOUCH_SECONDS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not drow.get("last_used_at") or drow["last_used_at"] <= threshold:
            conn.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (now_str, row["id"]))
        return Actor(
            kind="agent",
            user_id=created_by,
            username=creator_username,
            display_name=row["name"],
            creator_role=creator_role,
            can_create_projects=can_create,
            scoped_project_slug=scoped_slug,
            api_key_id=row["id"],
            api_key_name=row["name"],
            grants=agent_grants,
            owned_projects=owned,
        )

    # 2. Browser user session cookie
    sess_token = request.cookies.get(SESSION_COOKIE, "").strip()
    if sess_token:
        token_hash = sha256_hex(sess_token)
        row = conn.execute(
            """SELECT u.*, s.expires_at, s.last_seen_at AS session_last_seen_at
               FROM sessions s
               JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = ? AND u.active = 1""",
            (token_hash,),
        ).fetchone()
        if row and row["expires_at"] > utc_now():
            touch_session(conn, token_hash, row["session_last_seen_at"], request)
            return build_user_actor(conn, row)

    # 3. Scoped share link (header, query param, or cookie)
    share_token = (
        request.headers.get("x-share-token", "").strip()
        or request.query_params.get("share", "").strip()
        or request.cookies.get(SHARE_COOKIE, "").strip()
    )
    if share_token:
        srow = _resolve_share_link(conn, share_token)
        if srow:
            return Actor(
                kind="share",
                display_name="Guest",
                share_id=srow["id"],
                share_token=srow["token"],
                share_label=srow["label"],
                grants=[
                    Grant(
                        scope_type=srow["scope_type"],
                        project_slug=srow["project_slug"],
                        scope_value=srow["scope_value"],
                        permission=srow["permission"],
                    )
                ],
            )

    # 4. Pre-setup bootstrap grace mode when zero users exist in DB
    if not has_any_users(conn):
        all_slugs = {r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()}
        return Actor(
            kind="setup_open",
            display_name="Owner",
            creator_role="owner",
            can_create_projects=True,
            owned_projects=all_slugs,
        )

    return Actor(kind="anonymous")


def require_authenticated(actor: Actor) -> None:
    if not actor.is_authenticated:
        raise HTTPException(401, "Authentication required")


def require_site_admin(actor: Actor) -> None:
    if not actor.is_authenticated:
        raise HTTPException(401, "Authentication required")
    if not actor.is_site_admin:
        raise HTTPException(403, "Site admin permission required")


def require_browser_user(actor: Actor, action: str = "this action") -> None:
    require_authenticated(actor)
    if actor.kind not in ("owner", "friend", "setup_open"):
        raise HTTPException(403, f"Browser login required for {action}")


def owns_project(actor: Actor, project_slug: str) -> bool:
    if not actor.is_authenticated or not project_slug:
        return False
    if actor.kind == "setup_open":
        return True
    return project_slug in actor.owned_projects


def can_create_project(actor: Actor, slug: str = "") -> bool:
    if not actor.is_authenticated:
        return False
    if actor.kind == "setup_open":
        return True
    if actor.kind == "share":
        return False
    if actor.kind == "agent":
        if actor.scoped_project_slug:
            if not slug or actor.scoped_project_slug != slug:
                return False
        return actor.can_create_projects or actor.is_admin_agent
    return actor.is_site_admin or actor.can_create_projects


# Grant permissions, weakest first:
# - viewer: read-only
# - commenter: advisory feedback/redlines/ideas (lead/owner forwards to agents)
# - trusted: advisory feedback/redlines/ideas straight to agent inbox
# - contributor: team builder; agents can check out work, upload reviews, collect own/claimed inbox
# - lead: decision maker; can officially approve/request changes, forward feedback, triage, force-release
# - co_owner: project-wide lead + manages team grants, share links and project settings (cannot delete game)
# - owner: project creator (or site admin); full control including delete
PERMISSION_RANK = {
    "viewer": 1,
    "commenter": 2,
    "trusted": 3,
    "contributor": 4,
    "lead": 5,
    "co_owner": 6,
    "owner": 7,
}
GRANT_PERMISSIONS = ("viewer", "commenter", "trusted", "contributor", "lead", "co_owner")
SHARE_PERMISSIONS = ("viewer", "commenter")


def permission_rank(perm: str | None) -> int:
    return PERMISSION_RANK.get(perm or "", 0)


def can_comment(perm: str | None) -> bool:
    return permission_rank(perm) >= PERMISSION_RANK["commenter"]


def can_contribute(perm: str | None) -> bool:
    return permission_rank(perm) >= PERMISSION_RANK["contributor"]


def can_decide(perm: str | None) -> bool:
    return permission_rank(perm) >= PERMISSION_RANK["lead"]


def can_manage_project(perm: str | None) -> bool:
    return permission_rank(perm) >= PERMISSION_RANK["co_owner"]


def _stronger(current: str | None, candidate: str) -> str | None:
    if candidate not in PERMISSION_RANK:
        return current
    if current is None or PERMISSION_RANK[candidate] > PERMISSION_RANK.get(current, 0):
        return candidate
    return current


def permission_for_project(actor: Actor, project_slug: str) -> str | None:
    """Return highest project-wide role ('owner' | 'co_owner' | 'lead' | 'contributor' | 'trusted' | 'commenter' | 'viewer' | None)."""
    if not actor.is_authenticated or not project_slug:
        return None
    if owns_project(actor, project_slug):
        return "owner"
    best: str | None = None
    for g in actor.grants:
        if g.scope_type == "project" and g.scope_value == project_slug:
            best = _stronger(best, g.permission)
    return best


def permission_for_dept(actor: Actor, project_slug: str, dept: str) -> str | None:
    """Return highest role on a specific department within a project (project-wide grants apply to all depts)."""
    if not actor.is_authenticated or not project_slug:
        return None
    best = permission_for_project(actor, project_slug)
    if best == "owner":
        return "owner"
    d = (dept or "").strip().lower()
    if d:
        for g in actor.grants:
            if g.scope_type == "dept" and g.project_slug == project_slug and g.scope_value.lower() == d:
                best = _stronger(best, g.permission)
    return best


def permission_for_review(actor: Actor, review_row: sqlite3.Row | dict[str, Any]) -> str | None:
    """Return highest role for the given review across project, dept, thread, and review grants."""
    if not actor.is_authenticated:
        return None
    proj = review_row["project_slug"]
    if owns_project(actor, proj):
        return "owner"
    best: str | None = None
    tk = review_row["thread_key"]
    rid = review_row["id"]
    dept = (review_row["dept"] or "").strip().lower()
    for g in actor.grants:
        matched = False
        if g.scope_type == "project" and g.scope_value == proj:
            matched = True
        elif g.scope_type == "dept" and g.project_slug == proj and dept and g.scope_value.lower() == dept:
            matched = True
        elif g.scope_type == "thread" and g.project_slug == proj and tk and g.scope_value == tk:
            matched = True
        elif g.scope_type == "review" and g.scope_value == rid and (not g.project_slug or g.project_slug == proj):
            matched = True
        if matched:
            best = _stronger(best, g.permission)
    return best


def max_project_role(actor: Actor, project_slug: str) -> str | None:
    """Return the highest role the actor holds anywhere in a project (project-wide OR any dept grant)."""
    best = permission_for_project(actor, project_slug)
    if best == "owner":
        return "owner"
    for g in actor.grants:
        if g.scope_type == "dept" and g.project_slug == project_slug:
            best = _stronger(best, g.permission)
    return best


def has_project_team_access(actor: Actor, project_slug: str, min_perm: str = "contributor") -> bool:
    """True if actor holds at least `min_perm` at the project level or on any department in the project."""
    return permission_rank(max_project_role(actor, project_slug)) >= permission_rank(min_perm)


def manageable_project_slugs(actor: Actor) -> set[str]:
    """Projects the actor owns or co-owns (can manage team grants, share links, and settings)."""
    slugs = set(actor.owned_projects)
    for g in actor.grants:
        if g.scope_type == "project" and g.permission == "co_owner":
            slugs.add(g.scope_value)
    return slugs


def team_project_slugs(
    actor: Actor,
    min_perm: str = "contributor",
    conn: sqlite3.Connection | None = None,
) -> set[str]:
    """Projects where the actor has at least `min_perm` (project-wide or on any dept)."""
    if actor.kind == "setup_open" and conn is not None:
        return {r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()}
    slugs = set(actor.owned_projects)
    min_r = permission_rank(min_perm)
    for g in actor.grants:
        if permission_rank(g.permission) < min_r:
            continue
        if g.scope_type == "project":
            slugs.add(g.scope_value)
        elif g.scope_type == "dept" and g.project_slug:
            slugs.add(g.project_slug)
    return slugs


def project_owner_id(conn: sqlite3.Connection, project_slug: str) -> int | None:
    row = conn.execute("SELECT owner_user_id FROM projects WHERE slug = ?", (project_slug,)).fetchone()
    return row["owner_user_id"] if row else None


def review_audience_user_ids(conn: sqlite3.Connection, review: sqlite3.Row | dict[str, Any]) -> set[int]:
    """Active user IDs who can view a review: project owner + project/dept/thread/review grantees."""
    proj = review["project_slug"]
    tk = review["thread_key"] or ""
    dept = (review["dept"] or "").strip().lower()
    rid = review["id"]
    ids: set[int] = set()
    oid = project_owner_id(conn, proj)
    if oid:
        ids.add(oid)
    rows = conn.execute(
        """SELECT g.user_id FROM user_grants g
           JOIN users u ON u.id = g.user_id AND u.active = 1
           WHERE (g.scope_type = 'project' AND g.scope_value = ?)
              OR (g.scope_type = 'dept' AND g.project_slug = ? AND LOWER(g.scope_value) = ? AND ? != '')
              OR (g.scope_type = 'thread' AND g.project_slug = ? AND g.scope_value = ? AND ? != '')
              OR (g.scope_type = 'review' AND g.scope_value = ? AND (g.project_slug = '' OR g.project_slug = ?))""",
        (proj, proj, dept, dept, proj, tk, tk, rid, proj),
    ).fetchall()
    ids.update(r["user_id"] for r in rows)
    if oid:
        ok = conn.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (oid,)).fetchone()
        if not ok:
            ids.discard(oid)
    return ids


def project_team_user_ids(
    conn: sqlite3.Connection,
    project_slug: str,
    dept: str = "",
    min_perm: str = "contributor",
) -> set[int]:
    """Active user IDs with at least `min_perm` on a project (or specific dept within it)."""
    min_r = permission_rank(min_perm)
    allowed_perms = [p for p, r in PERMISSION_RANK.items() if r >= min_r]
    ids: set[int] = set()
    oid = project_owner_id(conn, project_slug)
    if oid:
        ok = conn.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (oid,)).fetchone()
        if ok:
            ids.add(oid)
    if not allowed_perms:
        return ids
    ph = ",".join("?" for _ in allowed_perms)
    d = (dept or "").strip().lower()
    if d and d != "unsure":
        rows = conn.execute(
            f"""SELECT g.user_id FROM user_grants g
                JOIN users u ON u.id = g.user_id AND u.active = 1
                WHERE g.permission IN ({ph})
                  AND ((g.scope_type = 'project' AND g.scope_value = ?)
                    OR (g.scope_type = 'dept' AND g.project_slug = ? AND LOWER(g.scope_value) = ?))""",
            (*allowed_perms, project_slug, project_slug, d),
        ).fetchall()
    else:
        rows = conn.execute(
            f"""SELECT g.user_id FROM user_grants g
                JOIN users u ON u.id = g.user_id AND u.active = 1
                WHERE g.permission IN ({ph})
                  AND ((g.scope_type = 'project' AND g.scope_value = ?)
                    OR (g.scope_type = 'dept' AND g.project_slug = ?))""",
            (*allowed_perms, project_slug, project_slug),
        ).fetchall()
    ids.update(r["user_id"] for r in rows)
    return ids


def can_manage_project_slug(actor: Actor, project_slug: str) -> bool:
    if not actor.is_authenticated or not project_slug:
        return False
    if actor.is_site_admin or actor.kind == "setup_open":
        return True
    return can_manage_project(permission_for_project(actor, project_slug))


def accessible_project_slugs(actor: Actor, conn: sqlite3.Connection) -> set[str]:
    if actor.kind == "setup_open":
        return {r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()}
    slugs: set[str] = set(actor.owned_projects)
    for g in actor.grants:
        if g.scope_type == "project":
            slugs.add(g.scope_value)
        elif g.project_slug:
            slugs.add(g.project_slug)
        elif g.scope_type == "review":
            r = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (g.scope_value,)).fetchone()
            if r:
                slugs.add(r["project_slug"])
    return slugs


def serialize_actor(actor: Actor, conn: sqlite3.Connection) -> dict[str, Any]:
    needs_setup = not has_any_users(conn)
    is_admin = actor.kind == "owner" or needs_setup
    can_create = bool(is_admin or actor.can_create_projects)
    manageable = sorted(manageable_project_slugs(actor))
    team_projs = sorted(team_project_slugs(actor, "contributor"))
    has_owned = bool(actor.owned_projects) or is_admin
    can_use_keys = bool(is_admin or can_create or actor.owned_projects or team_projs)
    return {
        "needs_setup": needs_setup,
        "authenticated": actor.is_authenticated and actor.kind != "setup_open",
        "kind": actor.kind,
        "is_owner": is_admin,
        "is_site_admin": is_admin,
        "is_privileged": is_admin or has_owned,
        "can_create_projects": can_create,
        "can_use_api_keys": can_use_keys,
        "owned_projects": sorted(actor.owned_projects),
        "manageable_projects": manageable,
        "team_projects": team_projs,
        "default_quota_mb": db.DEFAULT_QUOTA_MB,
        "max_file_mb": db.MAX_FILE_MB,
        "user": {
            "id": actor.user_id,
            "username": actor.username,
            "display_name": actor.display_name,
            "role": "owner" if is_admin else actor.kind,
            "can_create_projects": can_create,
            "must_change_password": actor.must_change_password,
        }
        if actor.is_authenticated
        else None,
        "share": {
            "id": actor.share_id,
            "label": actor.share_label,
            "scope_type": actor.grants[0].scope_type,
            "project_slug": actor.grants[0].project_slug,
            "scope_value": actor.grants[0].scope_value,
            "permission": actor.grants[0].permission,
        }
        if actor.kind == "share" and actor.grants
        else None,
        "grants": [
            {
                "scope_type": g.scope_type,
                "project_slug": g.project_slug,
                "scope_value": g.scope_value,
                "permission": g.permission,
            }
            for g in actor.grants
        ],
    }
