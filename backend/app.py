"""Review Hub — FastAPI + SQLite backend entrypoint for multi-agent creative & engineering reviews."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
import io
import mimetypes
import os
from pathlib import Path
import subprocess
import tarfile
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipResponder
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backup import backup_dir, nightly_loop
import claims
import community
from db import init_db, utc_now
import events
import mcp_http
import notifications
import replies
from routers import auth_admin, projects, reviews, tickets_inbox
from schemas import InboxAckIn, TicketCreate
from security import safe_resolve_under

VERSION = os.environ.get("REVIEW_HUB_VERSION", "1.14.0")
STATIC_DIR = Path(os.environ.get("REVIEW_HUB_STATIC", Path(__file__).resolve().parent.parent / "frontend" / "dist"))
# The public starter kit (kit/ in the repo), served as /kit.tar.gz.
KIT_DIR = Path(os.environ.get("REVIEW_HUB_KIT", Path(__file__).resolve().parent.parent / "kit"))
AGENT_GUIDE_PATH = Path(__file__).resolve().parent / "agent_guide.md"


@asynccontextmanager
async def _lifespan(application: FastAPI):
    init_db()
    community.init_community()
    backup_task = None
    if backup_dir() is not None:
        backup_task = asyncio.create_task(nightly_loop())
        application.state.backup_task = backup_task
    try:
        yield
    finally:
        if backup_task is not None:
            backup_task.cancel()
            try:
                await backup_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Review Hub", version=VERSION, lifespan=_lifespan)

_cors_raw = os.environ.get("REVIEW_HUB_CORS_ORIGINS", "").strip()
if _cors_raw:
    _cors_origins = [o.strip() for o in _cors_raw.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )


# ---- Compression & security headers ----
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


def _accepts_gzip(header_val: str) -> bool:
    for part in (header_val or "").split(","):
        tok, *params = [p.strip().lower() for p in part.split(";")]
        if tok == "gzip":
            for p in params:
                if p.startswith("q="):
                    try:
                        if float(p[2:]) <= 0.0:
                            return False
                    except ValueError:
                        pass
            return True
    return False


class SelectiveGZipMiddleware:
    def __init__(self, app: ASGIApp, minimum_size: int = 1024, compresslevel: int = 6) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _accepts_gzip(Headers(scope=scope).get("accept-encoding", "")):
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


# ---- Public endpoints: health, agent guide, starter kit ----

@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "version": VERSION, "time": utc_now()}


def _public_base_url(request: Request) -> str:
    return os.environ.get("REVIEW_HUB_PUBLIC_URL", "").strip().rstrip("/") or str(request.base_url).rstrip("/")


def _load_agent_guide() -> str:
    try:
        return AGENT_GUIDE_PATH.read_text(encoding="utf-8")
    except OSError:
        return "# Review Hub — Agent Entrypoint & API Guide\n\n**Base URL:** `{BASE_URL}`\n"


@app.get("/api/agent-guide", response_class=PlainTextResponse)
@app.get("/agent-guide.md", response_class=PlainTextResponse)
def agent_guide(request: Request) -> str:
    # Public on purpose: it holds no secrets, and newcomers need it before they have a key.
    return _load_agent_guide().replace("{BASE_URL}", _public_base_url(request))


_KIT_SKIP_DIRS = {".git", "__pycache__", ".lanes", "node_modules"}
_KIT_PREFIX = "claude-gamedev-kit"
_kit_cache: dict[tuple[str, tuple[tuple[str, int, int], ...]], bytes] = {}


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
    sig: list[tuple[str, int, int]] = []
    for f in files:
        st = f.stat()
        sig.append((f.relative_to(KIT_DIR).as_posix(), st.st_size, st.st_mtime_ns))
    cache_key = (base_url, tuple(sig))
    cached = _kit_cache.get(cache_key)
    if cached is not None:
        return cached
    entries: list[tuple[str, bytes, int, int]] = []
    manifest: list[str] = []
    for f in files:
        rel = f.relative_to(KIT_DIR).as_posix()
        data = f.read_bytes()
        st = f.stat()
        manifest.append(f"{hashlib.sha256(data).hexdigest()}  {rel}")
        entries.append((rel, data, int(st.st_mtime), 0o755 if f.suffix == ".sh" else 0o644))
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
        for rel, data, mtime, mode in entries:
            info = tarfile.TarInfo(f"{_KIT_PREFIX}/{rel}")
            info.size = len(data)
            info.mtime = mtime
            info.mode = mode
            tar.addfile(info, io.BytesIO(data))
        data = origin.encode("utf-8")
        info = tarfile.TarInfo(f"{_KIT_PREFIX}/.kit-origin")
        info.size = len(data)
        info.mtime = int(datetime.now(timezone.utc).timestamp())
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(data))
    result = buf.getvalue()
    if len(_kit_cache) >= 8:
        _kit_cache.clear()
    _kit_cache[cache_key] = result
    return result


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


# ---- MCP handlers & domain routers ----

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


mcp_http.register_handlers({
    "list_projects": lambda a, req: projects.list_projects(req),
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
    "get_inbox": lambda a, req: tickets_inbox.get_inbox(
        req,
        project=str(a.get("project", "all")),
        include_collected=_parse_bool_arg(a.get("include_collected"), False),
        mine=_parse_bool_arg(a.get("mine"), True),
    ),
    "ack_inbox": lambda a, req: tickets_inbox.ack_inbox(InboxAckIn(**a), req),
    "get_review": lambda a, req: reviews.get_review(str(a["review_id"]), req),
    "post_reply": lambda a, req: replies.create_reply(
        replies.ReplyIn(**{**a, "target_id": str(a["target_id"])} if "target_id" in a else a),
        req,
    ),
    "file_ticket": lambda a, req: tickets_inbox.create_ticket(TicketCreate(**a), req),
})

app.include_router(auth_admin.router)
app.include_router(projects.router)
app.include_router(reviews.router)
app.include_router(tickets_inbox.router)
app.include_router(events.router)
app.include_router(community.router)
app.include_router(replies.router)
app.include_router(notifications.router)
app.include_router(claims.router)
app.include_router(mcp_http.router)


# ---- Serve built React SPA ----

if STATIC_DIR.is_dir():
    static_root = STATIC_DIR.resolve()
    assets_dir = static_root / "assets"
    assets_root = assets_dir.resolve()

    @app.get("/assets/{asset_path:path}")
    def serve_asset(asset_path: str, request: Request) -> FileResponse:
        """Built JS/CSS. File names carry a content hash, so browsers keep them for a year."""
        target = safe_resolve_under(assets_root, asset_path)
        if not target or not target.is_file():
            raise HTTPException(404, "Not found")
        headers = {"Cache-Control": "public, max-age=31536000, immutable", "Vary": "Accept-Encoding"}
        mime, _ = mimetypes.guess_type(str(target))
        gz = target.with_name(target.name + ".gz")
        if _accepts_gzip(request.headers.get("accept-encoding", "")) and gz.is_file():
            headers["Content-Encoding"] = "gzip"
            return FileResponse(gz, media_type=mime or "application/octet-stream", headers=headers)
        return FileResponse(target, media_type=mime or "application/octet-stream", headers=headers)

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str) -> FileResponse:
        if full_path.startswith("api/"):
            raise HTTPException(404, "API endpoint not found")
        if full_path:
            candidate = safe_resolve_under(static_root, full_path)
            if candidate and candidate.is_file():
                return FileResponse(candidate)
        # index.html names the current assets: always check for a newer one after a deploy.
        return FileResponse(static_root / "index.html", headers={"Cache-Control": "no-cache"})
