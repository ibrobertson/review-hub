#!/usr/bin/env python3
"""Local stdio MCP server for ReviewStudio (stdlib-only, zero pip dependencies).

Gives any MCP-capable agent (Claude Code, Antigravity, OpenCode, Codex) native
tools to coordinate team checkouts, read/ack inbox items, mint WO numbers,
reply, file tickets, and upload reviews with local media files.

Config (env or ~/.config/claude-gamedev-kit/hosts.env):
    REVIEW_HUB_URL=https://your-hub.example.com
    REVIEW_HUB_API_KEY=rhk_...

MCP client config example:
    {
      "mcpServers": {
        "review-studio": {
          "command": "python3",
          "args": ["/path/to/claude-gamedev-kit/tools/review_hub_mcp.py"]
        }
      }
    }
"""
from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

MCP_PROTOCOL_VERSION = "2025-03-26"


def _load_config() -> tuple[str, str]:
    url = os.environ.get("REVIEW_HUB_URL", "").strip()
    key = os.environ.get("REVIEW_HUB_API_KEY", "").strip()
    if not url or not key:
        hosts = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "claude-gamedev-kit/hosts.env"
        if hosts.is_file():
            for raw in hosts.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[len("export "):].strip()
                k, sep, v = line.partition("=")
                if not sep:
                    continue
                k = k.strip()
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                else:
                    v = v.split("#", 1)[0].strip()
                if k == "REVIEW_HUB_URL" and not url:
                    url = v
                elif k == "REVIEW_HUB_API_KEY" and not key:
                    key = v
    return url.rstrip("/"), key


def _headers(api_key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    h = {"Accept": "application/json"}
    if api_key:
        h["X-API-Key"] = api_key
    if extra:
        h.update(extra)
    return h


def _post_remote_mcp(hub: str, api_key: str, method: str, params: dict[str, Any] | None = None, req_id: Any = 1) -> dict[str, Any]:
    body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}).encode("utf-8")
    req = urllib.request.Request(
        f"{hub}/mcp",
        data=body,
        headers=_headers(api_key, {"Content-Type": "application/json"}),
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _encode_multipart(fields: dict[str, str], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = f"----rhMCP{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, val in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode("utf-8")
        )
    for field_name, fname, data, ctype in files:
        safe = fname.replace("\r", "").replace("\n", "").replace('"', "_")
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field_name}\"; filename=\"{safe}\"\r\n"
            f"Content-Type: {ctype}\r\n\r\n".encode("utf-8")
            + data
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _detect_branch_and_pr(cwd: Path | None = None) -> tuple[str, str]:
    branch, pr_url = "", ""
    run_cwd = str(cwd) if cwd else None
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, check=True, timeout=5, cwd=run_cwd,
        ).stdout.strip()
        if out not in ("HEAD", "main", "master"):
            branch = out
    except Exception:
        pass
    if shutil.which("gh"):
        try:
            r = subprocess.run(
                ["gh", "pr", "view", "--json", "url", "-q", ".url"],
                capture_output=True, text=True, timeout=10, cwd=run_cwd,
            )
            if r.returncode == 0 and r.stdout.strip().startswith("http"):
                pr_url = r.stdout.strip()
        except Exception:
            pass
    return branch, pr_url


LOCAL_CREATE_REVIEW_TOOL: dict[str, Any] = {
    "name": "create_review",
    "description": "Upload a new review (or new round) to ReviewStudio with local media/attachment file paths, captions, questions, and git branch/PR metadata.",
    "inputSchema": {
        "type": "object",
        "required": ["project", "title", "dept"],
        "properties": {
            "project": {"type": "string", "description": "Game name or project slug."},
            "title": {"type": "string"},
            "dept": {"type": "string", "description": "Department id (design, engineering, art, audio, qa, etc.)."},
            "note": {"type": "string", "default": ""},
            "agent": {"type": "string", "default": ""},
            "work_order": {"type": "string", "default": ""},
            "thread_key": {"type": "string", "default": ""},
            "round_label": {"type": "string", "default": ""},
            "supersede_previous": {"type": "boolean", "default": False},
            "branch": {"type": "string", "default": ""},
            "pr_url": {"type": "string", "default": ""},
            "repo_dir": {"type": "string", "default": "", "description": "Optional local git repo path for auto-detecting branch/PR."},
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Local paths to primary media files (PNG, MP4, WAV, GLB, MD, TXT, etc.).",
            },
            "attachments": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Local paths to reference attachments.",
            },
            "captions": {"type": "object", "additionalProperties": {"type": "string"}},
            "subjects": {"type": "object", "additionalProperties": {"type": "string"}},
            "questions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "q": {"type": "string"},
                        "options": {"type": "array", "items": {"type": "string"}},
                        "proposal": {"type": "integer"},
                    },
                },
            },
        },
    },
}


def _handle_local_create_review(hub: str, api_key: str, args: dict[str, Any]) -> dict[str, Any]:
    for req_field in ("project", "title", "dept"):
        if not str(args.get(req_field) or "").strip():
            raise ValueError(f"Missing required argument: {req_field}")
    upload_files: list[tuple[str, str, bytes, str]] = []
    for field_name, key in (("files", "files"), ("attachments", "attachments")):
        for raw_path in args.get(key) or []:
            p = Path(str(raw_path)).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"File not found: {p}")
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            upload_files.append((field_name, p.name, p.read_bytes(), ctype))
    repo_dir = Path(str(args["repo_dir"])).expanduser() if args.get("repo_dir") else None
    auto_branch, auto_pr = _detect_branch_and_pr(repo_dir)
    meta = {
        "project": str(args["project"]).strip(),
        "title": str(args["title"]).strip(),
        "dept": str(args["dept"]).strip(),
        "note": args.get("note", ""),
        "agent": args.get("agent", ""),
        "work_order": args.get("work_order", ""),
        "thread_key": args.get("thread_key", ""),
        "round_label": args.get("round_label", ""),
        "supersede_previous": bool(args.get("supersede_previous", False)),
        "branch": args.get("branch") or auto_branch,
        "pr_url": args.get("pr_url") or auto_pr,
        "captions": args.get("captions") or {},
        "subjects": args.get("subjects") or {},
        "questions": args.get("questions") or [],
    }
    body, ctype_hdr = _encode_multipart({"metadata": json.dumps(meta)}, upload_files)
    req = urllib.request.Request(
        f"{hub}/api/reviews",
        data=body,
        headers=_headers(api_key, {"Content-Type": ctype_hdr}),
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _write_msg(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def main() -> int:
    hub, hub_key = _load_config()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except Exception:
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        if not isinstance(payload, dict):
            _write_msg({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            continue
        is_notification = "id" not in payload
        req_id = payload.get("id")
        method = str(payload.get("method") or "")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

        if is_notification or method.startswith("notifications/"):
            # JSON-RPC 2.0 notifications MUST NOT receive a response.
            continue
        if method == "initialize":
            _write_msg({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "review-studio-local", "version": "1.14.0"},
                },
            })
            continue
        if method == "ping":
            _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {}})
            continue
        if not hub:
            _write_msg({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": "REVIEW_HUB_URL is not configured (set env or ~/.config/claude-gamedev-kit/hosts.env)"},
            })
            continue

        try:
            if method == "tools/list":
                remote = _post_remote_mcp(hub, hub_key, "tools/list", {}, req_id=req_id)
                if "error" in remote:
                    remote["id"] = req_id
                    _write_msg(remote)
                else:
                    tools = list((remote.get("result") or {}).get("tools") or [])
                    tools.append(LOCAL_CREATE_REVIEW_TOOL)
                    _write_msg({"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}})
            elif method == "tools/call":
                name = str(params.get("name") or "")
                args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                if name == "create_review":
                    res = _handle_local_create_review(hub, hub_key, args)
                    _write_msg({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(res, indent=2)}],
                            "structuredContent": res,
                            "isError": False,
                        },
                    })
                else:
                    remote = _post_remote_mcp(hub, hub_key, "tools/call", params, req_id=req_id)
                    remote["id"] = req_id
                    _write_msg(remote)
            else:
                _write_msg({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", "replace")
            if method == "tools/call":
                _write_msg({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"HTTP {exc.code}: {err_body}"}],
                        "isError": True,
                    },
                })
            else:
                _write_msg({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": f"HTTP {exc.code}: {err_body[:300]}"},
                })
        except Exception as exc:
            if method == "tools/call":
                _write_msg({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                })
            else:
                _write_msg({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32000, "message": f"Error: {exc}"},
                })
    return 0


if __name__ == "__main__":
    sys.exit(main())
