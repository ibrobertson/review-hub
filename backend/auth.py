"""Authentication, session management, API keys, scoped user grants & share links for Review Hub."""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, Request, Response

from db import utc_now

SESSION_COOKIE = "rh_session"
SHARE_COOKIE = "rh_share"
SESSION_DAYS = 30
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")

# Lightweight in-memory login rate limiter: ip -> list[monotonic timestamps]
_login_failures: dict[str, list[float]] = {}
LOGIN_WINDOW_SEC = 300
LOGIN_MAX_FAILURES = 12


@dataclass
class Grant:
    scope_type: str  # 'project' | 'thread' | 'review'
    project_slug: str
    scope_value: str
    permission: str  # 'viewer' | 'commenter'


@dataclass
class Actor:
    kind: str  # 'owner' | 'agent' | 'friend' | 'share' | 'setup_open' | 'anonymous'
    user_id: int | None = None
    username: str = ""
    display_name: str = ""
    api_key_id: int | None = None
    api_key_name: str = ""
    share_id: int | None = None
    share_token: str = ""
    share_label: str = ""
    grants: list[Grant] = field(default_factory=list)

    @property
    def is_privileged(self) -> bool:
        return self.kind in ("owner", "agent", "setup_open")

    @property
    def is_owner(self) -> bool:
        return self.kind in ("owner", "setup_open")

    @property
    def is_authenticated(self) -> bool:
        return self.kind != "anonymous"


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 16384, 8, 1
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        parts = stored.split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.b64decode(parts[4])
        expected = base64.b64decode(parts[5])
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def normalize_username(raw: str) -> str:
    u = raw.strip().lower()
    if not USERNAME_RE.match(u):
        raise HTTPException(
            400,
            "Username must be 2–32 characters using lowercase letters, numbers, '.', '_' or '-'.",
        )
    return u


def check_login_rate_limit(client_ip: str) -> None:
    now = time.monotonic()
    recent = [t for t in _login_failures.get(client_ip, []) if now - t < LOGIN_WINDOW_SEC]
    _login_failures[client_ip] = recent
    if len(recent) >= LOGIN_MAX_FAILURES:
        raise HTTPException(429, "Too many failed login attempts. Please wait a few minutes and try again.")


def record_login_failure(client_ip: str) -> None:
    now = time.monotonic()
    recent = [t for t in _login_failures.get(client_ip, []) if now - t < LOGIN_WINDOW_SEC]
    recent.append(now)
    _login_failures[client_ip] = recent


def clear_login_failures(client_ip: str) -> None:
    _login_failures.pop(client_ip, None)


def is_https_request(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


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


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(SHARE_COOKIE, path="/")


def create_session(conn: sqlite3.Connection, user_id: int) -> str:
    raw = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    exp = (now + timedelta(days=SESSION_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
        (sha256_hex(raw), user_id, exp, now.strftime("%Y-%m-%dT%H:%M:%SZ")),
    )
    return raw


def create_api_key(conn: sqlite3.Connection, name: str, created_by: int | None = None) -> tuple[str, sqlite3.Row]:
    raw = f"rhk_{secrets.token_urlsafe(28)}"
    prefix = raw[:12]
    cur = conn.execute(
        """INSERT INTO api_keys (name, key_prefix, key_hash, created_by, created_at)
           VALUES (?, ?, ?, ?, ?)""",
        (name.strip() or "Agent Key", prefix, sha256_hex(raw), created_by, utc_now()),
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


def _resolve_share_link(conn: sqlite3.Connection, token: str) -> sqlite3.Row | None:
    if not token:
        return None
    row = conn.execute(
        "SELECT * FROM share_links WHERE token = ? AND revoked = 0",
        (token,),
    ).fetchone()
    if not row:
        return None
    if row["expires_at"] and row["expires_at"] < utc_now():
        return None
    return row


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
        conn.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (utc_now(), row["id"]))
        return Actor(
            kind="agent",
            display_name=row["name"],
            api_key_id=row["id"],
            api_key_name=row["name"],
        )

    # 2. Browser user session cookie
    sess_token = request.cookies.get(SESSION_COOKIE, "").strip()
    if sess_token:
        row = conn.execute(
            """SELECT u.*, s.expires_at
               FROM sessions s
               JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = ? AND u.active = 1""",
            (sha256_hex(sess_token),),
        ).fetchone()
        if row and row["expires_at"] > utc_now():
            grants = [] if row["role"] == "owner" else _load_user_grants(conn, row["id"])
            return Actor(
                kind="owner" if row["role"] == "owner" else "friend",
                user_id=row["id"],
                username=row["username"],
                display_name=row["display_name"],
                grants=grants,
            )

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
        return Actor(kind="setup_open", display_name="Owner")

    return Actor(kind="anonymous")


def require_authenticated(actor: Actor) -> None:
    if not actor.is_authenticated:
        raise HTTPException(401, "Authentication required")


def require_privileged(actor: Actor) -> None:
    if not actor.is_authenticated:
        raise HTTPException(401, "Authentication required")
    if not actor.is_privileged:
        raise HTTPException(403, "Owner or agent permission required")


def require_owner(actor: Actor) -> None:
    if not actor.is_authenticated:
        raise HTTPException(401, "Authentication required")
    if not actor.is_owner:
        raise HTTPException(403, "Owner permission required")


def permission_for_review(actor: Actor, review_row: sqlite3.Row | dict[str, Any]) -> str | None:
    """Return 'owner' | 'commenter' | 'viewer' | None for the given review."""
    if actor.is_privileged:
        return "owner"
    if not actor.is_authenticated:
        return None
    best: str | None = None
    proj = review_row["project_slug"]
    tk = review_row["thread_key"]
    rid = review_row["id"]
    for g in actor.grants:
        matched = False
        if g.scope_type == "project" and g.scope_value == proj:
            matched = True
        elif g.scope_type == "thread" and g.project_slug == proj and tk and g.scope_value == tk:
            matched = True
        elif g.scope_type == "review" and g.scope_value == rid:
            matched = True
        if matched:
            if g.permission == "commenter":
                return "commenter"
            best = "viewer"
    return best


def accessible_project_slugs(actor: Actor, conn: sqlite3.Connection) -> set[str]:
    if actor.is_privileged:
        return {r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()}
    slugs: set[str] = set()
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
    return {
        "needs_setup": needs_setup,
        "authenticated": actor.is_authenticated and actor.kind != "setup_open",
        "kind": actor.kind,
        "is_owner": actor.kind == "owner" or needs_setup,
        "is_privileged": actor.is_privileged,
        "user": {
            "id": actor.user_id,
            "username": actor.username,
            "display_name": actor.display_name,
            "role": "owner" if actor.is_owner else actor.kind,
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
