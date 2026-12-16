"""Auth, sessions, user directory, grants, share links, API keys, and backups routes."""
from __future__ import annotations

import asyncio
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response

from auth import (
    Actor,
    GRANT_PERMISSIONS,
    SESSION_COOKIE,
    SHARE_PERMISSIONS,
    build_user_actor,
    can_manage_project_slug,
    clear_auth_cookies,
    create_api_key,
    create_session,
    get_client_ip,
    has_any_users,
    has_project_team_access,
    manageable_project_slugs,
    normalize_username,
    owns_project,
    require_authenticated,
    require_browser_user,
    require_site_admin,
    resolve_actor,
    serialize_actor,
    set_session_cookie,
    set_share_cookie,
    sha256_hex,
    team_project_slugs,
)
from backup import backup_dir, backup_overview, run_backup
import db
from db import get_conn, utc_now
from deps import require_project_or_site_admin, resolve_scope_project
from events import evict_share_subscribers, evict_user_subscribers
from schemas import (
    CreateApiKeyIn,
    CreateShareIn,
    CreateUserIn,
    GrantIn,
    LoginIn,
    PasswordChangeIn,
    SetupOwnerIn,
    ShareSessionIn,
    UpdateUserIn,
)
from security import (
    check_login_rate_limit,
    clear_login_failures,
    hash_password,
    password_needs_rehash,
    password_problem,
    record_login_failure,
    require_good_password,
    require_protected_channel,
    verify_password,
    verify_password_dummy,
)
from serializers import API_KEY_UNUSED_DAYS, serialize_api_key, serialize_share, slugify

router = APIRouter()

def _validate_scope(scope_type: str, permission: str, allow_trusted: bool = True) -> None:
    allowed_scopes = ("project", "dept", "thread", "review") if allow_trusted else ("project", "thread", "review")
    if scope_type not in allowed_scopes:
        raise HTTPException(400, "scope_type must be " + ", ".join(f"'{s}'" for s in allowed_scopes))
    allowed = GRANT_PERMISSIONS if allow_trusted else SHARE_PERMISSIONS
    if permission not in allowed:
        if not allow_trusted and permission in ("trusted", "contributor", "lead", "co_owner"):
            raise HTTPException(400, f"'{permission}' can only be given to a named user, not a share link")
        raise HTTPException(400, "permission must be " + ", ".join(f"'{a}'" for a in allowed))
    if permission == "co_owner" and scope_type != "project":
        raise HTTPException(400, "co_owner permission must be granted at the 'project' scope")


@router.get("/api/auth/me")
def auth_me(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        return serialize_actor(actor, conn)


@router.post("/api/auth/setup")
def auth_setup(body: SetupOwnerIn, request: Request, response: Response) -> dict[str, Any]:
    require_protected_channel(request)
    username = normalize_username(body.username)
    display_name = body.display_name.strip() or username
    require_good_password(body.password, username, display_name)
    pw_hash = hash_password(body.password)
    with get_conn(immediate=True) as conn:
        if has_any_users(conn):
            raise HTTPException(409, "Owner account already exists. Please log in.")
        now = utc_now()
        cur = conn.execute(
            """INSERT INTO users (username, display_name, password_hash, role, can_create_projects, active, created_at)
               VALUES (?, ?, ?, 'owner', 1, 1, ?)""",
            (username, display_name, pw_hash, now),
        )
        uid = cur.lastrowid
        # Assign any pre-existing unowned projects to the initial site owner with unlimited quota
        conn.execute("UPDATE projects SET owner_user_id = ?, storage_quota_mb = 0 WHERE owner_user_id IS NULL", (uid,))
        sess = create_session(conn, uid, request)
        raw_key, key_row = create_api_key(conn, "Default Agent Key", created_by=uid)
        set_session_cookie(response, request, sess)
        urow = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        actor = build_user_actor(conn, urow)
        return {
            "actor": serialize_actor(actor, conn),
            "api_key": raw_key,
            "api_key_meta": {
                "id": key_row["id"],
                "name": key_row["name"],
                "key_prefix": key_row["key_prefix"],
                "project_slug": key_row["project_slug"],
                "created_at": key_row["created_at"],
            },
        }


@router.post("/api/auth/login")
def auth_login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
    require_protected_channel(request)
    client_ip = get_client_ip(request)
    username = body.username.strip().lower()
    check_login_rate_limit(client_ip, username)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ? AND active = 1", (username,)).fetchone()
        if not row:
            verify_password_dummy(body.password)
            ok = False
        else:
            ok = verify_password(body.password, row["password_hash"])
    if not ok or not row:
        record_login_failure(client_ip, username)
        raise HTTPException(401, "Invalid username or password")
    clear_login_failures(client_ip, username)
    with get_conn() as conn:
        if password_needs_rehash(row["password_hash"]):
            # Upgrade older scrypt hashes to Argon2id now that we have the password
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(body.password), row["id"]))
        if password_problem(body.password, row["username"], row["display_name"]):
            conn.execute("UPDATE users SET must_change_password = 1 WHERE id = ?", (row["id"],))
        row = conn.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone()
        sess = create_session(conn, row["id"], request)
        set_session_cookie(response, request, sess)
        actor = build_user_actor(conn, row)
        return {"actor": serialize_actor(actor, conn)}


@router.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict[str, Any]:
    sess_token = request.cookies.get(SESSION_COOKIE, "").strip()
    if sess_token:
        with get_conn() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (sha256_hex(sess_token),))
    clear_auth_cookies(response, request)
    return {"ok": True}


@router.post("/api/auth/password")
def auth_change_password(body: PasswordChangeIn, request: Request) -> dict[str, Any]:
    """Signed-in users change their own password from the browser.

    Agent API keys and share links can't. Wrong current passwords count toward
    the login rate limit, and every other browser session of the account is
    signed out (the one making the change stays signed in).
    """
    require_protected_channel(request)
    client_ip = get_client_ip(request)
    # Close Connection 1 before rate-limit helpers (which open Connection 2) to prevent SQLite self-deadlock.
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        if not actor.user_id or actor.kind not in ("owner", "friend"):
            raise HTTPException(401, "Sign in to change your password.")
        row = conn.execute("SELECT * FROM users WHERE id = ?", (actor.user_id,)).fetchone()
    check_login_rate_limit(client_ip, actor.username)
    if not row or not verify_password(body.current_password, row["password_hash"]):
        record_login_failure(client_ip, actor.username)
        raise HTTPException(400, "Current password is incorrect")
    if body.new_password == body.current_password:
        raise HTTPException(400, "The new password is the same as the current one.")
    require_good_password(body.new_password, row["username"], row["display_name"])
    new_hash = hash_password(body.new_password)
    current = request.cookies.get(SESSION_COOKIE, "").strip()
    with get_conn() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (new_hash, actor.user_id),
        )
        conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
            (actor.user_id, sha256_hex(current) if current else ""),
        )
    clear_login_failures(client_ip, actor.username)
    return {"ok": True}


def _session_user(request: Request, conn: sqlite3.Connection) -> tuple[Actor, str]:
    """The signed-in browser user and their session's token hash; agents and guests are refused."""
    actor = resolve_actor(request, conn)
    current = request.cookies.get(SESSION_COOKIE, "").strip()
    if not actor.user_id or actor.kind not in ("owner", "friend") or not current:
        raise HTTPException(401, "Sign in to manage your devices.")
    return actor, sha256_hex(current)


@router.get("/api/auth/sessions")
def auth_list_sessions(request: Request) -> dict[str, Any]:
    """The browsers signed in to your account, most recently active first."""
    with get_conn() as conn:
        actor, current_hash = _session_user(request, conn)
        conn.execute("DELETE FROM sessions WHERE user_id = ? AND expires_at <= ?", (actor.user_id, utc_now()))
        rows = conn.execute(
            """SELECT token_hash, public_id, user_agent, created_at, last_seen_at, expires_at
               FROM sessions WHERE user_id = ?
               ORDER BY COALESCE(last_seen_at, created_at) DESC""",
            (actor.user_id,),
        ).fetchall()
    return {
        "sessions": [
            {
                "id": r["public_id"],
                "user_agent": r["user_agent"],
                "created_at": r["created_at"],
                "last_seen_at": r["last_seen_at"] or r["created_at"],
                "expires_at": r["expires_at"],
                "current": r["token_hash"] == current_hash,
            }
            for r in rows
        ]
    }


@router.delete("/api/auth/sessions/{session_id}")
def auth_revoke_session(session_id: str, request: Request, response: Response) -> dict[str, Any]:
    """Sign out one of your own devices. Signing out the current one also clears its cookie."""
    with get_conn() as conn:
        actor, current_hash = _session_user(request, conn)
        row = conn.execute(
            "SELECT token_hash FROM sessions WHERE public_id = ? AND user_id = ?",
            (session_id, actor.user_id),
        ).fetchone()
        if not row:
            raise HTTPException(404, "That device is already signed out.")
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (row["token_hash"],))
    was_current = row["token_hash"] == current_hash
    if was_current:
        clear_auth_cookies(response, request)
    evict_user_subscribers(actor.user_id)
    return {"ok": True, "signed_out_current": was_current}


@router.post("/api/auth/sessions/sign-out-others")
def auth_revoke_other_sessions(request: Request) -> dict[str, Any]:
    """Sign out every browser on your account except this one."""
    with get_conn() as conn:
        actor, current_hash = _session_user(request, conn)
        cur = conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
            (actor.user_id, current_hash),
        )
    return {"ok": True, "signed_out": cur.rowcount}


@router.post("/api/auth/share-session")
def auth_share_session(body: ShareSessionIn, request: Request, response: Response) -> dict[str, Any]:
    token = body.token.strip()
    with get_conn() as conn:
        srow = conn.execute("SELECT * FROM share_links WHERE token = ? AND revoked = 0", (token,)).fetchone()
        if not srow or (srow["expires_at"] and srow["expires_at"] < utc_now()):
            raise HTTPException(404, "This share link is invalid, revoked, or expired.")
        conn.execute("UPDATE share_links SET use_count = use_count + 1 WHERE id = ?", (srow["id"],))
        set_share_cookie(response, request, token)
        # Resolve target route so the frontend jumps straight to the shared item
        proj = srow["project_slug"]
        review_id = ""
        if srow["scope_type"] == "review":
            review_id = srow["scope_value"]
            if not proj:
                r = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (review_id,)).fetchone()
                if r:
                    proj = r["project_slug"]
        elif srow["scope_type"] == "thread":
            r = conn.execute(
                "SELECT id, project_slug FROM reviews WHERE project_slug = ? AND thread_key = ? ORDER BY created_at DESC LIMIT 1",
                (proj, srow["scope_value"]),
            ).fetchone()
            if r:
                review_id = r["id"]
                proj = r["project_slug"]
        elif srow["scope_type"] == "project":
            proj = srow["scope_value"]

        from auth import Grant
        actor = Actor(
            kind="share",
            display_name="Guest",
            share_id=srow["id"],
            share_token=srow["token"],
            share_label=srow["label"],
            grants=[
                Grant(
                    scope_type=srow["scope_type"],
                    project_slug=proj,
                    scope_value=srow["scope_value"],
                    permission=srow["permission"],
                )
            ],
        )
        return {
            "actor": serialize_actor(actor, conn),
            "target": {
                "scope_type": srow["scope_type"],
                "project_slug": proj,
                "review_id": review_id,
                "thread_key": srow["scope_value"] if srow["scope_type"] == "thread" else "",
            },
        }


# ---- Admin & Creator Access: Users, Directory, Grants, Share Links, API Keys & Quotas ----


def _serialize_admin_user(conn: sqlite3.Connection, u: sqlite3.Row, by_user_grants: dict[int, list[dict[str, Any]]]) -> dict[str, Any]:
    item = dict(u)
    item["active"] = bool(item["active"])
    item["can_create_projects"] = bool(item.get("can_create_projects", 0) or item["role"] == "owner")
    owned = conn.execute("SELECT slug FROM projects WHERE owner_user_id = ?", (u["id"],)).fetchall()
    item["owned_projects"] = [r["slug"] for r in owned]
    item["storage_used_bytes"] = sum(db.project_storage_bytes(r["slug"]) for r in owned)
    item["grants"] = by_user_grants.get(u["id"], [])
    return item


@router.get("/api/directory/users")
def list_directory_users(request: Request) -> dict[str, Any]:
    """Minimal list of active users so any game creator can grant access to friends."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if not (
            actor.is_site_admin
            or actor.can_create_projects
            or actor.owned_projects
            or manageable_project_slugs(actor)
            or team_project_slugs(actor, "lead")
        ):
            raise HTTPException(403, "Project creator, co-owner, or lead permission required")
        rows = conn.execute(
            "SELECT id, username, display_name, role FROM users WHERE active = 1 ORDER BY display_name ASC, username ASC"
        ).fetchall()
        return {
            "users": [
                {
                    "id": r["id"],
                    "username": r["username"],
                    "display_name": r["display_name"],
                    "role": r["role"],
                }
                for r in rows
                if r["id"] != actor.user_id
            ]
        }


@router.get("/api/admin/users")
def admin_list_users(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_site_admin(actor)
        users = conn.execute(
            "SELECT id, username, display_name, role, can_create_projects, active, created_at FROM users ORDER BY id ASC"
        ).fetchall()
        grants = conn.execute("SELECT * FROM user_grants ORDER BY id DESC").fetchall()
        by_user: dict[int, list[dict[str, Any]]] = {}
        for g in grants:
            by_user.setdefault(g["user_id"], []).append(dict(g))
        return {"users": [_serialize_admin_user(conn, u, by_user) for u in users]}


@router.post("/api/admin/users")
def admin_create_user(body: CreateUserIn, request: Request) -> dict[str, Any]:
    require_protected_channel(request)
    username = normalize_username(body.username)
    display_name = body.display_name.strip() or username
    require_good_password(body.password, username, display_name)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_site_admin(actor)
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            raise HTTPException(409, f"Username '{username}' already exists")
        now = utc_now()
        cur = conn.execute(
            """INSERT INTO users (username, display_name, password_hash, role, can_create_projects, active, created_at,
                                  must_change_password)
               VALUES (?, ?, ?, 'friend', ?, 1, ?, 1)""",
            (username, display_name, hash_password(body.password), 1 if body.can_create_projects else 0, now),
        )
        uid = cur.lastrowid
        for g in body.grants:
            _validate_scope(g.scope_type, g.permission)
            conn.execute(
                """INSERT OR REPLACE INTO user_grants (user_id, scope_type, project_slug, scope_value, permission, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (uid, g.scope_type, g.project_slug.strip(), g.scope_value.strip(), g.permission, now),
            )
        user_row = conn.execute(
            "SELECT id, username, display_name, role, can_create_projects, active, created_at FROM users WHERE id = ?",
            (uid,),
        ).fetchone()
        grants = [dict(r) for r in conn.execute("SELECT * FROM user_grants WHERE user_id = ?", (uid,)).fetchall()]
        return {"user": _serialize_admin_user(conn, user_row, {uid: grants})}


@router.patch("/api/admin/users/{user_id}")
def admin_update_user(user_id: int, body: UpdateUserIn, request: Request) -> dict[str, Any]:
    if body.password is not None:
        require_protected_channel(request)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_site_admin(actor)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(404, "User not found")
        if body.active is False and user_id == actor.user_id:
            raise HTTPException(400, "You cannot deactivate your own admin account.")
        if body.display_name is not None:
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (body.display_name.strip() or row["username"], user_id))
        if body.active is not None:
            conn.execute("UPDATE users SET active = ? WHERE id = ?", (1 if body.active else 0, user_id))
            if not body.active:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                evict_user_subscribers(user_id)
        if body.can_create_projects is not None and row["role"] != "owner":
            conn.execute(
                "UPDATE users SET can_create_projects = ? WHERE id = ?",
                (1 if body.can_create_projects else 0, user_id),
            )
        if body.password is not None:
            require_good_password(body.password, row["username"], row["display_name"])
            is_self = user_id == actor.user_id
            # Someone else chose this password, so the user picks their own at next sign-in.
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = ? WHERE id = ?",
                (hash_password(body.password), 0 if is_self else 1, user_id),
            )
            if not is_self:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        updated = conn.execute(
            "SELECT id, username, display_name, role, can_create_projects, active, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        grants = [dict(r) for r in conn.execute("SELECT * FROM user_grants WHERE user_id = ?", (user_id,)).fetchall()]
        return {"user": _serialize_admin_user(conn, updated, {user_id: grants})}


@router.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_site_admin(actor)
        if user_id == actor.user_id:
            raise HTTPException(400, "You cannot delete your own admin account.")
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(404, "User not found")
        if row["role"] == "owner":
            raise HTTPException(400, "Cannot delete an admin account.")
        # Revoke/delete user's API keys and sessions BEFORE deleting user so orphaned keys can never escalate
        conn.execute("DELETE FROM api_keys WHERE created_by = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    evict_user_subscribers(user_id)
    return {"deleted": user_id}


@router.get("/api/admin/projects")
def admin_list_all_projects(request: Request) -> dict[str, Any]:
    """Site-admin inventory of all games and disk storage usage across the server."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_site_admin(actor)
        rows = conn.execute(
            """SELECT p.*, u.username AS owner_username, u.display_name AS owner_display_name
               FROM projects p
               LEFT JOIN users u ON u.id = p.owner_user_id
               ORDER BY p.created_at DESC"""
        ).fetchall()
        out = []
        total_bytes = 0
        for p in rows:
            used = db.project_storage_bytes(p["slug"])
            total_bytes += used
            rev_count = conn.execute("SELECT COUNT(*) FROM reviews WHERE project_slug = ?", (p["slug"],)).fetchone()[0]
            grant_count = conn.execute(
                "SELECT COUNT(*) FROM user_grants WHERE project_slug = ? OR (scope_type = 'project' AND scope_value = ?)",
                (p["slug"], p["slug"]),
            ).fetchone()[0]
            out.append({
                "slug": p["slug"],
                "name": p["name"],
                "description": p["description"],
                "owner_user_id": p["owner_user_id"],
                "owner_username": p["owner_username"] or "",
                "owner_display_name": p["owner_display_name"] or "Unassigned",
                "storage_used_bytes": used,
                "storage_quota_mb": int(p["storage_quota_mb"]) if p["storage_quota_mb"] is not None else db.DEFAULT_QUOTA_MB,
                "review_count": rev_count,
                "grant_count": grant_count,
                "created_at": p["created_at"],
            })
        return {
            "projects": out,
            "total_storage_bytes": total_bytes,
            "default_quota_mb": db.DEFAULT_QUOTA_MB,
            "max_file_mb": db.MAX_FILE_MB,
        }


@router.get("/api/projects/{slug}/grants")
def list_project_grants(slug: str, request: Request) -> dict[str, Any]:
    """List user grants on a specific project (Project Owner or Site Admin)."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_project_or_site_admin(actor, slug)
        rows = conn.execute(
            """SELECT g.*, u.username, u.display_name
               FROM user_grants g
               JOIN users u ON u.id = g.user_id
               WHERE g.project_slug = ? OR (g.scope_type = 'project' AND g.scope_value = ?)
               ORDER BY g.id DESC""",
            (slug, slug),
        ).fetchall()
        return {"grants": [dict(r) for r in rows]}


@router.post("/api/admin/users/{user_id}/grants")
def admin_add_grant(user_id: int, body: GrantIn, request: Request) -> dict[str, Any]:
    _validate_scope(body.scope_type, body.permission)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind == "share" or actor.kind == "agent":
            raise HTTPException(403, "Browser login required to manage grants")
        target_user = conn.execute("SELECT id, username, display_name FROM users WHERE id = ?", (user_id,)).fetchone()
        if not target_user:
            raise HTTPException(404, "User not found")
        proj, val = resolve_scope_project(conn, body.scope_type, body.project_slug, body.scope_value)
        if not actor.is_site_admin and not can_manage_project_slug(actor, proj):
            raise HTTPException(403, f"You can only grant access to games you own or co-own (not '{proj}')")
        prow = conn.execute("SELECT owner_user_id FROM projects WHERE slug = ?", (proj,)).fetchone()
        if not prow:
            raise HTTPException(404, f"Project '{proj}' not found")
        if prow["owner_user_id"] == user_id:
            raise HTTPException(400, "That user already owns this game.")
        conn.execute(
            """INSERT OR REPLACE INTO user_grants (user_id, scope_type, project_slug, scope_value, permission, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_id, body.scope_type, proj, val, body.permission, utc_now()),
        )
        grant = conn.execute(
            """SELECT g.*, u.username, u.display_name
               FROM user_grants g
               JOIN users u ON u.id = g.user_id
               WHERE g.user_id = ? AND g.scope_type = ? AND g.project_slug = ? AND g.scope_value = ?""",
            (user_id, body.scope_type, proj, val),
        ).fetchone()
        return {"grant": dict(grant)}


@router.delete("/api/admin/grants/{grant_id}")
def admin_delete_grant(grant_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_browser_user(actor, "managing grants")
        row = conn.execute("SELECT * FROM user_grants WHERE id = ?", (grant_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Grant not found")
        proj = row["project_slug"] or (row["scope_value"] if row["scope_type"] == "project" else "")
        require_project_or_site_admin(actor, proj)
        conn.execute("DELETE FROM user_grants WHERE id = ?", (grant_id,))
    evict_user_subscribers(row["user_id"])
    return {"deleted": grant_id}


@router.get("/api/admin/shares")
def admin_list_shares(
    request: Request,
    review_id: str = Query(""),
    project: str = Query(""),
) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_browser_user(actor, "listing share links")
        managed = sorted(manageable_project_slugs(actor))
        if not (actor.is_site_admin or managed or actor.can_create_projects):
            raise HTTPException(403, "Project owner or co-owner permission required")
        clauses, params = ["revoked = 0"], []
        if review_id:
            r = conn.execute("SELECT project_slug, thread_key FROM reviews WHERE id = ?", (review_id,)).fetchone()
            if not r:
                return {"shares": []}
            require_project_or_site_admin(actor, r["project_slug"])
            if r["thread_key"]:
                clauses.append("((scope_type = 'review' AND scope_value = ?) OR (scope_type = 'thread' AND project_slug = ? AND scope_value = ?) OR (scope_type = 'project' AND scope_value = ?))")
                params.extend([review_id, r["project_slug"], r["thread_key"], r["project_slug"]])
            else:
                clauses.append("((scope_type = 'review' AND scope_value = ?) OR (scope_type = 'project' AND scope_value = ?))")
                params.extend([review_id, r["project_slug"]])
        elif project and project != "all":
            require_project_or_site_admin(actor, project)
            clauses.append("(project_slug = ? OR (scope_type = 'project' AND scope_value = ?))")
            params.extend([project, project])
        elif not actor.is_site_admin:
            if not managed:
                return {"shares": []}
            ph = ",".join("?" for _ in managed)
            clauses.append(f"(project_slug IN ({ph}) OR (scope_type = 'project' AND scope_value IN ({ph})))")
            params.extend(managed)
            params.extend(managed)
        rows = conn.execute(
            f"SELECT * FROM share_links WHERE {' AND '.join(clauses)} ORDER BY created_at DESC",
            params,
        ).fetchall()
        return {"shares": [serialize_share(r) for r in rows]}


@router.post("/api/admin/shares")
def admin_create_share(body: CreateShareIn, request: Request) -> dict[str, Any]:
    _validate_scope(body.scope_type, body.permission, allow_trusted=False)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind in ("share", "agent"):
            raise HTTPException(403, "Browser login required to create share links")
        token = secrets.token_urlsafe(24)
        proj, val = resolve_scope_project(conn, body.scope_type, body.project_slug, body.scope_value)
        require_project_or_site_admin(actor, proj)
        expires_at = ""
        if body.expires_in_days and body.expires_in_days > 0:
            expires_at = (datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        cur = conn.execute(
            """INSERT INTO share_links
               (token, label, scope_type, project_slug, scope_value, permission, expires_at, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (token, body.label.strip(), body.scope_type, proj, val, body.permission, expires_at, actor.user_id, utc_now()),
        )
        row = conn.execute("SELECT * FROM share_links WHERE id = ?", (cur.lastrowid,)).fetchone()
        return {"share": serialize_share(row)}


@router.delete("/api/admin/shares/{share_id}")
def admin_revoke_share(share_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_browser_user(actor, "revoking share links")
        row = conn.execute("SELECT * FROM share_links WHERE id = ?", (share_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Share link not found")
        proj = row["project_slug"] or (row["scope_value"] if row["scope_type"] == "project" else "")
        if not actor.is_site_admin and row["created_by"] != actor.user_id and not can_manage_project_slug(actor, proj):
            raise HTTPException(403, "You can only revoke share links for games you own or co-own")
        conn.execute("UPDATE share_links SET revoked = 1 WHERE id = ?", (share_id,))
    evict_share_subscribers(share_id)
    return {"revoked": share_id}


@router.get("/api/admin/api-keys")
def admin_list_api_keys(request: Request, all_keys: bool = Query(False)) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind in ("share", "agent"):
            raise HTTPException(403, "Browser login required to manage API keys")
        if not (actor.is_site_admin or actor.can_create_projects or actor.owned_projects or team_project_slugs(actor, "contributor")):
            raise HTTPException(403, "Creator or team contributor permission required to use Agent API keys")
        if actor.is_site_admin and all_keys:
            rows = conn.execute(
                """SELECT k.id, k.name, k.key_prefix, k.project_slug, k.created_by, k.last_used_at, k.revoked, k.created_at, k.expires_at,
                          u.username AS owner_username, u.display_name AS owner_display_name
                   FROM api_keys k
                   LEFT JOIN users u ON u.id = k.created_by
                   ORDER BY k.created_at DESC"""
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT k.id, k.name, k.key_prefix, k.project_slug, k.created_by, k.last_used_at, k.revoked, k.created_at, k.expires_at,
                          u.username AS owner_username, u.display_name AS owner_display_name
                   FROM api_keys k
                   LEFT JOIN users u ON u.id = k.created_by
                   WHERE k.created_by = ?
                   ORDER BY k.created_at DESC""",
                (actor.user_id,),
            ).fetchall()
        return {
            "api_keys": [serialize_api_key(r) for r in rows],
            "unused_after_days": API_KEY_UNUSED_DAYS,
        }


@router.post("/api/admin/api-keys")
def admin_create_api_key(body: CreateApiKeyIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind in ("share", "agent"):
            raise HTTPException(403, "Browser login required to create API keys")
        if not (actor.is_site_admin or actor.can_create_projects or actor.owned_projects or team_project_slugs(actor, "contributor")):
            raise HTTPException(403, "Creator or team contributor permission required to create Agent API keys")
        scoped = slugify(body.project_slug) if body.project_slug.strip() else ""
        if scoped and not (owns_project(actor, scoped) or has_project_team_access(actor, scoped, "contributor")):
            raise HTTPException(403, f"You can only scope an API key to a game you own or contribute to ('{scoped}')")
        raw, row = create_api_key(
            conn, body.name, created_by=actor.user_id, project_slug=scoped, expires_in_days=body.expires_in_days
        )
        return {"key": raw, "api_key": serialize_api_key(row)}


@router.delete("/api/admin/api-keys/{key_id}")
def admin_revoke_api_key(key_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_browser_user(actor, "revoking API keys")
        row = conn.execute("SELECT * FROM api_keys WHERE id = ?", (key_id,)).fetchone()
        if not row:
            raise HTTPException(404, "API key not found")
        if not actor.is_site_admin and row["created_by"] != actor.user_id:
            raise HTTPException(403, "You can only revoke your own API keys")
        conn.execute("UPDATE api_keys SET revoked = 1 WHERE id = ?", (key_id,))
        return {"revoked": key_id}


@router.get("/api/admin/backups")
def admin_backups(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_browser_user(actor, "viewing backups")
        require_site_admin(actor)
    return backup_overview()


@router.post("/api/admin/backups")
async def admin_backup_now(request: Request) -> dict[str, Any]:
    def _check_admin() -> None:
        with get_conn() as conn:
            actor = resolve_actor(request, conn)
            require_browser_user(actor, "running backups")
            require_site_admin(actor)

    await asyncio.to_thread(_check_admin)
    if backup_dir() is None:
        raise HTTPException(400, "Backups are off: set REVIEW_HUB_BACKUP_DIR.")
    try:
        status = await asyncio.to_thread(run_backup, "manual")
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    overview = await asyncio.to_thread(backup_overview)
    return {"backup": status, **overview}


