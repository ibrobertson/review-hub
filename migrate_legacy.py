#!/usr/bin/env python3
"""Import legacy static ~/Review/<game>/ galleries into a running Review Hub server.

Usage:
    python3 migrate_legacy.py ~/Review/my-game --hub http://localhost:8085 --game "My Game"

Stdlib only. Idempotent: skips reviews whose ID already exists on the hub.
"""
from __future__ import annotations

import argparse
import html
import json
import mimetypes
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

MEDIA_SKIP = {"index.html", "review.json"}


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "game"


def encode_multipart(fields: dict[str, str], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = f"----ReviewHub{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
        chunks.append(v.encode("utf-8") + b"\r\n")
    for field, filename, data, ctype in files:
        safe = filename.replace("\r", "").replace("\n", "").replace('"', "_")
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(f'Content-Disposition: form-data; name="{field}"; filename="{safe}"\r\n'.encode())
        chunks.append(f"Content-Type: {ctype}\r\n\r\n".encode())
        chunks.append(data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _auth_headers(api_key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = dict(extra or {})
    if api_key:
        headers["X-API-Key"] = api_key
    return headers


def http_json(url: str, data: dict | None = None, api_key: str = "") -> dict:
    body = json.dumps(data).encode("utf-8") if data is not None else None
    headers = _auth_headers(api_key, {"Content-Type": "application/json"} if body is not None else None)
    req = urllib.request.Request(
        url,
        data=body,
        headers=headers,
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_captions_from_html(index_html: Path) -> dict[str, str]:
    if not index_html.exists():
        return {}
    text = index_html.read_text(encoding="utf-8", errors="replace")
    caps: dict[str, str] = {}
    for fig in re.finditer(r"<figure\b[^>]*>(.*?)</figure>", text, re.S):
        block = fig.group(1)
        m_src = re.search(r'(?:src|href)="([^"]+)"', block)
        m_cap = re.search(r"<figcaption[^>]*>(.*?)</figcaption>", block, re.S)
        if not m_src or not m_cap:
            continue
        fname = Path(html.unescape(m_src.group(1))).name
        cap = re.sub(r"<button\b.*?</button>", "", m_cap.group(1), flags=re.S)
        cap = re.sub(r"<[^>]+>", "", cap).strip()
        if fname and cap:
            caps[fname] = html.unescape(cap)
    return caps


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("source", help="Path to legacy game folder (e.g., ~/Review/my-game)")
    ap.add_argument("--hub", default="http://localhost:8085", help="Review Hub base URL")
    ap.add_argument("--game", default="", help="Display name (default: title-cased folder name)")
    ap.add_argument(
        "--api-key",
        default=os.environ.get("REVIEW_HUB_API_KEY", ""),
        help="Review Hub Agent API key (default: $REVIEW_HUB_API_KEY)",
    )
    a = ap.parse_args()

    src = Path(a.source).expanduser().resolve()
    if not src.is_dir():
        sys.exit(f"Source directory not found: {src}")

    hub = a.hub.rstrip("/")
    slug = slugify(src.name)
    game_name = a.game or slug.replace("-", " ").title()

    # Check existing reviews so migration is idempotent
    existing_ids: set[str] = set()
    try:
        res = http_json(f"{hub}/api/reviews?project={urllib.parse.quote(slug)}", api_key=a.api_key)
        existing_ids = {r["id"] for r in res.get("reviews", [])}
    except urllib.error.URLError as exc:
        sys.exit(f"Could not reach Review Hub at {hub}: {exc}")

    # Load departments if present
    depts = None
    dept_file = src / "_site/departments.json"
    if dept_file.exists():
        depts = json.loads(dept_file.read_text(encoding="utf-8"))

    # Parse studio.js to see which reviews are currently waiting vs historical
    waiting_reviews: set[str] = set()
    studio_data: dict = {}
    studio_js = src / "studio.js"
    if studio_js.exists():
        raw = studio_js.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"window\.STUDIO\s*=\s*(\{.*\})\s*;?\s*$", raw, re.S)
        if m:
            try:
                studio_data = json.loads(m.group(1))
                for att in studio_data.get("attention", []):
                    if att.get("review"):
                        waiting_reviews.add(att["review"])
            except ValueError:
                pass

    review_dirs = sorted(
        d for d in src.iterdir()
        if d.is_dir() and not d.name.startswith("_") and ((d / "review.json").exists() or (d / "index.html").exists())
    )
    print(f"Found {len(review_dirs)} legacy review folders in {src}")

    # Track newest reviews (latest 4 or ones referenced by studio.js) as needs_review if unanswered; older rounds as approved/answered
    imported = 0
    skipped = 0
    for idx, d in enumerate(review_dirs):
        rid = d.name
        if rid in existing_ids:
            skipped += 1
            continue

        rj = d / "review.json"
        if rj.exists():
            meta = json.loads(rj.read_text(encoding="utf-8"))
        else:
            meta = {"folder": rid, "title": rid, "time": rid[:10] + " 00:00", "dept": "unsorted", "note": "", "questions": []}

        caps = parse_captions_from_html(d / "index.html")
        created_at = str(meta.get("time") or rid[:10] + " 00:00").replace(" ", "T")
        if len(created_at) == 16:
            created_at += ":00Z"

        # Mark reviews waiting on user (or the newest couple with questions) as needs_review; older completed rounds as approved
        is_recent = idx >= max(0, len(review_dirs) - 3)
        if rid in waiting_reviews or (is_recent and meta.get("questions")):
            status = "needs_review"
        else:
            status = "approved"

        payload_meta = {
            "id": rid,
            "project": game_name,
            "project_slug": slug,
            "title": meta.get("title") or rid,
            "dept": meta.get("dept") or "unsorted",
            "note": meta.get("note") or "",
            "questions": meta.get("questions") or [],
            "captions": caps,
            "status": status,
            "created_at": created_at,
            "departments": depts,
        }

        upload_files: list[tuple[str, str, bytes, str]] = []
        for f in sorted(d.iterdir()):
            if f.is_file() and f.name not in MEDIA_SKIP:
                ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                upload_files.append(("files", f.name, f.read_bytes(), ctype))
        att_dir = d / "files"
        if att_dir.is_dir():
            for f in sorted(att_dir.iterdir()):
                if f.is_file():
                    ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                    upload_files.append(("attachments", f.name, f.read_bytes(), ctype))

        body, ctype_hdr = encode_multipart({"metadata": json.dumps(payload_meta)}, upload_files)
        req = urllib.request.Request(
            f"{hub}/api/reviews",
            data=body,
            headers=_auth_headers(a.api_key, {"Content-Type": ctype_hdr}),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                resp.read()
            imported += 1
            print(f"  [ok] {rid} ({len(upload_files)} files, {status})")
        except urllib.error.HTTPError as exc:
            print(f"  [err] {rid}: HTTP {exc.code} {exc.read().decode('utf-8', 'replace')[:200]}", file=sys.stderr)

    # Publish studio board & roadmap HTML if present
    roadmap_html = ""
    rm_path = src / "roadmap.html"
    if rm_path.exists():
        raw_rm = rm_path.read_text(encoding="utf-8", errors="replace")
        m_plan = re.search(r'<h2 id="plan">The plan</h2>(.*?)<script', raw_rm, re.S)
        if m_plan:
            roadmap_html = m_plan.group(1).strip()

    if studio_data:
        http_json(
            f"{hub}/api/projects/{urllib.parse.quote(slug)}/board",
            {
                "name": game_name,
                "departments": depts,
                "board": studio_data,
                "roadmap_html": roadmap_html,
            },
            api_key=a.api_key,
        )
        print(f"Published studio board + roadmap for {game_name}")

    print(f"Done: {imported} imported, {skipped} already present.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
