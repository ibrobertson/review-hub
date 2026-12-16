"""Built-in Streamable HTTP MCP endpoint (/mcp) for ReviewStudio agents (zero extra dependencies)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Callable
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from auth import require_authenticated, resolve_actor
from db import get_conn

logger = logging.getLogger("review_hub.mcp")
router = APIRouter()

MCP_PROTOCOL_VERSION = "2025-03-26"
_handlers: dict[str, Callable[[dict[str, Any], Request], Any]] = {}


def register_handlers(handlers: dict[str, Callable[[dict[str, Any], Request], Any]]) -> None:
    _handlers.clear()
    _handlers.update(handlers)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_projects",
        "description": "List games/projects accessible to this API key with Needs-You and active checkout counts.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "list_claims",
        "description": "List active work checkouts (reviews, tickets, work orders) for a game so you can avoid overlap.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Project slug (or 'all').", "default": "all"},
                "state": {"type": "string", "enum": ["active", "in_review", "completed", "released", "expired", "all"], "default": "active"},
            },
        },
    },
    {
        "name": "claim_work",
        "description": "Atomically check out a review, ticket, or work order (24h renewable lease). Returns 409 if already held, plus non-blocking path_warnings if declared paths overlap another active checkout.",
        "inputSchema": {
            "type": "object",
            "required": ["project_slug", "target_type", "target_id"],
            "properties": {
                "project_slug": {"type": "string"},
                "target_type": {"type": "string", "enum": ["review", "ticket", "wo"]},
                "target_id": {"type": "string", "description": "Review ID, Ticket ID, or WO-###."},
                "work_order": {"type": "string", "default": ""},
                "dept": {"type": "string", "default": ""},
                "agent_name": {"type": "string", "default": ""},
                "branch": {"type": "string", "default": ""},
                "pr_url": {"type": "string", "default": ""},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Optional repo paths/folders this task will edit (for overlap warnings)."},
                "note": {"type": "string", "default": ""},
                "lease_hours": {"type": "integer", "default": 24},
                "strict_paths": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "heartbeat_claim",
        "description": "Extend an active checkout lease by 24h and optionally update branch, PR URL, paths, note, or state.",
        "inputSchema": {
            "type": "object",
            "required": ["claim_id"],
            "properties": {
                "claim_id": {"type": "integer"},
                "branch": {"type": "string"},
                "pr_url": {"type": "string"},
                "paths": {"type": "array", "items": {"type": "string"}},
                "note": {"type": "string"},
                "agent_name": {"type": "string"},
                "state": {"type": "string", "enum": ["active", "in_review"]},
                "lease_hours": {"type": "integer", "default": 24},
            },
        },
    },
    {
        "name": "release_claim",
        "description": "Release a checkout back to the team pool.",
        "inputSchema": {
            "type": "object",
            "required": ["claim_id"],
            "properties": {"claim_id": {"type": "integer"}},
        },
    },
    {
        "name": "complete_claim",
        "description": "Mark a checkout completed (e.g., after its branch/PR is merged).",
        "inputSchema": {
            "type": "object",
            "required": ["claim_id"],
            "properties": {"claim_id": {"type": "integer"}},
        },
    },
    {
        "name": "next_work_order",
        "description": "Atomically mint the next sequential WO-### ID for a game so teammates on separate branches never collide.",
        "inputSchema": {
            "type": "object",
            "required": ["project_slug"],
            "properties": {"project_slug": {"type": "string"}},
        },
    },
    {
        "name": "get_inbox",
        "description": "Fetch uncollected human feedback, redlines, decisions, tickets, and replies. Set mine=true in team games to collect only items routed to your checkouts/reviews (unclaimed tickets are listed separately).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "default": "all"},
                "mine": {"type": "boolean", "default": True},
                "include_collected": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "ack_inbox",
        "description": "Acknowledge collected inbox items so they aren't picked up again.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "feedback_ids": {"type": "array", "items": {"type": "integer"}},
                "redline_ids": {"type": "array", "items": {"type": "integer"}},
                "decision_ids": {"type": "array", "items": {"type": "integer"}},
                "ticket_ids": {"type": "array", "items": {"type": "string"}},
                "reply_ids": {"type": "array", "items": {"type": "integer"}},
                "collected_by": {"type": "string", "default": "producer"},
            },
        },
    },
    {
        "name": "get_review",
        "description": "Fetch full review detail including media, feedback history, redlines, branch/PR link, and active checkout.",
        "inputSchema": {
            "type": "object",
            "required": ["review_id"],
            "properties": {"review_id": {"type": "string"}},
        },
    },
    {
        "name": "post_reply",
        "description": "Post an agent reply under a feedback entry, redline, or ticket.",
        "inputSchema": {
            "type": "object",
            "required": ["target_type", "target_id", "body"],
            "properties": {
                "target_type": {"type": "string", "enum": ["feedback", "redline", "ticket"]},
                "target_id": {"type": "string"},
                "body": {"type": "string"},
            },
        },
    },
    {
        "name": "file_ticket",
        "description": "File a new bug/task/idea ticket on a project.",
        "inputSchema": {
            "type": "object",
            "required": ["project_slug", "title"],
            "properties": {
                "project_slug": {"type": "string"},
                "title": {"type": "string"},
                "type": {"type": "string", "default": "task"},
                "area": {"type": "string", "default": "unsure"},
                "priority": {"type": "string", "default": "soon"},
                "milestone": {"type": "string", "default": "producer decides"},
                "details": {"type": "string", "default": ""},
                "review_id": {"type": "string", "default": ""},
            },
        },
    },
]


def _rpc_ok(req_id: Any, result: Any) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result})


def _rpc_err(req_id: Any, code: int, message: str, data: Any = None) -> JSONResponse:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "error": err})


def _check_mcp_origin(request: Request) -> None:
    """Validate Origin header on cookie-authenticated requests to prevent DNS rebinding / CSRF."""
    origin = request.headers.get("origin", "").strip()
    if not origin:
        return
    origin_host = (urlparse(origin).netloc or "").lower()
    req_host = (request.headers.get("host") or request.url.netloc or "").lower()
    if not origin_host or origin_host != req_host:
        raise HTTPException(403, "Cross-origin MCP requests are not permitted")


@router.post("/mcp")
async def mcp_endpoint(request: Request) -> Response:
    """Streamable HTTP JSON-RPC 2.0 endpoint for MCP-capable agents (uses X-API-Key auth)."""
    def _auth() -> Any:
        with get_conn() as conn:
            actor = resolve_actor(request, conn)
            require_authenticated(actor)
            return actor

    actor = await asyncio.to_thread(_auth)
    if actor.kind == "share":
        raise HTTPException(403, "Share links cannot access the MCP endpoint")
    if actor.kind in ("owner", "friend"):
        _check_mcp_origin(request)
        ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype and ctype != "application/json":
            raise HTTPException(415, "Content-Type must be application/json")

    try:
        payload = await request.json()
    except Exception:
        return _rpc_err(None, -32700, "Invalid JSON")

    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return _rpc_err(payload.get("id") if isinstance(payload, dict) else None, -32600, "Invalid JSON-RPC request")

    has_id = "id" in payload and payload.get("id") is not None
    req_id = payload.get("id")
    method = str(payload.get("method") or "")
    raw_params = payload.get("params")
    if raw_params is not None and not isinstance(raw_params, dict):
        if not has_id:
            return Response(status_code=202)
        return _rpc_err(req_id, -32602, "params must be an object")
    params = raw_params or {}

    # JSON-RPC 2.0 notifications have no id and MUST NOT receive a response body
    if not has_id or method.startswith("notifications/"):
        return Response(status_code=202)

    if method == "initialize":
        return _rpc_ok(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "review-studio", "version": os.environ.get("REVIEW_HUB_VERSION", "1.14.0")},
            },
        )
    if method == "ping":
        return _rpc_ok(req_id, {})
    if method == "tools/list":
        return _rpc_ok(req_id, {"tools": TOOLS})
    if method == "tools/call":
        name = str(params.get("name") or "")
        raw_args = params.get("arguments")
        if raw_args is not None and not isinstance(raw_args, dict):
            return _rpc_err(req_id, -32602, "arguments must be an object")
        args = raw_args or {}
        fn = _handlers.get(name)
        if not fn:
            return _rpc_err(req_id, -32601, f"Unknown tool: {name}")
        try:
            res = await asyncio.to_thread(fn, args, request)
            return _rpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps(res, indent=2)}],
                    "structuredContent": res,
                    "isError": False,
                },
            )
        except HTTPException as exc:
            detail = exc.detail
            text = json.dumps(detail) if isinstance(detail, (dict, list)) else str(detail)
            return _rpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": f"HTTP {exc.status_code}: {text}"}],
                    "isError": True,
                },
            )
        except (KeyError, ValueError, TypeError, ValidationError) as exc:
            return _rpc_err(req_id, -32602, f"Invalid arguments: {exc}")
        except Exception:
            logger.exception("Unhandled error in MCP tool %r", name)
            return _rpc_err(req_id, -32603, "Internal server error")

    return _rpc_err(req_id, -32601, f"Method not found: {method}")
