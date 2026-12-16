"""Review Hub — FastAPI + SQLite backend for multi-agent creative & engineering reviews."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import tarfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipResponder
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from pydantic import BaseModel, Field

from auth import (
    Actor,
    GRANT_PERMISSIONS,
    SESSION_COOKIE,
    SHARE_PERMISSIONS,
    accessible_project_slugs,
    build_user_actor,
    can_comment,
    can_contribute,
    can_create_project,
    can_decide,
    can_manage_project,
    can_manage_project_slug,
    check_login_rate_limit,
    clear_auth_cookies,
    clear_login_failures,
    create_api_key,
    create_session,
    get_client_ip,
    has_any_users,
    has_project_team_access,
    hash_password,
    manageable_project_slugs,
    max_project_role,
    normalize_username,
    owns_project,
    permission_for_dept,
    permission_for_project,
    permission_for_review,
    record_login_failure,
    require_authenticated,
    require_project_owner,
    require_site_admin,
    resolve_actor,
    serialize_actor,
    set_session_cookie,
    set_share_cookie,
    sha256_hex,
    team_project_slugs,
    verify_password,
)
from db import (
    DATA_DIR,
    DEFAULT_DEPARTMENTS,
    DEFAULT_QUOTA_MB,
    MAX_DATA_URL_BYTES,
    MAX_FILE_BYTES,
    MAX_FILE_MB,
    REDLINES_DIR,
    TICKETS_DIR,
    UPLOADS_DIR,
    ensure_project,
    get_conn,
    init_db,
    project_storage_bytes,
    utc_now,
)
import community
import replies
import notifications
import claims
import mcp_http
from backup import backup_dir, backup_overview, nightly_loop, run_backup
from security import password_needs_rehash, password_problem, require_good_password, require_protected_channel
from media_utils import classify_kind, composite_redline, inspect_media, save_data_url_image

VERSION = os.environ.get("REVIEW_HUB_VERSION", "1.14.0")
STATIC_DIR = Path(os.environ.get("REVIEW_HUB_STATIC", Path(__file__).resolve().parent.parent / "frontend" / "dist"))
# The public starter kit (kit/ in the repo), served as /kit.tar.gz.
KIT_DIR = Path(os.environ.get("REVIEW_HUB_KIT", Path(__file__).resolve().parent.parent / "kit"))

app = FastAPI(title="Review Hub", version=VERSION)

_cors_raw = os.environ.get("REVIEW_HUB_CORS_ORIGINS", "").strip()
if _cors_raw:
    _cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )


# ---- Compression ----
# Text-like responses (JSON, HTML, JS, CSS, SVG, WebAssembly) are gzipped for browsers
# that accept it. Images, video, audio and zips are already compressed and are sent as
# they are; so are range (206) responses, which video seeking uses, and the SSE stream.
_COMPRESSIBLE_TYPES = (
    "text/html",
    "text/plain",
    "text/css",
    "text/markdown",
    "text/javascript",
    "application/javascript",
    "application/json",
    "application/wasm",
    "image/svg+xml",
    "model/gltf+json",
)


class _SelectiveGZipResponder(GZipResponder):
    async def send_with_compression(self, message: Message) -> None:
        if message["type"] == "http.response.start":
            await super().send_with_compression(message)
            headers = Headers(raw=message["headers"])
            ctype = headers.get("content-type", "").split(";")[0].strip().lower()
            if (
                message.get("status") == 206
                or "content-range" in headers
                or ctype not in _COMPRESSIBLE_TYPES
            ):
                self.content_type_is_excluded = True
            return
        await super().send_with_compression(message)


class SelectiveGZipMiddleware:
    def __init__(self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 6) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and "gzip" in Headers(scope=scope).get("accept-encoding", ""):
            responder = _SelectiveGZipResponder(self.app, self.minimum_size, compresslevel=self.compresslevel)
            await responder(scope, receive, send)
            return
        await self.app(scope, receive, send)


app.add_middleware(SelectiveGZipMiddleware)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


# Uploaded media never changes under its id (ids are never reused: AUTOINCREMENT), so
# browsers may keep it for a week without asking again. "private": only the viewer's
# own browser, never a shared cache, since access depends on who is signed in.
MEDIA_CACHE_CONTROL = "private, max-age=604800"


# Per-subscriber SSE entry: (actor_kind, user_id, scoped_project_slug, accessible_slugs, queue)
_SseSub = tuple[str, int | None, str, frozenset[str], asyncio.Queue[dict[str, Any]]]
_event_queues: set[_SseSub] = set()


def broadcast_event(
    event_type: str,
    payload: dict[str, Any],
    owner_user_id: int | None = None,
) -> None:
    msg = {"type": event_type, "at": utc_now(), **payload}
    proj = str(payload.get("project_slug") or "")
    blind = {"type": "refresh", "project_slug": proj, "at": msg["at"]}
    for kind, uid, scoped_slug, acc_slugs, q in list(_event_queues):
        try:
            if kind == "setup_open":
                q.put_nowait(msg)
            elif owner_user_id is not None and uid is not None and uid == owner_user_id:
                if not scoped_slug or not proj or scoped_slug == proj:
                    q.put_nowait(msg)
            elif kind == "agent" and proj and proj in acc_slugs:
                if not scoped_slug or scoped_slug == proj:
                    q.put_nowait(msg)
            elif kind != "agent" and proj and proj in acc_slugs:
                q.put_nowait(blind)
        except asyncio.QueueFull:
            pass


def broadcast_to_members(msg: dict[str, Any]) -> None:
    """Send an event to every signed-in browser (Community Hub updates)."""
    msg = {"at": utc_now(), **msg}
    for kind, _uid, _scoped, _acc, q in list(_event_queues):
        if kind in ("owner", "friend", "setup_open"):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass


community.set_broadcaster(broadcast_to_members)


def push_notification_ping(uids: set[int]) -> None:
    """Tell these users' open browsers to refresh their notification bell."""
    msg = {"type": "notification", "at": utc_now()}
    for kind, uid, _scoped, _acc, q in list(_event_queues):
        if kind in ("owner", "friend") and uid in uids:
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass


notifications.set_pusher(push_notification_ping)
replies.set_broadcaster(lambda event_type, payload, owner_uid: broadcast_event(event_type, payload, owner_user_id=owner_uid))
claims.configure(lambda event_type, payload, owner_uid: broadcast_event(event_type, payload, owner_user_id=owner_uid))


def _project_owner_id(conn: sqlite3.Connection, slug: str) -> int | None:
    if not slug:
        return None
    row = conn.execute("SELECT owner_user_id FROM projects WHERE slug = ?", (slug,)).fetchone()
    return row["owner_user_id"] if row else None


def _default_quota_for_actor(actor: Actor) -> int:
    return 0 if (actor.is_site_admin or actor.is_admin_agent) else DEFAULT_QUOTA_MB


def _enforce_project_quota(conn: sqlite3.Connection, slug: str, incoming_bytes: int = 0) -> int | None:
    """Return remaining quota bytes (or None if unlimited). Raises 413 if quota would be exceeded."""
    row = conn.execute("SELECT storage_quota_mb FROM projects WHERE slug = ?", (slug,)).fetchone()
    quota_mb = int(row["storage_quota_mb"]) if row and row["storage_quota_mb"] is not None else DEFAULT_QUOTA_MB
    if quota_mb <= 0:
        return None
    quota_bytes = quota_mb * 1024 * 1024
    used = project_storage_bytes(slug)
    if used + incoming_bytes > quota_bytes:
        used_mb = used / (1024 * 1024)
        raise HTTPException(
            413,
            f"Storage quota exceeded for '{slug}' ({used_mb:.1f} MB used of {quota_mb} MB limit). "
            "Delete older reviews or ask the server admin to increase this game's quota.",
        )
    return max(0, quota_bytes - used)


def _check_data_url_quota(conn: sqlite3.Connection, slug: str, data_url: str | None) -> None:
    if not data_url:
        return
    _, _, b64 = data_url.partition(",")
    est_bytes = (len(b64) * 3) // 4
    if est_bytes > MAX_DATA_URL_BYTES:
        raise HTTPException(
            413,
            f"Image attachment exceeds maximum allowed size ({MAX_DATA_URL_BYTES // (1024 * 1024)} MB).",
        )
    _enforce_project_quota(conn, slug, est_bytes)


async def _write_upload_limited(
    up: UploadFile,
    dest: Path,
    max_file_bytes: int,
    remaining_quota_bytes: int | None,
    quota_mb: int,
    slug: str,
) -> int:
    """Stream UploadFile to disk while enforcing per-file and per-project limits without buffering huge files in RAM."""
    written = 0
    chunk_size = 1024 * 1024
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with dest.open("wb") as fh:
            while True:
                chunk = await up.read(chunk_size)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_file_bytes:
                    raise HTTPException(
                        413,
                        f"File '{up.filename or dest.name}' exceeds the {MAX_FILE_MB} MB single-file upload limit.",
                    )
                if remaining_quota_bytes is not None and written > remaining_quota_bytes:
                    raise HTTPException(
                        413,
                        f"Storage quota exceeded for '{slug}' ({quota_mb} MB limit). "
                        "Delete older reviews or ask the server admin to increase this game's quota.",
                    )
                fh.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return written


@app.on_event("startup")
async def on_startup() -> None:
    init_db()
    community.init_community()
    if backup_dir() is not None:
        app.state.backup_task = asyncio.create_task(nightly_loop())


def norm_review_id(s: Any) -> str:
    """Board files name reviews as `reviews/<folder>/`; the hub's id is the bare folder."""
    s = str(s or "").strip().strip("`").strip()
    if s.startswith("reviews/"):
        s = s[len("reviews/"):]
    return s.strip("/")



def reconcile_board_with_live_hub(conn: sqlite3.Connection, slug: str, board: dict[str, Any]) -> dict[str, Any]:
    """Overlay live Hub review/decision states onto the cached board_json snapshot.

    As soon as the human submits feedback or answers a decision on the Hub, any matching
    work order immediately stops showing as "waiting on user" (becoming "queued for agent")
    and drops out of department/KPI waiting counts, even before the producer collects and
    republishes --board.
    """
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
        if rid and rid in review_status_by_id:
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
            if rid and rid in review_status_by_id and review_status_by_id[rid] not in ("needs_review", "pow_wow"):
                continue
            if ref_id and ref_id in decisions_by_ref:
                d_statuses = decisions_by_ref[ref_id]
                if d_statuses and all(s not in ("pending", "pow_wow") for s in d_statuses):
                    continue
            filtered_att.append(item)
        board["attention"] = filtered_att

    return board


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
    if not tk:
        if work_order:
            tk = work_order
        elif m_round:
            if re.search(r"pine|boulder|style[\s_-]*test", title, re.I):
                tk = "style-test-pines-boulders"
        elif re.search(r"\btrout\b", title, re.I):
            tk = "trout-asset"
        elif re.search(r"\bgrass\b", title, re.I):
            tk = "grass-asset"
    return tk, rl


def format_timecode(sec: float | None) -> str:
    if sec is None:
        return "0:00.0"
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m}:{s:04.1f}"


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


def serialize_review_summary(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    media = conn.execute(
        "SELECT * FROM media_items WHERE review_id = ? ORDER BY is_attachment ASC, sort_order ASC, id ASC",
        (row["id"],),
    ).fetchall()
    primary = [m for m in media if not m["is_attachment"]]
    thumb_item = next((m for m in primary if m["kind"] in ("image", "video")), primary[0] if primary else None)
    thumb_url = ""
    thumb_kind = ""
    if thumb_item:
        thumb_kind = thumb_item["kind"]
        if thumb_item["thumb_path"]:
            thumb_url = f"/api/media/{thumb_item['id']}/thumb"
        elif thumb_item["kind"] == "image":
            thumb_url = f"/api/media/{thumb_item['id']}/content"
        elif thumb_item["kind"] == "video":
            thumb_url = f"/api/media/{thumb_item['id']}/content"

    redline_count = conn.execute(
        "SELECT COUNT(*) FROM redlines WHERE review_id = ?", (row["id"],)
    ).fetchone()[0]
    latest_fb = conn.execute(
        "SELECT * FROM feedback_entries WHERE review_id = ? AND COALESCE(advisory, 0) = 0 ORDER BY created_at DESC, id DESC LIMIT 1",
        (row["id"],),
    ).fetchone()
    questions = json.loads(row["questions_json"] or "[]")
    kinds = sorted({m["kind"] for m in primary})
    thread_count = 1
    if row["thread_key"]:
        thread_count = conn.execute(
            "SELECT COUNT(*) FROM reviews WHERE project_slug = ? AND thread_key = ?",
            (row["project_slug"], row["thread_key"]),
        ).fetchone()[0]

    d_row = dict(row)
    act_claim = claims.active_claim_for_review(conn, row)
    return {
        "id": row["id"],
        "project_slug": row["project_slug"],
        "thread_key": row["thread_key"],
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
        "redline_count": redline_count,
        "latest_feedback": serialize_feedback(latest_fb) if latest_fb else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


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


# ---- Pydantic schemas ----

class ProjectUpsert(BaseModel):
    slug: str
    name: str
    description: str = ""
    departments: list[dict[str, Any]] | None = None


class ProjectPatchIn(BaseModel):
    name: str | None = None
    description: str | None = None
    storage_quota_mb: int | None = None
    owner_user_id: int | None = None


class QuestionIn(BaseModel):
    q: str
    options: list[str] = Field(default_factory=list)
    proposal: int = -1


class ReviewUpdate(BaseModel):
    status: str | None = None
    title: str | None = None
    dept: str | None = None
    agent: str | None = None
    work_order: str | None = None
    thread_key: str | None = None
    round_label: str | None = None
    note: str | None = None
    branch: str | None = None
    pr_url: str | None = None


class AnswerItem(BaseModel):
    q_index: int
    question: str = ""
    answer: str = ""
    is_proposal: bool = False
    pow_wow: bool = False
    comment: str = ""


class FeedbackIn(BaseModel):
    answers: list[AnswerItem] = Field(default_factory=list)
    general_comment: str = ""
    decision: str = "answered"  # approved | changes_requested | answered | pow_wow
    author_name: str = ""


class RedlineIn(BaseModel):
    media_id: int | None = None
    media_filename: str = ""
    kind: str = "image_redline"  # image_redline | video_frame_redline | video_comments | audio_comments | model3d_redline
    timestamp_sec: float | None = None
    annotations: list[dict[str, Any]] = Field(default_factory=list)
    overall_comment: str = ""
    frame_data_url: str | None = None
    author_name: str = ""


class RedlineUpdateIn(BaseModel):
    annotations: list[dict[str, Any]] = Field(default_factory=list)
    overall_comment: str = ""
    timestamp_sec: float | None = None
    frame_data_url: str | None = None


class DecisionAnswerIn(BaseModel):
    answer: str = ""
    comment: str = ""
    pow_wow: bool = False
    resolve: bool = False


class TicketCreate(BaseModel):
    project_slug: str
    title: str
    type: str = "task"
    area: str = "unsure"
    priority: str = "soon"
    milestone: str = "producer decides"
    details: str = ""
    review_id: str = ""
    media_filename: str = ""
    attachment_data_url: str | None = None
    author_name: str = ""


class TicketUpdate(BaseModel):
    title: str | None = None
    details: str | None = None
    type: str | None = None
    status: str | None = None
    filed_as: str | None = None
    priority: str | None = None
    area: str | None = None
    milestone: str | None = None


class BoardPublishIn(BaseModel):
    name: str | None = None
    departments: list[dict[str, Any]] | None = None
    board: dict[str, Any]
    roadmap_html: str = ""
    filed_tickets: list[dict[str, Any]] = Field(default_factory=list)


class InboxAckIn(BaseModel):
    feedback_ids: list[int] = Field(default_factory=list)
    redline_ids: list[int] = Field(default_factory=list)
    decision_ids: list[int] = Field(default_factory=list)
    ticket_ids: list[str] = Field(default_factory=list)
    reply_ids: list[int] = Field(default_factory=list)
    collected_by: str = "producer"


class SetupOwnerIn(BaseModel):
    username: str
    display_name: str = ""
    password: str


class LoginIn(BaseModel):
    username: str
    password: str


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str


class ShareSessionIn(BaseModel):
    token: str


class GrantIn(BaseModel):
    scope_type: str  # 'project' | 'thread' | 'review'
    project_slug: str = ""
    scope_value: str
    permission: str = "commenter"  # 'viewer' | 'commenter' | 'trusted'


class CreateUserIn(BaseModel):
    username: str
    display_name: str = ""
    password: str
    can_create_projects: bool = False
    grants: list[GrantIn] = Field(default_factory=list)


class UpdateUserIn(BaseModel):
    display_name: str | None = None
    active: bool | None = None
    password: str | None = None
    can_create_projects: bool | None = None


class CreateShareIn(BaseModel):
    label: str = ""
    scope_type: str  # 'project' | 'thread' | 'review'
    project_slug: str = ""
    scope_value: str
    permission: str = "commenter"  # 'viewer' | 'commenter'
    expires_in_days: int | None = None


class CreateApiKeyIn(BaseModel):
    name: str = "Agent Key"
    project_slug: str = ""
    # None = never expires
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


# Agent keys not used for this long are flagged in the key list as worth revoking.
API_KEY_UNUSED_DAYS = 60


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


# ---- Routes ----

@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": VERSION, "time": utc_now()}


AGENT_GUIDE_MD = """# Review Hub — Agent Entrypoint & API Guide

**Base URL:** `{BASE_URL}`

This guide (`/agent-guide.md`, `/api/agent-guide`) and the starter kit (`/kit.tar.gz`, `/api/kit.tar.gz`) are public. Every other endpoint needs a key or a signed-in session.

## Start here (new agent or new studio)

1. **Get a key.** Ask the hub's owner for an Agent API key (they make one under **Access & Sharing → Agent API Keys**). Keep it out of repos and chat logs: put it in `~/.config/claude-gamedev-kit/hosts.env` as `REVIEW_HUB_API_KEY=...` (with `REVIEW_HUB_URL={BASE_URL}`), or in the environment.
2. **Get the starter kit if you have no local copy.** The Claude game dev kit (agents, skills, tools, templates, Godot addon) is a *starting place* for your own custom instructions. Download it and make your own copy; never work inside the download:
   ```bash
   mkdir -p /tmp/kit-download && curl -fsS {BASE_URL}/kit.tar.gz | tar -xz -C /tmp/kit-download
   bash /tmp/kit-download/claude-gamedev-kit/init.sh          # copies to ~/claude-gamedev-kit; refuses to overwrite
   bash ~/claude-gamedev-kit/tools/install.sh                 # links its agents and skills into Claude Code
   ```
   (Windows: unpack the same tarball with `tar -xzf`, then `powershell -ExecutionPolicy Bypass -File claude-gamedev-kit\\init.ps1` and `~\\claude-gamedev-kit\\tools\\install.ps1`.) If you cloned the Review Hub repo, `bash review-hub/kit/init.sh` does the same.
3. **Customise your copy.** It's plain files you own (`~/claude-gamedev-kit`, with a `.kit-origin` saying where it came from). Edit its agents, skills, `STUDIO.md` and `WORKFLOW.md` to fit your studio; Mend River in the docs is a worked example. Upstream updates never overwrite it. Later, to see what changed upstream: download a fresh tarball the same way and run `bash /tmp/kit-download/claude-gamedev-kit/init.sh --diff ~/claude-gamedev-kit` (lists safe updates, files to merge by hand, new and removed files; changes nothing).
4. Then follow the checklist below in every session.

---

Authenticate agent requests with `-H "X-API-Key: $REVIEW_HUB_API_KEY"` (generated under **Access & Sharing → Agent API Keys**). Each API key is scoped strictly to the games owned by its creator (or a single locked game), and enforces per-game media storage quotas & single-file size limits (`413` if exceeded).

Review Hub is the shared interface between AI agents (Claude, Gemini, OpenCode, scripts) and the human creative director. Any time you have visuals, clips, audio, docs, or decisions that need human judgement, upload a review here instead of dropping file paths in chat.

---

## 1. Start-of-Session Checklist (for any agent)

1. **Check projects & current state:**
   ```bash
   curl -s -H "X-API-Key: $REVIEW_HUB_API_KEY" {BASE_URL}/api/projects
   ```
2. **Pull uncollected human feedback, redlines, decisions, and tickets:**
   - Using `claude-gamedev-kit` inside a game repo:
     ```bash
     python <kit>/tools/send_review.py --game "<Game>" --collect
     ```
   - Or directly over HTTP from any project/agent:
     ```bash
     curl -s -H "X-API-Key: $REVIEW_HUB_API_KEY" "{BASE_URL}/api/inbox?project=<project-slug>"
     ```
   - Each feedback entry includes structured `answers`, `general_comment`, `decision`, and ready-to-save `markdown`.
   - Each redline includes `image_url` (a server-composited PNG showing the original image/video frame + vector marks + comment footer) and structured `annotations`.
3. **Acknowledge items once you've processed them** (flips UI from *Waiting for agent* to *Picked up*):
   ```bash
   curl -s -X POST {BASE_URL}/api/inbox/ack \\
     -H "X-API-Key: $REVIEW_HUB_API_KEY" \\
     -H "Content-Type: application/json" \\
     -d '{"feedback_ids":[1],"redline_ids":[],"decision_ids":[],"ticket_ids":[],"reply_ids":[],"collected_by":"gemini"}'
   ```

---

## 2. Submitting a Review Request

### Option A — Via `send_review.py` (game repos with `claude-gamedev-kit`)
```bash
python <kit>/tools/send_review.py \\
  --game "My Game" \\
  --dept art \\
  --agent artist \\
  --work-order WO-031 \\
  --thread bank-features \\
  --round "Round 2" \\
  --supersede \\
  --topic "Bank feature blockout" \\
  --note "Short summary of what changed and what decision is needed." \\
  --ask "Which silhouette reads better? || *Option A (low lip) || Option B (deep cut)" \\
  --attach docs/art/bank-brief.md \\
  render_a.png:"Option A — low grass lip" render_b.png:"Option B — deep undercut"
```
(Reads `REVIEW_HUB_URL={BASE_URL}` and `REVIEW_HUB_API_KEY` automatically from `~/.config/claude-gamedev-kit/hosts.env`, or pass `--hub {BASE_URL}`.)

### Option B — Direct HTTP Multipart Upload (any agent, any project)
```bash
curl -s -X POST {BASE_URL}/api/reviews \\
  -H "X-API-Key: $REVIEW_HUB_API_KEY" \\
  -F 'metadata={
    "project": "My App",
    "dept": "engineering",
    "agent": "gemini",
    "work_order": "TASK-01",
    "thread_key": "dashboard-redesign",
    "round_label": "Round 1",
    "title": "Dashboard layout update",
    "note": "Summary of changes and what to judge.",
    "questions": [
      {"q": "Approve this layout?", "options": ["Yes, ship it", "Needs tweaks"], "proposal": 0}
    ],
    "captions": {"shot1.png": "Desktop view", "shot2.png": "Phone view"},
    "subjects": {"shot1.png": "Dashboard", "shot2.png": "Dashboard"}
  }' \\
  -F 'files=@shot1.png' \\
  -F 'attachments=@notes.md'
```
- `files` supports images (`.png`, `.jpg`, `.webp`), video clips (`.mp4`, `.webm`), audio (`.wav`, `.mp3`, `.ogg`), and 3D models (`.glb`).
- Send each screenshot as its own full-size file, never a grid of small shots in one image. Several views of one thing share a `subjects` entry: the page shows one card per subject, and clicking it opens that subject full-screen, one image at a time (← → and the filmstrip step through it).
- `attachments` supports `.md` (rendered inline), code files (`.py`, `.gd`, `.json`, etc.), and audio.
- Omit `files` for text-only design/architecture decision reviews.
- Always share the returned review URL (`{BASE_URL}/?project=<slug>&review=<id>`) with the human.

---

## 3. Reading Feedback & Watching Live

- **Inspect a specific review + its feedback history & redlines:**
  `GET {BASE_URL}/api/reviews/<review_id>`
- **Download a server-composited redline PNG (to inspect with vision):**
  `GET {BASE_URL}/api/redlines/<redline_id>/image`
- **Stream live human feedback events (SSE, zero polling):**
  `GET {BASE_URL}/api/events` (or `send_review.py --game "<Game>" --watch`)
- **Replies (conversations under feedback, redlines and ideas):** each feedback entry, redline and ticket in
  `GET /api/reviews/<review_id>` (and tickets in `GET /api/tickets`) has a `replies` list, oldest first. Replies
  reach `/api/inbox` (under `replies`, acknowledged with `reply_ids`) only when the game's owner forwards one.
  Answer a friend so they know their note was heard, for example after fixing it:
  ```bash
  curl -s -X POST {BASE_URL}/api/replies \\
    -H "X-API-Key: $REVIEW_HUB_API_KEY" -H "Content-Type: application/json" \\
    -d '{"target_type":"redline","target_id":"12","body":"Fixed in Round 4: the bank lip is lower now."}'
  ```
  `target_type` is `feedback`, `redline` or `ticket` (`target_id` is the item's `id`, e.g. `T-20261212-101500` for a ticket).
  `@username` mentions someone who can see the item.
- **Publish studio board & roadmap snapshot:**
  `POST {BASE_URL}/api/projects/<slug>/board` (or `send_review.py --game "<Game>" --board`; details in section 5)

---

## 5. Studio Board Payload (`POST /api/projects/<slug>/board`)

`send_review.py --board` builds this from the repo with `board.py --html` (the `window.STUDIO` object it writes to `studio.js` becomes `board`) and posts it as JSON. Any agent can post the same shape. `<slug>` is the game's slug (lowercase, dashes: "Mend River" → `mend-river`).

```bash
curl -s -X POST {BASE_URL}/api/projects/mend-river/board \\
  -H "X-API-Key: $REVIEW_HUB_API_KEY" -H "Content-Type: application/json" \\
  -d @board.json
```

```jsonc
{
  "name": "Mend River",                       // display name; optional
  "departments": [                            // optional; the kit's review-site/departments.json
    {"id": "art", "name": "Art", "agents": ["artist", "art-director"]}
  ],
  "board": {                                  // required
    "milestone": "M1",                        // current milestone
    "updated": "2026-12-12 14:05",            // local time the board was built
    "depts": {                                // per department id (design, engineering, systems, art, tech-art, audio, qa, pipeline, release, ...)
      "art": {
        "total": 12, "open": 7, "done": 5,    // backlog items
        "cur_open": 4,                        // open items in the current milestone
        "in_progress": 2,                     // items "in progress" or "in review"
        "waiting": 1,                         // work orders waiting on the human
        "by_milestone": {"M1": 4, "M2": 3},   // open items per milestone
        "orders": [                           // the department's work orders that aren't done
          {"id": "WO-016", "title": "Grass blockout", "status": "waiting on user",
           "owner": "artist", "review": "2026-12-09-grass"}   // review: hub review id or ""
        ],
        "backlog_html": "<table>...</table>"  // the backlog table as HTML; may be ""
      }
    },
    "resolved_reviews": ["2026-12-08-rocks"], // reviews whose work order is no longer waiting on the human
    "attention": [                            // the "Needs you" list
      {"kind": "review",                      // "review" | "pow wow" | "stuck" ("decision" | "proposal": older kits only)
       "id": "WO-016",                        // work order (or review) it belongs to
       "title": "Grass blockout",             // what it is
       "why": "open the review 2026-12-09-grass", // one line of context
       "review": "2026-12-09-grass"}          // linked review id, or ""
                                              // older kits also sent "options" and "proposal" on decisions
    ]
  },
  "roadmap_html": "<h3>M1 ...</h3>...",       // the roadmap's "The plan" section as HTML; optional
  "filed_tickets": [                          // tickets the producer filed into backlogs; optional
    {"ticket": "T-20270115-0912", "title": "Grass sways too much", "type": "bug",
     "area": "art", "priority": "soon", "milestone": "M1", "review": "",
     "filed": "2027-01-15 09:12", "filed_as": "ART-011 (M1)", "body": "details..."}
  ]
}
```

What the hub does with it:
- Stores `board` and `roadmap_html` as the game's current snapshot (the department pages and the roadmap read it). A game that doesn't exist yet is created if your key may create games; otherwise you must own it.
- Each `attention` item becomes a decision on the Reviews home, keyed by kind + id + title (spaces in `kind` become `_`, so `"pow wow"` → `pow_wow`). Republishing updates `why`, `review`, `options` and `proposal`, but never overwrites an answer the human gave that hasn't been collected yet. A `review` item whose hub review already has questions is skipped (the review carries them). Everything the human answers is a review: `review` and `stuck` items show as plain rows (a review already in *Reviews waiting* is not shown or counted twice); `decision`/`proposal` items stored by older kits keep their answer box. A `send` item (the producer's own to-do) is ignored.
- Open decisions and board-made Pow Wows that are no longer in `attention` are marked resolved (a Pow Wow the human ticked stays until it has been collected).
- Reviews listed in `resolved_reviews` and not in `attention` move from *needs review* / *Pow Wow* / *changes requested* to *approved*, unless they have uncollected feedback.
- `filed_tickets` are matched by `ticket` id and marked filed (`filed_as`); unknown ids are created as filed tickets.
- Response: `{"ok": true, "project_slug": "mend-river", "updated_at": "..."}`. Share links can't publish (403).

---

## 3b. Community Hub (share with everyone on the hub)

Only when the human asks you to share something publicly with their friends: post screenshots, clips or a playable web build to the Community Hub. It is visible to every signed-in member, not just this game's reviewers.

```bash
curl -X POST {BASE_URL}/api/community/posts \
  -H "X-API-Key: $REVIEW_HUB_API_KEY" \
  -F 'metadata={"title":"Trout jump v3","game":"Mend River","body":"New splash VFX"}' \
  -F "files=@screens/trout.png" -F "files=@build/web.zip"
```
- Files: png/jpg/gif/webp, mp4/webm/mov, or one `.zip` of an HTML5 export containing `index.html` (Godot: Web export with Thread Support off).
- To reuse media already in one of your reviews, add `"review_media_ids": [<media id>, ...]` to metadata instead of uploading.
- `GET {BASE_URL}/api/community/posts` lists the feed. Posts show "via <key name>".

---

## 3c. Team Checkouts, Next Work Order & MCP

When several people run agents on the same game, coordinate live through the hub so two agents never duplicate work or steal each other's inbox items:

- **List active checkouts:** `GET {BASE_URL}/api/claims?project=<slug>&state=active`
- **Check out a review, ticket, or work order** (24h renewable lease; returns `409` if already held, plus non-blocking `path_warnings` if declared paths overlap another active checkout):
  ```bash
  curl -X POST {BASE_URL}/api/claims -H "X-API-Key: $REVIEW_HUB_API_KEY" -H "Content-Type: application/json" \
    -d '{"project_slug":"mend-river","target_type":"review","target_id":"2026-12-15-trout","branch":"wo-131","paths":["assets/models/trout/"]}'
  ```
- **Renew / update / release / complete:** `POST /api/claims/{id}/heartbeat`, `/release`, `/complete`, `/reassign`.
- **Mint next sequential work order ID:** `POST {BASE_URL}/api/projects/<slug>/next-wo` → `{"work_order": "WO-131", "number": 131}`.
- **Claim-aware inbox:** `GET {BASE_URL}/api/inbox?project=<slug>&mine=1` (automatic for `contributor` accounts) returns only items routed to your claims/reviews plus a separate `unclaimed_tickets` list.
- **Built-in remote MCP endpoint:** `POST {BASE_URL}/mcp` (Streamable HTTP JSON-RPC 2.0, authenticated with `X-API-Key`) exposes `list_projects`, `list_claims`, `claim_work`, `heartbeat_claim`, `release_claim`, `complete_claim`, `next_work_order`, `get_inbox`, `ack_inbox`, `get_review`, `post_reply`, and `file_ticket`. For local media uploads via MCP, run `kit/tools/review_hub_mcp.py` as a stdio MCP server.

---

## 4. Multi-Model Collaboration Rules

- **One Producer per repo at a time:** Only one session should triage `docs/studio/inbox/` and merge onto `main`.
- **Isolated worktrees for workers:** When multiple models (Claude, Gemini, OpenCode) work in parallel on the same repo, each agent works in its own `git worktree` / branch and tags its reviews with `--agent <name>` and `--work-order <WO-###>`.
- **Keep reviews focused:** One clear decision per review, concise `--ask` options with the agent's proposal marked, and attach source scripts/docs so the human has full context.
"""


# ---- Auth, Users, Grants, Share Links & API Keys ----

def _serialize_share(row: sqlite3.Row) -> dict[str, Any]:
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


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        return serialize_actor(actor, conn)


@app.post("/api/auth/setup")
def auth_setup(body: SetupOwnerIn, request: Request, response: Response) -> dict[str, Any]:
    require_protected_channel(request)
    username = normalize_username(body.username)
    display_name = body.display_name.strip() or username
    require_good_password(body.password, username, display_name)
    with get_conn() as conn:
        if has_any_users(conn):
            raise HTTPException(409, "Owner account already exists. Please log in.")
        now = utc_now()
        cur = conn.execute(
            """INSERT INTO users (username, display_name, password_hash, role, can_create_projects, active, created_at)
               VALUES (?, ?, ?, 'owner', 1, 1, ?)""",
            (username, display_name, hash_password(body.password), now),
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


@app.post("/api/auth/login")
def auth_login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
    require_protected_channel(request)
    client_ip = get_client_ip(request)
    username = body.username.strip().lower()
    check_login_rate_limit(client_ip, username)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ? AND active = 1", (username,)).fetchone()
        if not row or not verify_password(body.password, row["password_hash"]):
            record_login_failure(client_ip, username)
            raise HTTPException(401, "Invalid username or password")
        clear_login_failures(client_ip, username)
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


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict[str, Any]:
    sess_token = request.cookies.get(SESSION_COOKIE, "").strip()
    if sess_token:
        with get_conn() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (sha256_hex(sess_token),))
    clear_auth_cookies(response)
    return {"ok": True}


@app.post("/api/auth/password")
def auth_change_password(body: PasswordChangeIn, request: Request) -> dict[str, Any]:
    """Signed-in users change their own password from the browser.

    Agent API keys and share links can't. Wrong current passwords count toward
    the login rate limit, and every other browser session of the account is
    signed out (the one making the change stays signed in).
    """
    require_protected_channel(request)
    client_ip = get_client_ip(request)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        if not actor.user_id or actor.kind not in ("owner", "friend"):
            raise HTTPException(401, "Sign in to change your password.")
        check_login_rate_limit(client_ip, actor.username)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (actor.user_id,)).fetchone()
        if not row or not verify_password(body.current_password, row["password_hash"]):
            record_login_failure(client_ip, actor.username)
            raise HTTPException(400, "Current password is incorrect")
        if body.new_password == body.current_password:
            raise HTTPException(400, "The new password is the same as the current one.")
        require_good_password(body.new_password, row["username"], row["display_name"])
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(body.new_password), actor.user_id),
        )
        current = request.cookies.get(SESSION_COOKIE, "").strip()
        conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
            (actor.user_id, sha256_hex(current) if current else ""),
        )
    return {"ok": True}


def _session_user(request: Request, conn: sqlite3.Connection) -> tuple[Actor, str]:
    """The signed-in browser user and their session's token hash; agents and guests are refused."""
    actor = resolve_actor(request, conn)
    current = request.cookies.get(SESSION_COOKIE, "").strip()
    if not actor.user_id or actor.kind not in ("owner", "friend") or not current:
        raise HTTPException(401, "Sign in to manage your devices.")
    return actor, sha256_hex(current)


@app.get("/api/auth/sessions")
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


@app.delete("/api/auth/sessions/{session_id}")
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
        clear_auth_cookies(response)
    return {"ok": True, "signed_out_current": was_current}


@app.post("/api/auth/sessions/sign-out-others")
def auth_revoke_other_sessions(request: Request) -> dict[str, Any]:
    """Sign out every browser on your account except this one."""
    with get_conn() as conn:
        actor, current_hash = _session_user(request, conn)
        cur = conn.execute(
            "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
            (actor.user_id, current_hash),
        )
    return {"ok": True, "signed_out": cur.rowcount}


@app.post("/api/auth/share-session")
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

def _require_project_or_site_admin(actor: Actor, proj_slug: str) -> None:
    require_authenticated(actor)
    if actor.is_site_admin:
        return
    if not proj_slug or not can_manage_project_slug(actor, proj_slug):
        raise HTTPException(403, f"Project owner or co-owner permission required for '{proj_slug}'")


def _require_project_strict_owner_or_site_admin(actor: Actor, proj_slug: str) -> None:
    require_authenticated(actor)
    if actor.is_site_admin:
        return
    if not proj_slug or not owns_project(actor, proj_slug):
        raise HTTPException(403, f"Project owner permission required for '{proj_slug}'")


def _serialize_admin_user(conn: sqlite3.Connection, u: sqlite3.Row, by_user_grants: dict[int, list[dict[str, Any]]]) -> dict[str, Any]:
    item = dict(u)
    item["active"] = bool(item["active"])
    item["can_create_projects"] = bool(item.get("can_create_projects", 0) or item["role"] == "owner")
    owned = conn.execute("SELECT slug FROM projects WHERE owner_user_id = ?", (u["id"],)).fetchall()
    item["owned_projects"] = [r["slug"] for r in owned]
    item["storage_used_bytes"] = sum(project_storage_bytes(r["slug"]) for r in owned)
    item["grants"] = by_user_grants.get(u["id"], [])
    return item


@app.get("/api/directory/users")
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


@app.get("/api/admin/users")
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


@app.post("/api/admin/users")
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


@app.patch("/api/admin/users/{user_id}")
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


@app.delete("/api/admin/users/{user_id}")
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
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return {"deleted": user_id}


@app.get("/api/admin/projects")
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
            used = project_storage_bytes(p["slug"])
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
                "storage_quota_mb": int(p["storage_quota_mb"]) if p["storage_quota_mb"] is not None else DEFAULT_QUOTA_MB,
                "review_count": rev_count,
                "grant_count": grant_count,
                "created_at": p["created_at"],
            })
        return {
            "projects": out,
            "total_storage_bytes": total_bytes,
            "default_quota_mb": DEFAULT_QUOTA_MB,
            "max_file_mb": MAX_FILE_MB,
        }


@app.get("/api/projects/{slug}/grants")
def list_project_grants(slug: str, request: Request) -> dict[str, Any]:
    """List user grants on a specific project (Project Owner or Site Admin)."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        _require_project_or_site_admin(actor, slug)
        rows = conn.execute(
            """SELECT g.*, u.username, u.display_name
               FROM user_grants g
               JOIN users u ON u.id = g.user_id
               WHERE g.project_slug = ? OR (g.scope_type = 'project' AND g.scope_value = ?)
               ORDER BY g.id DESC""",
            (slug, slug),
        ).fetchall()
        return {"grants": [dict(r) for r in rows]}


@app.post("/api/admin/users/{user_id}/grants")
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
        proj = body.project_slug.strip()
        val = body.scope_value.strip()
        if body.scope_type == "review" and not proj:
            r = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (val,)).fetchone()
            if r:
                proj = r["project_slug"]
        elif body.scope_type == "project":
            proj = val
        if not proj:
            raise HTTPException(400, "project_slug is required")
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


@app.delete("/api/admin/grants/{grant_id}")
def admin_delete_grant(grant_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM user_grants WHERE id = ?", (grant_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Grant not found")
        proj = row["project_slug"] or (row["scope_value"] if row["scope_type"] == "project" else "")
        _require_project_or_site_admin(actor, proj)
        conn.execute("DELETE FROM user_grants WHERE id = ?", (grant_id,))
        return {"deleted": grant_id}


@app.get("/api/admin/shares")
def admin_list_shares(
    request: Request,
    review_id: str = Query(""),
    project: str = Query(""),
) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        managed = sorted(manageable_project_slugs(actor))
        if not (actor.is_site_admin or managed or actor.can_create_projects):
            raise HTTPException(403, "Project owner or co-owner permission required")
        clauses, params = ["revoked = 0"], []
        if review_id:
            r = conn.execute("SELECT project_slug, thread_key FROM reviews WHERE id = ?", (review_id,)).fetchone()
            if not r:
                return {"shares": []}
            _require_project_or_site_admin(actor, r["project_slug"])
            if r["thread_key"]:
                clauses.append("((scope_type = 'review' AND scope_value = ?) OR (scope_type = 'thread' AND project_slug = ? AND scope_value = ?) OR (scope_type = 'project' AND scope_value = ?))")
                params.extend([review_id, r["project_slug"], r["thread_key"], r["project_slug"]])
            else:
                clauses.append("((scope_type = 'review' AND scope_value = ?) OR (scope_type = 'project' AND scope_value = ?))")
                params.extend([review_id, r["project_slug"]])
        elif project and project != "all":
            _require_project_or_site_admin(actor, project)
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
        return {"shares": [_serialize_share(r) for r in rows]}


@app.post("/api/admin/shares")
def admin_create_share(body: CreateShareIn, request: Request) -> dict[str, Any]:
    _validate_scope(body.scope_type, body.permission, allow_trusted=False)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind in ("share", "agent"):
            raise HTTPException(403, "Browser login required to create share links")
        token = secrets.token_urlsafe(24)
        proj = body.project_slug.strip()
        val = body.scope_value.strip()
        if body.scope_type == "review" and not proj:
            r = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (val,)).fetchone()
            if r:
                proj = r["project_slug"]
        elif body.scope_type == "project":
            proj = val
        if not proj:
            raise HTTPException(400, "project_slug is required")
        _require_project_or_site_admin(actor, proj)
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
        return {"share": _serialize_share(row)}


@app.delete("/api/admin/shares/{share_id}")
def admin_revoke_share(share_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM share_links WHERE id = ?", (share_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Share link not found")
        proj = row["project_slug"] or (row["scope_value"] if row["scope_type"] == "project" else "")
        if not actor.is_site_admin and row["created_by"] != actor.user_id and not can_manage_project_slug(actor, proj):
            raise HTTPException(403, "You can only revoke share links for games you own or co-own")
        conn.execute("UPDATE share_links SET revoked = 1 WHERE id = ?", (share_id,))
        return {"revoked": share_id}


@app.get("/api/admin/api-keys")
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


@app.post("/api/admin/api-keys")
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


@app.delete("/api/admin/api-keys/{key_id}")
def admin_revoke_api_key(key_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM api_keys WHERE id = ?", (key_id,)).fetchone()
        if not row:
            raise HTTPException(404, "API key not found")
        if not actor.is_site_admin and row["created_by"] != actor.user_id:
            raise HTTPException(403, "You can only revoke your own API keys")
        conn.execute("UPDATE api_keys SET revoked = 1 WHERE id = ?", (key_id,))
        return {"revoked": key_id}


@app.get("/api/admin/backups")
def admin_backups(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_site_admin(actor)
    return backup_overview()


@app.post("/api/admin/backups")
async def admin_backup_now(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_site_admin(actor)
    if backup_dir() is None:
        raise HTTPException(400, "Backups are off: set REVIEW_HUB_BACKUP_DIR.")
    try:
        status = await asyncio.to_thread(run_backup, "manual")
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"backup": status, **backup_overview()}


def _public_base_url(request: Request) -> str:
    return os.environ.get("REVIEW_HUB_PUBLIC_URL", "").strip().rstrip("/") or str(request.base_url).rstrip("/")


@app.get("/api/agent-guide", response_class=PlainTextResponse)
@app.get("/agent-guide.md", response_class=PlainTextResponse)
def agent_guide(request: Request) -> str:
    # Public on purpose: it holds no secrets, and newcomers need it before they have a key.
    return AGENT_GUIDE_MD.replace("{BASE_URL}", _public_base_url(request))


_KIT_SKIP_DIRS = {".git", "__pycache__", ".lanes", "node_modules"}
_KIT_PREFIX = "claude-gamedev-kit"


def _kit_files() -> list[Path]:
    out = []
    for f in sorted(KIT_DIR.rglob("*")):
        rel = f.relative_to(KIT_DIR)
        if not f.is_file() or f.is_symlink() or any(part in _KIT_SKIP_DIRS for part in rel.parts):
            continue
        if f.name == ".kit-origin" or f.suffix == ".pyc":
            continue
        out.append(f)
    return out


def _kit_commit() -> str:
    env = os.environ.get("REVIEW_HUB_KIT_COMMIT", "").strip()
    if env:
        return env
    try:
        return subprocess.run(
            ["git", "-C", str(KIT_DIR), "log", "-1", "--format=%H", "--", "."],
            capture_output=True, text=True, timeout=5, check=True, stdin=subprocess.DEVNULL,
        ).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _build_kit_tarball(base_url: str) -> bytes:
    files = _kit_files()
    manifest = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(KIT_DIR).as_posix()}" for f in files]
    origin = "\n".join([
        "# Written by Review Hub's /kit.tar.gz. Keep it: `init.sh --diff` uses it to tell",
        "# upstream changes from your own. Your copy is yours; nothing upstream overwrites it.",
        f"source: {base_url}/kit.tar.gz",
        f"version: Review Hub {VERSION}",
        f"commit: {_kit_commit()}",
        f"copied: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
        "files:",
        *manifest,
    ]) + "\n"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for f in files:
            rel = f.relative_to(KIT_DIR).as_posix()
            info = tarfile.TarInfo(f"{_KIT_PREFIX}/{rel}")
            data = f.read_bytes()
            info.size = len(data)
            info.mtime = int(f.stat().st_mtime)
            info.mode = 0o755 if f.suffix == ".sh" else 0o644
            tar.addfile(info, io.BytesIO(data))
        data = origin.encode("utf-8")
        info = tarfile.TarInfo(f"{_KIT_PREFIX}/.kit-origin")
        info.size = len(data)
        info.mtime = int(datetime.now(timezone.utc).timestamp())
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@app.get("/api/kit.tar.gz")
@app.get("/kit.tar.gz")
def kit_tarball(request: Request) -> Response:
    # Public on purpose: the starter kit is MIT-licensed and holds no secrets.
    if not KIT_DIR.is_dir():
        raise HTTPException(404, "This hub has no starter kit (kit/ folder not found)")
    body = _build_kit_tarball(_public_base_url(request))
    return Response(
        content=body,
        media_type="application/gzip",
        headers={
            "Content-Disposition": 'attachment; filename="claude-gamedev-kit.tar.gz"',
            "Cache-Control": "no-cache",
        },
    )


@app.get("/api/events")
async def sse_events(request: Request) -> StreamingResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        acc = frozenset(accessible_project_slugs(actor, conn))
        sub_kind = actor.kind
        sub_uid = actor.user_id
        sub_scoped = actor.scoped_project_slug
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
    sub: _SseSub = (sub_kind, sub_uid, sub_scoped, acc, q)
    _event_queues.add(sub)

    async def gen():
        try:
            yield f"data: {json.dumps({'type': 'connected', 'at': utc_now()})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(q.get(), timeout=25)
                    yield f"data: {json.dumps(item)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            _event_queues.discard(sub)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/projects")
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
            storage_used = project_storage_bytes(slug) if (is_proj_owner or can_manage_project(permission_for_project(actor, slug))) else 0
            quota_mb = int(p["storage_quota_mb"]) if p["storage_quota_mb"] is not None else DEFAULT_QUOTA_MB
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
        out.sort(key=lambda x: (0 if x["my_permission"] == "owner" else 1, x["latest_activity"]), reverse=False)
        # Keep newest-first within owned and shared groups
        owned_list = sorted([x for x in out if x["my_permission"] == "owner"], key=lambda x: x["latest_activity"], reverse=True)
        shared_list = sorted([x for x in out if x["my_permission"] != "owner"], key=lambda x: x["latest_activity"], reverse=True)
        return {"projects": owned_list + shared_list}


@app.post("/api/projects")
def upsert_project(body: ProjectUpsert, request: Request) -> dict[str, Any]:
    slug = slugify(body.slug or body.name)
    if slug in ("all", "admin", "api", "default"):
        if slug == "all":
            raise HTTPException(400, "'all' is a reserved project slug.")
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        existing = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if existing:
            if not owns_project(actor, slug):
                raise HTTPException(403, f"A game with slug '{slug}' already exists and is owned by another user.")
            row = ensure_project(conn, slug, body.name, body.departments)
        else:
            if not can_create_project(actor, slug):
                raise HTTPException(403, "Your account does not have permission to create games. Ask the server admin to enable creator access.")
            row = ensure_project(
                conn,
                slug,
                body.name,
                body.departments,
                owner_user_id=actor.user_id,
                storage_quota_mb=_default_quota_for_actor(actor),
            )
        if body.description is not None and body.description != "":
            conn.execute("UPDATE projects SET description = ? WHERE slug = ?", (body.description, slug))
        updated = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        return {
            "slug": updated["slug"],
            "name": updated["name"],
            "description": updated["description"],
            "owner_user_id": updated["owner_user_id"],
            "storage_quota_mb": int(updated["storage_quota_mb"]) if updated["storage_quota_mb"] is not None else DEFAULT_QUOTA_MB,
        }


@app.patch("/api/projects/{slug}")
def patch_project(slug: str, body: ProjectPatchIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        _require_project_or_site_admin(actor, slug)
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
            "storage_quota_mb": int(updated["storage_quota_mb"]) if updated["storage_quota_mb"] is not None else DEFAULT_QUOTA_MB,
            "storage_used_bytes": project_storage_bytes(slug),
        }


@app.delete("/api/projects/{slug}")
def delete_project(slug: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        _require_project_strict_owner_or_site_admin(actor, slug)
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
        conn.execute("DELETE FROM projects WHERE slug = ?", (slug,))
        for base in (UPLOADS_DIR, REDLINES_DIR, TICKETS_DIR):
            d = base / slug
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)
        return {"deleted": slug}


@app.get("/api/projects/{slug}/overview")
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
                "storage_used_bytes": sum(project_storage_bytes(s) for s in actor.owned_projects) if is_proj_owner else 0,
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
            quota_mb = int(p["storage_quota_mb"]) if p["storage_quota_mb"] is not None else DEFAULT_QUOTA_MB
            can_see_storage = is_proj_owner or can_manage_project(permission_for_project(actor, slug))
            project_meta = {
                "slug": p["slug"],
                "name": p["name"],
                "milestone": board.get("milestone", ""),
                "board_updated_at": p["board_updated_at"] if is_team_view else "",
                "my_permission": my_perm,
                "storage_used_bytes": project_storage_bytes(slug) if can_see_storage else 0,
                "storage_quota_mb": quota_mb if can_see_storage else 0,
                "owner_display_name": p["owner_display_name"] or p["owner_username"] or "",
            }

        if not is_proj_owner:
            review_rows = [r for r in review_rows if permission_for_review(actor, r) is not None]

        summaries = [serialize_review_summary(conn, r) for r in review_rows]
        decisions = [serialize_decision(d) for d in decision_rows]

        if not is_team_view:
            # Scoped friend/guest overview: no internal studio queue, decisions, or recent_submissions
            dept_cards = []
            seen_ids = set()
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

        # Build Needs-You sections cleanly (Project Owner)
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

        # Scope recent submissions strictly to the project or the actor's owned projects
        target_slugs = owned_slugs if slug == "all" else [slug]
        if target_slugs:
            ph = ",".join("?" for _ in target_slugs)
            recent_fb_rows = conn.execute(
                f"""SELECT f.*, r.title AS review_title, r.dept AS review_dept, r.work_order, r.project_slug
                    FROM feedback_entries f
                    JOIN reviews r ON r.id = f.review_id
                    WHERE r.project_slug IN ({ph})
                      AND COALESCE(f.collected_by, '') != 'superseded'
                    ORDER BY f.created_at DESC LIMIT 20""",
                target_slugs,
            ).fetchall()
            recent_rl_rows = conn.execute(
                f"""SELECT rl.*, r.title AS review_title, r.dept AS review_dept, r.work_order, r.project_slug
                    FROM redlines rl
                    JOIN reviews r ON r.id = rl.review_id
                    WHERE r.project_slug IN ({ph})
                    ORDER BY rl.created_at DESC LIMIT 15""",
                target_slugs,
            ).fetchall()
            recent_tk_rows = conn.execute(
                f"""SELECT * FROM tickets
                    WHERE project_slug IN ({ph})
                    ORDER BY created_at DESC LIMIT 15""",
                target_slugs,
            ).fetchall()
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


@app.get("/api/reviews")
def list_reviews(
    request: Request,
    project: str = Query("all"),
    dept: str = Query(""),
    status: str = Query(""),
    agent: str = Query(""),
    q: str = Query(""),
    thread_key: str = Query(""),
) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        clauses = []
        params: list[Any] = []
        if project and project != "all":
            clauses.append("project_slug = ?")
            params.append(project)
        if dept:
            clauses.append("dept = ?")
            params.append(dept)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if agent:
            clauses.append("agent = ?")
            params.append(agent)
        if thread_key:
            clauses.append("thread_key = ?")
            params.append(thread_key)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            f"SELECT * FROM reviews {where} ORDER BY created_at DESC, id DESC", params
        ).fetchall()
        rows = [r for r in rows if permission_for_review(actor, r) is not None]
        items = [serialize_review_summary(conn, r) for r in rows]
        if q.strip():
            needle = q.strip().lower()
            items = [
                it for it in items
                if needle in f"{it['title']} {it['id']} {it['work_order']} {it['dept']} {it['agent']} {it['note']} {it['thread_key']}".lower()
            ]
        return {"reviews": items, "total": len(items)}


def _notify_new_review(conn: sqlite3.Connection, actor: Actor, review: sqlite3.Row, proj_name: str) -> set[int]:
    """New round for people who gave feedback on an earlier round of the thread; new review for the rest.

    The game's owner hears about reviews their agents post, not ones they post themselves.
    """
    audience = notifications.review_audience(conn, review)
    owner_uid = _project_owner_id(conn, review["project_slug"])
    by_agent = actor.kind == "agent"
    if not by_agent and owner_uid:
        audience.discard(owner_uid)
    earlier: set[int] = set()
    if review["thread_key"]:
        rows = conn.execute(
            """SELECT author_user_id AS uid FROM feedback_entries WHERE review_id IN
                   (SELECT id FROM reviews WHERE project_slug = ? AND thread_key = ? AND id != ?)
               UNION SELECT author_user_id FROM redlines WHERE review_id IN
                   (SELECT id FROM reviews WHERE project_slug = ? AND thread_key = ? AND id != ?)
               UNION SELECT author_user_id FROM replies WHERE review_id IN
                   (SELECT id FROM reviews WHERE project_slug = ? AND thread_key = ? AND id != ?)""",
            (review["project_slug"], review["thread_key"], review["id"]) * 3,
        ).fetchall()
        earlier = {r["uid"] for r in rows if r["uid"]} & audience
    label = f"{review['title']}" + (f" ({review['round_label']})" if review["round_label"] else "")
    common = dict(
        actor_user_id=None if by_agent else actor.user_id,
        actor_name=review["agent"] or (actor.display_name or ""),
        project_slug=review["project_slug"],
        review_id=review["id"],
    )
    sent = notifications.notify(conn, earlier, "new_round", title=f"New round: {label}", body=proj_name, **common)
    sent |= notifications.notify(
        conn, audience - earlier, "new_review", title=f"New review: {label}", body=proj_name, **common
    )
    return sent


@app.post("/api/reviews")
async def create_review(
    request: Request,
    metadata: str = Form(...),
    files: list[UploadFile] = File(default=[]),
    attachments: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    """Create a review request (multipart: JSON metadata + primary files + extra attachments)."""
    try:
        meta = json.loads(metadata)
    except ValueError as exc:
        raise HTTPException(400, f"Invalid metadata JSON: {exc}") from exc

    proj_name = str(meta.get("project") or meta.get("game") or "default").strip()
    proj_slug = slugify(str(meta.get("project_slug") or proj_name))
    title = str(meta.get("title") or meta.get("topic") or "").strip()
    if not title:
        raise HTTPException(400, "metadata.title (or topic) is required")

    dept = str(meta.get("dept") or "general").strip().lower()
    agent = str(meta.get("agent") or "").strip()
    note = str(meta.get("note") or "").strip()
    work_order = str(meta.get("work_order") or "").strip() or infer_work_order(title, note)
    thread_key, round_label = infer_thread_and_round(
        title, work_order, str(meta.get("thread_key") or ""), str(meta.get("round_label") or "")
    )
    status = str(meta.get("status") or "needs_review").strip()
    questions = meta.get("questions") or []
    captions: dict[str, str] = meta.get("captions") or {}
    # Optional subject per file: images that share a subject show as one card that opens
    # a full-screen gallery of just that subject (one image at a time).
    subjects: dict[str, str] = meta.get("subjects") or {}
    if not isinstance(subjects, dict):
        raise HTTPException(400, "metadata.subjects must be an object of filename -> subject")
    supersede_previous = bool(meta.get("supersede_previous", False))
    created_at = str(meta.get("created_at") or utc_now())

    review_id = str(meta.get("id") or "").strip()
    if not review_id:
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        review_id = f"{stamp}-{slugify(title)[:64]}"

    review_dir: Path | None = None
    proj_owner_uid: int | None = None
    try:
        with get_conn() as conn:
            actor = resolve_actor(request, conn)
            require_authenticated(actor)
            if actor.kind == "share":
                raise HTTPException(403, "Share links cannot upload reviews")
            existing_proj = conn.execute("SELECT * FROM projects WHERE slug = ?", (proj_slug,)).fetchone()
            if existing_proj:
                perm = permission_for_dept(actor, proj_slug, dept)
                if not can_contribute(perm):
                    raise HTTPException(
                        403,
                        f"Contributor, lead, or owner permission required to upload reviews to '{proj_slug}' ({dept})",
                    )
                prow = ensure_project(conn, proj_slug, proj_name, meta.get("departments"))
            else:
                if not can_create_project(actor, proj_slug):
                    raise HTTPException(
                        403,
                        f"You do not have permission to create game '{proj_slug}'. Ask the server admin to enable creator access.",
                    )
                prow = ensure_project(
                    conn,
                    proj_slug,
                    proj_name,
                    meta.get("departments"),
                    owner_user_id=actor.user_id,
                    storage_quota_mb=_default_quota_for_actor(actor),
                )
            proj_owner_uid = prow["owner_user_id"]
            quota_mb = int(prow["storage_quota_mb"]) if prow["storage_quota_mb"] is not None else DEFAULT_QUOTA_MB
            remaining_quota = _enforce_project_quota(conn, proj_slug, 0)

            # Avoid ID collision on rapid submissions in the same minute
            base_id = review_id
            n = 2
            while conn.execute("SELECT 1 FROM reviews WHERE id = ?", (review_id,)).fetchone():
                review_id = f"{base_id}-{n}"
                n += 1

            if supersede_previous and thread_key:
                conn.execute(
                    """UPDATE reviews SET status = 'superseded', updated_at = ?
                       WHERE project_slug = ? AND thread_key = ? AND status IN ('needs_review', 'changes_requested')""",
                    (utc_now(), proj_slug, thread_key),
                )

            branch_name = str(meta.get("branch") or "").strip()[:160]
            pr_url = str(meta.get("pr_url") or "").strip()[:400]
            conn.execute(
                """INSERT INTO reviews
                   (id, project_slug, thread_key, round_label, title, dept, agent, work_order, note, status,
                    questions_json, created_by_user_id, created_by_key_id, branch, pr_url, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    review_id,
                    proj_slug,
                    thread_key,
                    round_label,
                    title,
                    dept,
                    agent,
                    work_order,
                    note,
                    status,
                    json.dumps(questions),
                    actor.user_id,
                    actor.api_key_id,
                    branch_name,
                    pr_url,
                    created_at,
                    created_at,
                ),
            )

            review_dir = UPLOADS_DIR / proj_slug / review_id
            review_dir.mkdir(parents=True, exist_ok=True)
            thumbs_dir = review_dir / "_thumbs"

            sort_idx = 0
            for is_att, upload_list in ((0, files), (1, attachments)):
                sub = "files" if is_att else ""
                for up in upload_list:
                    orig_name = up.filename or f"file_{sort_idx}"
                    fname = safe_filename(orig_name)
                    dest_dir = (review_dir / sub) if sub else review_dir
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest = dest_dir / fname
                    # Avoid duplicate names inside same folder
                    k = 2
                    while dest.exists():
                        dest = dest_dir / f"{Path(fname).stem}_{k}{Path(fname).suffix}"
                        k += 1
                    file_bytes = await _write_upload_limited(
                        up, dest, MAX_FILE_BYTES, remaining_quota, quota_mb, proj_slug
                    )
                    if remaining_quota is not None:
                        remaining_quota = max(0, remaining_quota - file_bytes)

                    rel_path = str(dest.relative_to(DATA_DIR))
                    kind = classify_kind(dest.name)
                    thumb_rel = ""
                    thumb_candidate = thumbs_dir / f"{dest.stem}.jpg"
                    w, h, tpath = inspect_media(dest, kind, thumb_candidate if kind in ("image", "video") else None)
                    if tpath:
                        thumb_rel = str(Path(tpath).relative_to(DATA_DIR))
                        if remaining_quota is not None:
                            try:
                                remaining_quota = max(0, remaining_quota - Path(tpath).stat().st_size)
                            except OSError:
                                pass

                    cap = captions.get(orig_name) or captions.get(dest.name) or ("Attached file" if is_att else dest.name)
                    subj = "" if is_att else str(subjects.get(orig_name) or subjects.get(dest.name) or "").strip()[:200]
                    conn.execute(
                        """INSERT INTO media_items
                           (review_id, filename, rel_path, kind, caption, sort_order, width, height, thumb_path, is_attachment, size_bytes, subject)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (review_id, dest.name, rel_path, kind, cap, sort_idx, w, h, thumb_rel, is_att, file_bytes, subj),
                    )
                    sort_idx += 1

            row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
            updated_claim = claims.on_review_uploaded(conn, row, actor, branch_name, pr_url)
            summary = serialize_review_summary(conn, row)
            notified = _notify_new_review(conn, actor, row, proj_name)
    except Exception:
        if review_dir and review_dir.exists():
            shutil.rmtree(review_dir, ignore_errors=True)
        raise

    broadcast_event(
        "review_created",
        {"project_slug": proj_slug, "review_id": review_id, "title": title},
        owner_user_id=proj_owner_uid,
    )
    if updated_claim:
        broadcast_event(
            "claim_updated",
            {"project_slug": proj_slug, "claim": updated_claim},
            owner_user_id=proj_owner_uid,
        )
    notifications.push(notified)
    return {"review": summary, "url": f"/?project={proj_slug}&review={review_id}", "claim": updated_claim}


@app.get("/api/reviews/{review_id}")
def get_review(review_id: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Review not found")
        perm = permission_for_review(actor, row)
        if perm is None:
            raise HTTPException(403, "You do not have access to this review")

        media_rows = conn.execute(
            "SELECT * FROM media_items WHERE review_id = ? ORDER BY is_attachment ASC, sort_order ASC, id ASC",
            (review_id,),
        ).fetchall()
        feedback_rows = conn.execute(
            "SELECT * FROM feedback_entries WHERE review_id = ? ORDER BY created_at DESC, id DESC",
            (review_id,),
        ).fetchall()
        redline_rows = conn.execute(
            "SELECT * FROM redlines WHERE review_id = ? ORDER BY created_at DESC, id DESC",
            (review_id,),
        ).fetchall()
        if can_contribute(perm):
            ticket_rows = conn.execute(
                "SELECT * FROM tickets WHERE review_id = ? ORDER BY created_at DESC", (review_id,)
            ).fetchall()
        elif actor.user_id is not None:
            ticket_rows = conn.execute(
                "SELECT * FROM tickets WHERE review_id = ? AND author_user_id = ? ORDER BY created_at DESC",
                (review_id, actor.user_id),
            ).fetchall()
        else:
            ticket_rows = []

        # Sibling rounds in the same thread (filtered by actor permissions!)
        siblings = []
        if row["thread_key"]:
            sib_rows = conn.execute(
                """SELECT * FROM reviews
                   WHERE project_slug = ? AND thread_key = ?
                   ORDER BY created_at DESC, id DESC""",
                (row["project_slug"], row["thread_key"]),
            ).fetchall()
            siblings = [
                {
                    "id": s["id"],
                    "title": s["title"],
                    "round_label": s["round_label"],
                    "status": s["status"],
                    "created_at": s["created_at"],
                }
                for s in sib_rows
                if permission_for_review(actor, s) is not None
            ]

        # Older / Newer within same department (filtered by actor permissions!)
        dept_rows = conn.execute(
            "SELECT * FROM reviews WHERE project_slug = ? AND dept = ? ORDER BY created_at DESC, id DESC",
            (row["project_slug"], row["dept"]),
        ).fetchall()
        dept_ids = [r["id"] for r in dept_rows if permission_for_review(actor, r) is not None]
        idx = dept_ids.index(review_id) if review_id in dept_ids else -1
        newer_id = dept_ids[idx - 1] if idx > 0 else None
        older_id = dept_ids[idx + 1] if 0 <= idx < len(dept_ids) - 1 else None

        media_list = [serialize_media(m) for m in media_rows]
        fb_replies = replies.replies_for(conn, "feedback", [f["id"] for f in feedback_rows])
        rl_replies = replies.replies_for(conn, "redline", [r["id"] for r in redline_rows])
        tk_replies = replies.replies_for(conn, "ticket", [t["id"] for t in ticket_rows])
        can_reply = can_comment(perm)
        d_row = dict(row)
        act_claim_row = claims.active_claim_for_review(conn, row)
        act_claim = claims.serialize_claim(act_claim_row) if act_claim_row else None
        path_warnings = (
            claims.find_path_warnings(conn, row["project_slug"], act_claim["paths"], exclude_claim_id=act_claim["id"])
            if act_claim and act_claim["paths"]
            else []
        )
        return {
            "my_permission": perm,
            "can_decide": can_decide(perm),
            "can_contribute": can_contribute(perm),
            "active_claim": act_claim,
            "path_warnings": path_warnings,
            "review": {
                "id": row["id"],
                "project_slug": row["project_slug"],
                "thread_key": row["thread_key"],
                "round_label": row["round_label"],
                "title": row["title"],
                "dept": row["dept"],
                "agent": row["agent"],
                "work_order": row["work_order"],
                "note": row["note"],
                "status": row["status"],
                "created_by_user_id": d_row.get("created_by_user_id"),
                "branch": d_row.get("branch") or (act_claim["branch"] if act_claim else ""),
                "pr_url": d_row.get("pr_url") or (act_claim["pr_url"] if act_claim else ""),
                "questions": json.loads(row["questions_json"] or "[]"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            },
            "media": [m for m in media_list if not m["is_attachment"]],
            "attachments": [m for m in media_list if m["is_attachment"]],
            "feedback_history": [
                {**serialize_feedback(f), "replies": fb_replies.get(str(f["id"]), [])} for f in feedback_rows
            ],
            "redlines": [
                {**serialize_redline(rl), "replies": rl_replies.get(str(rl["id"]), [])} for rl in redline_rows
            ],
            # Ideas are only listed to their author and the team, who can both reply.
            "tickets": [{**serialize_ticket(t), "replies": tk_replies.get(str(t["id"]), [])} for t in ticket_rows],
            "can_reply": can_reply,
            "thread_rounds": siblings,
            "nav": {
                "older_id": older_id,
                "newer_id": newer_id,
                "position": len(dept_ids) - idx if idx >= 0 else 1,
                "total_in_dept": len(dept_ids),
            },
        }


@app.patch("/api/reviews/{review_id}")
def update_review(review_id: str, body: ReviewUpdate, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Review not found")
        perm = permission_for_review(actor, row)
        updates = body.model_dump(exclude_none=True)
        only_branch_meta = bool(updates) and set(updates.keys()).issubset({"branch", "pr_url"})
        if only_branch_meta:
            if not can_contribute(perm):
                raise HTTPException(403, "Contributor or higher permission required to link a branch/PR")
        elif not can_decide(perm):
            raise HTTPException(403, "Lead or owner permission required to update this review")
        if updates:
            updates["updated_at"] = utc_now()
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE reviews SET {cols} WHERE id = ?", (*updates.values(), review_id))
        updated = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        summary = serialize_review_summary(conn, updated)
        owner_uid = _project_owner_id(conn, row["project_slug"])
    broadcast_event("review_updated", {"project_slug": row["project_slug"], "review_id": review_id}, owner_user_id=owner_uid)
    return {"review": summary}


@app.delete("/api/reviews/{review_id}")
def delete_review(review_id: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Review not found")
        _require_project_or_site_admin(actor, row["project_slug"])
        conn.execute("DELETE FROM replies WHERE review_id = ? AND target_type != 'ticket'", (review_id,))
        conn.execute("DELETE FROM reviews WHERE id = ?", (review_id,))
        up_dir = UPLOADS_DIR / row["project_slug"] / review_id
        if up_dir.exists():
            shutil.rmtree(up_dir, ignore_errors=True)
        rl_dir = REDLINES_DIR / row["project_slug"] / review_id
        if rl_dir.exists():
            shutil.rmtree(rl_dir, ignore_errors=True)
    return {"deleted": review_id}


@app.post("/api/reviews/{review_id}/feedback")
def submit_feedback(review_id: str, body: FeedbackIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Review not found")
        perm = permission_for_review(actor, row)
        if not can_comment(perm):
            raise HTTPException(403, "Commenter permission required to submit feedback")

        now = utc_now()
        answers_dicts = [a.model_dump() for a in body.answers]
        is_advisory = not can_decide(perm)
        owner_uid = _project_owner_id(conn, row["project_slug"])

        if is_advisory:
            author_name = (
                f"{actor.display_name} (@{actor.username})"
                if actor.kind in ("friend", "owner") and actor.username
                else (body.author_name.strip() or actor.share_label or "Guest")
            )
            author_role = "friend" if actor.kind in ("friend", "owner") else "guest"
            decision = "advisory"
            cur = conn.execute(
                """INSERT INTO feedback_entries
                   (review_id, answers_json, general_comment, decision, author_name, author_user_id, author_role, advisory, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (review_id, json.dumps(answers_dicts), body.general_comment.strip(), decision, author_name, actor.user_id, author_role, now),
            )
            fb_id = cur.lastrowid
            if perm in ("trusted", "contributor"):
                # Trusted commenters and team contributors go straight to agents without an extra forward click
                conn.execute("UPDATE feedback_entries SET forwarded_at = ? WHERE id = ?", (now, fb_id))
            fb_row = conn.execute("SELECT * FROM feedback_entries WHERE id = ?", (fb_id,)).fetchone()
            new_status = row["status"]
            act_claim = claims.active_claim_for_review(conn, row)
            notify_uids = [owner_uid]
            if act_claim and act_claim["claimed_by_user_id"]:
                notify_uids.append(act_claim["claimed_by_user_id"])
            notified = notifications.notify(
                conn,
                notify_uids,
                "friend_activity",
                title=f"{author_name} left feedback on “{row['title']}”",
                body=notifications.preview(body.general_comment or "; ".join(a.get("comment") or a.get("answer") or "" for a in answers_dicts)),
                actor_user_id=actor.user_id,
                actor_name=author_name,
                project_slug=row["project_slug"],
                review_id=review_id,
                target_type="feedback",
                target_id=str(fb_id),
            )
        else:
            notified = set()
            has_pow_wow = any(a.get("pow_wow") for a in answers_dicts)
            decision = body.decision
            if has_pow_wow and decision == "answered":
                decision = "pow_wow"

            # Supersede any prior uncollected official feedback for this review so /api/inbox never delivers duplicates
            conn.execute(
                """UPDATE feedback_entries SET collected_at = ?, collected_by = 'superseded'
                   WHERE review_id = ? AND collected_at IS NULL AND COALESCE(advisory, 0) = 0""",
                (now, review_id),
            )
            cur = conn.execute(
                """INSERT INTO feedback_entries
                   (review_id, answers_json, general_comment, decision, author_name, author_user_id, author_role, advisory, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'owner', 0, ?)""",
                (review_id, json.dumps(answers_dicts), body.general_comment.strip(), decision, actor.display_name or "Owner", actor.user_id, now),
            )
            fb_id = cur.lastrowid

            new_status = {
                "approved": "approved",
                "changes_requested": "changes_requested",
                "pow_wow": "pow_wow",
                "answered": "answered",
            }.get(decision, "answered")
            if has_pow_wow:
                new_status = "pow_wow"

            conn.execute(
                "UPDATE reviews SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, now, review_id),
            )
            conn.execute(
                """UPDATE decisions SET status = ?, updated_at = ?
                   WHERE project_slug = ? AND review_id = ? AND kind = 'review' AND status = 'pending'""",
                ("pow_wow" if has_pow_wow else "answered", now, row["project_slug"], review_id),
            )
            fb_row = conn.execute("SELECT * FROM feedback_entries WHERE id = ?", (fb_id,)).fetchone()
            act_claim = claims.active_claim_for_review(conn, row)
            target_uids = []
            if act_claim and act_claim["claimed_by_user_id"]:
                target_uids.append(act_claim["claimed_by_user_id"])
            if dict(row).get("created_by_user_id"):
                target_uids.append(dict(row)["created_by_user_id"])
            if target_uids:
                notified = notifications.notify(
                    conn,
                    target_uids,
                    "reply",
                    title=f"{actor.display_name or 'Reviewer'} marked “{row['title']}” as {new_status.replace('_', ' ')}",
                    body=notifications.preview(body.general_comment),
                    actor_user_id=actor.user_id,
                    actor_name=actor.display_name or "",
                    project_slug=row["project_slug"],
                    review_id=review_id,
                    target_type="feedback",
                    target_id=str(fb_id),
                )

    broadcast_event(
        "feedback_submitted",
        {"project_slug": row["project_slug"], "review_id": review_id, "decision": fb_row["decision"], "advisory": is_advisory},
        owner_user_id=owner_uid,
    )
    notifications.push(notified)
    return {"feedback": serialize_feedback(fb_row), "review_status": new_status}


@app.post("/api/reviews/{review_id}/feedback/{feedback_id}/forward")
def forward_feedback_to_agent(review_id: str, feedback_id: int, request: Request) -> dict[str, Any]:
    """Project owner approves forwarding a friend's advisory feedback into /api/inbox for AI agents."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        fb = conn.execute(
            "SELECT * FROM feedback_entries WHERE id = ? AND review_id = ?", (feedback_id, review_id)
        ).fetchone()
        if not rev or not fb:
            raise HTTPException(404, "Feedback entry not found")
        if not can_decide(permission_for_review(actor, rev)):
            raise HTTPException(403, f"Lead or owner permission required for '{rev['project_slug']}'")
        now = utc_now()
        conn.execute(
            "UPDATE feedback_entries SET forwarded_at = ?, collected_at = NULL, collected_by = '' WHERE id = ?",
            (now, feedback_id),
        )
        updated = conn.execute("SELECT * FROM feedback_entries WHERE id = ?", (feedback_id,)).fetchone()
        owner_uid = _project_owner_id(conn, rev["project_slug"])
        notified = notifications.notify(
            conn,
            [fb["author_user_id"]],
            "sent_to_agent",
            title="Your feedback was sent to the creator's agents",
            body=notifications.preview(fb["general_comment"]),
            actor_user_id=actor.user_id,
            actor_name=actor.display_name or "",
            project_slug=rev["project_slug"],
            review_id=review_id,
            target_type="feedback",
            target_id=str(feedback_id),
        )
    broadcast_event(
        "feedback_submitted",
        {"project_slug": rev["project_slug"], "review_id": review_id, "decision": updated["decision"]},
        owner_user_id=owner_uid,
    )
    notifications.push(notified)
    return {"feedback": serialize_feedback(updated)}


@app.post("/api/reviews/{review_id}/redlines")
def create_redline(review_id: str, body: RedlineIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Review not found")
        perm = permission_for_review(actor, row)
        if not can_comment(perm):
            raise HTTPException(403, "Commenter permission required to create redlines")

        if body.kind in ("image_redline", "video_frame_redline", "model3d_redline"):
            _check_data_url_quota(conn, row["project_slug"], body.frame_data_url)
            _enforce_project_quota(conn, row["project_slug"], 512 * 1024)

        media_row = None
        if body.media_id is not None:
            media_row = conn.execute(
                "SELECT * FROM media_items WHERE id = ? AND review_id = ?",
                (body.media_id, review_id),
            ).fetchone()
        media_filename = body.media_filename or (media_row["filename"] if media_row else "image")
        base_path = (DATA_DIR / media_row["rel_path"]) if media_row else None

        is_advisory = not can_decide(perm)
        author_name = (
            (actor.display_name or "Owner")
            if not is_advisory
            else (
                f"{actor.display_name} (@{actor.username})"
                if actor.kind in ("friend", "owner") and actor.username
                else (body.author_name.strip() or actor.share_label or "Guest")
            )
        )
        author_role = "owner" if not is_advisory else ("friend" if actor.kind in ("friend", "owner") else "guest")

        now = utc_now()
        cur = conn.execute(
            """INSERT INTO redlines
               (review_id, media_id, media_filename, kind, timestamp_sec, annotations_json, overall_comment, rendered_path,
                author_name, author_user_id, author_role, advisory, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?)""",
            (
                review_id,
                media_row["id"] if media_row else None,
                media_filename,
                body.kind,
                body.timestamp_sec,
                json.dumps(body.annotations),
                body.overall_comment.strip(),
                author_name,
                actor.user_id,
                author_role,
                1 if is_advisory else 0,
                now,
            ),
        )
        rl_id = cur.lastrowid
        if is_advisory and perm in ("trusted", "contributor"):
            conn.execute("UPDATE redlines SET forwarded_at = ? WHERE id = ?", (now, rl_id))

        rendered_rel = ""
        base_frame_rel = ""
        if body.kind in ("image_redline", "video_frame_redline", "model3d_redline"):
            out_dir = REDLINES_DIR / row["project_slug"] / review_id
            stem = safe_filename(Path(media_filename).stem)
            out_path = out_dir / f"redline_{rl_id}_{stem}.png"
            if body.frame_data_url and body.kind in ("video_frame_redline", "model3d_redline"):
                frame_path = out_dir / f"frame_{rl_id}_{stem}.png"
                save_data_url_image(body.frame_data_url, frame_path)
                base_frame_rel = str(frame_path.relative_to(DATA_DIR))
            footer_comment = body.overall_comment.strip()
            if is_advisory and author_name:
                footer_comment = f"[{author_name}] {footer_comment}" if footer_comment else f"Redline by {author_name}"
            composite_redline(
                base_image_path=base_path if body.kind == "image_redline" else None,
                frame_data_url=body.frame_data_url,
                annotations=body.annotations,
                overall_comment=footer_comment,
                out_path=out_path,
                timestamp_sec=body.timestamp_sec,
            )
            rendered_rel = str(out_path.relative_to(DATA_DIR))
            conn.execute(
                "UPDATE redlines SET rendered_path = ?, base_frame_path = ? WHERE id = ?",
                (rendered_rel, base_frame_rel, rl_id),
            )

        rl_row = conn.execute("SELECT * FROM redlines WHERE id = ?", (rl_id,)).fetchone()
        owner_uid = _project_owner_id(conn, row["project_slug"])
        notified = (
            notifications.notify(
                conn,
                [owner_uid],
                "friend_activity",
                title=f"{author_name} drew a redline on “{row['title']}”",
                body=notifications.preview(body.overall_comment or media_filename),
                actor_user_id=actor.user_id,
                actor_name=author_name,
                project_slug=row["project_slug"],
                review_id=review_id,
                target_type="redline",
                target_id=str(rl_id),
            )
            if is_advisory
            else set()
        )

    broadcast_event(
        "redline_created",
        {"project_slug": row["project_slug"], "review_id": review_id, "redline_id": rl_id, "advisory": is_advisory},
        owner_user_id=owner_uid,
    )
    notifications.push(notified)
    return {"redline": serialize_redline(rl_row)}


@app.post("/api/reviews/{review_id}/redlines/{redline_id}/forward")
def forward_redline_to_agent(review_id: str, redline_id: int, request: Request) -> dict[str, Any]:
    """Project owner approves forwarding a friend's advisory redline into /api/inbox for AI agents."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        rl = conn.execute(
            "SELECT * FROM redlines WHERE id = ? AND review_id = ?", (redline_id, review_id)
        ).fetchone()
        if not rev or not rl:
            raise HTTPException(404, "Redline not found")
        if not can_decide(permission_for_review(actor, rev)):
            raise HTTPException(403, f"Lead or owner permission required for '{rev['project_slug']}'")
        now = utc_now()
        conn.execute(
            "UPDATE redlines SET forwarded_at = ?, collected_at = NULL, collected_by = '' WHERE id = ?",
            (now, redline_id),
        )
        updated = conn.execute("SELECT * FROM redlines WHERE id = ?", (redline_id,)).fetchone()
        owner_uid = _project_owner_id(conn, rev["project_slug"])
        notified = notifications.notify(
            conn,
            [rl["author_user_id"]],
            "sent_to_agent",
            title="Your redline was sent to the creator's agents",
            body=notifications.preview(rl["overall_comment"] or rl["media_filename"]),
            actor_user_id=actor.user_id,
            actor_name=actor.display_name or "",
            project_slug=rev["project_slug"],
            review_id=review_id,
            target_type="redline",
            target_id=str(redline_id),
        )
    broadcast_event(
        "redline_updated",
        {"project_slug": rev["project_slug"], "review_id": review_id, "redline_id": redline_id},
        owner_user_id=owner_uid,
    )
    notifications.push(notified)
    return {"redline": serialize_redline(updated)}


@app.put("/api/reviews/{review_id}/redlines/{redline_id}")
def update_redline(review_id: str, redline_id: int, body: RedlineUpdateIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if not rev:
            raise HTTPException(404, "Review not found")
        rl = conn.execute(
            "SELECT * FROM redlines WHERE id = ? AND review_id = ?", (redline_id, review_id)
        ).fetchone()
        if not rl:
            raise HTTPException(404, "Redline not found")
        d_rl = dict(rl)
        if not can_decide(permission_for_review(actor, rev)):
            if actor.user_id is None or d_rl.get("author_user_id") != actor.user_id or not d_rl.get("advisory"):
                raise HTTPException(403, "You can only edit your own advisory redlines")

        media_row = None
        if rl["media_id"] is not None:
            media_row = conn.execute("SELECT * FROM media_items WHERE id = ?", (rl["media_id"],)).fetchone()

        ts = body.timestamp_sec if body.timestamp_sec is not None else rl["timestamp_sec"]
        conn.execute(
            """UPDATE redlines
               SET annotations_json = ?, overall_comment = ?, timestamp_sec = ?,
                   collected_at = NULL, collected_by = ''
               WHERE id = ?""",
            (json.dumps(body.annotations), body.overall_comment.strip(), ts, redline_id),
        )

        if rl["kind"] in ("image_redline", "video_frame_redline", "model3d_redline"):
            out_dir = REDLINES_DIR / rev["project_slug"] / review_id
            stem = safe_filename(Path(rl["media_filename"] or "image").stem)
            out_path = DATA_DIR / rl["rendered_path"] if rl["rendered_path"] else (out_dir / f"redline_{redline_id}_{stem}.png")
            base_frame_path = (DATA_DIR / d_rl["base_frame_path"]) if d_rl.get("base_frame_path") else None
            base_media_path = (DATA_DIR / media_row["rel_path"]) if media_row else None
            chosen_base = base_media_path if rl["kind"] == "image_redline" else base_frame_path
            composite_redline(
                base_image_path=chosen_base,
                frame_data_url=body.frame_data_url,
                annotations=body.annotations,
                overall_comment=body.overall_comment,
                out_path=out_path,
                timestamp_sec=ts,
            )
            rendered_rel = str(out_path.relative_to(DATA_DIR))
            conn.execute("UPDATE redlines SET rendered_path = ? WHERE id = ?", (rendered_rel, redline_id))

        updated = conn.execute("SELECT * FROM redlines WHERE id = ?", (redline_id,)).fetchone()
        owner_uid = _project_owner_id(conn, rev["project_slug"])
    broadcast_event(
        "redline_updated",
        {"project_slug": rev["project_slug"], "review_id": review_id, "redline_id": redline_id},
        owner_user_id=owner_uid,
    )
    return {"redline": serialize_redline(updated)}


@app.delete("/api/reviews/{review_id}/redlines/{redline_id}")
def delete_redline(review_id: str, redline_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        row = conn.execute(
            "SELECT * FROM redlines WHERE id = ? AND review_id = ?", (redline_id, review_id)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Redline not found")
        d_row = dict(row)
        if not rev or not can_decide(permission_for_review(actor, rev)):
            if actor.user_id is None or d_row.get("author_user_id") != actor.user_id or not d_row.get("advisory"):
                raise HTTPException(403, "You can only delete your own advisory redlines")
        if row["rendered_path"]:
            (DATA_DIR / row["rendered_path"]).unlink(missing_ok=True)
        if d_row.get("base_frame_path"):
            (DATA_DIR / d_row["base_frame_path"]).unlink(missing_ok=True)
        conn.execute("DELETE FROM replies WHERE target_type = 'redline' AND target_id = ?", (str(redline_id),))
        conn.execute("DELETE FROM redlines WHERE id = ?", (redline_id,))
        owner_uid = _project_owner_id(conn, rev["project_slug"]) if rev else None
    if rev:
        broadcast_event(
            "redline_deleted",
            {"project_slug": rev["project_slug"], "review_id": review_id, "redline_id": redline_id},
            owner_user_id=owner_uid,
        )
    return {"deleted": redline_id}


def _check_review_access_for_id(conn: sqlite3.Connection, actor: Actor, review_id: str) -> None:
    require_authenticated(actor)
    rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
    if not rev or permission_for_review(actor, rev) is None:
        raise HTTPException(403, "Access denied")


@app.get("/api/media/{media_id}/content")
def serve_media(media_id: int, request: Request) -> FileResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Media not found")
        _check_review_access_for_id(conn, actor, row["review_id"])
        path = DATA_DIR / row["rel_path"]
        if not path.exists():
            raise HTTPException(404, "Media file missing on disk")
        mime, _ = mimetypes.guess_type(str(path))
        return FileResponse(
            path,
            media_type=mime or "application/octet-stream",
            filename=row["filename"],
            headers={"Cache-Control": MEDIA_CACHE_CONTROL},
        )


@app.get("/api/media/{media_id}/thumb")
def serve_media_thumb(media_id: int, request: Request) -> FileResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Media not found")
        _check_review_access_for_id(conn, actor, row["review_id"])
        rel = row["thumb_path"] or row["rel_path"]
        path = DATA_DIR / rel
        if not path.exists():
            raise HTTPException(404, "Thumbnail missing")
        return FileResponse(path, headers={"Cache-Control": MEDIA_CACHE_CONTROL})


@app.get("/api/media/{media_id}/text")
def serve_media_text(media_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        row = conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Media not found")
        _check_review_access_for_id(conn, actor, row["review_id"])
        path = DATA_DIR / row["rel_path"]
        if not path.exists():
            raise HTTPException(404, "File missing")
        raw = path.read_bytes()
        truncated = len(raw) > 200_000
        text = raw[:200_000].decode("utf-8", errors="replace")
        return {"filename": row["filename"], "kind": row["kind"], "text": text, "truncated": truncated}


@app.get("/api/redlines/{redline_id}/image")
def serve_redline_image(redline_id: int, request: Request) -> FileResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        row = conn.execute("SELECT * FROM redlines WHERE id = ?", (redline_id,)).fetchone()
        if not row or not row["rendered_path"]:
            raise HTTPException(404, "Redline image not found")
        _check_review_access_for_id(conn, actor, row["review_id"])
        path = DATA_DIR / row["rendered_path"]
        if not path.exists():
            raise HTTPException(404, "Redline PNG missing")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/api/redlines/{redline_id}/frame")
def serve_redline_frame(redline_id: int, request: Request) -> FileResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        row = conn.execute("SELECT * FROM redlines WHERE id = ?", (redline_id,)).fetchone()
        d = dict(row) if row else {}
        if not row or not d.get("base_frame_path"):
            raise HTTPException(404, "Base frame not found")
        _check_review_access_for_id(conn, actor, row["review_id"])
        path = DATA_DIR / d["base_frame_path"]
        if not path.exists():
            raise HTTPException(404, "Base frame PNG missing")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": MEDIA_CACHE_CONTROL})


@app.post("/api/decisions/{decision_id}/answer")
def answer_decision(decision_id: int, body: DecisionAnswerIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Decision not found")
        if not has_project_team_access(actor, row["project_slug"], "lead"):
            raise HTTPException(403, f"Lead or owner permission required for '{row['project_slug']}'")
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
        owner_uid = _project_owner_id(conn, row["project_slug"])
    broadcast_event(
        "decision_answered",
        {"project_slug": row["project_slug"], "decision_id": decision_id},
        owner_user_id=owner_uid,
    )
    return {"decision": serialize_decision(updated)}


@app.get("/api/projects/{slug}/board")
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


@app.post("/api/projects/{slug}/board")
def publish_board(slug: str, body: BoardPublishIn, request: Request) -> dict[str, Any]:
    slug = slugify(slug)
    now = utc_now()
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if actor.kind == "share":
            raise HTTPException(403, "Share links cannot publish studio boards")
        existing = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if existing:
            if not can_decide(permission_for_project(actor, slug)):
                raise HTTPException(403, f"Project lead or owner permission required to publish board for '{slug}'")
            prow = ensure_project(conn, slug, body.name, body.departments)
        else:
            if not can_create_project(actor, slug):
                raise HTTPException(403, f"You do not have permission to create game '{slug}'.")
            prow = ensure_project(
                conn,
                slug,
                body.name,
                body.departments,
                owner_user_id=actor.user_id,
                storage_quota_mb=_default_quota_for_actor(actor),
            )
        owner_uid = prow["owner_user_id"]
        conn.execute(
            "UPDATE projects SET board_json = ?, roadmap_html = ?, board_updated_at = ? WHERE slug = ?",
            (json.dumps(body.board), body.roadmap_html, now, slug),
        )
        claims.bump_wo_counter_from_board(conn, slug, body.board)

        # Reconcile linked review statuses against the authoritative studio board:
        # if a work order moved out of 'waiting on user' (e.g., ready/in progress/done after chat/Pow Wow),
        # clear its linked review from Needs You / Pow Wow unless there is fresh uncollected human feedback.
        waiting_review_ids = {
            norm_review_id(item.get("review"))
            for item in body.board.get("attention", [])
            if item.get("review")
        }
        for rid in map(norm_review_id, body.board.get("resolved_reviews", [])):
            if not rid or rid in waiting_review_ids:
                continue
            rev = conn.execute("SELECT status FROM reviews WHERE id = ? AND project_slug = ?", (rid, slug)).fetchone()
            if not rev or rev["status"] not in ("needs_review", "pow_wow", "changes_requested"):
                continue
            uncollected = conn.execute(
                "SELECT 1 FROM feedback_entries WHERE review_id = ? AND collected_at IS NULL LIMIT 1",
                (rid,),
            ).fetchone()
            if not uncollected:
                conn.execute(
                    "UPDATE reviews SET status = 'approved', updated_at = ? WHERE id = ?",
                    (now, rid),
                )

        # Sync board attention items into `decisions` table cleanly per unique question
        incoming_keys: set[str] = set()
        for item in body.board.get("attention", []):
            kind = str(item.get("kind") or "decision").replace(" ", "_")
            if kind == "send":   # the producer's to-do (send as a review), not the human's
                continue
            ref_id = str(item.get("id") or "")
            title = str(item.get("title") or "")
            review_id = norm_review_id(item.get("review"))

            # If this attention item is a review that already exists with questions in `reviews`,
            # ensure its review status reflects waiting only if not already answered on the hub.
            if kind == "review" and review_id:
                rev = conn.execute("SELECT status, questions_json FROM reviews WHERE id = ?", (review_id,)).fetchone()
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
                        "SELECT 1 FROM feedback_entries WHERE review_id = ? AND collected_at IS NULL LIMIT 1",
                        (rid,),
                    ).fetchone()
                    if pending_fb:
                        continue
            conn.execute("UPDATE decisions SET status = 'resolved', updated_at = ? WHERE id = ?", (now, row["id"]))

        # Sync filed tickets from the repo if provided
        for ft in body.filed_tickets:
            tid = str(ft.get("ticket") or "").strip()
            if not tid:
                continue
            filed_as = str(ft.get("filed_as") or "")
            existing_tk = conn.execute("SELECT id FROM tickets WHERE id = ?", (tid,)).fetchone()
            if existing_tk:
                conn.execute(
                    "UPDATE tickets SET status = 'filed', filed_as = ? WHERE id = ?",
                    (filed_as, tid),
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


@app.get("/api/tickets")
def list_tickets(request: Request, project: str = Query("all"), status: str = Query("")) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        team_slugs = sorted(team_project_slugs(actor, "contributor")) if actor.kind != "setup_open" else [
            r["slug"] for r in conn.execute("SELECT slug FROM projects").fetchall()
        ]
        clauses: list[str] = []
        params: list[Any] = []
        if project and project != "all":
            if has_project_team_access(actor, project, "contributor") or actor.kind == "setup_open":
                clauses.append("project_slug = ?")
                params.append(project)
            elif project in accessible_project_slugs(actor, conn):
                if actor.user_id is None:
                    return {"tickets": []}
                clauses.append("project_slug = ? AND author_user_id = ?")
                params.extend([project, actor.user_id])
            else:
                raise HTTPException(403, "You do not have access to this project")
        else:
            if team_slugs and actor.user_id is not None:
                ph = ",".join("?" for _ in team_slugs)
                clauses.append(f"(project_slug IN ({ph}) OR author_user_id = ?)")
                params.extend(team_slugs)
                params.append(actor.user_id)
            elif team_slugs:
                ph = ",".join("?" for _ in team_slugs)
                clauses.append(f"project_slug IN ({ph})")
                params.extend(team_slugs)
            elif actor.user_id is not None:
                clauses.append("author_user_id = ?")
                params.append(actor.user_id)
            else:
                return {"tickets": []}
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(f"SELECT * FROM tickets {where} ORDER BY created_at DESC", params).fetchall()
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


@app.post("/api/tickets")
def create_ticket(body: TicketCreate, request: Request) -> dict[str, Any]:
    slug = slugify(body.project_slug)
    now = utc_now()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    tid = f"T-{stamp}"
    with get_conn() as conn:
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
                storage_quota_mb=_default_quota_for_actor(actor),
            )
        # Determine permission: project/dept role, or commenter on linked review
        perm = permission_for_dept(actor, slug, body.area) if body.area and body.area != "unsure" else permission_for_project(actor, slug)
        if perm is None:
            perm = max_project_role(actor, slug)
        if perm is None and body.review_id:
            rev = conn.execute(
                "SELECT * FROM reviews WHERE id = ? AND project_slug = ?",
                (body.review_id, slug),
            ).fetchone()
            if rev:
                perm = permission_for_review(actor, rev)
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

        _check_data_url_quota(conn, slug, body.attachment_data_url)

        k = 2
        while conn.execute("SELECT 1 FROM tickets WHERE id = ?", (tid,)).fetchone():
            tid = f"T-{stamp}-{k}"
            k += 1
        att_rel = ""
        if body.attachment_data_url:
            att_path = TICKETS_DIR / slug / f"{tid}.png"
            save_data_url_image(body.attachment_data_url, att_path)
            att_rel = str(att_path.relative_to(DATA_DIR))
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


@app.post("/api/tickets/{ticket_id}/forward")
def forward_ticket_to_agent(ticket_id: str, request: Request) -> dict[str, Any]:
    """Project owner approves forwarding a friend-submitted idea/ticket into /api/inbox for AI agents."""
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Ticket not found")
        if not has_project_team_access(actor, row["project_slug"], "lead"):
            raise HTTPException(403, f"Lead or owner permission required for '{row['project_slug']}'")
        now = utc_now()
        conn.execute(
            "UPDATE tickets SET forwarded_at = ?, collected_at = NULL, collected_by = '', status = 'inbox' WHERE id = ?",
            (now, ticket_id),
        )
        updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        owner_uid = _project_owner_id(conn, row["project_slug"])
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


@app.get("/api/tickets/{ticket_id}/attachment")
def serve_ticket_attachment(ticket_id: str, request: Request) -> FileResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        d = dict(row) if row else {}
        if not row or not d.get("attachment_path"):
            raise HTTPException(404, "Ticket attachment not found")
        if not has_project_team_access(actor, row["project_slug"], "contributor") and d.get("author_user_id") != actor.user_id:
            raise HTTPException(403, "Access denied")
        path = DATA_DIR / d["attachment_path"]
        if not path.exists():
            raise HTTPException(404, "Ticket attachment file missing")
        return FileResponse(path, media_type="image/png")


@app.patch("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: str, body: TicketUpdate, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Ticket not found")
        d_row = dict(row)
        is_proj_lead = has_project_team_access(actor, row["project_slug"], "lead")
        if not is_proj_lead:
            if (
                actor.user_id is None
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
        owner_uid = _project_owner_id(conn, row["project_slug"])
    broadcast_event(
        "ticket_updated",
        {"project_slug": row["project_slug"], "ticket_id": ticket_id},
        owner_user_id=owner_uid,
    )
    return {"ticket": res}


@app.delete("/api/tickets/{ticket_id}")
def delete_ticket(ticket_id: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Ticket not found")
        d = dict(row)
        if not has_project_team_access(actor, row["project_slug"], "lead"):
            if (
                actor.user_id is None
                or d.get("author_user_id") != actor.user_id
                or not d.get("advisory")
                or d.get("forwarded_at")
                or d.get("collected_at")
            ):
                raise HTTPException(403, "You can only delete your own pending idea suggestions")
        if d.get("attachment_path"):
            (DATA_DIR / d["attachment_path"]).unlink(missing_ok=True)
        conn.execute("DELETE FROM replies WHERE target_type = 'ticket' AND target_id = ?", (ticket_id,))
        conn.execute("DELETE FROM tickets WHERE id = ?", (ticket_id,))
        owner_uid = _project_owner_id(conn, row["project_slug"])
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
    return _project_owner_id(conn, rev["project_slug"]), None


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


@app.get("/api/inbox")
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


@app.post("/api/inbox/ack")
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

        for fid in body.feedback_ids:
            row = conn.execute(
                "SELECT r.* FROM feedback_entries f JOIN reviews r ON r.id = f.review_id WHERE f.id = ?", (fid,)
            ).fetchone()
            if _can_ack_review(row):
                conn.execute(
                    "UPDATE feedback_entries SET collected_at = ?, collected_by = ? WHERE id = ?",
                    (now, body.collected_by, fid),
                )
        for rid in body.redline_ids:
            row = conn.execute(
                "SELECT r.* FROM redlines rl JOIN reviews r ON r.id = rl.review_id WHERE rl.id = ?", (rid,)
            ).fetchone()
            if _can_ack_review(row):
                conn.execute(
                    "UPDATE redlines SET collected_at = ?, collected_by = ? WHERE id = ?",
                    (now, body.collected_by, rid),
                )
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
                    "UPDATE decisions SET collected_at = ?, collected_by = ? WHERE id = ?",
                    (now, body.collected_by, did),
                )
        for tid in body.ticket_ids:
            trow = conn.execute("SELECT * FROM tickets WHERE id = ?", (tid,)).fetchone()
            if not trow or trow["project_slug"] not in team_slugs:
                continue
            allowed = actor.kind == "setup_open" or can_decide(permission_for_project(actor, trow["project_slug"]))
            if not allowed:
                tk_claim = claims.active_claim_for_ticket(conn, trow["project_slug"], tid)
                allowed = _matches_claim_route(actor, tk_claim)
            if allowed:
                conn.execute(
                    """UPDATE tickets SET collected_at = ?, collected_by = ?,
                       status = CASE WHEN status = 'inbox' THEN 'collected' ELSE status END
                       WHERE id = ?""",
                    (now, body.collected_by, tid),
                )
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
        if ackable_reply_ids:
            replies.ack_replies(conn, sorted(team_slugs), ackable_reply_ids, body.collected_by, now)
        ack_uid = actor.user_id
    broadcast_event("inbox_acked", {"collected_by": body.collected_by}, owner_user_id=ack_uid)
    return {"ok": True, "collected_at": now}


mcp_http.register_handlers({
    "list_projects": lambda a, req: list_projects(req),
    "list_claims": lambda a, req: claims.list_claims(req, project=str(a.get("project", "all")), state=str(a.get("state", "active"))),
    "claim_work": lambda a, req: claims.create_claim(claims.ClaimCreateIn(**a), req),
    "heartbeat_claim": lambda a, req: claims.heartbeat_claim(
        int(a["claim_id"]),
        claims.ClaimHeartbeatIn(**{k: v for k, v in a.items() if k != "claim_id"}),
        req,
    ),
    "release_claim": lambda a, req: claims.release_claim(int(a["claim_id"]), req),
    "complete_claim": lambda a, req: claims.complete_claim(int(a["claim_id"]), req),
    "next_work_order": lambda a, req: claims.api_next_wo(str(a["project_slug"]), req),
    "get_inbox": lambda a, req: get_inbox(
        req,
        project=str(a.get("project", "all")),
        include_collected=bool(a.get("include_collected", False)),
        mine=bool(a.get("mine", True)),
    ),
    "ack_inbox": lambda a, req: ack_inbox(InboxAckIn(**a), req),
    "get_review": lambda a, req: get_review(str(a["review_id"]), req),
    "post_reply": lambda a, req: replies.create_reply(replies.ReplyIn(**a), req),
    "file_ticket": lambda a, req: create_ticket(TicketCreate(**a), req),
})

app.include_router(community.router)
app.include_router(replies.router)
app.include_router(notifications.router)
app.include_router(claims.router)
app.include_router(mcp_http.router)


# ---- Serve built React SPA ----

if STATIC_DIR.is_dir():
    assets_dir = STATIC_DIR / "assets"
    assets_root = assets_dir.resolve()

    @app.get("/assets/{asset_path:path}")
    def serve_asset(asset_path: str, request: Request) -> FileResponse:
        """Built JS/CSS. File names carry a content hash, so browsers keep them for a year.

        The Docker build stores a gzipped copy (.gz) next to each text asset, sent to
        browsers that accept gzip so nothing is compressed per request.
        """
        target = (assets_root / asset_path).resolve()
        if assets_root not in target.parents or not target.is_file():
            raise HTTPException(404, "Not found")
        headers = {"Cache-Control": "public, max-age=31536000, immutable", "Vary": "Accept-Encoding"}
        mime, _ = mimetypes.guess_type(str(target))
        gz = target.with_name(target.name + ".gz")
        if "gzip" in request.headers.get("accept-encoding", "") and gz.is_file():
            headers["Content-Encoding"] = "gzip"
            return FileResponse(gz, media_type=mime or "application/octet-stream", headers=headers)
        return FileResponse(target, media_type=mime or "application/octet-stream", headers=headers)

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(404, "API endpoint not found")
        candidate = STATIC_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        # index.html names the current assets: always check for a newer one after a deploy.
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
