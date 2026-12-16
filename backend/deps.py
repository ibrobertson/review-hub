"""Shared route-level authorization and validation helpers for ReviewSTUDIO routers."""
from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from auth import (
    Actor,
    can_contribute,
    can_decide,
    can_manage_project_slug,
    has_project_team_access,
    owns_project,
    permission_for_dept,
    permission_for_project,
    require_authenticated,
)
from serializers import RESERVED_PROJECT_SLUGS


def check_project_slug_allowed(slug: str) -> None:
    if slug in RESERVED_PROJECT_SLUGS:
        raise HTTPException(400, f"'{slug}' is a reserved project slug.")


def require_project_or_site_admin(actor: Actor, proj_slug: str) -> None:
    require_authenticated(actor)
    if actor.is_site_admin:
        return
    if not proj_slug or not can_manage_project_slug(actor, proj_slug):
        raise HTTPException(403, f"Project owner or co-owner permission required for '{proj_slug}'")


def require_project_strict_owner_or_site_admin(actor: Actor, proj_slug: str) -> None:
    require_authenticated(actor)
    if actor.is_site_admin:
        return
    if not proj_slug or not owns_project(actor, proj_slug):
        raise HTTPException(403, f"Project owner permission required for '{proj_slug}'")


def ticket_team_allowed(actor: Actor, project_slug: str, area: str, min_perm: str) -> bool:
    if owns_project(actor, project_slug):
        return True
    a = (area or "").strip().lower()
    perm = permission_for_dept(actor, project_slug, a) if (a and a != "unsure") else permission_for_project(actor, project_slug)
    if min_perm == "lead":
        if can_decide(perm):
            return True
        return (not a or a == "unsure") and has_project_team_access(actor, project_slug, "lead")
    if can_contribute(perm):
        return True
    return (not a or a == "unsure") and has_project_team_access(actor, project_slug, "contributor")


def resolve_scope_project(
    conn: sqlite3.Connection,
    scope_type: str,
    project_slug: str,
    scope_value: str,
) -> tuple[str, str]:
    """Authoritatively resolve (project_slug, scope_value) so review-scoped grants/shares cannot cross projects."""
    proj = project_slug.strip()
    val = scope_value.strip()
    if scope_type == "review":
        if not val:
            raise HTTPException(400, "scope_value (review id) is required")
        r = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (val,)).fetchone()
        if not r:
            raise HTTPException(404, "Review not found")
        real_proj = r["project_slug"]
        if proj and proj != real_proj:
            raise HTTPException(400, f"Review '{val}' does not belong to project '{proj}'")
        proj = real_proj
    elif scope_type == "project":
        proj = val
    if not proj:
        raise HTTPException(400, "project_slug is required")
    return proj, val
