"""SQLite schema and helpers for Review Hub."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

DATA_DIR = Path(os.environ.get("REVIEW_HUB_DATA", "/data"))
DB_PATH = DATA_DIR / "review_hub.db"
UPLOADS_DIR = DATA_DIR / "uploads"
REDLINES_DIR = DATA_DIR / "redlines"
TICKETS_DIR = DATA_DIR / "tickets"

DEFAULT_DEPARTMENTS = [
    {"id": "design", "name": "Design", "agents": ["designer"]},
    {"id": "engineering", "name": "Engineering", "agents": ["gameplay-engineer"]},
    {"id": "systems", "name": "Systems", "agents": ["systems-engineer"]},
    {"id": "art", "name": "Art", "agents": ["artist", "art-director"]},
    {"id": "tech-art", "name": "Tech art", "agents": ["tech-artist"]},
    {"id": "audio", "name": "Audio", "agents": ["sound-designer"]},
    {"id": "qa", "name": "QA", "agents": ["qa", "code-reviewer"]},
    {"id": "pipeline", "name": "Pipeline", "agents": []},
    {"id": "release", "name": "Release", "agents": ["producer"]},
]

SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS projects (
    slug TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    departments_json TEXT NOT NULL,
    board_json TEXT NOT NULL DEFAULT '{}',
    roadmap_html TEXT NOT NULL DEFAULT '',
    board_updated_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reviews (
    id TEXT PRIMARY KEY,
    project_slug TEXT NOT NULL REFERENCES projects(slug) ON DELETE CASCADE,
    thread_key TEXT NOT NULL DEFAULT '',
    round_label TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    dept TEXT NOT NULL DEFAULT 'general',
    agent TEXT NOT NULL DEFAULT '',
    work_order TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'needs_review',
    questions_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reviews_project ON reviews(project_slug, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reviews_thread ON reviews(project_slug, thread_key);

CREATE TABLE IF NOT EXISTS media_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id TEXT NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    kind TEXT NOT NULL,
    caption TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    thumb_path TEXT NOT NULL DEFAULT '',
    is_attachment INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_media_review ON media_items(review_id, sort_order);

CREATE TABLE IF NOT EXISTS feedback_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id TEXT NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
    answers_json TEXT NOT NULL DEFAULT '[]',
    general_comment TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL DEFAULT 'answered',
    collected_at TEXT,
    collected_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_review ON feedback_entries(review_id, created_at DESC);

CREATE TABLE IF NOT EXISTS redlines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id TEXT NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
    media_id INTEGER REFERENCES media_items(id) ON DELETE SET NULL,
    media_filename TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'image_redline',
    timestamp_sec REAL,
    annotations_json TEXT NOT NULL DEFAULT '[]',
    overall_comment TEXT NOT NULL DEFAULT '',
    rendered_path TEXT NOT NULL DEFAULT '',
    base_frame_path TEXT NOT NULL DEFAULT '',
    collected_at TEXT,
    collected_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_redlines_review ON redlines(review_id, created_at DESC);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_slug TEXT NOT NULL REFERENCES projects(slug) ON DELETE CASCADE,
    item_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    ref_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    why TEXT NOT NULL DEFAULT '',
    review_id TEXT NOT NULL DEFAULT '',
    options_json TEXT NOT NULL DEFAULT '[]',
    proposal_index INTEGER NOT NULL DEFAULT -1,
    status TEXT NOT NULL DEFAULT 'pending',
    answer TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    collected_at TEXT,
    collected_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_slug, item_key)
);
CREATE INDEX IF NOT EXISTS idx_decisions_project ON decisions(project_slug, status);

CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY,
    project_slug TEXT NOT NULL REFERENCES projects(slug) ON DELETE CASCADE,
    title TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'task',
    area TEXT NOT NULL DEFAULT 'unsure',
    priority TEXT NOT NULL DEFAULT 'soon',
    milestone TEXT NOT NULL DEFAULT 'producer decides',
    details TEXT NOT NULL DEFAULT '',
    review_id TEXT NOT NULL DEFAULT '',
    media_filename TEXT NOT NULL DEFAULT '',
    attachment_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'inbox',
    filed_as TEXT NOT NULL DEFAULT '',
    collected_at TEXT,
    collected_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tickets_project ON tickets(project_slug, created_at DESC);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'friend',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    key_prefix TEXT NOT NULL,
    key_hash TEXT NOT NULL UNIQUE,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    last_used_at TEXT NOT NULL DEFAULT '',
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_grants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope_type TEXT NOT NULL,
    project_slug TEXT NOT NULL DEFAULT '',
    scope_value TEXT NOT NULL,
    permission TEXT NOT NULL DEFAULT 'commenter',
    created_at TEXT NOT NULL,
    UNIQUE(user_id, scope_type, project_slug, scope_value)
);
CREATE INDEX IF NOT EXISTS idx_grants_user ON user_grants(user_id);

CREATE TABLE IF NOT EXISTS share_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL DEFAULT '',
    scope_type TEXT NOT NULL,
    project_slug TEXT NOT NULL DEFAULT '',
    scope_value TEXT NOT NULL,
    permission TEXT NOT NULL DEFAULT 'commenter',
    expires_at TEXT NOT NULL DEFAULT '',
    revoked INTEGER NOT NULL DEFAULT 0,
    use_count INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_shares_scope ON share_links(scope_type, scope_value);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    REDLINES_DIR.mkdir(parents=True, exist_ok=True)
    TICKETS_DIR.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        _ensure_column(conn, "redlines", "base_frame_path", "TEXT NOT NULL DEFAULT ''")
        _ensure_column(conn, "tickets", "attachment_path", "TEXT NOT NULL DEFAULT ''")
        # Auth / author / advisory columns on feedback_entries and redlines
        for tbl in ("feedback_entries", "redlines"):
            _ensure_column(conn, tbl, "author_name", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(conn, tbl, "author_user_id", "INTEGER")
            _ensure_column(conn, tbl, "author_role", "TEXT NOT NULL DEFAULT 'owner'")
            _ensure_column(conn, tbl, "advisory", "INTEGER NOT NULL DEFAULT 0")
            _ensure_column(conn, tbl, "forwarded_at", "TEXT")


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_project(
    conn: sqlite3.Connection,
    slug: str,
    name: str | None = None,
    departments: list[dict] | None = None,
) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
    if row:
        if name and name != row["name"]:
            conn.execute("UPDATE projects SET name = ? WHERE slug = ?", (name, slug))
        if departments:
            conn.execute(
                "UPDATE projects SET departments_json = ? WHERE slug = ?",
                (json.dumps(departments), slug),
            )
        return conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
    display = name or slug.replace("-", " ").title()
    depts = departments or DEFAULT_DEPARTMENTS
    conn.execute(
        """INSERT INTO projects (slug, name, description, departments_json, created_at)
           VALUES (?, ?, '', ?, ?)""",
        (slug, display, json.dumps(depts), utc_now()),
    )
    return conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
