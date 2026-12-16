"""Team work checkouts (renewable leases), path-overlap warnings, and sequential WO minting (v1.15.0)."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from auth import (
    Actor,
    can_contribute,
    can_decide,
    has_project_team_access,
    owns_project,
    permission_for_dept,
    permission_for_project,
    permission_for_review,
    project_owner_id,
    project_team_user_ids,
    require_authenticated,
    resolve_actor,
    team_project_slugs,
)
from db import get_conn, utc_now
import events
import notifications
from security import validate_http_url

router = APIRouter()

DEFAULT_LEASE_HOURS = 24
TARGET_TYPES = ("review", "ticket", "wo")
ACTIVE_STATES = ("active", "in_review")
VALID_LIST_STATES = ("active", "in_review", "completed", "released", "expired", "all")
WO_NUM_RE = re.compile(r"\bWO[-_ ]?(\d+)\b", re.IGNORECASE)

_broadcast_fn: Callable[[str, dict[str, Any], int | None], None] = events.broadcast_event


def configure(broadcast_fn: Callable[[str, dict[str, Any], int | None], None]) -> None:
    global _broadcast_fn
    _broadcast_fn = broadcast_fn


def _broadcast(event: str, payload: dict[str, Any], owner_uid: int | None = None) -> None:
    if _broadcast_fn:
        _broadcast_fn(event, payload, owner_uid)


def normalize_wo(raw: str) -> str:
    s = (raw or "").strip().upper()
    if not s:
        return ""
    m = WO_NUM_RE.search(s)
    if m:
        return f"WO-{int(m.group(1)):03d}"
    return s[:40]


def _extract_wo_int(raw: str) -> int:
    m = WO_NUM_RE.search(raw or "")
    return int(m.group(1)) if m else 0


def normalize_paths(paths: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for p in paths or []:
        s = str(p or "").strip().replace("\\", "/")
        while s.startswith("./"):
            s = s[2:]
        s = s.strip("/")
        while "//" in s:
            s = s.replace("//", "/")
        if s and s not in seen:
            seen.add(s)
            out.append(s[:240])
    return out[:40]


def paths_overlap(a: str, b: str) -> bool:
    al, bl = a.lower(), b.lower()
    return al == bl or al.startswith(bl + "/") or bl.startswith(al + "/")


def _lease_expiry(hours: int = DEFAULT_LEASE_HOURS) -> str:
    h = max(1, min(168, int(hours or DEFAULT_LEASE_HOURS)))
    return (datetime.now(timezone.utc) + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")


def expire_stale_claims(conn: sqlite3.Connection, project_slug: str = "") -> int:
    """Expire 'active' claims past their lease. Claims in 'in_review' wait for human approval without expiring."""
    now = utc_now()
    if project_slug:
        cur = conn.execute(
            """UPDATE claims SET state = 'expired', closed_at = expires_at
               WHERE project_slug = ? AND state = 'active' AND expires_at <= ?""",
            (project_slug, now),
        )
    else:
        cur = conn.execute(
            """UPDATE claims SET state = 'expired', closed_at = expires_at
               WHERE state = 'active' AND expires_at <= ?""",
            (now,),
        )
    return cur.rowcount or 0


def serialize_claim(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    try:
        paths = json.loads(d.get("paths_json") or "[]")
        if not isinstance(paths, list):
            paths = []
    except Exception:
        paths = []
    remaining_sec = 0
    if d.get("state") == "active" and d.get("expires_at"):
        try:
            exp_dt = datetime.strptime(d["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            remaining_sec = max(0, int((exp_dt - datetime.now(timezone.utc)).total_seconds()))
        except ValueError:
            remaining_sec = 0
    return {
        "id": d["id"],
        "project_slug": d["project_slug"],
        "target_type": d["target_type"],
        "target_id": d["target_id"],
        "work_order": d.get("work_order") or "",
        "dept": d.get("dept") or "",
        "claimed_by_user_id": d["claimed_by_user_id"],
        "claimed_by_key_id": d.get("claimed_by_key_id"),
        "claimed_by_name": d.get("claimed_by_name") or "",
        "agent_name": d.get("agent_name") or "",
        "branch": d.get("branch") or "",
        "pr_url": d.get("pr_url") or "",
        "paths": paths,
        "note": d.get("note") or "",
        "state": d["state"],
        "is_active": d["state"] in ACTIVE_STATES,
        "claimed_at": d["claimed_at"],
        "heartbeat_at": d["heartbeat_at"],
        "expires_at": d["expires_at"],
        "remaining_seconds": remaining_sec,
        "closed_at": d.get("closed_at"),
    }


def find_path_warnings(
    conn: sqlite3.Connection,
    project_slug: str,
    paths: list[str],
    exclude_claim_id: int | None = None,
) -> list[dict[str, Any]]:
    if not paths:
        return []
    rows = conn.execute(
        """SELECT * FROM claims
           WHERE project_slug = ? AND state IN ('active', 'in_review')""",
        (project_slug,),
    ).fetchall()
    warnings: list[dict[str, Any]] = []
    for r in rows:
        if exclude_claim_id is not None and r["id"] == exclude_claim_id:
            continue
        try:
            raw_other = json.loads(r["paths_json"] or "[]")
        except Exception:
            raw_other = []
        other_paths = normalize_paths(raw_other if isinstance(raw_other, list) else [])
        if not other_paths:
            continue
        overlaps: list[str] = []
        for a in paths:
            for b in other_paths:
                if paths_overlap(a, b):
                    label = a if a == b else f"{a} ↔ {b}"
                    if label not in overlaps:
                        overlaps.append(label)
        if overlaps:
            warnings.append({
                "claim_id": r["id"],
                "target_type": r["target_type"],
                "target_id": r["target_id"],
                "work_order": r["work_order"] or "",
                "claimed_by_user_id": r["claimed_by_user_id"],
                "claimed_by_name": r["claimed_by_name"] or "",
                "branch": r["branch"] or "",
                "pr_url": r["pr_url"] or "",
                "overlapping_paths": overlaps,
            })
    return warnings


def active_claim_for_review(conn: sqlite3.Connection, review_row: sqlite3.Row | dict[str, Any]) -> sqlite3.Row | None:
    proj = review_row["project_slug"]
    expire_stale_claims(conn, proj)
    rid = review_row["id"]
    wo = normalize_wo(review_row["work_order"] or "")
    row = conn.execute(
        """SELECT * FROM claims
           WHERE project_slug = ? AND target_type = 'review' AND target_id = ?
             AND state IN ('active', 'in_review')
           ORDER BY id DESC LIMIT 1""",
        (proj, rid),
    ).fetchone()
    if row or not wo:
        return row
    return conn.execute(
        """SELECT * FROM claims
           WHERE project_slug = ? AND work_order = ?
             AND state IN ('active', 'in_review')
           ORDER BY id DESC LIMIT 1""",
        (proj, wo),
    ).fetchone()


def active_claim_for_ticket(conn: sqlite3.Connection, project_slug: str, ticket_id: str) -> sqlite3.Row | None:
    expire_stale_claims(conn, project_slug)
    return conn.execute(
        """SELECT * FROM claims
           WHERE project_slug = ? AND target_type = 'ticket' AND target_id = ?
             AND state IN ('active', 'in_review')
           ORDER BY id DESC LIMIT 1""",
        (project_slug, ticket_id),
    ).fetchone()


def active_claims_for_project(conn: sqlite3.Connection, project_slug: str) -> list[dict[str, Any]]:
    expire_stale_claims(conn, project_slug)
    rows = conn.execute(
        """SELECT * FROM claims
           WHERE project_slug = ? AND state IN ('active', 'in_review')
           ORDER BY claimed_at DESC, id DESC""",
        (project_slug,),
    ).fetchall()
    return [serialize_claim(r) for r in rows]


def on_review_uploaded(
    conn: sqlite3.Connection,
    review_row: sqlite3.Row,
    actor: Actor,
    branch: str = "",
    pr_url: str = "",
) -> dict[str, Any] | None:
    """When a contributor/owner uploads a new round matching an active claim, renew its lease and mark it in_review."""
    proj = review_row["project_slug"]
    expire_stale_claims(conn, proj)
    wo = normalize_wo(review_row["work_order"] or "")
    cand: sqlite3.Row | None = None
    if wo:
        cand = conn.execute(
            """SELECT * FROM claims
               WHERE project_slug = ? AND work_order = ? AND state IN ('active', 'in_review')
               ORDER BY id DESC LIMIT 1""",
            (proj, wo),
        ).fetchone()
    if not cand and review_row["thread_key"]:
        # Check if an earlier round in the same thread was checked out
        prev_ids = [
            r["id"]
            for r in conn.execute(
                "SELECT id FROM reviews WHERE project_slug = ? AND thread_key = ?",
                (proj, review_row["thread_key"]),
            ).fetchall()
        ]
        if prev_ids:
            ph = ",".join("?" for _ in prev_ids)
            cand = conn.execute(
                f"""SELECT * FROM claims
                    WHERE project_slug = ? AND target_type = 'review' AND target_id IN ({ph})
                      AND state IN ('active', 'in_review')
                    ORDER BY id DESC LIMIT 1""",
                (proj, *prev_ids),
            ).fetchone()
    if not cand:
        return None
    if actor.user_id is not None and cand["claimed_by_user_id"] != actor.user_id and not owns_project(actor, proj):
        return None
    now = utc_now()
    new_branch = (branch or "").strip() or cand["branch"]
    new_pr = (pr_url or "").strip() or cand["pr_url"]
    conn.execute(
        """UPDATE claims
           SET state = 'in_review', heartbeat_at = ?, expires_at = ?, branch = ?, pr_url = ?
           WHERE id = ?""",
        (now, _lease_expiry(DEFAULT_LEASE_HOURS), new_branch, new_pr, cand["id"]),
    )
    updated = conn.execute("SELECT * FROM claims WHERE id = ?", (cand["id"],)).fetchone()
    return serialize_claim(updated) if updated else None


def _max_wo_in_board(board: dict[str, Any]) -> int:
    max_num = 0
    if not isinstance(board, dict):
        return 0
    for dept_data in (board.get("depts") or board.get("departments") or {}).values():
        if isinstance(dept_data, dict):
            for order in dept_data.get("orders") or []:
                if isinstance(order, dict):
                    max_num = max(max_num, _extract_wo_int(str(order.get("id") or "")))
    for item in board.get("attention") or []:
        if isinstance(item, dict):
            max_num = max(max_num, _extract_wo_int(str(item.get("id") or "")))
    return max_num


def bump_wo_counter_from_board(conn: sqlite3.Connection, project_slug: str, board: dict[str, Any]) -> None:
    """Keep projects.next_wo_number ahead of any WO already present in the repo's published board."""
    max_num = _max_wo_in_board(board)
    if max_num > 0:
        conn.execute(
            "UPDATE projects SET next_wo_number = MAX(COALESCE(next_wo_number, 1), ?) WHERE slug = ?",
            (max_num + 1, project_slug),
        )


def _seed_wo_counter(conn: sqlite3.Connection, project_slug: str) -> int:
    prow = conn.execute("SELECT next_wo_number, board_json FROM projects WHERE slug = ?", (project_slug,)).fetchone()
    if not prow:
        raise HTTPException(404, f"Project '{project_slug}' not found")
    current = int(prow["next_wo_number"] or 1)
    max_seen = current - 1
    for r in conn.execute("SELECT work_order FROM reviews WHERE project_slug = ? AND work_order != ''", (project_slug,)):
        max_seen = max(max_seen, _extract_wo_int(r["work_order"]))
    for r in conn.execute("SELECT work_order, target_id FROM claims WHERE project_slug = ?", (project_slug,)):
        max_seen = max(max_seen, _extract_wo_int(r["work_order"]), _extract_wo_int(r["target_id"]))
    try:
        board = json.loads(prow["board_json"] or "{}")
        max_seen = max(max_seen, _max_wo_in_board(board))
    except Exception:
        pass
    return max(current, max_seen + 1)


def mint_next_wo(conn: sqlite3.Connection, project_slug: str) -> tuple[str, int]:
    num = _seed_wo_counter(conn, project_slug)
    conn.execute("UPDATE projects SET next_wo_number = ? WHERE slug = ?", (num + 1, project_slug))
    return f"WO-{num:03d}", num


class ClaimCreateIn(BaseModel):
    project_slug: str
    target_type: str = Field(..., description="'review' | 'ticket' | 'wo'")
    target_id: str
    work_order: str = ""
    dept: str = ""
    agent_name: str = ""
    branch: str = ""
    pr_url: str = ""
    paths: list[str] = Field(default_factory=list)
    note: str = ""
    lease_hours: int = DEFAULT_LEASE_HOURS
    strict_paths: bool = False


class ClaimHeartbeatIn(BaseModel):
    branch: str | None = None
    pr_url: str | None = None
    paths: list[str] | None = None
    note: str | None = None
    agent_name: str | None = None
    state: str | None = None  # 'active' | 'in_review'
    lease_hours: int = DEFAULT_LEASE_HOURS


class ClaimReassignIn(BaseModel):
    user_id: int
    note: str = ""


def _can_act_on_claim(
    actor: Actor,
    claim_row: sqlite3.Row,
    *,
    allow_revoked_holder: bool = False,
) -> tuple[bool, bool]:
    """Return (is_holder, is_lead_or_owner) for this claim, enforcing project scoping and active access."""
    proj = claim_row["project_slug"]
    if actor.scoped_project_slug and actor.scoped_project_slug != proj:
        return False, False
    dept = (claim_row["dept"] or "").strip().lower()
    perm = permission_for_dept(actor, proj, dept) if dept and dept != "unsure" else permission_for_project(actor, proj)
    is_lead = owns_project(actor, proj) or can_decide(perm)
    raw_holder = actor.user_id is not None and claim_row["claimed_by_user_id"] == actor.user_id
    has_team = is_lead or can_contribute(perm) or has_project_team_access(actor, proj, "contributor")
    is_holder = raw_holder and (has_team or allow_revoked_holder)
    return is_holder, is_lead


def _actor_display_name(conn: sqlite3.Connection, actor: Actor) -> str:
    if actor.user_id is not None:
        u = conn.execute("SELECT display_name, username FROM users WHERE id = ?", (actor.user_id,)).fetchone()
        if u:
            return u["display_name"] or u["username"]
    return actor.display_name or actor.username or "Owner"


@router.get("/api/claims")
def list_claims(
    request: Request,
    project: str = Query("all"),
    state: str = Query("active"),
) -> dict[str, Any]:
    if state not in VALID_LIST_STATES:
        raise HTTPException(400, f"state must be one of: {', '.join(VALID_LIST_STATES)}")
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind == "share":
            raise HTTPException(403, "Team member access required to view checkouts")
        expire_stale_claims(conn, "" if project in ("", "all") else project)
        allowed = team_project_slugs(actor, "contributor", conn)
        if project and project != "all":
            if project not in allowed:
                raise HTTPException(403, "Team member access required for this project's checkouts")
            slugs = [project]
        else:
            slugs = sorted(allowed)
        if not slugs:
            return {"claims": []}
        ph = ",".join("?" for _ in slugs)
        clauses = [f"project_slug IN ({ph})"]
        params: list[Any] = list(slugs)
        if state == "active":
            clauses.append("state IN ('active', 'in_review')")
        elif state in ("in_review", "completed", "released", "expired"):
            clauses.append("state = ?")
            params.append(state)
        rows = conn.execute(
            f"SELECT * FROM claims WHERE {' AND '.join(clauses)} ORDER BY claimed_at DESC, id DESC",
            params,
        ).fetchall()
        # Filter dept-scoped grants cleanly before applying the 200-item cap
        visible = []
        for r in rows:
            if owns_project(actor, r["project_slug"]) or can_contribute(permission_for_project(actor, r["project_slug"])):
                visible.append(r)
            elif r["dept"] and can_contribute(permission_for_dept(actor, r["project_slug"], r["dept"])):
                visible.append(r)
            elif r["claimed_by_user_id"] == actor.user_id:
                visible.append(r)
            if len(visible) >= 200:
                break
        return {"claims": [serialize_claim(r) for r in visible]}


@router.post("/api/claims")
def create_claim(body: ClaimCreateIn, request: Request) -> dict[str, Any]:
    ttype = body.target_type.strip().lower()
    if ttype not in TARGET_TYPES:
        raise HTTPException(400, f"target_type must be one of {', '.join(TARGET_TYPES)}")
    tid = body.target_id.strip()
    if not tid:
        raise HTTPException(400, "target_id is required")
    proj = body.project_slug.strip()
    if not proj:
        raise HTTPException(400, "project_slug is required")
    pr_url = validate_http_url(body.pr_url, max_len=400, field="PR URL")

    with get_conn(immediate=True) as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind == "share" or actor.user_id is None:
            raise HTTPException(403, "Signed-in team member or agent API key required to check out work")
        if actor.scoped_project_slug and actor.scoped_project_slug != proj:
            raise HTTPException(403, f"API key is scoped to '{actor.scoped_project_slug}', not '{proj}'")
        if not conn.execute("SELECT 1 FROM projects WHERE slug = ?", (proj,)).fetchone():
            raise HTTPException(404, f"Project '{proj}' not found")

        expire_stale_claims(conn, proj)

        req_dept = body.dept.strip().lower()
        wo = normalize_wo(body.work_order)

        if ttype == "review":
            rev = conn.execute("SELECT * FROM reviews WHERE id = ? AND project_slug = ?", (tid, proj)).fetchone()
            if not rev:
                raise HTTPException(404, f"Review '{tid}' not found in '{proj}'")
            perm = permission_for_review(actor, rev)
            if not can_contribute(perm):
                raise HTTPException(403, "Contributor or higher permission required to check out this review")
            # Derive dept authoritatively from the review so callers cannot hide claims from dept leads
            dept = (rev["dept"] or "").strip().lower() or req_dept
            wo = wo or normalize_wo(rev["work_order"] or "")
        elif ttype == "ticket":
            tk = conn.execute("SELECT * FROM tickets WHERE id = ? AND project_slug = ?", (tid, proj)).fetchone()
            if not tk:
                raise HTTPException(404, f"Ticket '{tid}' not found in '{proj}'")
            tk_area = (tk["area"] or "").strip().lower()
            dept = tk_area if (tk_area and tk_area != "unsure") else (req_dept or tk_area)
            perm = permission_for_dept(actor, proj, dept) if dept and dept != "unsure" else permission_for_project(actor, proj)
            if not can_contribute(perm) and not (
                (not dept or dept == "unsure") and has_project_team_access(actor, proj, "contributor")
            ):
                raise HTTPException(403, "Contributor or higher permission required to check out tickets")
            if tk["review_id"] and not wo:
                rev = conn.execute("SELECT work_order FROM reviews WHERE id = ?", (tk["review_id"],)).fetchone()
                if rev:
                    wo = normalize_wo(rev["work_order"] or "")
        else:  # 'wo'
            tid = normalize_wo(tid)
            wo = tid
            dept = req_dept
            perm = permission_for_dept(actor, proj, dept) if dept else permission_for_project(actor, proj)
            if not can_contribute(perm) and not (not dept and has_project_team_access(actor, proj, "contributor")):
                raise HTTPException(403, "Contributor or higher permission required to check out work orders")

        paths = normalize_paths(body.paths)
        warnings = find_path_warnings(conn, proj, paths)
        if body.strict_paths and warnings:
            raise HTTPException(
                409,
                {
                    "message": "Path overlap with another active checkout",
                    "path_warnings": warnings,
                },
            )

        now = utc_now()
        exp = _lease_expiry(body.lease_hours)
        holder_name = _actor_display_name(conn, actor)
        agent_name = body.agent_name.strip() or (actor.api_key_name if actor.kind == "agent" else "")
        try:
            cur = conn.execute(
                """INSERT INTO claims
                   (project_slug, target_type, target_id, work_order, dept, claimed_by_user_id, claimed_by_key_id,
                    claimed_by_name, agent_name, branch, pr_url, paths_json, note, state, claimed_at, heartbeat_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)""",
                (
                    proj,
                    ttype,
                    tid,
                    wo,
                    dept,
                    actor.user_id,
                    actor.api_key_id,
                    holder_name,
                    agent_name,
                    body.branch.strip()[:160],
                    pr_url,
                    json.dumps(paths),
                    body.note.strip()[:500],
                    now,
                    now,
                    exp,
                ),
            )
        except sqlite3.IntegrityError:
            existing = conn.execute(
                """SELECT * FROM claims
                   WHERE project_slug = ? AND state IN ('active', 'in_review')
                     AND ((target_type = ? AND target_id = ?) OR (? != '' AND work_order = ?))
                   ORDER BY id DESC LIMIT 1""",
                (proj, ttype, tid, wo, wo),
            ).fetchone()
            if not existing:
                raise
            holder_info = serialize_claim(existing)
            who = holder_info["claimed_by_name"] or "another teammate"
            raise HTTPException(
                409,
                {
                    "message": f"Already checked out by {who}",
                    "existing_claim": holder_info,
                },
            )

        row = conn.execute("SELECT * FROM claims WHERE id = ?", (cur.lastrowid,)).fetchone()
        claim = serialize_claim(row)
        owner_uid = project_owner_id(conn, proj)

    _broadcast("claim_created", {"project_slug": proj, "claim": claim}, owner_uid)
    return {"claim": claim, "path_warnings": warnings}


@router.post("/api/claims/{claim_id}/heartbeat")
def heartbeat_claim(claim_id: int, body: ClaimHeartbeatIn, request: Request) -> dict[str, Any]:
    if body.state is not None and body.state not in ACTIVE_STATES:
        raise HTTPException(400, f"state must be one of: {', '.join(ACTIVE_STATES)}")
    new_pr_val = validate_http_url(body.pr_url, max_len=400, field="PR URL") if body.pr_url is not None else None
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Checkout not found")
        expire_stale_claims(conn, row["project_slug"])
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if row["state"] not in ACTIVE_STATES:
            raise HTTPException(409, f"Checkout is already {row['state']}")
        is_holder, is_lead = _can_act_on_claim(actor, row)
        if not (is_holder or is_lead):
            raise HTTPException(403, "Only the checkout holder or a lead/owner can update this checkout")

        now = utc_now()
        exp = _lease_expiry(body.lease_hours)
        new_branch = row["branch"] if body.branch is None else body.branch.strip()[:160]
        new_pr = row["pr_url"] if new_pr_val is None else new_pr_val
        new_note = row["note"] if body.note is None else body.note.strip()[:500]
        new_agent = row["agent_name"] if body.agent_name is None else body.agent_name.strip()[:80]
        if body.paths is None:
            try:
                raw_p = json.loads(row["paths_json"] or "[]")
            except Exception:
                raw_p = []
            new_paths = normalize_paths(raw_p if isinstance(raw_p, list) else [])
        else:
            new_paths = normalize_paths(body.paths)
        new_state = body.state if body.state is not None else row["state"]

        warnings = find_path_warnings(conn, row["project_slug"], new_paths, exclude_claim_id=claim_id)
        conn.execute(
            """UPDATE claims
               SET branch = ?, pr_url = ?, note = ?, agent_name = ?, paths_json = ?,
                   state = ?, heartbeat_at = ?, expires_at = ?
               WHERE id = ?""",
            (new_branch, new_pr, new_note, new_agent, json.dumps(new_paths), new_state, now, exp, claim_id),
        )
        updated = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        claim = serialize_claim(updated)
        owner_uid = project_owner_id(conn, row["project_slug"])

    _broadcast("claim_updated", {"project_slug": row["project_slug"], "claim": claim}, owner_uid)
    return {"claim": claim, "path_warnings": warnings}


@router.post("/api/claims/{claim_id}/release")
def release_claim(claim_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Checkout not found")
        expire_stale_claims(conn, row["project_slug"])
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if row["state"] not in ACTIVE_STATES:
            raise HTTPException(409, f"Checkout is already {row['state']}")
        is_holder, is_lead = _can_act_on_claim(actor, row, allow_revoked_holder=True)
        if not (is_holder or is_lead):
            raise HTTPException(403, "Only the checkout holder or a lead/owner can release this checkout")
        now = utc_now()
        conn.execute(
            "UPDATE claims SET state = 'released', closed_at = ?, closed_by_user_id = ? WHERE id = ?",
            (now, actor.user_id, claim_id),
        )
        updated = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        claim = serialize_claim(updated)
        owner_uid = project_owner_id(conn, row["project_slug"])
        notified: set[int] = set()
        if not is_holder and row["claimed_by_user_id"]:
            label = row["work_order"] or row["target_id"]
            notified = notifications.notify(
                conn,
                [row["claimed_by_user_id"]],
                "reply",
                title=f"{actor.display_name or 'A lead'} released your checkout on {label}",
                body=f"Project: {row['project_slug']}",
                actor_user_id=None if actor.kind == "agent" else actor.user_id,
                actor_name=actor.display_name or "",
                project_slug=row["project_slug"],
                review_id=row["target_id"] if row["target_type"] == "review" else "",
                target_type="claim",
                target_id=str(claim_id),
            )

    _broadcast("claim_closed", {"project_slug": row["project_slug"], "claim": claim}, owner_uid)
    notifications.push(notified)
    return {"claim": claim}


@router.post("/api/claims/{claim_id}/complete")
def complete_claim(claim_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Checkout not found")
        expire_stale_claims(conn, row["project_slug"])
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if row["state"] not in ACTIVE_STATES:
            raise HTTPException(409, f"Checkout is already {row['state']}")
        is_holder, is_lead = _can_act_on_claim(actor, row)
        if not (is_holder or is_lead):
            raise HTTPException(403, "Only the checkout holder or a lead/owner can complete this checkout")
        now = utc_now()
        conn.execute(
            "UPDATE claims SET state = 'completed', closed_at = ?, closed_by_user_id = ? WHERE id = ?",
            (now, actor.user_id, claim_id),
        )
        updated = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        claim = serialize_claim(updated)
        owner_uid = project_owner_id(conn, row["project_slug"])

    _broadcast("claim_closed", {"project_slug": row["project_slug"], "claim": claim}, owner_uid)
    return {"claim": claim}


@router.post("/api/claims/{claim_id}/reassign")
def reassign_claim(claim_id: int, body: ClaimReassignIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Checkout not found")
        expire_stale_claims(conn, row["project_slug"])
        row = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if row["state"] not in ACTIVE_STATES:
            raise HTTPException(409, f"Checkout is already {row['state']}")
        is_holder, is_lead = _can_act_on_claim(actor, row)
        if not (is_holder or is_lead):
            raise HTTPException(403, "Only the checkout holder or a lead/owner can reassign this checkout")
        target_user = conn.execute(
            "SELECT id, username, display_name, role, active FROM users WHERE id = ?",
            (body.user_id,),
        ).fetchone()
        if not target_user or not target_user["active"]:
            raise HTTPException(404, "Target user not found or inactive")
        proj = row["project_slug"]
        team_ids = project_team_user_ids(conn, proj, row["dept"] or "", "contributor")
        if target_user["id"] not in team_ids:
            raise HTTPException(400, "Target user needs contributor (or higher) permission on this project/department")

        now = utc_now()
        exp = _lease_expiry(DEFAULT_LEASE_HOURS)
        new_name = target_user["display_name"] or target_user["username"]
        new_note = body.note.strip()[:500] if body.note.strip() else row["note"]
        prev_uid = row["claimed_by_user_id"]
        conn.execute(
            """UPDATE claims
               SET claimed_by_user_id = ?, claimed_by_key_id = NULL, claimed_by_name = ?, agent_name = '',
                   note = ?, heartbeat_at = ?, expires_at = ?
               WHERE id = ?""",
            (target_user["id"], new_name, new_note, now, exp, claim_id),
        )
        updated = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        claim = serialize_claim(updated)
        owner_uid = project_owner_id(conn, proj)
        label = row["work_order"] or row["target_id"]
        notified = notifications.notify(
            conn,
            [target_user["id"], prev_uid],
            "reply",
            title=f"{actor.display_name or 'A teammate'} assigned checkout {label} to {new_name}",
            body=notifications.preview(new_note or f"Project: {proj}"),
            actor_user_id=None if actor.kind == "agent" else actor.user_id,
            actor_name=actor.display_name or "",
            project_slug=proj,
            review_id=row["target_id"] if row["target_type"] == "review" else "",
            target_type="claim",
            target_id=str(claim_id),
        )

    _broadcast("claim_updated", {"project_slug": proj, "claim": claim}, owner_uid)
    notifications.push(notified)
    return {"claim": claim}


@router.post("/api/projects/{slug}/next-wo")
def api_next_wo(slug: str, request: Request) -> dict[str, Any]:
    with get_conn(immediate=True) as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind == "share":
            raise HTTPException(403, "Share links cannot mint work orders")
        if actor.scoped_project_slug and actor.scoped_project_slug != slug:
            raise HTTPException(403, f"API key is scoped to '{actor.scoped_project_slug}', not '{slug}'")
        if not has_project_team_access(actor, slug, "contributor"):
            raise HTTPException(403, f"Contributor permission required for '{slug}'")
        wo_id, num = mint_next_wo(conn, slug)
        return {"project_slug": slug, "work_order": wo_id, "number": num}
