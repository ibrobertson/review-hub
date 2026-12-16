"""Decisions, tickets CRUD & attachments, and agent inbox/ack routes."""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from auth import (
    Actor,
    accessible_project_slugs,
    can_comment,
    can_contribute,
    can_create_project,
    can_decide,
    has_project_team_access,
    max_project_role,
    owns_project,
    permission_for_dept,
    permission_for_project,
    permission_for_review,
    project_owner_id,
    require_authenticated,
    resolve_actor,
    team_project_slugs,
)
import claims
import db
from db import ensure_project, get_conn, utc_now
from deps import check_project_slug_allowed, ticket_team_allowed
from events import broadcast_event
from media_utils import save_data_url_image
import notifications
import replies
from schemas import DecisionAnswerIn, InboxAckIn, TicketCreate, TicketUpdate
from security import safe_resolve_under
from serializers import (
    render_answers_markdown,
    render_ticket_markdown,
    render_video_comments_markdown,
    safe_filename,
    serialize_decision,
    serialize_feedback,
    serialize_redline,
    serialize_ticket,
    slugify,
)
from storage import FILE_SECURITY_HEADERS, check_data_url_quota, default_quota_for_actor

router = APIRouter()

@router.post("/api/decisions/{decision_id}/answer")
def answer_decision(decision_id: int, body: DecisionAnswerIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Decision not found")
        allowed = owns_project(actor, row["project_slug"]) or can_decide(permission_for_project(actor, row["project_slug"]))
        if not allowed and row["review_id"]:
            rev = conn.execute("SELECT * FROM reviews WHERE id = ? AND project_slug = ?", (row["review_id"], row["project_slug"])).fetchone()
            allowed = bool(rev and can_decide(permission_for_review(actor, rev)))
        if not allowed:
            raise HTTPException(403, f"Project lead or owner permission required for '{row['project_slug']}'")
        now = utc_now()
        if body.resolve:
            new_status = "resolved"
            ans = body.answer or row["answer"] or "Resolved"
        elif body.pow_wow:
            new_status = "pow_wow"
            ans = "POW WOW"
        else:
            new_status = "answered"
            ans = body.answer.strip()
        conn.execute(
            """UPDATE decisions
               SET status = ?, answer = ?, comment = ?, collected_at = NULL, collected_by = '', updated_at = ?
               WHERE id = ?""",
            (new_status, ans, body.comment.strip(), now, decision_id),
        )
        updated = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        owner_uid = project_owner_id(conn, row["project_slug"])
    broadcast_event(
        "decision_answered",
        {"project_slug": row["project_slug"], "decision_id": decision_id},
        owner_user_id=owner_uid,
    )
    return {"decision": serialize_decision(updated)}



@router.get("/api/tickets")
def list_tickets(request: Request, project: str = Query("all"), status: str = Query("")) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        team_slugs = sorted(team_project_slugs(actor, "contributor")) if actor.kind != "setup_open" else [
            r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()
        ]
        clauses: list[str] = []
        params: list[Any] = []
        accessible = accessible_project_slugs(actor, conn) if actor.kind != "setup_open" else None
        if project and project != "all":
            if has_project_team_access(actor, project, "contributor") or actor.kind == "setup_open":
                clauses.append("project_slug = ?")
                params.append(project)
            elif accessible is not None and project in accessible:
                if actor.user_id is None:
                    return {"tickets": []}
                clauses.append("project_slug = ? AND author_user_id = ?")
                params.extend([project, actor.user_id])
            else:
                raise HTTPException(403, "You do not have access to this project")
        else:
            acc_slugs = sorted(accessible) if accessible is not None else []
            if team_slugs and actor.user_id is not None and acc_slugs:
                ph = ",".join("?" for _ in team_slugs)
                aph = ",".join("?" for _ in acc_slugs)
                clauses.append(f"(project_slug IN ({ph}) OR (author_user_id = ? AND project_slug IN ({aph})))")
                params.extend(team_slugs)
                params.append(actor.user_id)
                params.extend(acc_slugs)
            elif team_slugs:
                ph = ",".join("?" for _ in team_slugs)
                clauses.append(f"project_slug IN ({ph})")
                params.extend(team_slugs)
            elif actor.user_id is not None and acc_slugs:
                aph = ",".join("?" for _ in acc_slugs)
                clauses.append(f"author_user_id = ? AND project_slug IN ({aph})")
                params.append(actor.user_id)
                params.extend(acc_slugs)
            else:
                return {"tickets": []}
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(f"SELECT * FROM tickets {where} ORDER BY created_at DESC", params).fetchall()
        # Filter dept-scoped team members so they see their own dept/unsure tickets + own authored tickets
        if actor.kind != "setup_open":
            rows = [
                r for r in rows
                if ticket_team_allowed(actor, r["project_slug"], r["area"] or "", "contributor")
                or (actor.user_id is not None and dict(r).get("author_user_id") == actor.user_id and (accessible is None or r["project_slug"] in accessible))
            ]
        tk_replies = replies.replies_for(conn, "ticket", [r["id"] for r in rows])
        out = []
        for r in rows:
            act = claims.active_claim_for_ticket(conn, r["project_slug"], r["id"])
            out.append({
                **serialize_ticket(r),
                "active_claim": claims.serialize_claim(act) if act else None,
                "replies": tk_replies.get(str(r["id"]), []),
            })
        return {"tickets": out}


@router.post("/api/tickets")
def create_ticket(body: TicketCreate, request: Request) -> dict[str, Any]:
    slug = slugify(body.project_slug)
    check_project_slug_allowed(slug)
    now = utc_now()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    tid = f"T-{stamp}"
    att_path: Path | None = None
    with get_conn(immediate=True) as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        existing_proj = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if not existing_proj:
            if not can_create_project(actor, slug):
                raise HTTPException(404, f"Project '{slug}' not found")
            existing_proj = ensure_project(
                conn,
                slug,
                owner_user_id=actor.user_id,
                storage_quota_mb=default_quota_for_actor(actor),
            )
        # Validate review_id belongs to this project if provided
        rev_for_ticket = None
        if body.review_id:
            rev_for_ticket = conn.execute(
                "SELECT * FROM reviews WHERE id = ? AND project_slug = ?",
                (body.review_id, slug),
            ).fetchone()
            if not rev_for_ticket:
                raise HTTPException(404, f"Review '{body.review_id}' not found in '{slug}'")
        # Determine permission: specific dept role (or project role for 'unsure'), else linked review
        area = (body.area or "").strip().lower()
        if area and area != "unsure":
            perm = permission_for_dept(actor, slug, area)
        else:
            perm = permission_for_project(actor, slug) or max_project_role(actor, slug)
        if perm is None and rev_for_ticket is not None:
            perm = permission_for_review(actor, rev_for_ticket)
        if not can_comment(perm):
            raise HTTPException(403, "Commenter or team permission required to submit ideas/tickets")

        is_advisory = not can_decide(perm)
        if is_advisory:
            author_name = (
                f"{actor.display_name} (@{actor.username})"
                if actor.kind in ("friend", "owner") and actor.username
                else (body.author_name.strip() or actor.share_label or "Guest")
            )
            author_role = "friend" if actor.kind in ("friend", "owner") else "guest"
        else:
            author_name = (
                f"{actor.display_name} (@{actor.username})"
                if actor.username
                else (actor.display_name or "Owner")
            )
            author_role = "owner"

        check_data_url_quota(conn, slug, body.attachment_data_url)

        k = 2
        while conn.execute("SELECT 1 FROM tickets WHERE id = ?", (tid,)).fetchone():
            tid = f"T-{stamp}-{k}"
            k += 1
        att_rel = ""
        try:
            if body.attachment_data_url:
                att_path = db.TICKETS_DIR / slug / f"{tid}.png"
                try:
                    save_data_url_image(body.attachment_data_url, att_path)
                except Exception as exc:
                    raise HTTPException(400, f"Invalid attachment image data: {exc}") from exc
                att_rel = str(att_path.relative_to(db.DATA_DIR))
            conn.execute(
                """INSERT INTO tickets
                   (id, project_slug, title, type, area, priority, milestone, details, review_id, media_filename, attachment_path,
                    status, author_name, author_user_id, author_role, advisory, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'inbox', ?, ?, ?, ?, ?)""",
                (
                    tid,
                    slug,
                    body.title.strip(),
                    body.type,
                    body.area,
                    body.priority,
                    body.milestone,
                    body.details.strip(),
                    body.review_id,
                    body.media_filename,
                    att_rel,
                    author_name,
                    actor.user_id,
                    author_role,
                    1 if is_advisory else 0,
                    now,
                ),
            )
            if is_advisory and perm in ("trusted", "contributor"):
                conn.execute("UPDATE tickets SET forwarded_at = ? WHERE id = ?", (now, tid))
        except Exception:
            if att_path is not None:
                att_path.unlink(missing_ok=True)
            raise
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (tid,)).fetchone()
        owner_uid = existing_proj["owner_user_id"]
        notified = (
            notifications.notify(
                conn,
                [owner_uid],
                "friend_activity",
                title=f"{author_name} suggested an idea: “{body.title.strip()}”",
                body=notifications.preview(body.details),
                actor_user_id=actor.user_id,
                actor_name=author_name,
                project_slug=slug,
                review_id=body.review_id,
                target_type="ticket",
                target_id=tid,
            )
            if is_advisory
            else set()
        )
    broadcast_event(
        "ticket_created",
        {"project_slug": slug, "ticket_id": tid, "advisory": is_advisory},
        owner_user_id=owner_uid,
    )
    notifications.push(notified)
    return {"ticket": serialize_ticket(row)}


@router.post("/api/tickets/{ticket_id}/forward")
def forward_ticket_to_agent(ticket_id: str, request: Request) -> dict[str, Any]:
    """Project owner approves forwarding a friend-submitted idea/ticket into /api/inbox for AI agents."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Ticket not found")
        if not ticket_team_allowed(actor, row["project_slug"], row["area"] or "", "lead"):
            raise HTTPException(403, f"Lead or owner permission required for '{row['project_slug']}'")
        if not dict(row).get("advisory"):
            raise HTTPException(400, "Official tickets are already routed to agents")
        now = utc_now()
        conn.execute(
            "UPDATE tickets SET forwarded_at = ?, collected_at = NULL, collected_by = '', status = 'inbox' WHERE id = ?",
            (now, ticket_id),
        )
        updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        owner_uid = project_owner_id(conn, row["project_slug"])
        notified = notifications.notify(
            conn,
            [row["author_user_id"]],
            "sent_to_agent",
            title=f"Your idea “{row['title']}” was sent to the creator's agents",
            body=notifications.preview(row["details"]),
            actor_user_id=actor.user_id,
            actor_name=actor.display_name or "",
            project_slug=row["project_slug"],
            review_id=row["review_id"] or "",
            target_type="ticket",
            target_id=ticket_id,
        )
    broadcast_event(
        "ticket_updated",
        {"project_slug": row["project_slug"], "ticket_id": ticket_id},
        owner_user_id=owner_uid,
    )
    notifications.push(notified)
    return {"ticket": serialize_ticket(updated)}


@router.get("/api/tickets/{ticket_id}/attachment")
def serve_ticket_attachment(ticket_id: str, request: Request) -> FileResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        d = dict(row) if row else {}
        if not row or not d.get("attachment_path"):
            raise HTTPException(404, "Ticket attachment not found")
        is_team = ticket_team_allowed(actor, row["project_slug"], row["area"] or "", "contributor")
        is_active_author = (
            actor.user_id is not None
            and d.get("author_user_id") == actor.user_id
            and row["project_slug"] in accessible_project_slugs(actor, conn)
        )
        if not (is_team or is_active_author):
            raise HTTPException(403, "Access denied")
        path = safe_resolve_under(db.DATA_DIR, d["attachment_path"])
        if not path or not path.is_file():
            raise HTTPException(404, "Ticket attachment file missing")
        return FileResponse(path, media_type="image/png", headers=FILE_SECURITY_HEADERS)


@router.patch("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: str, body: TicketUpdate, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Ticket not found")
        d_row = dict(row)
        is_proj_lead = ticket_team_allowed(actor, row["project_slug"], row["area"] or "", "lead")
        if not is_proj_lead:
            has_proj_access = row["project_slug"] in accessible_project_slugs(actor, conn)
            if (
                not has_proj_access
                or actor.user_id is None
                or d_row.get("author_user_id") != actor.user_id
                or not d_row.get("advisory")
                or d_row.get("forwarded_at")
                or d_row.get("collected_at")
            ):
                raise HTTPException(403, "You can only edit your own pending idea suggestions")
        updates = body.model_dump(exclude_none=True)
        if not is_proj_lead:
            # Friends/contributors cannot change workflow status or filed_as
            updates.pop("status", None)
            updates.pop("filed_as", None)
        if updates:
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE tickets SET {cols} WHERE id = ?", (*updates.values(), ticket_id))
        updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        res = serialize_ticket(updated)
        owner_uid = project_owner_id(conn, row["project_slug"])
    broadcast_event(
        "ticket_updated",
        {"project_slug": row["project_slug"], "ticket_id": ticket_id},
        owner_user_id=owner_uid,
    )
    return {"ticket": res}


@router.delete("/api/tickets/{ticket_id}")
def delete_ticket(ticket_id: str, request: Request) -> dict[str, Any]:
    att_to_unlink = ""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Ticket not found")
        d = dict(row)
        if not ticket_team_allowed(actor, row["project_slug"], row["area"] or "", "lead"):
            has_proj_access = row["project_slug"] in accessible_project_slugs(actor, conn)
            if (
                not has_proj_access
                or actor.user_id is None
                or d.get("author_user_id") != actor.user_id
                or not d.get("advisory")
                or d.get("forwarded_at")
                or d.get("collected_at")
            ):
                raise HTTPException(403, "You can only delete your own pending idea suggestions")
        att_to_unlink = d.get("attachment_path") or ""
        conn.execute("DELETE FROM replies WHERE target_type = 'ticket' AND target_id = ?", (ticket_id,))
        conn.execute("DELETE FROM tickets WHERE id = ?", (ticket_id,))
        owner_uid = project_owner_id(conn, row["project_slug"])
    if att_to_unlink:
        p = safe_resolve_under(db.DATA_DIR, att_to_unlink)
        if p:
            p.unlink(missing_ok=True)
    broadcast_event(
        "ticket_deleted",
        {"project_slug": row["project_slug"], "ticket_id": ticket_id},
        owner_user_id=owner_uid,
    )
    return {"deleted": ticket_id}


def _review_routed_target(conn: sqlite3.Connection, rev: sqlite3.Row) -> tuple[int | None, int | None]:
    """Return (routed_user_id, routed_key_id) for claim/harness-aware inbox routing."""
    act = claims.active_claim_for_review(conn, rev)
    if act:
        da = dict(act)
        return da["claimed_by_user_id"], da.get("claimed_by_key_id")
    d = dict(rev)
    if d.get("created_by_user_id") is not None:
        return d["created_by_user_id"], d.get("created_by_key_id")
    return project_owner_id(conn, rev["project_slug"]), None


def _matches_actor_route(actor: Actor, routed_uid: int | None, routed_key_id: int | None) -> bool:
    if routed_uid != actor.user_id:
        return False
    if actor.kind == "agent" and actor.api_key_id is not None and routed_key_id is not None:
        return routed_key_id == actor.api_key_id
    return True


def _matches_claim_route(actor: Actor, claim_row: sqlite3.Row | None) -> bool:
    if not claim_row:
        return False
    dc = dict(claim_row)
    return _matches_actor_route(actor, dc["claimed_by_user_id"], dc.get("claimed_by_key_id"))


@router.get("/api/inbox")
def get_inbox(
    request: Request,
    project: str = Query("all"),
    include_collected: bool = Query(False),
    mine: bool = Query(False),
) -> dict[str, Any]:
    """Structured inbox for agents/producers: claim/author-aware when mine=1 or caller is a contributor."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind == "share":
            raise HTTPException(403, "Share links cannot access agent inbox")
        if project and project != "all":
            if not has_project_team_access(actor, project, "contributor") and actor.kind != "setup_open":
                raise HTTPException(403, f"Contributor, lead, or owner permission required for '{project}'")
            target_slugs = [project]
        else:
            target_slugs = sorted(team_project_slugs(actor, "contributor")) if actor.kind != "setup_open" else [
                r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()
            ]
        if not target_slugs:
            return {
                "project": project,
                "counts": {"feedback": 0, "redlines": 0, "decisions": 0, "tickets": 0, "unclaimed_tickets": 0, "replies": 0, "total": 0},
                "feedback": [],
                "redlines": [],
                "decisions": [],
                "tickets": [],
                "unclaimed_tickets": [],
                "replies": [],
            }
        ph = ",".join("?" for _ in target_slugs)

        def _should_filter_mine(proj_slug: str) -> bool:
            if mine:
                return True
            if actor.kind == "setup_open":
                return False
            return not (owns_project(actor, proj_slug) or can_decide(permission_for_project(actor, proj_slug)))

        col_clause = "" if include_collected else "AND f.collected_at IS NULL"
        fb_rows = conn.execute(
            f"""SELECT f.*, r.project_slug, r.title AS review_title, r.dept, r.work_order
                FROM feedback_entries f
                JOIN reviews r ON r.id = f.review_id
                WHERE r.project_slug IN ({ph})
                  AND (COALESCE(f.advisory, 0) = 0 OR f.forwarded_at IS NOT NULL)
                  {col_clause}
                ORDER BY f.created_at ASC""",
            target_slugs,
        ).fetchall()
        feedback_items = []
        for f in fb_rows:
            rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (f["review_id"],)).fetchone()
            if not rev or not can_contribute(permission_for_review(actor, rev)):
                continue
            if _should_filter_mine(f["project_slug"]) and not _matches_actor_route(actor, *_review_routed_target(conn, rev)):
                continue
            item = serialize_feedback(f)
            item["project_slug"] = f["project_slug"]
            item["review_title"] = f["review_title"]
            item["dept"] = f["dept"]
            item["work_order"] = f["work_order"]
            item["markdown"] = render_answers_markdown(rev, f)
            item["suggested_filename"] = (
                f"answers_{f['review_id']}_friend_{f['id']}.md"
                if item["advisory"]
                else f"answers_{f['review_id']}.md"
            )
            feedback_items.append(item)

        rl_clause = "" if include_collected else "AND rl.collected_at IS NULL"
        rl_rows = conn.execute(
            f"""SELECT rl.*, r.project_slug, r.title AS review_title
                FROM redlines rl
                JOIN reviews r ON r.id = rl.review_id
                WHERE r.project_slug IN ({ph})
                  AND (COALESCE(rl.advisory, 0) = 0 OR rl.forwarded_at IS NOT NULL)
                  {rl_clause}
                ORDER BY rl.created_at ASC""",
            target_slugs,
        ).fetchall()
        redline_items = []
        for rl in rl_rows:
            rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (rl["review_id"],)).fetchone()
            if not rev or not can_contribute(permission_for_review(actor, rev)):
                continue
            if _should_filter_mine(rl["project_slug"]) and not _matches_actor_route(actor, *_review_routed_target(conn, rev)):
                continue
            item = serialize_redline(rl)
            item["project_slug"] = rl["project_slug"]
            item["review_title"] = rl["review_title"]
            stem = safe_filename(Path(rl["media_filename"] or "image").stem)
            if rl["kind"] in ("video_comments", "audio_comments"):
                item["markdown"] = render_video_comments_markdown(rl["review_id"], rl["media_filename"], rl)
                item["suggested_filename"] = f"redline_{rl['review_id']}__{stem}.md"
            else:
                suffix = f"_t{int(rl['timestamp_sec'])}s" if rl["timestamp_sec"] is not None else ""
                item["suggested_filename"] = f"redline_{rl['review_id']}__{stem}{suffix}_r{rl['id']}.png"
            redline_items.append(item)

        dec_clause = "" if include_collected else "AND collected_at IS NULL"
        dec_rows = conn.execute(
            f"""SELECT * FROM decisions
                WHERE project_slug IN ({ph})
                  AND status IN ('answered', 'pow_wow', 'resolved')
                  AND (answer != '' OR comment != '')
                  {dec_clause}
                ORDER BY updated_at ASC""",
            target_slugs,
        ).fetchall()
        decision_items = []
        for d in dec_rows:
            if _should_filter_mine(d["project_slug"]):
                if d["review_id"]:
                    rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (d["review_id"],)).fetchone()
                    if not rev or not _matches_actor_route(actor, *_review_routed_target(conn, rev)):
                        continue
                elif not can_decide(permission_for_project(actor, d["project_slug"])):
                    continue
            decision_items.append(serialize_decision(d))

        tk_clause = "" if include_collected else "AND collected_at IS NULL AND status = 'inbox'"
        tk_rows = conn.execute(
            f"""SELECT * FROM tickets
                WHERE project_slug IN ({ph})
                  AND (COALESCE(advisory, 0) = 0 OR forwarded_at IS NOT NULL)
                  {tk_clause}
                ORDER BY created_at ASC""",
            target_slugs,
        ).fetchall()
        ticket_items = []
        unclaimed_ticket_items = []
        for t in tk_rows:
            tk_claim = claims.active_claim_for_ticket(conn, t["project_slug"], t["id"])
            item = serialize_ticket(t)
            item["active_claim"] = claims.serialize_claim(tk_claim) if tk_claim else None
            item["markdown"] = render_ticket_markdown(t)
            item["suggested_filename"] = f"ticket_{t['id'].replace('T-', '')}_{slugify(t['title'])[:40]}.md"
            if _should_filter_mine(t["project_slug"]):
                if _matches_claim_route(actor, tk_claim):
                    ticket_items.append(item)
                elif not tk_claim:
                    area = (t["area"] or "").strip().lower()
                    if (
                        can_contribute(permission_for_project(actor, t["project_slug"]))
                        or not area
                        or area == "unsure"
                        or can_contribute(permission_for_dept(actor, t["project_slug"], area))
                    ):
                        unclaimed_ticket_items.append(item)
            else:
                ticket_items.append(item)
                if not tk_claim:
                    unclaimed_ticket_items.append(item)

        raw_replies = replies.inbox_replies(conn, target_slugs, include_collected)
        reply_items = []
        for rp in raw_replies:
            pslug = rp["project_slug"]
            if _should_filter_mine(pslug):
                if rp.get("review_id"):
                    rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (rp["review_id"],)).fetchone()
                    if not rev or not can_contribute(permission_for_review(actor, rev)) or not _matches_actor_route(actor, *_review_routed_target(conn, rev)):
                        continue
                elif rp.get("target_type") == "ticket":
                    tk_claim = claims.active_claim_for_ticket(conn, pslug, str(rp.get("target_id") or ""))
                    if not _matches_claim_route(actor, tk_claim):
                        continue
            reply_items.append(rp)

        return {
            "project": project,
            "counts": {
                "feedback": len(feedback_items),
                "redlines": len(redline_items),
                "decisions": len(decision_items),
                "tickets": len(ticket_items),
                "unclaimed_tickets": len(unclaimed_ticket_items),
                "replies": len(reply_items),
                "total": len(feedback_items)
                + len(redline_items)
                + len(decision_items)
                + len(ticket_items)
                + len(reply_items),
            },
            "feedback": feedback_items,
            "redlines": redline_items,
            "decisions": decision_items,
            "tickets": ticket_items,
            "unclaimed_tickets": unclaimed_ticket_items,
            "replies": reply_items,
        }


@router.post("/api/inbox/ack")
def ack_inbox(body: InboxAckIn, request: Request) -> dict[str, Any]:
    now = utc_now()
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind == "share":
            raise HTTPException(403, "Share links cannot acknowledge inbox items")
        team_slugs = set(team_project_slugs(actor, "contributor")) if actor.kind != "setup_open" else {
            r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()
        }
        if not team_slugs:
            return {"ok": True, "collected_at": now}

        def _can_ack_review(rev: sqlite3.Row | None) -> bool:
            if not rev or rev["project_slug"] not in team_slugs:
                return False
            if actor.kind == "setup_open" or can_decide(permission_for_review(actor, rev)):
                return True
            if not can_contribute(permission_for_review(actor, rev)):
                return False
            return _matches_actor_route(actor, *_review_routed_target(conn, rev))

        affected_projects: dict[str, int | None] = {}
        for fid in body.feedback_ids:
            row = conn.execute(
                "SELECT r.* FROM feedback_entries f JOIN reviews r ON r.id = f.review_id WHERE f.id = ?", (fid,)
            ).fetchone()
            if _can_ack_review(row):
                conn.execute(
                    "UPDATE feedback_entries SET collected_at = ?, collected_by = ? WHERE id = ? AND collected_at IS NULL",
                    (now, body.collected_by, fid),
                )
                affected_projects.setdefault(row["project_slug"], project_owner_id(conn, row["project_slug"]))
        for rid in body.redline_ids:
            row = conn.execute(
                "SELECT r.* FROM redlines rl JOIN reviews r ON r.id = rl.review_id WHERE rl.id = ?", (rid,)
            ).fetchone()
            if _can_ack_review(row):
                conn.execute(
                    "UPDATE redlines SET collected_at = ?, collected_by = ? WHERE id = ? AND collected_at IS NULL",
                    (now, body.collected_by, rid),
                )
                affected_projects.setdefault(row["project_slug"], project_owner_id(conn, row["project_slug"]))
        for did in body.decision_ids:
            drow = conn.execute("SELECT * FROM decisions WHERE id = ?", (did,)).fetchone()
            if not drow or drow["project_slug"] not in team_slugs:
                continue
            allowed = actor.kind == "setup_open" or can_decide(permission_for_project(actor, drow["project_slug"]))
            if not allowed and drow["review_id"]:
                rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (drow["review_id"],)).fetchone()
                allowed = _can_ack_review(rev)
            if allowed:
                conn.execute(
                    "UPDATE decisions SET collected_at = ?, collected_by = ? WHERE id = ? AND collected_at IS NULL",
                    (now, body.collected_by, did),
                )
                affected_projects.setdefault(drow["project_slug"], project_owner_id(conn, drow["project_slug"]))
        for tid in body.ticket_ids:
            trow = conn.execute("SELECT * FROM tickets WHERE id = ?", (tid,)).fetchone()
            if not trow or trow["project_slug"] not in team_slugs:
                continue
            allowed = actor.kind == "setup_open" or ticket_team_allowed(actor, trow["project_slug"], trow["area"] or "", "lead")
            if not allowed:
                tk_claim = claims.active_claim_for_ticket(conn, trow["project_slug"], tid)
                allowed = _matches_claim_route(actor, tk_claim)
            if allowed:
                conn.execute(
                    """UPDATE tickets SET collected_at = ?, collected_by = ?,
                       status = CASE WHEN status = 'inbox' THEN 'collected' ELSE status END
                       WHERE id = ? AND collected_at IS NULL""",
                    (now, body.collected_by, tid),
                )
                affected_projects.setdefault(trow["project_slug"], project_owner_id(conn, trow["project_slug"]))
        ackable_reply_ids = []
        for rpid in body.reply_ids:
            rprow = conn.execute("SELECT * FROM replies WHERE id = ?", (rpid,)).fetchone()
            if not rprow or rprow["project_slug"] not in team_slugs:
                continue
            allowed = actor.kind == "setup_open" or can_decide(permission_for_project(actor, rprow["project_slug"]))
            if not allowed and rprow["review_id"]:
                rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (rprow["review_id"],)).fetchone()
                allowed = _can_ack_review(rev)
            elif not allowed and rprow["target_type"] == "ticket":
                tk_claim = claims.active_claim_for_ticket(conn, rprow["project_slug"], rprow["target_id"])
                allowed = _matches_claim_route(actor, tk_claim)
            if allowed:
                ackable_reply_ids.append(rpid)
                affected_projects.setdefault(rprow["project_slug"], project_owner_id(conn, rprow["project_slug"]))
        if ackable_reply_ids:
            replies.ack_replies(conn, sorted(team_slugs), ackable_reply_ids, body.collected_by, now)
        ack_uid = actor.user_id
    if affected_projects:
        for pslug, p_owner_uid in affected_projects.items():
            broadcast_event(
                "inbox_acked",
                {"project_slug": pslug, "collected_by": body.collected_by},
                owner_user_id=p_owner_uid,
            )
    else:
        broadcast_event("inbox_acked", {"collected_by": body.collected_by}, owner_user_id=ack_uid)
    return {"ok": True, "collected_at": now}


def _parse_bool_arg(val: Any, default: bool) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off", ""):
        return False
    return default


