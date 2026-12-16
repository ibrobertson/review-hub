"""Storage quota checks, streaming upload writer, and shared file-serving headers."""
from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

from fastapi import HTTPException, UploadFile

from auth import Actor
import db

MEDIA_CACHE_CONTROL = "private, max-age=604800"
SAFE_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})
FILE_SECURITY_HEADERS = {
    "Cache-Control": MEDIA_CACHE_CONTROL,
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


def default_quota_for_actor(actor: Actor) -> int:
    return 0 if (actor.is_site_admin or actor.is_admin_agent) else db.DEFAULT_QUOTA_MB


def enforce_project_quota(conn: sqlite3.Connection, slug: str, incoming_bytes: int = 0) -> int | None:
    """Return remaining quota bytes (or None if unlimited). Raises 413 if quota would be exceeded."""
    row = conn.execute("SELECT storage_quota_mb FROM projects WHERE slug = ?", (slug,)).fetchone()
    quota_mb = int(row["storage_quota_mb"]) if row and row["storage_quota_mb"] is not None else db.DEFAULT_QUOTA_MB
    if quota_mb <= 0:
        return None
    quota_bytes = quota_mb * 1024 * 1024
    used = db.project_storage_bytes(slug)
    if used + incoming_bytes > quota_bytes:
        used_mb = used / (1024 * 1024)
        raise HTTPException(
            413,
            f"Storage quota exceeded for '{slug}' ({used_mb:.1f} MB used of {quota_mb} MB limit). "
            "Delete older reviews or ask the server admin to increase this game's quota.",
        )
    return max(0, quota_bytes - used)


def check_data_url_quota(conn: sqlite3.Connection, slug: str, data_url: str | None) -> None:
    if not data_url:
        return
    _, _, b64 = data_url.partition(",")
    est_bytes = (len(b64) * 3) // 4
    if est_bytes > db.MAX_DATA_URL_BYTES:
        raise HTTPException(
            413,
            f"Image attachment exceeds maximum allowed size ({db.MAX_DATA_URL_BYTES // (1024 * 1024)} MB).",
        )
    enforce_project_quota(conn, slug, est_bytes)


async def write_upload_limited(
    up: UploadFile,
    dest: Path,
    max_file_bytes: int,
    remaining_quota_bytes: int | None,
    quota_mb: int,
    slug: str,
) -> int:
    """Stream UploadFile to disk while enforcing per-file and per-project limits without blocking the event loop."""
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
                        f"File '{up.filename or dest.name}' exceeds the {db.MAX_FILE_MB} MB single-file upload limit.",
                    )
                if remaining_quota_bytes is not None and written > remaining_quota_bytes:
                    raise HTTPException(
                        413,
                        f"Storage quota exceeded for '{slug}' ({quota_mb} MB limit). "
                        "Delete older reviews or ask the server admin to increase this game's quota.",
                    )
                await asyncio.to_thread(fh.write, chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return written
