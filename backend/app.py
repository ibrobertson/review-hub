"""Review Hub — FastAPI + SQLite backend for multi-agent creative & engineering reviews."""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from auth import (
    Actor,
    SESSION_COOKIE,
    accessible_project_slugs,
    check_login_rate_limit,
    clear_auth_cookies,
    clear_login_failures,
    create_api_key,
    create_session,
    has_any_users,
    hash_password,
    normalize_username,
    permission_for_review,
    record_login_failure,
    require_authenticated,
    require_owner,
    require_privileged,
    resolve_actor,
    serialize_actor,
    set_session_cookie,
    set_share_cookie,
    sha256_hex,
    verify_password,
)
from db import (
    DATA_DIR,
    DEFAULT_DEPARTMENTS,
    REDLINES_DIR,
    TICKETS_DIR,
    UPLOADS_DIR,
    ensure_project,
    get_conn,
    init_db,
    utc_now,
)
from media_utils import classify_kind, composite_redline, inspect_media, save_data_url_image

VERSION = os.environ.get("REVIEW_HUB_VERSION", "1.0.0")
STATIC_DIR = Path(os.environ.get("REVIEW_HUB_STATIC", Path(__file__).resolve().parent.parent / "frontend" / "dist"))

app = FastAPI(title="Review Hub", version=VERSION)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Lightweight SSE broadcast subscribers: (is_privileged, queue)
_event_queues: set[tuple[bool, asyncio.Queue[dict[str, Any]]]] = set()


def broadcast_event(event_type: str, payload: dict[str, Any]) -> None:
    msg = {"type": event_type, "at": utc_now(), **payload}
    # Non-privileged subscribers only get a blind refresh signal (zero cross-project leakage)
    blind = {"type": "refresh", "at": msg["at"]}
    for is_priv, q in list(_event_queues):
        try:
            q.put_nowait(msg if is_priv else blind)
        except asyncio.QueueFull:
            pass


@app.on_event("startup")
def on_startup() -> None:
    init_db()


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
    permission: str = "commenter"  # 'viewer' | 'commenter'


class CreateUserIn(BaseModel):
    username: str
    display_name: str = ""
    password: str
    grants: list[GrantIn] = Field(default_factory=list)


class UpdateUserIn(BaseModel):
    display_name: str | None = None
    active: bool | None = None
    password: str | None = None


class CreateShareIn(BaseModel):
    label: str = ""
    scope_type: str  # 'project' | 'thread' | 'review'
    project_slug: str = ""
    scope_value: str
    permission: str = "commenter"  # 'viewer' | 'commenter'
    expires_in_days: int | None = None


class CreateApiKeyIn(BaseModel):
    name: str = "Agent Key"


# ---- Routes ----

@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": VERSION, "time": utc_now()}


AGENT_GUIDE_MD = """# Review Hub — Agent Entrypoint & API Guide

**Base URL:** `{BASE_URL}`

Authenticate agent requests with `-H "X-API-Key: $REVIEW_HUB_API_KEY"` (created in Admin → Agent API Keys).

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
     -d '{"feedback_ids":[1],"redline_ids":[],"decision_ids":[],"ticket_ids":[],"collected_by":"gemini"}'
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
    "captions": {"shot1.png": "Desktop view"}
  }' \\
  -F 'files=@shot1.png' \\
  -F 'attachments=@notes.md'
```
- `files` supports images (`.png`, `.jpg`, `.webp`), video clips (`.mp4`, `.webm`), audio (`.wav`, `.mp3`, `.ogg`), and 3D models (`.glb`).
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
- **Publish studio board & roadmap snapshot:**
  `POST {BASE_URL}/api/projects/<slug>/board` (or `send_review.py --game "<Game>" --board`)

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


def _validate_scope(scope_type: str, permission: str) -> None:
    if scope_type not in ("project", "thread", "review"):
        raise HTTPException(400, "scope_type must be 'project', 'thread', or 'review'")
    if permission not in ("viewer", "commenter"):
        raise HTTPException(400, "permission must be 'viewer' or 'commenter'")


@app.get("/api/auth/me")
def auth_me(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        return serialize_actor(actor, conn)


@app.post("/api/auth/setup")
def auth_setup(body: SetupOwnerIn, request: Request, response: Response) -> dict[str, Any]:
    username = normalize_username(body.username)
    if len(body.password) < 6:
        raise HTTPException(400, "Password must be at least 6 characters.")
    display_name = body.display_name.strip() or username
    with get_conn() as conn:
        if has_any_users(conn):
            raise HTTPException(409, "Owner account already exists. Please log in.")
        now = utc_now()
        cur = conn.execute(
            """INSERT INTO users (username, display_name, password_hash, role, active, created_at)
               VALUES (?, ?, ?, 'owner', 1, ?)""",
            (username, display_name, hash_password(body.password), now),
        )
        uid = cur.lastrowid
        sess = create_session(conn, uid)
        raw_key, key_row = create_api_key(conn, "Default Agent Key", created_by=uid)
        set_session_cookie(response, request, sess)
        actor = Actor(kind="owner", user_id=uid, username=username, display_name=display_name)
        return {
            "actor": serialize_actor(actor, conn),
            "api_key": raw_key,
            "api_key_meta": {
                "id": key_row["id"],
                "name": key_row["name"],
                "key_prefix": key_row["key_prefix"],
                "created_at": key_row["created_at"],
            },
        }


@app.post("/api/auth/login")
def auth_login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
    client_ip = request.client.host if request.client else "unknown"
    check_login_rate_limit(client_ip)
    username = body.username.strip().lower()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ? AND active = 1", (username,)).fetchone()
        if not row or not verify_password(body.password, row["password_hash"]):
            record_login_failure(client_ip)
            raise HTTPException(401, "Invalid username or password")
        clear_login_failures(client_ip)
        sess = create_session(conn, row["id"])
        set_session_cookie(response, request, sess)
        # Re-resolve actor cleanly with grants
        from auth import _load_user_grants
        grants = [] if row["role"] == "owner" else _load_user_grants(conn, row["id"])
        actor = Actor(
            kind="owner" if row["role"] == "owner" else "friend",
            user_id=row["id"],
            username=row["username"],
            display_name=row["display_name"],
            grants=grants,
        )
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
    if len(body.new_password) < 6:
        raise HTTPException(400, "New password must be at least 6 characters.")
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        if not actor.user_id:
            raise HTTPException(401, "Login required")
        row = conn.execute("SELECT * FROM users WHERE id = ?", (actor.user_id,)).fetchone()
        if not row or not verify_password(body.current_password, row["password_hash"]):
            raise HTTPException(400, "Current password is incorrect")
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(body.new_password), actor.user_id))
    return {"ok": True}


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


# ---- Admin: Users, Grants, Share Links & Agent API Keys (Owner Only) ----

@app.get("/api/admin/users")
def admin_list_users(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        users = conn.execute("SELECT id, username, display_name, role, active, created_at FROM users ORDER BY id ASC").fetchall()
        grants = conn.execute("SELECT * FROM user_grants ORDER BY id DESC").fetchall()
        by_user: dict[int, list[dict[str, Any]]] = {}
        for g in grants:
            by_user.setdefault(g["user_id"], []).append(dict(g))
        out = []
        for u in users:
            item = dict(u)
            item["active"] = bool(item["active"])
            item["grants"] = by_user.get(u["id"], [])
            out.append(item)
        return {"users": out}


@app.post("/api/admin/users")
def admin_create_user(body: CreateUserIn, request: Request) -> dict[str, Any]:
    username = normalize_username(body.username)
    if len(body.password) < 6:
        raise HTTPException(400, "Password must be at least 6 characters.")
    display_name = body.display_name.strip() or username
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            raise HTTPException(409, f"Username '{username}' already exists")
        now = utc_now()
        cur = conn.execute(
            """INSERT INTO users (username, display_name, password_hash, role, active, created_at)
               VALUES (?, ?, ?, 'friend', 1, ?)""",
            (username, display_name, hash_password(body.password), now),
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
            "SELECT id, username, display_name, role, active, created_at FROM users WHERE id = ?", (uid,)
        ).fetchone()
        grants = [dict(r) for r in conn.execute("SELECT * FROM user_grants WHERE user_id = ?", (uid,)).fetchall()]
        res = dict(user_row)
        res["active"] = bool(res["active"])
        res["grants"] = grants
        return {"user": res}


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(user_id: int, body: UpdateUserIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(404, "User not found")
        if body.active is False and user_id == actor.user_id:
            raise HTTPException(400, "You cannot deactivate your own owner account.")
        if body.display_name is not None:
            conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (body.display_name.strip() or row["username"], user_id))
        if body.active is not None:
            conn.execute("UPDATE users SET active = ? WHERE id = ?", (1 if body.active else 0, user_id))
            if not body.active:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        if body.password is not None:
            if len(body.password) < 6:
                raise HTTPException(400, "Password must be at least 6 characters.")
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(body.password), user_id))
        updated = conn.execute(
            "SELECT id, username, display_name, role, active, created_at FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        res = dict(updated)
        res["active"] = bool(res["active"])
        res["grants"] = [dict(r) for r in conn.execute("SELECT * FROM user_grants WHERE user_id = ?", (user_id,)).fetchall()]
        return {"user": res}


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        if user_id == actor.user_id:
            raise HTTPException(400, "You cannot delete your own owner account.")
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(404, "User not found")
        if row["role"] == "owner":
            raise HTTPException(400, "Cannot delete an owner account.")
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return {"deleted": user_id}


@app.post("/api/admin/users/{user_id}/grants")
def admin_add_grant(user_id: int, body: GrantIn, request: Request) -> dict[str, Any]:
    _validate_scope(body.scope_type, body.permission)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        if not conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
            raise HTTPException(404, "User not found")
        proj = body.project_slug.strip()
        val = body.scope_value.strip()
        if body.scope_type == "review" and not proj:
            r = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (val,)).fetchone()
            if r:
                proj = r["project_slug"]
        elif body.scope_type == "project":
            proj = val
        conn.execute(
            """INSERT OR REPLACE INTO user_grants (user_id, scope_type, project_slug, scope_value, permission, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (user_id, body.scope_type, proj, val, body.permission, utc_now()),
        )
        grant = conn.execute(
            """SELECT * FROM user_grants
               WHERE user_id = ? AND scope_type = ? AND project_slug = ? AND scope_value = ?""",
            (user_id, body.scope_type, proj, val),
        ).fetchone()
        return {"grant": dict(grant)}


@app.delete("/api/admin/grants/{grant_id}")
def admin_delete_grant(grant_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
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
        require_owner(actor)
        clauses, params = ["revoked = 0"], []
        if review_id:
            r = conn.execute("SELECT project_slug, thread_key FROM reviews WHERE id = ?", (review_id,)).fetchone()
            if r and r["thread_key"]:
                clauses.append("((scope_type = 'review' AND scope_value = ?) OR (scope_type = 'thread' AND project_slug = ? AND scope_value = ?) OR (scope_type = 'project' AND scope_value = ?))")
                params.extend([review_id, r["project_slug"], r["thread_key"], r["project_slug"]])
            elif r:
                clauses.append("((scope_type = 'review' AND scope_value = ?) OR (scope_type = 'project' AND scope_value = ?))")
                params.extend([review_id, r["project_slug"]])
            else:
                clauses.append("(scope_type = 'review' AND scope_value = ?)")
                params.append(review_id)
        elif project and project != "all":
            clauses.append("(project_slug = ? OR (scope_type = 'project' AND scope_value = ?))")
            params.extend([project, project])
        rows = conn.execute(
            f"SELECT * FROM share_links WHERE {' AND '.join(clauses)} ORDER BY created_at DESC",
            params,
        ).fetchall()
        return {"shares": [_serialize_share(r) for r in rows]}


@app.post("/api/admin/shares")
def admin_create_share(body: CreateShareIn, request: Request) -> dict[str, Any]:
    _validate_scope(body.scope_type, body.permission)
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        token = secrets.token_urlsafe(24)
        proj = body.project_slug.strip()
        val = body.scope_value.strip()
        if body.scope_type == "review" and not proj:
            r = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (val,)).fetchone()
            if r:
                proj = r["project_slug"]
        elif body.scope_type == "project":
            proj = val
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
        require_owner(actor)
        conn.execute("UPDATE share_links SET revoked = 1 WHERE id = ?", (share_id,))
        return {"revoked": share_id}


@app.get("/api/admin/api-keys")
def admin_list_api_keys(request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        rows = conn.execute(
            "SELECT id, name, key_prefix, last_used_at, revoked, created_at FROM api_keys ORDER BY created_at DESC"
        ).fetchall()
        return {
            "api_keys": [
                {**dict(r), "revoked": bool(r["revoked"])}
                for r in rows
            ]
        }


@app.post("/api/admin/api-keys")
def admin_create_api_key(body: CreateApiKeyIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        raw, row = create_api_key(conn, body.name, created_by=actor.user_id)
        return {
            "key": raw,
            "api_key": {
                "id": row["id"],
                "name": row["name"],
                "key_prefix": row["key_prefix"],
                "last_used_at": row["last_used_at"],
                "revoked": bool(row["revoked"]),
                "created_at": row["created_at"],
            },
        }


@app.delete("/api/admin/api-keys/{key_id}")
def admin_revoke_api_key(key_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_owner(actor)
        conn.execute("UPDATE api_keys SET revoked = 1 WHERE id = ?", (key_id,))
        return {"revoked": key_id}


@app.get("/api/agent-guide", response_class=PlainTextResponse)
@app.get("/agent-guide.md", response_class=PlainTextResponse)
def agent_guide(request: Request) -> str:
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
    base_url = os.environ.get("REVIEW_HUB_PUBLIC_URL", "").strip().rstrip("/") or str(request.base_url).rstrip("/")
    return AGENT_GUIDE_MD.replace("{BASE_URL}", base_url)


@app.get("/api/events")
async def sse_events(request: Request) -> StreamingResponse:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        is_priv = actor.is_privileged
    q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
    sub = (is_priv, q)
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
        rows = conn.execute("SELECT * FROM projects ORDER BY created_at DESC").fetchall()
        out = []
        for p in rows:
            slug = p["slug"]
            if not actor.is_privileged and slug not in allowed_slugs:
                continue
            if actor.is_privileged:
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
                needs_reviews = 0
                pow_reviews = 0
                pending_decisions = 0
                latest = max((r["created_at"] for r in vis), default=p["created_at"])
            board = json.loads(p["board_json"] or "{}") if actor.is_privileged else {}
            out.append({
                "slug": slug,
                "name": p["name"],
                "description": p["description"],
                "departments": json.loads(p["departments_json"] or "[]"),
                "milestone": board.get("milestone", ""),
                "board_updated_at": p["board_updated_at"] if actor.is_privileged else "",
                "review_count": total_reviews,
                "needs_review_count": needs_reviews,
                "pow_wow_count": pow_reviews,
                "pending_decisions_count": pending_decisions,
                "needs_you_count": needs_reviews + pow_reviews + pending_decisions,
                "latest_activity": latest,
            })
        out.sort(key=lambda x: x["latest_activity"], reverse=True)
        return {"projects": out}


@app.post("/api/projects")
def upsert_project(body: ProjectUpsert, request: Request) -> dict[str, Any]:
    slug = slugify(body.slug)
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        row = ensure_project(conn, slug, body.name, body.departments)
        if body.description:
            conn.execute("UPDATE projects SET description = ? WHERE slug = ?", (body.description, slug))
        return {"slug": row["slug"], "name": body.name or row["name"]}


@app.get("/api/projects/{slug}/overview")
def project_overview(slug: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        if slug == "all":
            review_rows = conn.execute("SELECT * FROM reviews ORDER BY created_at DESC").fetchall()
            decision_rows = conn.execute("SELECT * FROM decisions ORDER BY created_at DESC").fetchall() if actor.is_privileged else []
            depts = DEFAULT_DEPARTMENTS
            board: dict[str, Any] = {}
            project_meta = {"slug": "all", "name": "All Projects", "milestone": "", "board_updated_at": ""}
        else:
            p = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
            if not p:
                raise HTTPException(404, f"Project '{slug}' not found")
            if not actor.is_privileged and slug not in accessible_project_slugs(actor, conn):
                raise HTTPException(403, "You do not have access to this project")
            review_rows = conn.execute(
                "SELECT * FROM reviews WHERE project_slug = ? ORDER BY created_at DESC", (slug,)
            ).fetchall()
            decision_rows = (
                conn.execute("SELECT * FROM decisions WHERE project_slug = ? ORDER BY created_at DESC", (slug,)).fetchall()
                if actor.is_privileged
                else []
            )
            depts = json.loads(p["departments_json"] or "[]")
            board = (
                reconcile_board_with_live_hub(conn, slug, json.loads(p["board_json"] or "{}"))
                if actor.is_privileged
                else {}
            )
            project_meta = {
                "slug": p["slug"],
                "name": p["name"],
                "milestone": board.get("milestone", ""),
                "board_updated_at": p["board_updated_at"] if actor.is_privileged else "",
            }

        if not actor.is_privileged:
            review_rows = [r for r in review_rows if permission_for_review(actor, r) is not None]

        summaries = [serialize_review_summary(conn, r) for r in review_rows]
        decisions = [serialize_decision(d) for d in decision_rows]

        if not actor.is_privileged:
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

        # Build Needs-You sections cleanly (Owner / Agent)
        reviews_waiting = [r for r in summaries if r["status"] == "needs_review"]
        pow_wow_reviews = [r for r in summaries if r["status"] == "pow_wow"]
        pow_wow_decisions = [d for d in decisions if d["status"] == "pow_wow" or (d["kind"] == "pow_wow" and d["status"] == "pending")]
        quick_decisions = [
            d for d in decisions
            if d["status"] == "pending" and d["kind"] != "pow_wow"
        ]

        # Recently submitted feedback, decisions, redlines, and tickets
        recent_fb_rows = conn.execute(
            """SELECT f.*, r.title AS review_title, r.dept AS review_dept, r.work_order, r.project_slug
               FROM feedback_entries f
               JOIN reviews r ON r.id = f.review_id
               WHERE (? = 'all' OR r.project_slug = ?)
                 AND COALESCE(f.collected_by, '') != 'superseded'
               ORDER BY f.created_at DESC LIMIT 20""",
            (slug, slug),
        ).fetchall()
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
        recent_rl_rows = conn.execute(
            """SELECT rl.*, r.title AS review_title, r.dept AS review_dept, r.work_order, r.project_slug
               FROM redlines rl
               JOIN reviews r ON r.id = rl.review_id
               WHERE (? = 'all' OR r.project_slug = ?)
               ORDER BY rl.created_at DESC LIMIT 15""",
            (slug, slug),
        ).fetchall()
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
        recent_tk_rows = conn.execute(
            """SELECT * FROM tickets
               WHERE (? = 'all' OR project_slug = ?)
               ORDER BY created_at DESC LIMIT 10""",
            (slug, slug),
        ).fetchall()
        for tk in recent_tk_rows:
            recent_submissions.append({
                "kind": "ticket",
                "id": tk["id"],
                "review_id": tk["review_id"],
                "project_slug": tk["project_slug"],
                "title": f"Ticket: {tk['title']}",
                "dept": tk["area"],
                "work_order": tk["filed_as"],
                "decision": tk["status"],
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
        if not actor.is_privileged:
            rows = [r for r in rows if permission_for_review(actor, r) is not None]
        items = [serialize_review_summary(conn, r) for r in rows]
        if q.strip():
            needle = q.strip().lower()
            items = [
                it for it in items
                if needle in f"{it['title']} {it['id']} {it['work_order']} {it['dept']} {it['agent']} {it['note']} {it['thread_key']}".lower()
            ]
        return {"reviews": items, "total": len(items)}


@app.post("/api/reviews")
async def create_review(
    request: Request,
    metadata: str = Form(...),
    files: list[UploadFile] = File(default=[]),
    attachments: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    """Create a review request (multipart: JSON metadata + primary files + extra attachments)."""
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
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
    supersede_previous = bool(meta.get("supersede_previous", False))
    created_at = str(meta.get("created_at") or utc_now())

    review_id = str(meta.get("id") or "").strip()
    if not review_id:
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        review_id = f"{stamp}-{slugify(title)[:64]}"

    with get_conn() as conn:
        ensure_project(conn, proj_slug, proj_name, meta.get("departments"))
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

        conn.execute(
            """INSERT INTO reviews
               (id, project_slug, thread_key, round_label, title, dept, agent, work_order, note, status, questions_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
                data = await up.read()
                dest.write_bytes(data)

                rel_path = str(dest.relative_to(DATA_DIR))
                kind = classify_kind(dest.name)
                thumb_rel = ""
                thumb_candidate = thumbs_dir / f"{dest.stem}.jpg"
                w, h, tpath = inspect_media(dest, kind, thumb_candidate if kind in ("image", "video") else None)
                if tpath:
                    thumb_rel = str(Path(tpath).relative_to(DATA_DIR))

                cap = captions.get(orig_name) or captions.get(dest.name) or ("Attached file" if is_att else dest.name)
                conn.execute(
                    """INSERT INTO media_items
                       (review_id, filename, rel_path, kind, caption, sort_order, width, height, thumb_path, is_attachment)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (review_id, dest.name, rel_path, kind, cap, sort_idx, w, h, thumb_rel, is_att),
                )
                sort_idx += 1

        row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        summary = serialize_review_summary(conn, row)

    broadcast_event("review_created", {"project_slug": proj_slug, "review_id": review_id, "title": title})
    return {"review": summary, "url": f"/?project={proj_slug}&review={review_id}"}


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
        ticket_rows = (
            conn.execute("SELECT * FROM tickets WHERE review_id = ? ORDER BY created_at DESC", (review_id,)).fetchall()
            if actor.is_privileged
            else []
        )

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
        return {
            "my_permission": perm,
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
                "questions": json.loads(row["questions_json"] or "[]"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            },
            "media": [m for m in media_list if not m["is_attachment"]],
            "attachments": [m for m in media_list if m["is_attachment"]],
            "feedback_history": [serialize_feedback(f) for f in feedback_rows],
            "redlines": [serialize_redline(rl) for rl in redline_rows],
            "tickets": [serialize_ticket(t) for t in ticket_rows],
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
        require_privileged(resolve_actor(request, conn))
        row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Review not found")
        updates = body.model_dump(exclude_none=True)
        if updates:
            updates["updated_at"] = utc_now()
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE reviews SET {cols} WHERE id = ?", (*updates.values(), review_id))
        updated = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        summary = serialize_review_summary(conn, updated)
    broadcast_event("review_updated", {"project_slug": row["project_slug"], "review_id": review_id})
    return {"review": summary}


@app.delete("/api/reviews/{review_id}")
def delete_review(review_id: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        row = conn.execute("SELECT * FROM reviews WHERE id = ?", (review_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Review not found")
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
        if perm not in ("owner", "commenter"):
            raise HTTPException(403, "Commenter permission required to submit feedback")

        now = utc_now()
        answers_dicts = [a.model_dump() for a in body.answers]
        is_advisory = not actor.is_privileged

        if is_advisory:
            author_name = (
                actor.display_name
                if actor.kind == "friend"
                else (body.author_name.strip() or actor.share_label or "Guest")
            )
            author_role = "friend" if actor.kind == "friend" else "guest"
            decision = "advisory"
            cur = conn.execute(
                """INSERT INTO feedback_entries
                   (review_id, answers_json, general_comment, decision, author_name, author_user_id, author_role, advisory, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                (review_id, json.dumps(answers_dicts), body.general_comment.strip(), decision, author_name, actor.user_id, author_role, now),
            )
            fb_id = cur.lastrowid
            fb_row = conn.execute("SELECT * FROM feedback_entries WHERE id = ?", (fb_id,)).fetchone()
            new_status = row["status"]
        else:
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

    broadcast_event(
        "feedback_submitted",
        {"project_slug": row["project_slug"], "review_id": review_id, "decision": fb_row["decision"], "advisory": is_advisory},
    )
    return {"feedback": serialize_feedback(fb_row), "review_status": new_status}


@app.post("/api/reviews/{review_id}/feedback/{feedback_id}/forward")
def forward_feedback_to_agent(review_id: str, feedback_id: int, request: Request) -> dict[str, Any]:
    """Owner approves forwarding a friend's advisory feedback into /api/inbox for AI agents."""
    with get_conn() as conn:
        require_owner(resolve_actor(request, conn))
        rev = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (review_id,)).fetchone()
        fb = conn.execute(
            "SELECT * FROM feedback_entries WHERE id = ? AND review_id = ?", (feedback_id, review_id)
        ).fetchone()
        if not rev or not fb:
            raise HTTPException(404, "Feedback entry not found")
        now = utc_now()
        conn.execute(
            "UPDATE feedback_entries SET forwarded_at = ?, collected_at = NULL, collected_by = '' WHERE id = ?",
            (now, feedback_id),
        )
        updated = conn.execute("SELECT * FROM feedback_entries WHERE id = ?", (feedback_id,)).fetchone()
    broadcast_event("feedback_submitted", {"project_slug": rev["project_slug"], "review_id": review_id, "decision": updated["decision"]})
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
        if perm not in ("owner", "commenter"):
            raise HTTPException(403, "Commenter permission required to create redlines")

        media_row = None
        if body.media_id is not None:
            media_row = conn.execute(
                "SELECT * FROM media_items WHERE id = ? AND review_id = ?",
                (body.media_id, review_id),
            ).fetchone()
        media_filename = body.media_filename or (media_row["filename"] if media_row else "image")
        base_path = (DATA_DIR / media_row["rel_path"]) if media_row else None

        is_advisory = not actor.is_privileged
        author_name = (
            (actor.display_name or "Owner")
            if actor.is_privileged
            else (actor.display_name if actor.kind == "friend" else (body.author_name.strip() or actor.share_label or "Guest"))
        )
        author_role = "owner" if actor.is_privileged else ("friend" if actor.kind == "friend" else "guest")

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

    broadcast_event(
        "redline_created",
        {"project_slug": row["project_slug"], "review_id": review_id, "redline_id": rl_id, "advisory": is_advisory},
    )
    return {"redline": serialize_redline(rl_row)}


@app.post("/api/reviews/{review_id}/redlines/{redline_id}/forward")
def forward_redline_to_agent(review_id: str, redline_id: int, request: Request) -> dict[str, Any]:
    """Owner approves forwarding a friend's advisory redline into /api/inbox for AI agents."""
    with get_conn() as conn:
        require_owner(resolve_actor(request, conn))
        rev = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (review_id,)).fetchone()
        rl = conn.execute(
            "SELECT * FROM redlines WHERE id = ? AND review_id = ?", (redline_id, review_id)
        ).fetchone()
        if not rev or not rl:
            raise HTTPException(404, "Redline not found")
        now = utc_now()
        conn.execute(
            "UPDATE redlines SET forwarded_at = ?, collected_at = NULL, collected_by = '' WHERE id = ?",
            (now, redline_id),
        )
        updated = conn.execute("SELECT * FROM redlines WHERE id = ?", (redline_id,)).fetchone()
    broadcast_event("redline_updated", {"project_slug": rev["project_slug"], "review_id": review_id, "redline_id": redline_id})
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
        if not actor.is_privileged:
            if actor.kind != "friend" or d_rl.get("author_user_id") != actor.user_id or not d_rl.get("advisory"):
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
    broadcast_event("redline_updated", {"project_slug": rev["project_slug"], "review_id": review_id, "redline_id": redline_id})
    return {"redline": serialize_redline(updated)}


@app.delete("/api/reviews/{review_id}/redlines/{redline_id}")
def delete_redline(review_id: str, redline_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_authenticated(actor)
        rev = conn.execute("SELECT project_slug FROM reviews WHERE id = ?", (review_id,)).fetchone()
        row = conn.execute(
            "SELECT * FROM redlines WHERE id = ? AND review_id = ?", (redline_id, review_id)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Redline not found")
        d_row = dict(row)
        if not actor.is_privileged:
            if actor.kind != "friend" or d_row.get("author_user_id") != actor.user_id or not d_row.get("advisory"):
                raise HTTPException(403, "You can only delete your own advisory redlines")
        if row["rendered_path"]:
            (DATA_DIR / row["rendered_path"]).unlink(missing_ok=True)
        if d_row.get("base_frame_path"):
            (DATA_DIR / d_row["base_frame_path"]).unlink(missing_ok=True)
        conn.execute("DELETE FROM redlines WHERE id = ?", (redline_id,))
    if rev:
        broadcast_event("redline_deleted", {"project_slug": rev["project_slug"], "review_id": review_id, "redline_id": redline_id})
    return {"deleted": redline_id}


def _check_review_access_for_id(conn: sqlite3.Connection, actor: Actor, review_id: str) -> None:
    require_authenticated(actor)
    if actor.is_privileged:
        return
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
        return FileResponse(path, media_type=mime or "application/octet-stream", filename=row["filename"])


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
        return FileResponse(path)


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
        return FileResponse(path, media_type="image/png")


@app.post("/api/decisions/{decision_id}/answer")
def answer_decision(decision_id: int, body: DecisionAnswerIn, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        row = conn.execute("SELECT * FROM decisions WHERE id = ?", (decision_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Decision not found")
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
    broadcast_event("decision_answered", {"project_slug": row["project_slug"], "decision_id": decision_id})
    return {"decision": serialize_decision(updated)}


@app.get("/api/projects/{slug}/board")
def get_board(slug: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        if slug == "all":
            p = conn.execute("SELECT * FROM projects ORDER BY created_at DESC LIMIT 1").fetchone()
            if not p:
                return {"board": {}, "roadmap_html": "", "departments": DEFAULT_DEPARTMENTS, "tickets": []}
            slug = p["slug"]
        p = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if not p:
            raise HTTPException(404, f"Project '{slug}' not found")
        tks = conn.execute(
            "SELECT * FROM tickets WHERE project_slug = ? ORDER BY created_at DESC", (slug,)
        ).fetchall()
        return {
            "project_slug": p["slug"],
            "project_name": p["name"],
            "departments": json.loads(p["departments_json"] or "[]"),
            "board": reconcile_board_with_live_hub(conn, slug, json.loads(p["board_json"] or "{}")),
            "roadmap_html": p["roadmap_html"],
            "board_updated_at": p["board_updated_at"],
            "tickets": [serialize_ticket(t) for t in tks],
        }


@app.post("/api/projects/{slug}/board")
def publish_board(slug: str, body: BoardPublishIn, request: Request) -> dict[str, Any]:
    slug = slugify(slug)
    now = utc_now()
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        ensure_project(conn, slug, body.name, body.departments)
        conn.execute(
            "UPDATE projects SET board_json = ?, roadmap_html = ?, board_updated_at = ? WHERE slug = ?",
            (json.dumps(body.board), body.roadmap_html, now, slug),
        )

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

    broadcast_event("board_updated", {"project_slug": slug})
    return {"ok": True, "project_slug": slug, "updated_at": now}


@app.get("/api/tickets")
def list_tickets(request: Request, project: str = Query("all"), status: str = Query("")) -> dict[str, Any]:
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        clauses, params = [], []
        if project and project != "all":
            clauses.append("project_slug = ?")
            params.append(project)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(f"SELECT * FROM tickets {where} ORDER BY created_at DESC", params).fetchall()
        return {"tickets": [serialize_ticket(r) for r in rows]}


@app.post("/api/tickets")
def create_ticket(body: TicketCreate, request: Request) -> dict[str, Any]:
    slug = slugify(body.project_slug)
    now = utc_now()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    tid = f"T-{stamp}"
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        ensure_project(conn, slug)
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
               (id, project_slug, title, type, area, priority, milestone, details, review_id, media_filename, attachment_path, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'inbox', ?)""",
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
                now,
            ),
        )
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (tid,)).fetchone()
    broadcast_event("ticket_created", {"project_slug": slug, "ticket_id": tid})
    return {"ticket": serialize_ticket(row)}


@app.get("/api/tickets/{ticket_id}/attachment")
def serve_ticket_attachment(ticket_id: str, request: Request) -> FileResponse:
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        d = dict(row) if row else {}
        if not row or not d.get("attachment_path"):
            raise HTTPException(404, "Ticket attachment not found")
        path = DATA_DIR / d["attachment_path"]
        if not path.exists():
            raise HTTPException(404, "Ticket attachment file missing")
        return FileResponse(path, media_type="image/png")


@app.patch("/api/tickets/{ticket_id}")
def update_ticket(ticket_id: str, body: TicketUpdate, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Ticket not found")
        updates = body.model_dump(exclude_none=True)
        if updates:
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE tickets SET {cols} WHERE id = ?", (*updates.values(), ticket_id))
        updated = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        res = serialize_ticket(updated)
    broadcast_event("ticket_updated", {"project_slug": row["project_slug"], "ticket_id": ticket_id})
    return {"ticket": res}


@app.delete("/api/tickets/{ticket_id}")
def delete_ticket(ticket_id: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Ticket not found")
        d = dict(row)
        if d.get("attachment_path"):
            (DATA_DIR / d["attachment_path"]).unlink(missing_ok=True)
        conn.execute("DELETE FROM tickets WHERE id = ?", (ticket_id,))
    broadcast_event("ticket_deleted", {"project_slug": row["project_slug"], "ticket_id": ticket_id})
    return {"deleted": ticket_id}


@app.get("/api/inbox")
def get_inbox(
    request: Request,
    project: str = Query("all"),
    include_collected: bool = Query(False),
) -> dict[str, Any]:
    """Structured inbox for agents/producers: all uncollected official (or owner-forwarded) feedback, redlines, decisions, tickets."""
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        col_clause = "" if include_collected else "AND f.collected_at IS NULL"
        fb_rows = conn.execute(
            f"""SELECT f.*, r.project_slug, r.title AS review_title, r.dept, r.work_order
                FROM feedback_entries f
                JOIN reviews r ON r.id = f.review_id
                WHERE (? = 'all' OR r.project_slug = ?)
                  AND (COALESCE(f.advisory, 0) = 0 OR f.forwarded_at IS NOT NULL)
                  {col_clause}
                ORDER BY f.created_at ASC""",
            (project, project),
        ).fetchall()
        feedback_items = []
        for f in fb_rows:
            rev = conn.execute("SELECT * FROM reviews WHERE id = ?", (f["review_id"],)).fetchone()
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
                WHERE (? = 'all' OR r.project_slug = ?)
                  AND (COALESCE(rl.advisory, 0) = 0 OR rl.forwarded_at IS NOT NULL)
                  {rl_clause}
                ORDER BY rl.created_at ASC""",
            (project, project),
        ).fetchall()
        redline_items = []
        for rl in rl_rows:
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
                WHERE (? = 'all' OR project_slug = ?)
                  AND status IN ('answered', 'pow_wow', 'resolved')
                  AND (answer != '' OR comment != '')
                  {dec_clause}
                ORDER BY updated_at ASC""",
            (project, project),
        ).fetchall()
        decision_items = [serialize_decision(d) for d in dec_rows]

        tk_clause = "" if include_collected else "AND collected_at IS NULL AND status = 'inbox'"
        tk_rows = conn.execute(
            f"""SELECT * FROM tickets
                WHERE (? = 'all' OR project_slug = ?) {tk_clause}
                ORDER BY created_at ASC""",
            (project, project),
        ).fetchall()
        ticket_items = []
        for t in tk_rows:
            item = serialize_ticket(t)
            item["markdown"] = render_ticket_markdown(t)
            item["suggested_filename"] = f"ticket_{t['id'].replace('T-', '')}_{slugify(t['title'])[:40]}.md"
            ticket_items.append(item)

        return {
            "project": project,
            "counts": {
                "feedback": len(feedback_items),
                "redlines": len(redline_items),
                "decisions": len(decision_items),
                "tickets": len(ticket_items),
                "total": len(feedback_items) + len(redline_items) + len(decision_items) + len(ticket_items),
            },
            "feedback": feedback_items,
            "redlines": redline_items,
            "decisions": decision_items,
            "tickets": ticket_items,
        }


@app.post("/api/inbox/ack")
def ack_inbox(body: InboxAckIn, request: Request) -> dict[str, Any]:
    now = utc_now()
    with get_conn() as conn:
        require_privileged(resolve_actor(request, conn))
        for fid in body.feedback_ids:
            conn.execute(
                "UPDATE feedback_entries SET collected_at = ?, collected_by = ? WHERE id = ?",
                (now, body.collected_by, fid),
            )
        for rid in body.redline_ids:
            conn.execute(
                "UPDATE redlines SET collected_at = ?, collected_by = ? WHERE id = ?",
                (now, body.collected_by, rid),
            )
        for did in body.decision_ids:
            conn.execute(
                "UPDATE decisions SET collected_at = ?, collected_by = ? WHERE id = ?",
                (now, body.collected_by, did),
            )
        for tid in body.ticket_ids:
            conn.execute(
                "UPDATE tickets SET collected_at = ?, collected_by = ?, status = CASE WHEN status = 'inbox' THEN 'collected' ELSE status END WHERE id = ?",
                (now, body.collected_by, tid),
            )
    broadcast_event("inbox_acked", {"collected_by": body.collected_by})
    return {"ok": True, "collected_at": now}


# ---- Serve built React SPA ----

if STATIC_DIR.is_dir():
    assets_dir = STATIC_DIR / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(404, "API endpoint not found")
        candidate = STATIC_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(STATIC_DIR / "index.html")
