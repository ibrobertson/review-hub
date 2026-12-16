"""Community Hub (v1.6.0, widened in v1.7.0): a shared feed where every signed-in member posts their
latest screenshots, videos, audio, 3D models, docs, code and playable web demos, so nobody has to go
looking for them. Game owners share any item of their reviews (media, attachments, redlines) in one click.

- Visible to every signed-in account (site admin and friends). Not to share-link guests.
- Anyone signed in can post; agent API keys post on behalf of the account that owns the key.
- A game owner can post media straight from one of their reviews (review_media_ids).
- Playable demos are a .zip of an HTML5 export (for example Godot's web export with
  Thread Support off). They are unpacked and served from /community-demo/<token>/, a
  capability URL, with `Content-Security-Policy: sandbox allow-scripts ...`: the demo runs
  in an opaque origin, so it can't read the hub's cookies or call the API as the viewer,
  even if someone opens the URL directly.
- Uploads count toward a per-person community quota (REVIEW_HUB_COMMUNITY_QUOTA_MB,
  default the same as the per-game quota; 0 = unlimited; the site admin is unlimited).
"""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import stat
import zipfile
import zlib
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from auth import Actor, owns_project, require_authenticated, resolve_actor
import db
from db import DATA_DIR, DEFAULT_QUOTA_MB, MAX_FILE_BYTES, MAX_FILE_MB, env_int, get_conn, in_chunks, utc_now
import events
from media_utils import AUDIO_EXTS, CODE_EXTS, MARKDOWN_EXTS, inspect_media
from security import safe_resolve_under, validate_http_url

router = APIRouter()

COMMUNITY_DIR = DATA_DIR / "community"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v"}
DEMO_EXTS = {".zip"}
MODEL_EXTS = {".glb"}
DOC_EXTS = set(MARKDOWN_EXTS)
TEXT_KINDS = ("doc", "code")
SAFE_IMAGE_MIMES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
# Review media kind -> community kind
REVIEW_KIND_MAP = {"image": "image", "video": "video", "audio": "audio", "model3d": "model", "markdown": "doc", "code": "code"}


def kind_for_ext(ext: str) -> str | None:
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in MODEL_EXTS:
        return "model"
    if ext in DOC_EXTS:
        return "doc"
    if ext in CODE_EXTS:
        return "code"
    if ext in DEMO_EXTS:
        return "demo"
    return None


DEMO_MAX_FILES = 5000
DEMO_MAX_UNPACKED = env_int("REVIEW_HUB_DEMO_MAX_MB", 1024, lo=1) * 1024 * 1024
MAX_FILES_PER_POST = 12

mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/octet-stream", ".pck")
mimetypes.add_type("text/javascript", ".js")


def _default_broadcast(msg: dict[str, Any]) -> None:
    m = dict(msg)
    event_type = str(m.pop("type", "community_updated"))
    events.broadcast_to_members(event_type, m)


_broadcast: Callable[[dict[str, Any]], None] = _default_broadcast


def set_broadcaster(fn: Callable[[dict[str, Any]], None]) -> None:
    global _broadcast
    _broadcast = fn


SCHEMA = """
CREATE TABLE IF NOT EXISTS community_posts (
    id TEXT PRIMARY KEY,
    author_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    via_agent TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    game TEXT NOT NULL DEFAULT '',
    link_url TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_community_posts_created ON community_posts(created_at);
CREATE TABLE IF NOT EXISTS community_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id TEXT NOT NULL REFERENCES community_posts(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    filename TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    thumb_path TEXT NOT NULL DEFAULT '',
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    demo_token TEXT NOT NULL DEFAULT '',
    demo_entry TEXT NOT NULL DEFAULT '',
    sort INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_community_files_post ON community_files(post_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_community_demo_token ON community_files(demo_token) WHERE demo_token != '';
CREATE TABLE IF NOT EXISTS community_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id TEXT NOT NULL REFERENCES community_posts(id) ON DELETE CASCADE,
    author_user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_community_comments_post ON community_comments(post_id);
"""


def init_community() -> None:
    COMMUNITY_DIR.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(SCHEMA)


# ---- Access ----

def _member(actor: Actor) -> bool:
    if not (actor.is_authenticated and actor.user_id is not None and actor.kind in ("owner", "friend", "agent")):
        return False
    # Project-locked API keys should not read or write the site-wide Community Hub
    if actor.kind == "agent" and actor.scoped_project_slug:
        return False
    return True


def require_member(actor: Actor) -> None:
    require_authenticated(actor)
    if not _member(actor):
        raise HTTPException(403, "The Community Hub is for signed-in members.")


def _can_moderate(actor: Actor, post: sqlite3.Row) -> bool:
    if actor.kind == "agent" and actor.scoped_project_slug:
        return False
    return actor.is_site_admin or (actor.user_id is not None and actor.user_id == post["author_user_id"])


def _quota_bytes(actor: Actor) -> int | None:
    if actor.is_site_admin or actor.is_admin_agent:
        return None
    mb = env_int("REVIEW_HUB_COMMUNITY_QUOTA_MB", db.DEFAULT_QUOTA_MB, lo=0)
    return None if mb <= 0 else mb * 1024 * 1024


def _used_bytes(conn: sqlite3.Connection, user_id: int) -> int:
    row = conn.execute(
        """SELECT COALESCE(SUM(f.size_bytes), 0) AS n FROM community_files f
           JOIN community_posts p ON p.id = f.post_id WHERE p.author_user_id = ?""",
        (user_id,),
    ).fetchone()
    return int(row["n"])


# ---- Serialization ----

def _safe_name(name: str) -> str:
    base = Path(name or "file").name
    return re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "file"


def _file_out(f: sqlite3.Row) -> dict[str, Any]:
    out = {
        "id": f["id"],
        "kind": f["kind"],
        "filename": f["filename"],
        "width": f["width"],
        "height": f["height"],
        "size_bytes": f["size_bytes"],
        "url": f"/api/community/files/{f['id']}/content",
        "thumb_url": f"/api/community/files/{f['id']}/thumb" if f["thumb_path"] else "",
    }
    if f["kind"] == "demo":
        out["demo_url"] = f"/community-demo/{f['demo_token']}/{f['demo_entry']}"
        out["url"] = ""
    return out


def _post_out(
    conn: sqlite3.Connection,
    p: sqlite3.Row,
    actor: Actor,
    with_comments: bool = False,
    *,
    files: list[sqlite3.Row] | None = None,
    n_comments: int | None = None,
) -> dict[str, Any]:
    if files is None:
        files = conn.execute("SELECT * FROM community_files WHERE post_id = ? ORDER BY sort, id", (p["id"],)).fetchall()
    if n_comments is None:
        n_comments = conn.execute("SELECT COUNT(*) AS n FROM community_comments WHERE post_id = ?", (p["id"],)).fetchone()["n"]
    out = {
        "id": p["id"],
        "title": p["title"],
        "body": p["body"],
        "game": p["game"],
        "link_url": p["link_url"],
        "author_user_id": p["author_user_id"],
        "author_name": p["display_name"] or p["username"] or "Unknown",
        "author_username": p["username"] or "",
        "via_agent": p["via_agent"],
        "created_at": p["created_at"],
        "updated_at": p["updated_at"],
        "files": [_file_out(f) for f in files],
        "kinds": sorted({f["kind"] for f in files} | ({"link"} if p["link_url"] else set())),
        "comment_count": n_comments,
        "can_edit": _can_moderate(actor, p),
    }
    if with_comments:
        rows = conn.execute(
            """SELECT c.*, u.username, u.display_name FROM community_comments c
               LEFT JOIN users u ON u.id = c.author_user_id WHERE c.post_id = ? ORDER BY c.created_at, c.id""",
            (p["id"],),
        ).fetchall()
        out["comments"] = [
            {
                "id": c["id"],
                "body": c["body"],
                "author_name": c["display_name"] or c["username"] or "Unknown",
                "author_username": c["username"] or "",
                "created_at": c["created_at"],
                "can_delete": actor.is_site_admin
                or (actor.user_id is not None and actor.user_id in (c["author_user_id"], p["author_user_id"])),
            }
            for c in rows
        ]
    return out


POST_SELECT = """SELECT p.*, u.username, u.display_name FROM community_posts p
                 LEFT JOIN users u ON u.id = p.author_user_id"""


def _get_post(conn: sqlite3.Connection, post_id: str) -> sqlite3.Row:
    row = conn.execute(f"{POST_SELECT} WHERE p.id = ?", (post_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Post not found")
    return row


# ---- Demo unpacking ----

def _unpack_demo(zip_path: Path, dest: Path, max_unpacked: int | None = None) -> tuple[str, int]:
    """Extract an HTML5 build safely. Returns (entry html path relative to dest, unpacked bytes)."""
    limit_bytes = DEMO_MAX_UNPACKED if max_unpacked is None else min(DEMO_MAX_UNPACKED, max(0, max_unpacked))
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise HTTPException(400, "The demo isn't a valid .zip file.") from exc
    try:
        with zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if not infos:
                raise HTTPException(400, "The demo zip is empty.")
            if len(infos) > DEMO_MAX_FILES:
                raise HTTPException(400, f"The demo zip has more than {DEMO_MAX_FILES} files.")
            total = sum(i.file_size for i in infos)
            if total > limit_bytes:
                raise HTTPException(
                    413,
                    "This demo would exceed the allowed unpacked size or your Community Hub space.",
                )
            dest.mkdir(parents=True, exist_ok=True)
            root = dest.resolve()
            written = 0
            names: list[str] = []
            for info in infos:
                mode = (info.external_attr >> 16) & 0o170000
                if mode == stat.S_IFLNK:
                    continue  # never create symlinks from an upload
                if "\x00" in info.filename:
                    raise HTTPException(400, "The demo zip contains an invalid filename.")
                name = info.filename.replace("\\", "/")
                target = (root / name).resolve()
                if root not in target.parents:
                    raise HTTPException(400, f"The demo zip has an unsafe path: {info.filename}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, target.open("wb") as out:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > limit_bytes:  # sizes in the zip header can lie
                            raise HTTPException(413, "The demo unpacks to more than the allowed size.")
                        out.write(chunk)
                names.append(target.relative_to(root).as_posix())
    except HTTPException:
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, ValueError, OSError) as exc:
        raise HTTPException(400, f"Could not unpack demo zip: {exc}") from exc

    htmls = [n for n in names if n.lower().endswith((".html", ".htm"))]
    if not htmls:
        raise HTTPException(400, "No .html file found in the demo zip. Upload the folder your web export made, zipped.")
    depth = min(n.count("/") for n in htmls)
    shallow = [n for n in htmls if n.count("/") == depth]
    index = [n for n in shallow if n.rsplit("/", 1)[-1].lower() == "index.html"]
    if index:
        entry = index[0]
    elif len(shallow) == 1:
        entry = shallow[0]
    else:
        raise HTTPException(400, "The demo zip has several .html files and no index.html. Rename the game's page to index.html.")
    return entry, written


# ---- Routes ----

class PostPatch(BaseModel):
    title: str | None = None
    body: str | None = None
    game: str | None = None
    link_url: str | None = None


class CommentIn(BaseModel):
    body: str


def _clean_link(url: str) -> str:
    return validate_http_url(url, max_len=1000, field="Link")


@router.get("/api/community/posts")
def list_posts(request: Request, kind: str = "", author: str = "", before: str = "", limit: int = 30) -> dict[str, Any]:
    page_limit = max(1, min(100, limit))
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_member(actor)
        where, params = [], []
        if before:
            if "|" in before:
                b_ts, b_id = before.split("|", 1)
                b_row = conn.execute("SELECT rowid FROM community_posts WHERE id = ?", (b_id,)).fetchone()
                if b_row:
                    where.append("(p.created_at < ? OR (p.created_at = ? AND p.rowid < ?))")
                    params.extend([b_ts, b_ts, b_row["rowid"]])
                else:
                    where.append("p.created_at < ?")
                    params.append(b_ts)
            else:
                where.append("p.created_at < ?")
                params.append(before)
        if author:
            where.append("u.username = ?")
            params.append(author.strip().lower())
        if kind in ("image", "video", "demo", "audio", "model"):
            where.append("EXISTS (SELECT 1 FROM community_files f WHERE f.post_id = p.id AND f.kind = ?)")
            params.append(kind)
        elif kind == "code":
            where.append("EXISTS (SELECT 1 FROM community_files f WHERE f.post_id = p.id AND f.kind IN ('doc', 'code'))")
        elif kind == "link":
            where.append("p.link_url != ''")
        sql = POST_SELECT + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY p.created_at DESC, p.rowid DESC LIMIT ?"
        rows = conn.execute(sql, (*params, page_limit + 1)).fetchall()
        has_more = len(rows) > page_limit
        rows = rows[:page_limit]
        post_ids = [r["id"] for r in rows]
        files_by_post: dict[str, list[sqlite3.Row]] = {pid: [] for pid in post_ids}
        counts_by_post: dict[str, int] = {pid: 0 for pid in post_ids}
        for chunk in in_chunks(post_ids):
            ph = ",".join("?" for _ in chunk)
            for f in conn.execute(
                f"SELECT * FROM community_files WHERE post_id IN ({ph}) ORDER BY sort, id", tuple(chunk)
            ).fetchall():
                files_by_post[f["post_id"]].append(f)
            for c in conn.execute(
                f"SELECT post_id, COUNT(*) AS n FROM community_comments WHERE post_id IN ({ph}) GROUP BY post_id",
                tuple(chunk),
            ).fetchall():
                counts_by_post[c["post_id"]] = int(c["n"])
        posts = [
            _post_out(conn, r, actor, files=files_by_post.get(r["id"], []), n_comments=counts_by_post.get(r["id"], 0))
            for r in rows
        ]
        next_cursor = f"{rows[-1]['created_at']}|{rows[-1]['id']}" if has_more and rows else ""
        quota = _quota_bytes(actor)
        return {
            "posts": posts,
            "has_more": has_more,
            "next_cursor": next_cursor,
            "my_used_bytes": _used_bytes(conn, actor.user_id) if actor.user_id else 0,
            "my_quota_bytes": quota,
            "max_file_mb": db.MAX_FILE_MB,
        }


@router.get("/api/community/posts/{post_id}")
def get_post(post_id: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_member(actor)
        return {"post": _post_out(conn, _get_post(conn, post_id), actor, with_comments=True)}


@router.post("/api/community/posts")
async def create_post(
    request: Request,
    metadata: str = Form(...),
    files: list[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    # Authenticate first before parsing/spooling uploads
    def _auth_and_validate() -> tuple[Actor, int, int | None, int, list[dict[str, Any]], str, dict[str, Any]]:
        try:
            meta = json.loads(metadata)
        except ValueError as exc:
            raise HTTPException(400, f"Invalid metadata JSON: {exc}") from exc
        if not isinstance(meta, dict):
            raise HTTPException(400, "metadata must be a JSON object")
        with get_conn() as conn:
            actor = resolve_actor(request, conn)
            require_member(actor)
            uid = actor.user_id
            assert uid is not None
            quota = _quota_bytes(actor)
            used = _used_bytes(conn, uid)
            try:
                review_media_ids = list(dict.fromkeys(int(x) for x in (meta.get("review_media_ids") or [])))
                review_redline_ids = list(dict.fromkeys(int(x) for x in (meta.get("review_redline_ids") or [])))
            except (TypeError, ValueError) as exc:
                raise HTTPException(400, "review_media_ids and review_redline_ids must be lists of ids") from exc
            review_media = []
            for mid in review_media_ids:
                m = conn.execute(
                    "SELECT m.*, r.project_slug FROM media_items m JOIN reviews r ON r.id = m.review_id WHERE m.id = ?", (mid,)
                ).fetchone()
                if not m:
                    raise HTTPException(404, f"Review media {mid} not found")
                if not owns_project(actor, m["project_slug"]):
                    raise HTTPException(403, "You can only post media from reviews of your own games.")
                ckind = REVIEW_KIND_MAP.get(m["kind"])
                if m["kind"] == "model3d" and Path(m["filename"]).suffix.lower() not in MODEL_EXTS:
                    ckind = None  # .gltf needs its side files; only self-contained .glb is shared
                if ckind is None:
                    raise HTTPException(400, f"'{m['filename']}' can't be shared to the Community Hub.")
                review_media.append({"kind": ckind, "filename": m["filename"], "rel_path": m["rel_path"]})
            for rid in review_redline_ids:
                rl = conn.execute(
                    "SELECT rl.*, r.project_slug FROM redlines rl JOIN reviews r ON r.id = rl.review_id WHERE rl.id = ?", (rid,)
                ).fetchone()
                if not rl:
                    raise HTTPException(404, f"Redline {rid} not found")
                if not owns_project(actor, rl["project_slug"]):
                    raise HTTPException(403, "You can only post media from reviews of your own games.")
                if not rl["rendered_path"]:
                    raise HTTPException(400, "Only drawn redlines (images) can be shared.")
                stem = Path(rl["media_filename"] or "image").stem
                review_media.append({"kind": "image", "filename": f"redline-{rid}-{stem}.png", "rel_path": rl["rendered_path"]})
            via_agent = actor.api_key_name if actor.kind == "agent" else ""
            return actor, uid, quota, used, review_media, via_agent, meta

    actor, uid, quota, used, review_media, via_agent, meta = await asyncio.to_thread(_auth_and_validate)
    title = str(meta.get("title") or "").strip()[:200]
    if not title:
        raise HTTPException(400, "A title is required.")
    body = str(meta.get("body") or "").strip()[:5000]
    game = str(meta.get("game") or "").strip()[:120]
    link_url = _clean_link(str(meta.get("link_url") or ""))
    uploads = [f for f in files if f.filename]
    if not uploads and not review_media and not link_url:
        raise HTTPException(400, "Add at least one file, demo or link.")
    if len(uploads) + len(review_media) > MAX_FILES_PER_POST:
        raise HTTPException(400, f"At most {MAX_FILES_PER_POST} files per post.")
    for up in uploads:
        if kind_for_ext(Path(up.filename or "").suffix.lower()) is None:
            raise HTTPException(
                400,
                f"'{up.filename}' isn't supported. Post images, videos, audio, .glb models, markdown or code files, "
                "or a playable web demo (.zip).",
            )

    post_id = f"cp-{utc_now()[:10].replace('-', '')}-{secrets.token_hex(4)}"
    post_dir = COMMUNITY_DIR / post_id
    post_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    total_new = 0
    try:
        def _copy_review_items() -> tuple[list[dict[str, Any]], int]:
            copied_recs: list[dict[str, Any]] = []
            added = 0
            for sort, m in enumerate(review_media):
                src = safe_resolve_under(DATA_DIR, m["rel_path"])
                if not src or not src.is_file():
                    raise HTTPException(404, f"'{m['filename']}' is missing on disk")
                name = f"{sort:02d}-{_safe_name(m['filename'])}"
                dest = post_dir / name
                shutil.copy2(src, dest)
                sz = dest.stat().st_size
                added += sz
                if quota is not None and used + added > quota:
                    raise HTTPException(
                        413, f"This would go over your Community Hub space ({quota // (1024 * 1024)} MB). Delete older posts first."
                    )
                copied_recs.append({"kind": m["kind"], "filename": Path(m["filename"]).name[:200], "path": dest, "sort": sort, "size": sz})
            return copied_recs, added

        copied_recs, total_new = await asyncio.to_thread(_copy_review_items)
        records.extend(copied_recs)

        for i, up in enumerate(uploads):
            sort = len(review_media) + i
            orig_fname = Path(up.filename or "file").name[:200]
            ext = Path(orig_fname).suffix.lower()
            name = f"{sort:02d}-{_safe_name(orig_fname)}"
            dest = post_dir / name
            written = 0
            with dest.open("wb") as fh:
                while True:
                    chunk = await up.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > db.MAX_FILE_BYTES:
                        raise HTTPException(413, f"'{orig_fname}' is over the {db.MAX_FILE_MB} MB file limit.")
                    if quota is not None and used + total_new + written > quota:
                        raise HTTPException(
                            413, f"This would go over your Community Hub space ({quota // (1024 * 1024)} MB). Delete older posts first."
                        )
                    await asyncio.to_thread(fh.write, chunk)
            kind = kind_for_ext(ext) or "file"
            rec: dict[str, Any] = {"kind": kind, "filename": orig_fname, "path": dest, "sort": sort, "size": written}
            if kind == "demo":
                demo_dir = post_dir / f"demo-{sort:02d}"
                rem_quota = (quota - used - total_new) if quota is not None else None
                entry, unpacked = await asyncio.to_thread(_unpack_demo, dest, demo_dir, rem_quota)
                dest.unlink(missing_ok=True)  # keep only the unpacked build
                rec.update(path=demo_dir, entry=entry, size=unpacked)
                written = unpacked
                if quota is not None and used + total_new + written > quota:
                    raise HTTPException(
                        413, f"This would go over your Community Hub space ({quota // (1024 * 1024)} MB). Delete older posts first."
                    )
            total_new += written
            records.append(rec)

        # Inspect media & generate thumbnails (including ffmpeg) BEFORE taking the SQLite write lock
        def _inspect_all() -> None:
            for rec in records:
                w = h = 0
                thumb_rel = ""
                if rec["kind"] in ("image", "video"):
                    thumb = post_dir / f"thumb-{rec['sort']:02d}.jpg"
                    w, h, tpath = inspect_media(rec["path"], rec["kind"], thumb)
                    thumb_rel = str(Path(tpath).relative_to(DATA_DIR)) if tpath else ""
                rec["width"] = w
                rec["height"] = h
                rec["thumb_rel"] = thumb_rel

        await asyncio.to_thread(_inspect_all)

        def _commit_post() -> dict[str, Any]:
            now = utc_now()
            with get_conn(immediate=True) as conn:
                if quota is not None:
                    live_used = _used_bytes(conn, uid)
                    if live_used + total_new > quota:
                        raise HTTPException(
                            413,
                            f"This would go over your Community Hub space ({quota // (1024 * 1024)} MB). Delete older posts first.",
                        )
                conn.execute(
                    """INSERT INTO community_posts (id, author_user_id, via_agent, title, body, game, link_url, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (post_id, uid, via_agent, title, body, game, link_url, now, now),
                )
                for rec in records:
                    size = rec["size"] if "size" in rec else rec["path"].stat().st_size
                    conn.execute(
                        """INSERT INTO community_files (post_id, kind, filename, rel_path, thumb_path, width, height, size_bytes,
                                                        demo_token, demo_entry, sort)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            post_id,
                            rec["kind"],
                            rec["filename"],
                            str(rec["path"].relative_to(DATA_DIR)),
                            rec.get("thumb_rel", ""),
                            rec.get("width", 0),
                            rec.get("height", 0),
                            size,
                            secrets.token_urlsafe(24) if rec["kind"] == "demo" else "",
                            rec.get("entry", ""),
                            rec["sort"],
                        ),
                    )
                return _post_out(conn, _get_post(conn, post_id), actor)

        out = await asyncio.to_thread(_commit_post)
    except BaseException:
        shutil.rmtree(post_dir, ignore_errors=True)
        raise
    _broadcast({"type": "community_updated", "post_id": post_id, "title": title, "author_name": out["author_name"]})
    return {"post": out}


@router.patch("/api/community/posts/{post_id}")
def update_post(post_id: str, body: PostPatch, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_member(actor)
        p = _get_post(conn, post_id)
        if not _can_moderate(actor, p):
            raise HTTPException(403, "Only the poster or the site admin can edit this post.")
        fields = {}
        if body.title is not None:
            if not body.title.strip():
                raise HTTPException(400, "A title is required.")
            fields["title"] = body.title.strip()[:200]
        if body.body is not None:
            fields["body"] = body.body.strip()[:5000]
        if body.game is not None:
            fields["game"] = body.game.strip()[:120]
        if body.link_url is not None:
            cleaned = _clean_link(body.link_url)
            if not cleaned:
                file_cnt = conn.execute("SELECT COUNT(*) FROM community_files WHERE post_id = ?", (post_id,)).fetchone()[0]
                if file_cnt == 0:
                    raise HTTPException(400, "Cannot clear the link on a post with no files.")
            fields["link_url"] = cleaned
        if fields:
            fields["updated_at"] = utc_now()
            conn.execute(
                f"UPDATE community_posts SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*fields.values(), post_id)
            )
        out = _post_out(conn, _get_post(conn, post_id), actor, with_comments=True)
    _broadcast({"type": "community_updated", "post_id": post_id})
    return {"post": out}


@router.delete("/api/community/posts/{post_id}")
def delete_post(post_id: str, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_member(actor)
        p = _get_post(conn, post_id)
        if not _can_moderate(actor, p):
            raise HTTPException(403, "Only the poster or the site admin can delete this post.")
        conn.execute("DELETE FROM community_posts WHERE id = ?", (post_id,))
    shutil.rmtree(COMMUNITY_DIR / post_id, ignore_errors=True)
    _broadcast({"type": "community_updated", "post_id": post_id})
    return {"deleted": post_id}


@router.post("/api/community/posts/{post_id}/comments")
def add_comment(post_id: str, body: CommentIn, request: Request) -> dict[str, Any]:
    text = body.body.strip()[:3000]
    if not text:
        raise HTTPException(400, "Write something first.")
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_member(actor)
        _get_post(conn, post_id)
        conn.execute(
            "INSERT INTO community_comments (post_id, author_user_id, body, created_at) VALUES (?, ?, ?, ?)",
            (post_id, actor.user_id, text, utc_now()),
        )
        out = _post_out(conn, _get_post(conn, post_id), actor, with_comments=True)
    _broadcast({"type": "community_updated", "post_id": post_id})
    return {"post": out}


@router.delete("/api/community/comments/{comment_id}")
def delete_comment(comment_id: int, request: Request) -> dict[str, Any]:
    with get_conn() as conn:
        actor = resolve_actor(request, conn)
        require_member(actor)
        c = conn.execute("SELECT * FROM community_comments WHERE id = ?", (comment_id,)).fetchone()
        if not c:
            raise HTTPException(404, "Comment not found")
        p = _get_post(conn, c["post_id"])
        if not (actor.is_site_admin or actor.user_id in (c["author_user_id"], p["author_user_id"])):
            raise HTTPException(403, "You can't delete this comment.")
        conn.execute("DELETE FROM community_comments WHERE id = ?", (comment_id,))
        out = _post_out(conn, p, actor, with_comments=True)
    _broadcast({"type": "community_updated", "post_id": c["post_id"]})
    return {"post": out}


def _file_row(conn: sqlite3.Connection, file_id: int, request: Request) -> sqlite3.Row:
    actor = resolve_actor(request, conn)
    require_member(actor)
    f = conn.execute("SELECT * FROM community_files WHERE id = ?", (file_id,)).fetchone()
    if not f or f["kind"] == "demo":
        raise HTTPException(404, "File not found")
    return f


FILE_SECURITY_HEADERS = {
    "Cache-Control": "private, max-age=604800",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


@router.get("/api/community/files/{file_id}/content")
def file_content(file_id: int, request: Request) -> FileResponse:
    with get_conn() as conn:
        f = _file_row(conn, file_id, request)
    path = safe_resolve_under(DATA_DIR, f["rel_path"])
    if not path or not path.is_file():
        raise HTTPException(404, "File missing on disk")
    if f["kind"] in TEXT_KINDS:
        # Never serve uploaded HTML/JS/SVG as active content on the hub's origin.
        mime = "text/plain; charset=utf-8"
    elif f["kind"] == "model":
        mime = "model/gltf-binary"
    else:
        mime, _ = mimetypes.guess_type(str(path))
    return FileResponse(
        path,
        media_type=mime or "application/octet-stream",
        filename=f["filename"],
        content_disposition_type="inline",
        headers=FILE_SECURITY_HEADERS,
    )


@router.get("/api/community/files/{file_id}/thumb")
def file_thumb(file_id: int, request: Request) -> FileResponse:
    with get_conn() as conn:
        f = _file_row(conn, file_id, request)
    # Never fall back to serving non-image files (e.g. .html/.svg) inline via /thumb
    rel = f["thumb_path"] or (f["rel_path"] if f["kind"] == "image" else "")
    if not rel:
        raise HTTPException(404, "Thumbnail missing")
    path = safe_resolve_under(DATA_DIR, rel)
    if not path or not path.is_file():
        raise HTTPException(404, "Thumbnail missing")
    mime, _ = mimetypes.guess_type(str(path))
    if mime not in SAFE_IMAGE_MIMES:
        raise HTTPException(404, "Thumbnail missing")
    return FileResponse(path, media_type=mime, headers=FILE_SECURITY_HEADERS)


# Community files never change under their id (AUTOINCREMENT); see app.MEDIA_CACHE_CONTROL.
MEDIA_CACHE_CONTROL = "private, max-age=604800"


DEMO_HEADERS = {
    # Opaque origin: the demo can't read the hub's cookies, storage or API as the viewer.
    "Content-Security-Policy": "sandbox allow-scripts allow-pointer-lock allow-downloads; frame-ancestors 'self'; form-action 'none'",
    "X-Frame-Options": "SAMEORIGIN",
    "Access-Control-Allow-Origin": "*",  # the sandboxed page fetches its own .wasm/.pck cross-origin
    "Cross-Origin-Resource-Policy": "cross-origin",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "private, max-age=3600",
}


@router.get("/community-demo/{token}/{path:path}")
def serve_demo(token: str, path: str) -> FileResponse:
    with get_conn() as conn:
        f = conn.execute("SELECT * FROM community_files WHERE demo_token = ? AND kind = 'demo'", (token,)).fetchone()
    if not f or not token:
        raise HTTPException(404, "Demo not found")
    root = (DATA_DIR / f["rel_path"]).resolve()
    target = (root / (path or f["demo_entry"])).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(404, "Not found")
    mime, _ = mimetypes.guess_type(str(target))
    return FileResponse(target, media_type=mime or "application/octet-stream", headers=DEMO_HEADERS)
