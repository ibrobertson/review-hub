"""Serializers, board reconciliation, slug/filename helpers, and Markdown renderers."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import claims
from db import in_chunks

API_KEY_UNUSED_DAYS = 60
VALID_REVIEW_STATUSES = frozenset({"needs_review", "changes_requested", "approved", "answered", "pow_wow", "superseded"})
RESERVED_PROJECT_SLUGS = frozenset({"all", "admin", "api", "default"})


def norm_review_id(s: Any) -> str:
    """Board files name reviews as `reviews/<folder>/`; the hub's id is the bare folder."""
    s = str(s or "").strip().strip("`").strip()
    if s.startswith("reviews/"):
        s = s[len("reviews/"):]
    return s.strip("/")


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "item"


def safe_filename(name: str) -> str:
    base = Path(name).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned or "file"


def infer_work_order(title: str, note: str = "") -> str:
    m = re.search(r"\b(WO-\d+)\b", f"{title} {note}", re.I)
    return m.group(1).upper() if m else ""


def infer_thread_and_round(title: str, work_order: str, thread_key: str, round_label: str) -> tuple[str, str]:
    tk = thread_key.strip()
    rl = round_label.strip()
    m_round = re.search(r"\bround[\s_-]*(\d+)\b", title, re.I)
    if m_round and not rl:
        rl = f"Round {m_round.group(1)}"
    if not tk and work_order:
        tk = work_order
    return tk, rl


def format_timecode(sec: float | None) -> str:
    if sec is None or not math.isfinite(float(sec)):
        return "0:00.0"
    safe = max(0.0, float(sec))
    m = int(safe // 60)
    s = safe - m * 60
    return f"{m}:{s:04.1f}"


def reconcile_board_with_live_hub(conn: sqlite3.Connection, slug: str, board: dict[str, Any]) -> dict[str, Any]:
    """Overlay live Hub review/decision states onto the cached board_json snapshot."""
    if not board or not isinstance(board, dict):
        return board

    rev_rows = conn.execute(
        "SELECT id, status, work_order FROM reviews WHERE project_slug = ?",
        (slug,),
    ).fetchall()
    review_status_by_id: dict[str, str] = {r["id"]: r["status"] for r in rev_rows}
    reviews_by_wo: dict[str, list[str]] = {}
    for r in rev_rows:
        wo = (r["work_order"] or "").strip()
        if wo:
            reviews_by_wo.setdefault(wo, []).append(r["status"])

    dec_rows = conn.execute(
        "SELECT ref_id, review_id, status FROM decisions WHERE project_slug = ?",
        (slug,),
    ).fetchall()
    decisions_by_ref: dict[str, list[str]] = {}
    decisions_by_review: dict[str, list[str]] = {}
    for d in dec_rows:
        ref = (d["ref_id"] or "").strip()
        if ref:
            decisions_by_ref.setdefault(ref, []).append(d["status"])
        rid = norm_review_id(d["review_id"])
        if rid:
            decisions_by_review.setdefault(rid, []).append(d["status"])

    def _order_answered_on_hub(order: dict[str, Any]) -> bool:
        if order.get("status") != "waiting on user":
            return False
        rid = norm_review_id(order.get("review"))
        if rid and rid in review_status_by_id and review_status_by_id[rid] != "superseded":
            return review_status_by_id[rid] not in ("needs_review", "pow_wow")
        wo_id = str(order.get("id") or "").strip()
        if wo_id and wo_id in reviews_by_wo:
            statuses = reviews_by_wo[wo_id]
            if statuses and all(s not in ("needs_review", "pow_wow") for s in statuses):
                return True
        if wo_id and wo_id in decisions_by_ref:
            d_statuses = decisions_by_ref[wo_id]
            if d_statuses and all(s not in ("pending", "pow_wow") for s in d_statuses):
                return True
        if rid and rid in decisions_by_review:
            d_statuses = decisions_by_review[rid]
            if d_statuses and all(s not in ("pending", "pow_wow") for s in d_statuses):
                return True
        return False

    depts = board.get("depts")
    if isinstance(depts, dict):
        for bd in depts.values():
            if not isinstance(bd, dict):
                continue
            orders = bd.get("orders")
            if isinstance(orders, list):
                for o in orders:
                    if isinstance(o, dict) and _order_answered_on_hub(o):
                        o["status"] = "queued for agent"
                bd["waiting"] = sum(
                    1 for o in orders if isinstance(o, dict) and o.get("status") == "waiting on user"
                )

    attention = board.get("attention")
    if isinstance(attention, list):
        filtered_att = []
        for item in attention:
            if not isinstance(item, dict):
                filtered_att.append(item)
                continue
            rid = norm_review_id(item.get("review"))
            ref_id = str(item.get("id") or "").strip()
            if rid and rid in review_status_by_id and review_status_by_id[rid] not in ("needs_review", "pow_wow", "superseded"):
                continue
            if ref_id and ref_id in decisions_by_ref:
                d_statuses = decisions_by_ref[ref_id]
                if d_statuses and all(s not in ("pending", "pow_wow") for s in d_statuses):
                    continue
            filtered_att.append(item)
        board["attention"] = filtered_att

    return board


def serialize_media(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "review_id": row["review_id"],
        "filename": row["filename"],
        "kind": row["kind"],
        "caption": row["caption"],
        "subject": row["subject"] if "subject" in row.keys() else "",
        "sort_order": row["sort_order"],
        "width": row["width"],
        "height": row["height"],
        "is_attachment": bool(row["is_attachment"]),
        "url": f"/api/media/{row['id']}/content",
        "thumb_url": f"/api/media/{row['id']}/thumb" if row["thumb_path"] else (
            f"/api/media/{row['id']}/content" if row["kind"] == "image" else ""
        ),
        "text_url": f"/api/media/{row['id']}/text" if row["kind"] in ("markdown", "code") else "",
    }


def serialize_redline(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    base_frame_path = d.get("base_frame_path") or ""
    return {
        "id": row["id"],
        "review_id": row["review_id"],
        "media_id": row["media_id"],
        "media_filename": row["media_filename"],
        "kind": row["kind"],
        "timestamp_sec": row["timestamp_sec"],
        "annotations": json.loads(row["annotations_json"] or "[]"),
        "overall_comment": row["overall_comment"],
        "image_url": f"/api/redlines/{row['id']}/image" if row["rendered_path"] else "",
        "base_frame_url": f"/api/redlines/{row['id']}/frame" if base_frame_path else "",
        "author_name": d.get("author_name") or "",
        "author_user_id": d.get("author_user_id"),
        "author_role": d.get("author_role") or "owner",
        "advisory": bool(d.get("advisory", 0)),
        "forwarded_at": d.get("forwarded_at"),
        "collected_at": row["collected_at"],
        "collected_by": row["collected_by"],
        "created_at": row["created_at"],
    }


def serialize_feedback(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    return {
        "id": row["id"],
        "review_id": row["review_id"],
        "answers": json.loads(row["answers_json"] or "[]"),
        "general_comment": row["general_comment"],
        "decision": row["decision"],
        "author_name": d.get("author_name") or "",
        "author_user_id": d.get("author_user_id"),
        "author_role": d.get("author_role") or "owner",
        "advisory": bool(d.get("advisory", 0)),
        "forwarded_at": d.get("forwarded_at"),
        "collected_at": row["collected_at"],
        "collected_by": row["collected_by"],
        "created_at": row["created_at"],
    }


def serialize_decision(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_slug": row["project_slug"],
        "item_key": row["item_key"],
        "kind": row["kind"],
        "ref_id": row["ref_id"],
        "title": row["title"],
        "why": row["why"],
        "review_id": row["review_id"],
        "options": json.loads(row["options_json"] or "[]"),
        "proposal_index": row["proposal_index"],
        "status": row["status"],
        "answer": row["answer"],
        "comment": row["comment"],
        "collected_at": row["collected_at"],
        "collected_by": row["collected_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def serialize_ticket(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    att = d.get("attachment_path") or ""
    d["attachment_url"] = f"/api/tickets/{row['id']}/attachment" if att else ""
    d["author_name"] = d.get("author_name") or ""
    d["author_user_id"] = d.get("author_user_id")
    d["author_role"] = d.get("author_role") or "owner"
    d["advisory"] = bool(d.get("advisory", 0))
    d["forwarded_at"] = d.get("forwarded_at")
    return d


def serialize_api_key(r: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(r)
    now = datetime.now(timezone.utc)
    now_s = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    unused_since = (now - timedelta(days=API_KEY_UNUSED_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    revoked = bool(d.get("revoked"))
    expires_at = d.get("expires_at") or ""
    expired = bool(expires_at) and expires_at <= now_s
    last_activity = d.get("last_used_at") or d.get("created_at") or ""
    d.pop("key_hash", None)
    return {
        **d,
        "project_slug": d.get("project_slug") or "",
        "revoked": revoked,
        "expires_at": expires_at,
        "expired": expired,
        "unused": not revoked and not expired and last_activity < unused_since,
    }


def serialize_share(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "token": row["token"],
        "label": row["label"],
        "scope_type": row["scope_type"],
        "project_slug": row["project_slug"],
        "scope_value": row["scope_value"],
        "permission": row["permission"],
        "expires_at": row["expires_at"],
        "revoked": bool(row["revoked"]),
        "use_count": row["use_count"],
        "created_at": row["created_at"],
        "share_path": f"/?share={row['token']}",
    }


def serialize_review_summaries(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    """Batch-serialize review summaries without N+1 queries."""
    if not rows:
        return []
    rids = [r["id"] for r in rows]
    proj_slugs = sorted({r["project_slug"] for r in rows})
    for p in proj_slugs:
        claims.expire_stale_claims(conn, p)

    media_by_rev: dict[str, list[sqlite3.Row]] = {rid: [] for rid in rids}
    rl_count_by_rev: dict[str, int] = {rid: 0 for rid in rids}
    latest_fb_by_rev: dict[str, sqlite3.Row] = {}
    for chunk in in_chunks(rids):
        ph = ",".join("?" for _ in chunk)
        for m in conn.execute(
            f"SELECT * FROM media_items WHERE review_id IN ({ph}) ORDER BY is_attachment ASC, sort_order ASC, id ASC",
            tuple(chunk),
        ).fetchall():
            media_by_rev[m["review_id"]].append(m)
        for c in conn.execute(
            f"SELECT review_id, COUNT(*) AS n FROM redlines WHERE review_id IN ({ph}) GROUP BY review_id",
            tuple(chunk),
        ).fetchall():
            rl_count_by_rev[c["review_id"]] = int(c["n"])
        for fb in conn.execute(
            f"""SELECT * FROM feedback_entries
                WHERE review_id IN ({ph}) AND COALESCE(advisory, 0) = 0
                ORDER BY created_at DESC, id DESC""",
            tuple(chunk),
        ).fetchall():
            if fb["review_id"] not in latest_fb_by_rev:
                latest_fb_by_rev[fb["review_id"]] = fb

    thread_counts: dict[tuple[str, str], int] = {}
    claims_by_rev: dict[tuple[str, str], sqlite3.Row] = {}
    claims_by_wo: dict[tuple[str, str], sqlite3.Row] = {}
    for p in proj_slugs:
        for tr in conn.execute(
            "SELECT thread_key, COUNT(*) AS n FROM reviews WHERE project_slug = ? AND thread_key != '' GROUP BY thread_key",
            (p,),
        ).fetchall():
            thread_counts[(p, tr["thread_key"])] = int(tr["n"])
        for cl in conn.execute(
            """SELECT * FROM claims
               WHERE project_slug = ? AND state IN ('active', 'in_review')
               ORDER BY id DESC""",
            (p,),
        ).fetchall():
            if cl["target_type"] == "review" and (p, cl["target_id"]) not in claims_by_rev:
                claims_by_rev[(p, cl["target_id"])] = cl
            if cl["work_order"] and (p, cl["work_order"]) not in claims_by_wo:
                claims_by_wo[(p, cl["work_order"])] = cl

    out: list[dict[str, Any]] = []
    for row in rows:
        media = media_by_rev.get(row["id"], [])
        primary = [m for m in media if not m["is_attachment"]]
        thumb_item = next((m for m in primary if m["kind"] in ("image", "video")), primary[0] if primary else None)
        thumb_url = ""
        thumb_kind = ""
        if thumb_item:
            thumb_kind = thumb_item["kind"]
            if thumb_item["thumb_path"]:
                thumb_url = f"/api/media/{thumb_item['id']}/thumb"
            elif thumb_item["kind"] in ("image", "video"):
                thumb_url = f"/api/media/{thumb_item['id']}/content"
        questions = json.loads(row["questions_json"] or "[]")
        kinds = sorted({m["kind"] for m in primary})
        tk = row["thread_key"]
        thread_count = thread_counts.get((row["project_slug"], tk), 1) if tk else 1
        d_row = dict(row)
        wo = claims.normalize_wo(row["work_order"] or "")
        act_claim = claims_by_rev.get((row["project_slug"], row["id"])) or (
            claims_by_wo.get((row["project_slug"], wo)) if wo else None
        )
        latest_fb = latest_fb_by_rev.get(row["id"])
        out.append({
            "id": row["id"],
            "project_slug": row["project_slug"],
            "thread_key": tk,
            "round_label": row["round_label"],
            "thread_count": thread_count,
            "title": row["title"],
            "dept": row["dept"],
            "agent": row["agent"],
            "work_order": row["work_order"],
            "note": row["note"],
            "status": row["status"],
            "created_by_user_id": d_row.get("created_by_user_id"),
            "branch": d_row.get("branch") or "",
            "pr_url": d_row.get("pr_url") or "",
            "active_claim": claims.serialize_claim(act_claim) if act_claim else None,
            "questions": questions,
            "question_count": len(questions),
            "media_count": len(primary),
            "attachment_count": len(media) - len(primary),
            "media_kinds": kinds,
            "thumb_url": thumb_url,
            "thumb_kind": thumb_kind,
            "redline_count": rl_count_by_rev.get(row["id"], 0),
            "latest_feedback": serialize_feedback(latest_fb) if latest_fb else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        })
    return out


def serialize_review_summary(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    return serialize_review_summaries(conn, [row])[0]


def render_answers_markdown(review: sqlite3.Row, fb: sqlite3.Row) -> str:
    answers = json.loads(fb["answers_json"] or "[]")
    filed = fb["created_at"].replace("T", " ").replace("Z", "")[:16]
    d = dict(fb)
    author = d.get("author_name") or ""
    advisory_tag = " (forwarded friend feedback)" if d.get("advisory") else ""
    lines = [
        "---",
        f"answers: {review['id']}",
        f"title: {review['title']}",
        f"dept: {review['dept']}",
        f"decision: {fb['decision']}",
        *([f"author: {author}{advisory_tag}"] if author else []),
        f"filed: {filed}",
        "---",
        "",
    ]
    if not answers:
        label = {
            "approved": "Approved (Looks good)",
            "changes_requested": "Changes needed",
            "pow_wow": "POW WOW",
        }.get(fb["decision"], fb["decision"])
        lines.append("## Overall decision")
        lines.append(f"Answer: {label}")
        lines.append("")
    for i, a in enumerate(answers, 1):
        q_text = a.get("question") or f"Question {i}"
        lines.append(f"## {i}. {q_text}")
        if a.get("pow_wow"):
            lines.append("Answer: POW WOW")
        else:
            ans = a.get("answer", "")
            suffix = " (the proposal)" if a.get("is_proposal") else ""
            lines.append(f"Answer: {ans}{suffix}")
        if a.get("comment"):
            lines.append(f"Comment: {a['comment']}")
        lines.append("")
    if fb["general_comment"]:
        lines.append("## Anything else")
        lines.append(fb["general_comment"])
        lines.append("")
    return "\n".join(lines)


def render_ticket_markdown(tk: sqlite3.Row) -> str:
    filed = tk["created_at"].replace("T", " ").replace("Z", "")[:16]
    d = dict(tk)
    att_line = f"attachment: /api/tickets/{tk['id']}/attachment\n" if d.get("attachment_path") else ""
    author = d.get("author_name") or ""
    advisory_tag = " (forwarded friend idea)" if d.get("advisory") else ""
    author_line = f"author: {author}{advisory_tag}\n" if author else ""
    return (
        f"---\n"
        f"ticket: {tk['id']}\n"
        f"title: {tk['title']}\n"
        f"type: {tk['type']}\n"
        f"area: {tk['area']}\n"
        f"priority: {tk['priority']}\n"
        f"milestone: {tk['milestone']}\n"
        f"review: {tk['review_id']}\n"
        f"media: {tk['media_filename']}\n"
        f"{author_line}"
        f"{att_line}"
        f"filed: {filed}\n"
        f"---\n\n"
        f"{tk['details']}\n"
    )


def render_video_comments_markdown(review_id: str, media_filename: str, redline: sqlite3.Row) -> str:
    anns = json.loads(redline["annotations_json"] or "[]")
    heading = "Audio comments" if redline["kind"] == "audio_comments" else "Video comments"
    lines = [f"# {heading}: {media_filename}", "", f"Review: {review_id}", ""]
    for c in anns:
        t = c.get("t", redline["timestamp_sec"])
        s = c.get("s") or c.get("text") or ""
        if s:
            lines.append(f"- **{format_timecode(t)}** {s}")
    if redline["overall_comment"]:
        lines.extend(["", "## Overall", "", redline["overall_comment"]])
    lines.append("")
    return "\n".join(lines)
