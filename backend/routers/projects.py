"""Projects CRUD, project overview, and studio board routes."""
from __future__ import annotations

import json
import shutil
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from auth import (
    accessible_project_slugs,
    can_contribute,
    can_create_project,
    can_decide,
    can_manage_project,
    has_project_team_access,
    max_project_role,
    owns_project,
    permission_for_dept,
    permission_for_project,
    permission_for_review,
    require_authenticated,
    require_browser_user,
    resolve_actor,
    team_project_slugs,
)
import claims
import db
from db import DEFAULT_DEPARTMENTS, ensure_project, get_conn, utc_now
from deps import (
    check_project_slug_allowed,
    require_project_or_site_admin,
    require_project_strict_owner_or_site_admin,
)
from events import broadcast_event
from schemas import BoardPublishIn, ProjectPatchIn, ProjectUpsert
from security import safe_resolve_under, sanitize_html
from serializers import (
    norm_review_id,
    reconcile_board_with_live_hub,
    serialize_decision,
    serialize_review_summaries,
    serialize_ticket,
    slugify,
)
from storage import default_quota_for_actor

router = APIRouter()

@router.get("/api/projects")
def list_projects(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        allowed_slugs = accessible_project_slugs(actor, conn)
        rows = conn.execute(
            """SELECT p.*, u.username AS owner_username, u.display_name AS owner_display_name
               FROM projects p
               LEFT JOIN users u ON u.id = p.owner_user_id
               ORDER BY p.created_at DESC"""
        ).fetchall()
        out = []
        for p in rows:
            slug = p["slug"]
            if slug not in allowed_slugs:
                continue
            is_proj_owner = owns_project(actor, slug)
            proj_perm = max_project_role(actor, slug) or "viewer"
            is_team = has_project_team_access(actor, slug, "contributor")
            is_decider = has_project_team_access(actor, slug, "lead")
            if is_proj_owner or can_decide(permission_for_project(actor, slug)):
                total_reviews = conn.execute(
                    "SELECT COUNT(*) FROM reviews WHERE project_slug = ?", (slug,)
                ).fetchone()[0]
                needs_reviews = conn.execute(
                    "SELECT COUNT(*) FROM reviews WHERE project_slug = ? AND status = 'needs_review'",
                    (slug,),
                ).fetchone()[0]
                pow_reviews = conn.execute(
                    "SELECT COUNT(*) FROM reviews WHERE project_slug = ? AND status = 'pow_wow'",
                    (slug,),
                ).fetchone()[0]
                pending_decisions = conn.execute(
                    "SELECT COUNT(*) FROM decisions WHERE project_slug = ? AND status IN ('pending', 'pow_wow')",
                    (slug,),
                ).fetchone()[0]
                latest = conn.execute(
                    "SELECT MAX(created_at) FROM reviews WHERE project_slug = ?", (slug,)
                ).fetchone()[0] or p["created_at"]
            else:
                revs = conn.execute("SELECT * FROM reviews WHERE project_slug = ?", (slug,)).fetchall()
                vis = [r for r in revs if permission_for_review(actor, r) is not None]
                total_reviews = len(vis)
                if is_decider:
                    needs_reviews = sum(
                        1 for r in vis if r["status"] == "needs_review" and can_decide(permission_for_review(actor, r))
                    )
                    pow_reviews = sum(
                        1 for r in vis if r["status"] == "pow_wow" and can_decide(permission_for_review(actor, r))
                    )
                else:
                    needs_reviews = 0
                    pow_reviews = 0
                pending_decisions = 0
                latest = max((r["created_at"] for r in vis), default=p["created_at"])
            board = json.loads(p["board_json"] or "{}") if is_team else {}
            storage_used = db.project_storage_bytes(slug) if (is_proj_owner or can_manage_project(permission_for_project(actor, slug))) else 0
            quota_mb = int(p["storage_quota_mb"]) if p["storage_quota_mb"] is not None else db.DEFAULT_QUOTA_MB
            active_claims_count = len(claims.active_claims_for_project(conn, slug)) if is_team else 0
            out.append({
                "slug": slug,
                "name": p["name"],
                "description": p["description"],
                "departments": json.loads(p["departments_json"] or "[]"),
                "milestone": board.get("milestone", ""),
                "board_updated_at": p["board_updated_at"] if is_team else "",
                "review_count": total_reviews,
                "needs_review_count": needs_reviews,
                "pow_wow_count": pow_reviews,
                "pending_decisions_count": pending_decisions,
                "needs_you_count": needs_reviews + pow_reviews + pending_decisions,
                "active_claims_count": active_claims_count,
                "latest_activity": latest,
                "my_permission": "owner" if is_proj_owner else proj_perm,
                "owner_user_id": p["owner_user_id"],
                "owner_username": p["owner_username"] or "",
                "owner_display_name": p["owner_display_name"] or "",
                "storage_used_bytes": storage_used,
                "storage_quota_mb": quota_mb if (is_proj_owner or can_manage_project(permission_for_project(actor, slug))) else 0,
            })
        # Keep newest-first within owned and shared groups
        owned_list = sorted([x for x in out if x["my_permission"] == "owner"], key=lambda x: x["latest_activity"], reverse=True)
        shared_list = sorted([x for x in out if x["my_permission"] != "owner"], key=lambda x: x["latest_activity"], reverse=True)
        return {"projects": owned_list + shared_list}



@router.post("/api/projects")
def upsert_project(body: ProjectUpsert, request: Request) -> dict[str, Any]:
    slug = slugify(body.slug or body.name)
    check_project_slug_allowed(slug)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        existing = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if existing:
            if not owns_project(actor, slug):
                raise HTTPException(403, f"A game with slug '{slug}' already exists and is owned by another user.")
            row = ensure_project(conn, slug, body.name, body.departments, allow_update=True)
        else:
            if not can_create_project(actor, slug):
                raise HTTPException(403, "Your account does not have permission to create games. Ask the server admin to enable creator access.")
            row = ensure_project(
                conn,
                slug,
                body.name,
                body.departments,
                owner_user_id=actor.user_id,
                storage_quota_mb=default_quota_for_actor(actor),
            )
        if body.description is not None and body.description != "":
            conn.execute("UPDATE projects SET description = ? WHERE slug = ?", (body.description, slug))
        updated = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        return {
            "slug": updated["slug"],
            "name": updated["name"],
            "description": updated["description"],
            "owner_user_id": updated["owner_user_id"],
            "storage_quota_mb": int(updated["storage_quota_mb"]) if updated["storage_quota_mb"] is not None else db.DEFAULT_QUOTA_MB,
        }


@router.patch("/api/projects/{slug}")
def patch_project(slug: str, body: ProjectPatchIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_browser_user(actor, "updating project settings")
        require_project_or_site_admin(actor, slug)
        row = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if not row:
            raise HTTPException(404, f"Project '{slug}' not found")
        if body.name is not None and body.name.strip():
            conn.execute("UPDATE projects SET name = ? WHERE slug = ?", (body.name.strip(), slug))
        if body.description is not None:
            conn.execute("UPDATE projects SET description = ? WHERE slug = ?", (body.description.strip(), slug))
        if body.storage_quota_mb is not None:
            if not actor.is_site_admin:
                raise HTTPException(403, "Only the server admin can change storage quotas.")
            conn.execute("UPDATE projects SET storage_quota_mb = ? WHERE slug = ?", (max(0, int(body.storage_quota_mb)), slug))
        if body.owner_user_id is not None:
            if not actor.is_site_admin:
                raise HTTPException(403, "Only the server admin can transfer game ownership.")
            if not conn.execute("SELECT 1 FROM users WHERE id = ?", (body.owner_user_id,)).fetchone():
                raise HTTPException(404, "Target owner user not found")
            conn.execute("UPDATE projects SET owner_user_id = ? WHERE slug = ?", (body.owner_user_id, slug))
        updated = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        return {
            "slug": updated["slug"],
            "name": updated["name"],
            "description": updated["description"],
            "owner_user_id": updated["owner_user_id"],
            "storage_quota_mb": int(updated["storage_quota_mb"]) if updated["storage_quota_mb"] is not None else db.DEFAULT_QUOTA_MB,
            "storage_used_bytes": db.project_storage_bytes(slug),
        }


@router.delete("/api/projects/{slug}")
def delete_project(slug: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_browser_user(actor, "deleting a project")
        require_project_strict_owner_or_site_admin(actor, slug)
        row = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if not row:
            raise HTTPException(404, f"Project '{slug}' not found")
        conn.execute(
            "DELETE FROM user_grants WHERE project_slug = ? OR (scope_type = 'project' AND scope_value = ?)",
            (slug, slug),
        )
        conn.execute(
            "DELETE FROM share_links WHERE project_slug = ? OR (scope_type = 'project' AND scope_value = ?)",
            (slug, slug),
        )
        conn.execute("DELETE FROM replies WHERE project_slug = ?", (slug,))
        conn.execute("DELETE FROM notifications WHERE project_slug = ?", (slug,))
        conn.execute("DELETE FROM projects WHERE slug = ?", (slug,))
    # Delete disk files only AFTER SQLite transaction commits
    for base in (db.UPLOADS_DIR, db.REDLINES_DIR, db.TICKETS_DIR):
        d = safe_resolve_under(base, slug)
        if d and d.exists():
            shutil.rmtree(d, ignore_errors=True)
    return {"deleted": slug}


@router.get("/api/projects/{slug}/overview")
def project_overview(slug: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        owned_slugs = sorted(team_project_slugs(actor, "contributor")) if actor.kind != "setup_open" else [
            r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()
        ]
        if slug == "all":
            is_team_view = bool(owned_slugs) or actor.kind == "setup_open"
            is_proj_owner = bool(actor.owned_projects) or actor.kind == "setup_open"
            my_perm = "owner" if is_proj_owner else ("contributor" if is_team_view else "viewer")
            if is_team_view and owned_slugs:
                ph = ",".join("?" for _ in owned_slugs)
                review_rows = conn.execute(
                    f"SELECT * FROM reviews WHERE project_slug IN ({ph}) ORDER BY created_at DESC",
                    owned_slugs,
                ).fetchall()
                review_rows = [r for r in review_rows if permission_for_review(actor, r) is not None]
                lead_slugs = [s for s in owned_slugs if owns_project(actor, s) or can_decide(permission_for_project(actor, s))]
                if lead_slugs:
                    lph = ",".join("?" for _ in lead_slugs)
                    decision_rows = conn.execute(
                        f"SELECT * FROM decisions WHERE project_slug IN ({lph}) ORDER BY created_at DESC",
                        lead_slugs,
                    ).fetchall()
                else:
                    decision_rows = []
            elif is_team_view:
                review_rows = []
                decision_rows = []
            else:
                review_rows = conn.execute("SELECT * FROM reviews ORDER BY created_at DESC").fetchall()
                decision_rows = []
            depts = DEFAULT_DEPARTMENTS
            board: dict[str, Any] = {}
            project_meta = {
                "slug": "all",
                "name": "My Projects" if is_team_view else "All Shared Projects",
                "milestone": "",
                "board_updated_at": "",
                "my_permission": my_perm,
                "storage_used_bytes": sum(db.project_storage_bytes(s) for s in actor.owned_projects) if is_proj_owner else 0,
                "storage_quota_mb": 0,
                "owner_display_name": "",
            }
        else:
            p = conn.execute(
                """SELECT p.*, u.username AS owner_username, u.display_name AS owner_display_name
                   FROM projects p LEFT JOIN users u ON u.id = p.owner_user_id
                   WHERE p.slug = ?""",
                (slug,),
            ).fetchone()
            if not p:
                raise HTTPException(404, f"Project '{slug}' not found")
            if slug not in accessible_project_slugs(actor, conn):
                raise HTTPException(403, "You do not have access to this project")
            is_proj_owner = owns_project(actor, slug)
            is_team_view = has_project_team_access(actor, slug, "contributor")
            is_proj_lead = is_proj_owner or can_decide(permission_for_project(actor, slug))
            my_perm = "owner" if is_proj_owner else (max_project_role(actor, slug) or "viewer")
            review_rows = conn.execute(
                "SELECT * FROM reviews WHERE project_slug = ? ORDER BY created_at DESC", (slug,)
            ).fetchall()
            decision_rows = (
                conn.execute("SELECT * FROM decisions WHERE project_slug = ? ORDER BY created_at DESC", (slug,)).fetchall()
                if is_proj_lead
                else []
            )
            depts = json.loads(p["departments_json"] or "[]")
            board = (
                reconcile_board_with_live_hub(conn, slug, json.loads(p["board_json"] or "{}"))
                if is_team_view
                else {}
            )
            quota_mb = int(p["storage_quota_mb"]) if p["storage_quota_mb"] is not None else db.DEFAULT_QUOTA_MB
            can_see_storage = is_proj_owner or can_manage_project(permission_for_project(actor, slug))
            project_meta = {
                "slug": p["slug"],
                "name": p["name"],
                "milestone": board.get("milestone", ""),
                "board_updated_at": p["board_updated_at"] if is_team_view else "",
                "my_permission": my_perm,
                "storage_used_bytes": db.project_storage_bytes(slug) if can_see_storage else 0,
                "storage_quota_mb": quota_mb if can_see_storage else 0,
                "owner_display_name": p["owner_display_name"] or p["owner_username"] or "",
            }

        if not is_proj_owner:
            review_rows = [r for r in review_rows if permission_for_review(actor, r) is not None]

        summaries = serialize_review_summaries(conn, review_rows)
        decisions = [serialize_decision(d) for d in decision_rows]
        visible_review_ids = {r["id"] for r in review_rows}

        if not is_team_view:
            # Scoped friend/guest overview: no internal studio queue, decisions, or recent_submissions
            dept_cards = []
            seen_ids: set[str] = set()
            for d in depts:
                did = d["id"]
                mine = [r for r in summaries if r["dept"] == did]
                if not mine:
                    continue
                seen_ids.add(did)
                dept_cards.append({
                    "id": did,
                    "name": d["name"],
                    "agents": [],
                    "review_count": len(mine),
                    "waiting_reviews": 0,
                    "pow_wow_reviews": 0,
                    "approved_reviews": sum(1 for r in mine if r["status"] == "approved"),
                    "latest_time": mine[0]["created_at"],
                    "thumb_url": mine[0]["thumb_url"],
                    "board": {},
                })
            for did in sorted({r["dept"] for r in summaries} - seen_ids):
                mine = [r for r in summaries if r["dept"] == did]
                dept_cards.append({
                    "id": did,
                    "name": did.replace("-", " ").title(),
                    "agents": [],
                    "review_count": len(mine),
                    "waiting_reviews": 0,
                    "pow_wow_reviews": 0,
                    "approved_reviews": sum(1 for r in mine if r["status"] == "approved"),
                    "latest_time": mine[0]["created_at"],
                    "thumb_url": mine[0]["thumb_url"],
                    "board": {},
                })
            return {
                "project": project_meta,
                "counts": {
                    "total_reviews": len(summaries),
                    "reviews_waiting": 0,
                    "pow_wow": 0,
                    "quick_decisions": 0,
                    "needs_you": 0,
                },
                "pow_wow_reviews": [],
                "pow_wow_decisions": [],
                "reviews_waiting": [],
                "quick_decisions": [],
                "recent_submissions": [],
                "departments": dept_cards,
            }

        # Build Needs-You sections cleanly (Project Owner / Team)
        reviews_waiting = [r for r in summaries if r["status"] == "needs_review"]
        pow_wow_reviews = [r for r in summaries if r["status"] == "pow_wow"]
        pow_wow_decisions = [d for d in decisions if d["status"] == "pow_wow" or (d["kind"] == "pow_wow" and d["status"] == "pending")]
        # A board "review" item for a review already listed (waiting or Pow Wow) is the same
        # thing twice: drop it so each review shows and counts once. "send" items are the
        # producer's to-do (send this as a review), never the human's.
        listed_review_ids = {r["id"] for r in reviews_waiting} | {r["id"] for r in pow_wow_reviews}
        quick_decisions = [
            d for d in decisions
            if d["status"] == "pending" and d["kind"] not in ("pow_wow", "send")
            and not (d["kind"] == "review" and d["review_id"] and d["review_id"] in listed_review_ids)
        ]

        # Scope recent submissions strictly to the reviews/depts the actor can access
        target_slugs = owned_slugs if slug == "all" else [slug]
        if target_slugs:
            ph = ",".join("?" for _ in target_slugs)
            recent_fb_rows = conn.execute(
                f"""SELECT f.*, r.title AS review_title, r.dept AS review_dept, r.work_order, r.project_slug
                    FROM feedback_entries f
                    JOIN reviews r ON r.id = f.review_id
                    WHERE r.project_slug IN ({ph})
                      AND COALESCE(f.collected_by, '') != 'superseded'
                    ORDER BY f.created_at DESC LIMIT 40""",
                target_slugs,
            ).fetchall()
            recent_fb_rows = [f for f in recent_fb_rows if f["review_id"] in visible_review_ids][:20]
            recent_rl_rows = conn.execute(
                f"""SELECT rl.*, r.title AS review_title, r.dept AS review_dept, r.work_order, r.project_slug
                    FROM redlines rl
                    JOIN reviews r ON r.id = rl.review_id
                    WHERE r.project_slug IN ({ph})
                    ORDER BY rl.created_at DESC LIMIT 30""",
                target_slugs,
            ).fetchall()
            recent_rl_rows = [rl for rl in recent_rl_rows if rl["review_id"] in visible_review_ids][:15]
            raw_tk_rows = conn.execute(
                f"""SELECT * FROM tickets
                    WHERE project_slug IN ({ph})
                    ORDER BY created_at DESC LIMIT 30""",
                target_slugs,
            ).fetchall()
            recent_tk_rows = [
                tk for tk in raw_tk_rows
                if owns_project(actor, tk["project_slug"])
                or can_contribute(permission_for_project(actor, tk["project_slug"]))
                or not (tk["area"] and tk["area"] != "unsure")
                or can_contribute(permission_for_dept(actor, tk["project_slug"], tk["area"]))
            ][:15]
        else:
            recent_fb_rows, recent_rl_rows, recent_tk_rows = [], [], []

        recent_submissions = [
            {
                "kind": "review_feedback",
                "id": f["id"],
                "review_id": f["review_id"],
                "project_slug": f["project_slug"],
                "title": f["review_title"],
                "dept": f["review_dept"],
                "work_order": f["work_order"],
                "decision": f["decision"],
                "author_name": dict(f).get("author_name") or "",
                "advisory": bool(dict(f).get("advisory", 0)),
                "forwarded_at": dict(f).get("forwarded_at"),
                "collected_at": f["collected_at"],
                "collected_by": f["collected_by"],
                "created_at": f["created_at"],
            }
            for f in recent_fb_rows
        ]
        for rl in recent_rl_rows:
            drl = dict(rl)
            recent_submissions.append({
                "kind": f"redline:{rl['kind']}",
                "id": rl["id"],
                "review_id": rl["review_id"],
                "project_slug": rl["project_slug"],
                "title": f"Redline on {rl['media_filename']} ({rl['review_title']})",
                "dept": rl["review_dept"],
                "work_order": rl["work_order"],
                "decision": "redline",
                "author_name": drl.get("author_name") or "",
                "advisory": bool(drl.get("advisory", 0)),
                "forwarded_at": drl.get("forwarded_at"),
                "collected_at": rl["collected_at"],
                "collected_by": rl["collected_by"],
                "created_at": rl["created_at"],
            })
        for tk in recent_tk_rows:
            dtk = dict(tk)
            recent_submissions.append({
                "kind": "ticket",
                "id": tk["id"],
                "review_id": tk["review_id"],
                "project_slug": tk["project_slug"],
                "title": f"Ticket: {tk['title']}",
                "dept": tk["area"],
                "work_order": tk["filed_as"],
                "decision": tk["status"],
                "author_name": dtk.get("author_name") or "",
                "advisory": bool(dtk.get("advisory", 0)),
                "forwarded_at": dtk.get("forwarded_at"),
                "collected_at": tk["collected_at"],
                "collected_by": tk["collected_by"],
                "created_at": tk["created_at"],
            })
        for d in decisions:
            if d["status"] in ("answered", "resolved"):
                recent_submissions.append({
                    "kind": f"decision:{d['kind']}",
                    "id": d["id"],
                    "review_id": d["review_id"],
                    "project_slug": d["project_slug"],
                    "title": f"{d['ref_id']}: {d['title']}" if d["ref_id"] else d["title"],
                    "dept": "",
                    "work_order": d["ref_id"],
                    "decision": d["answer"] or d["status"],
                    "collected_at": d["collected_at"],
                    "collected_by": d["collected_by"],
                    "created_at": d["updated_at"],
                })
        recent_submissions.sort(key=lambda x: x["created_at"], reverse=True)

        # Department stats combining live reviews + board.py backlog snapshot
        board_depts = board.get("depts", {})
        dept_cards = []
        seen_ids = set()
        for d in depts:
            did = d["id"]
            seen_ids.add(did)
            mine = [r for r in summaries if r["dept"] == did]
            bd = board_depts.get(did, {})
            dept_cards.append({
                "id": did,
                "name": d["name"],
                "agents": d.get("agents", []),
                "review_count": len(mine),
                "waiting_reviews": sum(1 for r in mine if r["status"] == "needs_review"),
                "pow_wow_reviews": sum(1 for r in mine if r["status"] == "pow_wow"),
                "approved_reviews": sum(1 for r in mine if r["status"] == "approved"),
                "latest_time": mine[0]["created_at"] if mine else "",
                "thumb_url": mine[0]["thumb_url"] if mine else "",
                "board": bd,
            })
        # Include any extra depts present in reviews
        for did in sorted({r["dept"] for r in summaries} - seen_ids):
            mine = [r for r in summaries if r["dept"] == did]
            dept_cards.append({
                "id": did,
                "name": did.replace("-", " ").title(),
                "agents": [],
                "review_count": len(mine),
                "waiting_reviews": sum(1 for r in mine if r["status"] == "needs_review"),
                "pow_wow_reviews": sum(1 for r in mine if r["status"] == "pow_wow"),
                "approved_reviews": sum(1 for r in mine if r["status"] == "approved"),
                "latest_time": mine[0]["created_at"] if mine else "",
                "thumb_url": mine[0]["thumb_url"] if mine else "",
                "board": board_depts.get(did, {}),
            })

        return {
            "project": project_meta,
            "counts": {
                "total_reviews": len(summaries),
                "reviews_waiting": len(reviews_waiting),
                "pow_wow": len(pow_wow_reviews) + len(pow_wow_decisions),
                "quick_decisions": len(quick_decisions),
                "needs_you": len(reviews_waiting) + len(pow_wow_reviews) + len(quick_decisions) + len(pow_wow_decisions),
            },
            "pow_wow_reviews": pow_wow_reviews,
            "pow_wow_decisions": pow_wow_decisions,
            "reviews_waiting": reviews_waiting,
            "quick_decisions": quick_decisions,
            "recent_submissions": recent_submissions[:20],
            "departments": dept_cards,
        }



@router.get("/api/projects/{slug}/board")
def get_board(slug: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if slug == "all":
            owned = sorted(team_project_slugs(actor, "contributor")) if actor.kind != "setup_open" else [
                r["slug"] for r in conn.execute("SELECT slug FROM projects ORDER BY created_at DESC").fetchall()
            ]
            if not owned:
                return {"board": {}, "roadmap_html": "", "departments": DEFAULT_DEPARTMENTS, "tickets": [], "active_claims": []}
            ph = ",".join("?" for _ in owned)
            p = conn.execute(
                f"SELECT * FROM projects WHERE slug IN ({ph}) ORDER BY created_at DESC LIMIT 1", owned
            ).fetchone()
            if not p:
                return {"board": {}, "roadmap_html": "", "departments": DEFAULT_DEPARTMENTS, "tickets": [], "active_claims": []}
            slug = p["slug"]
        if not has_project_team_access(actor, slug, "contributor"):
            raise HTTPException(403, f"Contributor, lead, or owner permission required for '{slug}'")
        p = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if not p:
            raise HTTPException(404, f"Project '{slug}' not found")
        tks = conn.execute(
            "SELECT * FROM tickets WHERE project_slug = ? ORDER BY created_at DESC", (slug,)
        ).fetchall()
        active_claims = claims.active_claims_for_project(conn, slug)
        tk_claims = {c["target_id"]: c for c in active_claims if c["target_type"] == "ticket"}
        return {
            "project_slug": p["slug"],
            "project_name": p["name"],
            "departments": json.loads(p["departments_json"] or "[]"),
            "board": reconcile_board_with_live_hub(conn, slug, json.loads(p["board_json"] or "{}")),
            "roadmap_html": p["roadmap_html"],
            "board_updated_at": p["board_updated_at"],
            "tickets": [{**serialize_ticket(t), "active_claim": tk_claims.get(t["id"])} for t in tks],
            "active_claims": active_claims,
        }


@router.post("/api/projects/{slug}/board")
def publish_board(slug: str, body: BoardPublishIn, request: Request) -> dict[str, Any]:
    slug = slugify(slug)
    check_project_slug_allowed(slug)
    now = utc_now()
    # Sanitize untrusted HTML fields before storing so BoardView cannot execute stored XSS
    clean_board = json.loads(json.dumps(body.board))
    if isinstance(clean_board, dict) and isinstance(clean_board.get("depts"), dict):
        for dept_val in clean_board["depts"].values():
            if isinstance(dept_val, dict) and isinstance(dept_val.get("backlog_html"), str):
                dept_val["backlog_html"] = sanitize_html(dept_val["backlog_html"])
    clean_roadmap_html = sanitize_html(body.roadmap_html)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind == "share":
            raise HTTPException(403, "Share links cannot publish studio boards")
        existing = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if existing:
            if not can_decide(permission_for_project(actor, slug)):
                raise HTTPException(403, f"Project lead or owner permission required to publish board for '{slug}'")
            can_update_proj = owns_project(actor, slug) or can_manage_project(permission_for_project(actor, slug))
            prow = ensure_project(conn, slug, body.name, body.departments, allow_update=can_update_proj)
        else:
            if not can_create_project(actor, slug):
                raise HTTPException(403, f"You do not have permission to create game '{slug}'.")
            prow = ensure_project(
                conn,
                slug,
                body.name,
                body.departments,
                owner_user_id=actor.user_id,
                storage_quota_mb=default_quota_for_actor(actor),
            )
        owner_uid = prow["owner_user_id"]
        conn.execute(
            "UPDATE projects SET board_json = ?, roadmap_html = ?, board_updated_at = ? WHERE slug = ?",
            (json.dumps(clean_board), clean_roadmap_html, now, slug),
        )
        claims.bump_wo_counter_from_board(conn, slug, clean_board)

        # Reconcile linked review statuses against the authoritative studio board:
        # if a work order moved out of 'waiting on user' (e.g., ready/in progress/done after chat/Pow Wow),
        # clear its linked review from Needs You / Pow Wow unless there is fresh uncollected actionable feedback.
        waiting_review_ids = {
            norm_review_id(item.get("review"))
            for item in clean_board.get("attention", [])
            if item.get("review")
        }
        for rid in map(norm_review_id, clean_board.get("resolved_reviews", [])):
            if not rid or rid in waiting_review_ids:
                continue
            rev = conn.execute("SELECT status FROM reviews WHERE id = ? AND project_slug = ?", (rid, slug)).fetchone()
            if not rev or rev["status"] not in ("needs_review", "pow_wow", "changes_requested"):
                continue
            uncollected = conn.execute(
                """SELECT 1 FROM feedback_entries
                   WHERE review_id = ? AND collected_at IS NULL
                     AND (COALESCE(advisory, 0) = 0 OR forwarded_at IS NOT NULL)
                   LIMIT 1""",
                (rid,),
            ).fetchone()
            if not uncollected:
                conn.execute(
                    "UPDATE reviews SET status = 'approved', updated_at = ? WHERE id = ?",
                    (now, rid),
                )

        # Sync board attention items into `decisions` table cleanly per unique question
        incoming_keys: set[str] = set()
        for item in clean_board.get("attention", []):
            kind = str(item.get("kind") or "decision").replace(" ", "_")
            if kind == "send":   # the producer's to-do (send as a review), not the human's
                continue
            ref_id = str(item.get("id") or "")
            title = str(item.get("title") or "")
            review_id = norm_review_id(item.get("review"))

            # If this attention item is a review that already exists with questions in `reviews`,
            # ensure its review status reflects waiting only if not already answered on the hub.
            if kind == "review" and review_id:
                rev = conn.execute(
                    "SELECT status, questions_json FROM reviews WHERE id = ? AND project_slug = ?",
                    (review_id, slug),
                ).fetchone()
                if rev and len(json.loads(rev["questions_json"] or "[]")) > 0:
                    continue

            item_key = f"{kind}:{ref_id}:{slugify(title)[:60]}"
            incoming_keys.add(item_key)
            existing = conn.execute(
                "SELECT * FROM decisions WHERE project_slug = ? AND item_key = ?",
                (slug, item_key),
            ).fetchone()
            if existing:
                # Preserve human's uncollected answer so board republish never clobbers it!
                if existing["status"] in ("answered", "resolved") and not existing["collected_at"]:
                    continue
                conn.execute(
                    """UPDATE decisions SET why = ?, review_id = ?, options_json = ?, proposal_index = ?, updated_at = ?
                       WHERE id = ?""",
                    (
                        str(item.get("why") or ""),
                        review_id,
                        json.dumps(item.get("options") or []),
                        int(item.get("proposal", -1)),
                        now,
                        existing["id"],
                    ),
                )
            else:
                init_status = "pow_wow" if kind == "pow_wow" else "pending"
                conn.execute(
                    """INSERT INTO decisions
                       (project_slug, item_key, kind, ref_id, title, why, review_id, options_json, proposal_index, status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        slug,
                        item_key,
                        kind,
                        ref_id,
                        title,
                        str(item.get("why") or ""),
                        review_id,
                        json.dumps(item.get("options") or []),
                        int(item.get("proposal", -1)),
                        init_status,
                        now,
                        now,
                    ),
                )

        # Mark previously pending decisions that the board no longer flags as resolved.
        # Pow Wows too, once the producer has collected them (a Pow Wow the human just
        # ticked and nobody has collected yet stays until it is picked up).
        all_open = conn.execute(
            """SELECT id, item_key, kind, status, review_id, collected_at FROM decisions
               WHERE project_slug = ? AND status IN ('pending', 'pow_wow')""",
            (slug,),
        ).fetchall()
        for row in all_open:
            if row["item_key"] in incoming_keys:
                continue
            if row["status"] == "pow_wow":
                rid = norm_review_id(row["review_id"])
                if rid and rid in waiting_review_ids:
                    continue
                # Board-made Pow Wow items (kind 'pow_wow') are the board's own echo: gone from
                # the board means discussed and filed. A Pow Wow the human ticked is resolved only
                # once it has been picked up (the decision, or its review's feedback, collected).
                if row["kind"] != "pow_wow" and not row["collected_at"]:
                    if not rid:
                        continue
                    pending_fb = conn.execute(
                        """SELECT 1 FROM feedback_entries
                           WHERE review_id = ? AND collected_at IS NULL
                             AND (COALESCE(advisory, 0) = 0 OR forwarded_at IS NOT NULL)
                           LIMIT 1""",
                        (rid,),
                    ).fetchone()
                    if pending_fb:
                        continue
            conn.execute("UPDATE decisions SET status = 'resolved', updated_at = ? WHERE id = ?", (now, row["id"]))

        # Sync filed tickets from the repo if provided (strictly scoped to this project_slug)
        for ft in body.filed_tickets:
            tid = str(ft.get("ticket") or "").strip()
            if not tid:
                continue
            filed_as = str(ft.get("filed_as") or "")
            existing_tk = conn.execute("SELECT id, project_slug FROM tickets WHERE id = ?", (tid,)).fetchone()
            if existing_tk:
                if existing_tk["project_slug"] == slug:
                    conn.execute(
                        "UPDATE tickets SET status = 'filed', filed_as = ? WHERE id = ? AND project_slug = ?",
                        (filed_as, tid, slug),
                    )
            else:
                conn.execute(
                    """INSERT INTO tickets
                       (id, project_slug, title, type, area, priority, milestone, details, review_id, status, filed_as, collected_at, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'filed', ?, ?, ?)""",
                    (
                        tid,
                        slug,
                        str(ft.get("title") or tid),
                        str(ft.get("type") or "task"),
                        str(ft.get("area") or "unsure"),
                        str(ft.get("priority") or "soon"),
                        str(ft.get("milestone") or ""),
                        str(ft.get("body") or ""),
                        str(ft.get("review") or ""),
                        filed_as,
                        now,
                        str(ft.get("filed") or now),
                    ),
                )

    broadcast_event("board_updated", {"project_slug": slug}, owner_user_id=owner_uid)
    return {"ok": True, "project_slug": slug, "updated_at": now}


