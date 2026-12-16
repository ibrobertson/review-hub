#!/usr/bin/env python3
"""send_review: put images/files in front of the user on their review machine.

Copies files into a dated folder on the review host and writes an index.html
gallery (captions, notes, click to enlarge), so the user opens one page.

    python send_review.py --game "Mend River" --dept art --topic "style tests" \
        --note "Three candidates from the game camera; pick one or mix." \
        a.png:"A - painterly" b.png:"B - stylised PBR" sheet.png

    -> review host: ~/Review/mend-river/2026-12-05-style-tests/index.html

Every review is a new folder named date-time-topic (never overwritten). Each game's
site also lives in its repo: run inside the game repo and the same pages go
to <repo>/reviews/ (or --archive DIR / REVIEW_ARCHIVE), so the review history
is versioned in git. The kit's REVIEW-SITE.md documents the whole site.
Subjects: several views of one thing go to the hub as one subject gallery by
starting their captions with the subject and " > ":
    fin_side.png:"Trout fins > side" fin_top.png:"Trout fins > top"
The review page shows one card per subject; clicking it opens that subject
full screen, one image at a time. Send each view as its own full-size image,
never a grid of small shots in one picture (those are for your own checks).
--attach adds files (textures, scripts) to the snapshot as links (repeatable:
--attach f1 --attach f2, or pass multiple files at the end; path:"caption"
review items are never swallowed into --attach).

Settings (env or flags): REVIEW_HOST (default from
~/.config/claude-gamedev-kit/hosts.env, else "review-pc"; "local" = this
machine), REVIEW_DIR (default "~/Review"). Copies with scp, so the host must
be reachable by name over SSH with keys. Prints the folder and the file://
URL of index.html as the last line. Stdlib only.

--dept (required when sending) puts the review in that department's area
(review-site/departments.json). Clips (.mp4, .webm; skills/video-capture)
play in the page.

Clicking an image opens it for marking up (red pen, highlighter, text,
comment; Esc closes); if anything was marked it downloads
redline_<folder>__<image>.png. Clip comments download as
redline_<folder>__<clip>.md. Collect them with `send_review.py --collect`.

Questions: --ask "Question || option || *proposal" (repeat) puts an answer
form on the page; the human picks, types, or ticks Pow Wow (talk it through
in chat instead). It downloads answers_<folder>.md; on the Reviews home,
Needs-you proposals and decisions download decisions_<stamp>.md.
`--collect` puts both in docs/studio/inbox/ with the tickets.

Tickets: every page has a "+ Ticket" button: title, type, area, priority,
milestone, details -> downloads ticket_<stamp>_<slug>.md. `--collect` also
copies new tickets into the game repo's docs/studio/inbox/ (run it inside
the game repo), where the producer files them in the backlog or roadmap.
`--board` publishes roadmap.html and studio.js (board.py --html): the
roadmap page (backlog summary, work orders, tickets, the plan), the
department numbers and the Needs-you list.

The site's code (menu, viewer, styles, indexer) is the kit's review-site/,
copied into each game's site as _site/ on every send or reindex.
`send_review.py --game ... --reindex [--archive DIR]` rebuilds the pages.

On the review machine, a tiny `review` command (in ~/.local/bin) opens the
newest gallery; `review all` the overview; `review list` / `review N` older ones. Its source is in
the kit's SETUP.md ("Review machine").
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

IMG = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
VID = {".mp4", ".webm"}   # short clips of mechanics (skills/video-capture)

# Review navigation. Every page carries <div id="rvnav"> and loads the game's
# shared ../reviews.js (a script, because file:// pages cannot fetch JSON), so
# old pages always list the newest reviews: a dropdown of all reviews, Older /
# Newer (also the arrow keys) and "All reviews", the game's index.html (a
# filterable grid with one card per review). Each review folder keeps a
# review.json; reindexing rebuilds reviews.js and index.html from them,
# backfilling review.json and the nav bar for pages made before this existed.
SITE_DIR = Path(__file__).resolve().parent.parent / "review-site"   # the kit's review-site component
INDEXER = (SITE_DIR / "indexer.py").read_text(encoding="utf-8")
SITE_FILES = ["site.js", "site.css", "viewer.js", "answers.js", "departments.json"]
DEPTS = json.loads((SITE_DIR / "departments.json").read_text(encoding="utf-8"))


def push_site(host: str, game_dir: str) -> None:
    """Copy the kit's site code into <game dir>/_site/ (live site or repo copy)."""
    files = [SITE_DIR / f for f in SITE_FILES]
    if host == "local":
        dest = Path(os.path.expanduser(game_dir)) / "_site"
        dest.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copy2(f, dest / f.name)
    else:
        subprocess.run(["ssh", "-o", "BatchMode=yes", host, f"mkdir -p {game_dir}/_site"], check=True)
        subprocess.run(["scp", "-q", *map(str, files), f"{host}:{game_dir}/_site/"], check=True)



def reindex(host: str, game_dir: str, site: bool = True) -> None:
    """Rebuild reviews.js + index.html for one game's folder on the host (or locally)."""
    push_site(host, game_dir)
    if host == "local":
        cmd = [sys.executable, "-", game_dir]
    else:
        cmd = ["ssh", "-o", "BatchMode=yes", host, "python3", "-", game_dir]
    if site:
        cmd.append("--site")
    r = subprocess.run(cmd, input=INDEXER, text=True, capture_output=True)
    if r.returncode:
        print(f"[send_review] reindex failed on {host}: {r.stderr.strip()[-400:]}", file=sys.stderr)
    else:
        print(r.stdout.strip())


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "review"


def parse_ask(spec: str) -> dict:
    """'Question || A || *B' -> {"q": "Question", "options": ["A", "B"], "proposal": 1}."""
    parts = [p.strip() for p in spec.split("||")]
    opts, prop = [], -1
    for o in parts[1:]:
        if o.startswith("*"):
            prop, o = len(opts), o[1:].strip()
        if o:
            opts.append(o)
    return {"q": parts[0], "options": opts, "proposal": prop}


def redline_source(path: Path) -> str:
    """Downscaled JPEG data URI of an image, for the redline canvas."""
    import base64, io
    try:
        from PIL import Image
    except ImportError:
        return ""
    im = Image.open(path).convert("RGB")
    im.thumbnail((1800, 1800))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def build_index(title: str, note: str, items: list[tuple[str, str]], sources: dict | None = None,
                folder: str = "") -> str:
    # NB: the <body> line below also carries the nav bar (see INDEXER)
    sources = sources or {}
    cards = []
    for name, cap in items:
        n, c = html.escape(name), html.escape(cap or name)
        if Path(name).suffix.lower() in IMG:
            src = sources.get(name, "")
            btn = (f'<button class="rl" data-name="{n}" data-cap="{c}" data-src="{src}">Redline</button>'
                   if src else "")
            cards.append(f'<figure><a href="{n}"><img src="{n}" loading="lazy"></a>'
                         f'<figcaption>{c} {btn}</figcaption></figure>')
        elif Path(name).suffix.lower() in VID:
            cards.append(f'<figure class="vid"><video src="{n}" loop muted autoplay playsinline preload="metadata" title="Click to open large"></video>'
                         f'<figcaption>{c}</figcaption></figure>')
        else:
            cards.append(f'<figure class="file"><a href="{n}">{n}</a><figcaption>{c}</figcaption></figure>')
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<link rel="stylesheet" href="../_site/site.css"></head><body class="rv-review" data-folder="{html.escape(folder)}">
<div id="rvnav"></div><script src="../reviews.js"></script>
<h1>{html.escape(title)}</h1>
<small>{dt.datetime.now().strftime("%Y-%m-%d %H:%M")}</small>
<div class="note">{html.escape(note)}</div>
<div class="grid">
{chr(10).join(cards)}
</div>
</body></html>
"""


def _fetch(a, pattern: str, tmp: Path) -> list[Path]:
    import glob
    if a.host == "local":
        return sorted(Path(f) for f in glob.glob(os.path.expanduser(f"~/Downloads/{pattern}")))
    sub = tmp / pattern.replace("*", "").replace(".", "_")
    sub.mkdir()
    subprocess.run(["scp", "-q", f"{a.host}:Downloads/{pattern}", str(sub)], capture_output=True, text=True)
    return sorted(sub.glob(pattern))


def _encode_multipart(fields: dict[str, str], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = f"----SendReview{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
        parts.append(v.encode("utf-8") + b"\r\n")
    for field, filename, data, ctype in files:
        safe = filename.replace("\r", "").replace("\n", "").replace('"', "_")
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(f'Content-Disposition: form-data; name="{field}"; filename="{safe}"\r\n'.encode())
        parts.append(f"Content-Type: {ctype}\r\n\r\n".encode())
        parts.append(data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _hub_headers(api_key: str = "", extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = dict(extra or {})
    if api_key:
        headers["X-API-Key"] = api_key
    return headers


def _hub_json(url: str, payload: dict | None = None, api_key: str = "") -> dict:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = _hub_headers(api_key, {"Content-Type": "application/json"} if body is not None else None)
    req = urllib.request.Request(
        url,
        data=body,
        headers=headers,
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def watch_hub(a) -> int:
    """Stream Review Hub SSE events for human feedback/redlines/decisions/tickets (for Producer Monitor).

    Prints one plain line per matching event and flushes immediately; reconnects automatically
    if the connection drops. Exits cleanly on Ctrl-C / SIGTERM.
    """
    import time
    hub = a.hub.rstrip("/")
    api_key = getattr(a, "api_key", "")
    proj = slug(a.game) if a.game else ""
    wanted = {"feedback_submitted", "redline_created", "redline_updated", "decision_answered", "ticket_created"}
    # Also check immediately on startup if anything is already waiting in the inbox
    try:
        inbox = _hub_json(f"{hub}/api/inbox?project={proj or 'all'}", api_key=api_key)
        total = inbox.get("counts", {}).get("total", 0)
        if total:
            print(f"[review-hub] pending in inbox: {inbox['counts']}", flush=True)
    except Exception:
        pass

    while True:
        try:
            req = urllib.request.Request(
                f"{hub}/api/events",
                headers=_hub_headers(api_key, {"Accept": "text/event-stream"}),
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        ev = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    ev_type = ev.get("type", "")
                    if ev_type not in wanted:
                        continue
                    if proj and ev.get("project_slug") and ev.get("project_slug") != proj:
                        continue
                    detail = ev.get("review_id") or ev.get("ticket_id") or ev.get("decision_id") or ""
                    print(f"[review-hub] {ev_type} project={ev.get('project_slug', proj)} id={detail}", flush=True)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            print(f"[review-hub] stream reconnecting ({exc})", file=sys.stderr, flush=True)
            time.sleep(5)


def collect_hub(a) -> int:
    """Collect uncollected answers, decisions, redlines, and tickets from Review Hub HTTP API."""
    hub = a.hub.rstrip("/")
    api_key = getattr(a, "api_key", "")
    proj = slug(a.game)
    arch = Path(a.archive or ".").expanduser()
    try:
        root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                                   text=True, check=True).stdout.strip())
    except subprocess.CalledProcessError:
        root = Path.cwd()
    inbox = root / "docs/studio/inbox"

    mine_q = "&mine=1" if getattr(a, "mine", False) else ""
    data = _hub_json(f"{hub}/api/inbox?project={proj}{mine_q}", api_key=api_key)
    fb_ids, rl_ids, dec_ids, tk_ids = [], [], [], []

    for fb in data.get("feedback", []):
        inbox.mkdir(parents=True, exist_ok=True)
        fname = fb.get("suggested_filename") or f"answers_{fb['review_id']}.md"
        dest = inbox / fname
        dest.write_text(fb["markdown"], encoding="utf-8")
        fb_ids.append(fb["id"])
        print(f"[send_review] answers -> {dest}")

    decisions = data.get("decisions", [])
    if decisions:
        inbox.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        when = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        lines = ["---", "decisions: needs-you", f"filed: {when}", "---", ""]
        for d in decisions:
            kind = d["kind"].replace("_", " ")
            lines.append(f"## {kind} {d['ref_id']}: {d['title']}")
            lines.append(f"Answer: {d['answer'] or d['status']}")
            if d.get("comment"):
                lines.append(f"Comment: {d['comment']}")
            lines.append("")
            dec_ids.append(d["id"])
        dest = inbox / f"decisions_{stamp}.md"
        dest.write_text("\n".join(lines), encoding="utf-8")
        print(f"[send_review] decisions ({len(decisions)}) -> {dest}")

    for rl in data.get("redlines", []):
        dest_dir = arch / rl["review_id"] / "redlines"
        dest_dir.mkdir(parents=True, exist_ok=True)
        fname = rl.get("suggested_filename") or f"redline_{rl['review_id']}_{rl['id']}.png"
        dest = dest_dir / fname
        if rl["kind"] in ("video_comments", "audio_comments"):
            dest.write_text(rl.get("markdown", ""), encoding="utf-8")
        elif rl.get("image_url"):
            dl_req = urllib.request.Request(f"{hub}{rl['image_url']}", headers=_hub_headers(api_key))
            with urllib.request.urlopen(dl_req, timeout=30) as resp:
                dest.write_bytes(resp.read())
        rl_ids.append(rl["id"])
        print(f"[send_review] redline -> {dest}")

    for tk in data.get("tickets", []):
        inbox.mkdir(parents=True, exist_ok=True)
        fname = tk.get("suggested_filename") or f"ticket_{tk['id']}.md"
        dest = inbox / fname
        if not (inbox / "filed" / fname).exists():
            md_text = tk["markdown"]
            att_url = tk.get("attachment_url") or ""
            if att_url:
                shot_dest = dest.with_suffix(".png")
                try:
                    full_url = att_url if att_url.startswith("http") else f"{hub}{att_url}"
                    att_req = urllib.request.Request(full_url, headers=_hub_headers(api_key))
                    with urllib.request.urlopen(att_req, timeout=30) as resp:
                        shot_dest.write_bytes(resp.read())
                    md_text = md_text.replace(f"attachment: {att_url}", f"attachment: {shot_dest.name}")
                    print(f"[send_review] ticket attachment -> {shot_dest}")
                except Exception as exc:
                    print(f"[send_review] warning: failed to download ticket attachment {att_url}: {exc}", file=sys.stderr)
            dest.write_text(md_text, encoding="utf-8")
            print(f"[send_review] ticket -> {dest}")
        tk_ids.append(tk["id"])

    if fb_ids or rl_ids or dec_ids or tk_ids:
        _hub_json(
            f"{hub}/api/inbox/ack",
            {
                "feedback_ids": fb_ids,
                "redline_ids": rl_ids,
                "decision_ids": dec_ids,
                "ticket_ids": tk_ids,
                "collected_by": a.agent or "producer",
            },
            api_key=api_key,
        )
    print(f"[send_review] hub collect: {len(fb_ids)} answers, {len(dec_ids)} decisions, {len(rl_ids)} redlines, {len(tk_ids)} tickets")
    unclaimed = data.get("unclaimed_tickets") or []
    if getattr(a, "mine", False) and unclaimed:
        print(f"[send_review] {len(unclaimed)} unclaimed ticket(s) in shared pool (claim one with --claim ticket:<id>):")
        for ut in unclaimed[:15]:
            print(f"  - {ut['id']} [{ut.get('area', 'unsure')}/{ut.get('priority', 'soon')}] {ut.get('title', '')}")
    return 0


def _detect_git_branch() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, check=True, timeout=5,
        ).stdout.strip()
        return "" if out in ("HEAD", "main", "master") else out
    except Exception:
        return ""


def _detect_gh_pr_url(create_if_missing: bool = False) -> str:
    if not shutil.which("gh"):
        return ""
    try:
        r = subprocess.run(
            ["gh", "pr", "view", "--json", "url", "-q", ".url"],
            capture_output=True, text=True, timeout=10,
        )
        if r.returncode == 0 and r.stdout.strip().startswith("http"):
            return r.stdout.strip()
        if create_if_missing:
            c = subprocess.run(["gh", "pr", "create", "--fill"], capture_output=True, text=True, timeout=20)
            if c.returncode == 0:
                for line in reversed(c.stdout.splitlines()):
                    if line.strip().startswith("http"):
                        return line.strip()
    except Exception:
        pass
    return ""


def _parse_claim_target(raw: str) -> tuple[str, str]:
    s = raw.strip()
    for prefix in ("review:", "ticket:", "wo:"):
        if s.lower().startswith(prefix):
            return prefix[:-1], s[len(prefix):].strip()
    if re.match(r"^WO[-_]?\d+$", s, re.I):
        return "wo", s.upper()
    if re.match(r"^T-\d+", s, re.I):
        return "ticket", s
    return "review", s


def claims_hub(a) -> int:
    hub = a.hub.rstrip("/")
    proj = slug(a.game)
    res = _hub_json(f"{hub}/api/claims?project={proj}&state=active", api_key=getattr(a, "api_key", ""))
    items = res.get("claims") or []
    if not items:
        print(f"[send_review] no active checkouts for {proj}")
        return 0
    for c in items:
        label = c.get("work_order") or f"{c['target_type']}:{c['target_id']}"
        br = f" branch={c['branch']}" if c.get("branch") else ""
        pr = f" pr={c['pr_url']}" if c.get("pr_url") else ""
        paths = f" paths={','.join(c['paths'])}" if c.get("paths") else ""
        print(f"  #{c['id']} [{c['state']}] {label} -> {c['claimed_by_name']}{br}{pr}{paths}")
    return 0


def claim_hub(a) -> int:
    hub = a.hub.rstrip("/")
    proj = slug(a.game)
    ttype, tid = _parse_claim_target(a.claim)
    branch = a.branch or _detect_git_branch()
    pr_url = a.pr_url or _detect_gh_pr_url(create_if_missing=getattr(a, "create_pr", False))
    payload = {
        "project_slug": proj,
        "target_type": ttype,
        "target_id": tid,
        "work_order": a.work_order or (tid if ttype == "wo" else ""),
        "dept": a.dept or "",
        "agent_name": a.agent or "",
        "branch": branch,
        "pr_url": pr_url,
        "paths": list(getattr(a, "paths", None) or []),
        "note": a.note or "",
    }
    try:
        res = _hub_json(f"{hub}/api/claims", payload, api_key=getattr(a, "api_key", ""))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        print(f"[send_review] checkout failed (HTTP {exc.code}): {body}", file=sys.stderr)
        return 1
    c = res["claim"]
    print(f"[send_review] checked out #{c['id']} ({c['target_type']}:{c['target_id']}) until {c['expires_at']}")
    for w in res.get("path_warnings") or []:
        print(
            f"[send_review] WARNING path overlap with {w['claimed_by_name']} ({w.get('work_order') or w['target_id']}): "
            + ", ".join(w.get("overlapping_paths") or []),
            file=sys.stderr,
        )
    return 0


def claim_action_hub(a, action: str, claim_id: int) -> int:
    hub = a.hub.rstrip("/")
    payload: dict = {}
    if action == "heartbeat":
        branch = a.branch or _detect_git_branch()
        pr_url = a.pr_url or _detect_gh_pr_url(create_if_missing=getattr(a, "create_pr", False))
        if branch:
            payload["branch"] = branch
        if pr_url:
            payload["pr_url"] = pr_url
        if getattr(a, "paths", None):
            payload["paths"] = list(a.paths)
        if a.note:
            payload["note"] = a.note
        if a.agent:
            payload["agent_name"] = a.agent
    res = _hub_json(f"{hub}/api/claims/{claim_id}/{action}", payload, api_key=getattr(a, "api_key", ""))
    c = res.get("claim", {})
    print(f"[send_review] claim #{claim_id} {action} -> state={c.get('state', '?')}")
    return 0


def next_wo_hub(a) -> int:
    if a.hub:
        hub = a.hub.rstrip("/")
        proj = slug(a.game)
        try:
            res = _hub_json(f"{hub}/api/projects/{proj}/next-wo", {}, api_key=getattr(a, "api_key", ""))
            print(res["work_order"])
            return 0
        except Exception as exc:
            if os.environ.get("REVIEW_HUB_NO_LOCAL_FALLBACK") == "1":
                print(f"[send_review] hub next-wo unavailable ({exc})", file=sys.stderr)
                return 1
            print(f"[send_review] hub next-wo unavailable ({exc}); falling back to local board.py --next", file=sys.stderr)
    env = {**os.environ, "REVIEW_HUB_URL": ""}
    r = subprocess.run([sys.executable, str(Path(__file__).with_name("board.py")), "--next"], env=env)
    return r.returncode


def board_hub(a) -> int:
    """Render board.py --html and publish studio data + roadmap HTML to Review Hub."""
    hub = a.hub.rstrip("/")
    proj = slug(a.game)
    with tempfile.TemporaryDirectory() as tmpdir:
        out = Path(tmpdir) / "roadmap.html"
        r = subprocess.run([sys.executable, str(Path(__file__).with_name("board.py")), "--html", str(out), "--game", a.game])
        if r.returncode or not out.exists():
            print("[send_review] board.py failed", file=sys.stderr)
            return 1
        studio_raw = out.with_name("studio.js").read_text(encoding="utf-8")
        m_st = re.search(r"window\.STUDIO\s*=\s*(\{.*\})\s*;?\s*$", studio_raw, re.S)
        studio_data = json.loads(m_st.group(1)) if m_st else {}
        rm_raw = out.read_text(encoding="utf-8")
        m_plan = re.search(r'<h2 id="plan">The plan</h2>(.*?)<script', rm_raw, re.S)
        roadmap_html = m_plan.group(1).strip() if m_plan else ""

    # Include filed tickets from repo if available
    filed_tickets = []
    try:
        root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                                   text=True, check=True).stdout.strip())
        filed_dir = root / "docs/studio/inbox/filed"
        if filed_dir.is_dir():
            for f in sorted(filed_dir.glob("ticket_*.md")):
                text = f.read_text(encoding="utf-8", errors="replace")
                fm, _, body = text.partition("\n---\n")
                tk = {"body": body.strip()}
                for line in fm.splitlines():
                    k, _, v = line.partition(":")
                    if v:
                        tk[k.strip()] = v.strip()
                m_fa = re.search(r"Filed as:?\s*(.+)", text)
                tk["filed_as"] = m_fa.group(1).strip() if m_fa else ""
                filed_tickets.append(tk)
    except Exception:
        pass

    _hub_json(
        f"{hub}/api/projects/{proj}/board",
        {
            "name": a.game,
            "departments": DEPTS,
            "board": studio_data,
            "roadmap_html": roadmap_html,
            "filed_tickets": filed_tickets,
        },
        api_key=getattr(a, "api_key", ""),
    )
    print(f"[send_review] board & roadmap published -> {hub}/?project={proj}")
    return 0


def collect(a) -> int:
    """Copy redline PNGs from the review host's Downloads next to their review
    snapshot, and new ticket_*.md files into the game's docs/studio/inbox/."""
    arch = Path(a.archive or ".").expanduser()
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        redlines = _fetch(a, "redline_*.png", tmp) + _fetch(a, "redline_*.md", tmp)  # .md: video comments
        for f in redlines:
            folder = f.name[len("redline_"):].split("__")[0]
            dest = arch / folder / "redlines"
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest / f.name)
            print(f"[send_review] redline -> {dest / f.name}")
        if not redlines:
            print("[send_review] no redlines found")
        tickets = _fetch(a, "ticket_*.md", tmp) + _fetch(a, "answers_*.md", tmp) + _fetch(a, "decisions_*.md", tmp)
        try:
            root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                                       text=True, check=True).stdout.strip())
        except subprocess.CalledProcessError:
            root = Path.cwd()
        inbox = root / "docs/studio/inbox"
        new = 0
        for f in tickets:
            if (inbox / f.name).exists() or (inbox / "filed" / f.name).exists():
                continue
            inbox.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, inbox / f.name)
            new += 1
            print(f"[send_review] ticket -> {inbox / f.name}")
        print(f"[send_review] {len(redlines)} redlines, {new} new tickets/answers ({len(tickets) - new} already collected)")
    return 0


def board(a, game_dir: str) -> int:
    """Render the roadmap page and studio.js (board.py --html) and put them on the review site."""
    with tempfile.TemporaryDirectory() as tmpdir:
        out = Path(tmpdir) / "roadmap.html"
        r = subprocess.run([sys.executable, str(Path(__file__).with_name("board.py")), "--html", str(out), "--game", a.game])
        if r.returncode or not out.exists():
            print("[send_review] board.py failed")
            return 1
        pages = [out, out.with_name("studio.js")]
        stale = ["board.html", "attention.js"]   # from before the roadmap page took the board's place
        if a.host == "local":
            dest = Path(os.path.expanduser(game_dir))
            dest.mkdir(parents=True, exist_ok=True)
            for f in pages:
                shutil.copy2(f, dest / f.name)
            for f in stale:
                (dest / f).unlink(missing_ok=True)
        else:
            subprocess.run(["ssh", "-o", "BatchMode=yes", a.host, f"mkdir -p {game_dir}"], check=True)
            subprocess.run(["scp", "-q", *map(str, pages), f"{a.host}:{game_dir}/"], check=True)
            subprocess.run(["ssh", "-o", "BatchMode=yes", a.host, "cd " + game_dir + " && rm -f " + " ".join(stale)], check=True)
        reindex(a.host, game_dir)
        if a.archive:
            arch = Path(a.archive).expanduser()
            for f in pages:
                shutil.copy2(f, arch / f.name)
            for f in stale:
                (arch / f).unlink(missing_ok=True)
            reindex("local", str(arch), site=False)
            print(f"[send_review] roadmap, department numbers, Needs you -> {arch}/")
    print(f"[send_review] roadmap, department numbers, Needs you -> {a.host}:{game_dir}/")
    return 0


def _has_windows_drive(spec: str) -> bool:
    return (
        len(spec) >= 2
        and spec[0].isalpha()
        and spec[1] == ":"
        and (len(spec) == 2 or spec[2] in ("\\", "/"))
    )


def _path_suffix_lower(path: str) -> str:
    return Path(path.replace("\\", "/")).suffix.lower()


def split_caption_spec(spec: str) -> tuple[str, str, bool]:
    """Split a positional 'path:caption' spec into (path, caption, has_caption).

    - If `spec` is an existing regular file on disk, treat it as a plain path.
    - Leading Windows drive letters (e.g. 'C:\\...' or 'C:/...') are never
      treated as caption delimiters.
    - First pass: split at the first non-drive ':' whose left side is an
      existing regular file (captions and parent directories may contain colons).
    - Second pass: for missing media files, split at the first filename ':'
      whose left side has an image/video extension in IMG | VID (skipping colons
      inside parent directory segments such as 'round:2/missing.png:Hero').
    """
    if not spec:
        return spec, "", False
    if Path(spec).is_file():
        return spec, "", False
    start = 2 if _has_windows_drive(spec) else 0
    for i in range(start, len(spec)):
        if spec[i] == ":" and i > 0:
            candidate = spec[:i]
            if Path(candidate).is_file():
                return candidate, spec[i + 1:], True
    for i in range(start, len(spec)):
        if spec[i] == ":" and i > 0:
            candidate = spec[:i]
            if _path_suffix_lower(candidate) in IMG | VID:
                return candidate, spec[i + 1:], True
            # Keep scanning only if a path separator precedes the next ':'
            # (meaning this ':' sits inside a parent directory name, not a caption).
            next_colon = spec.find(":", i + 1)
            if next_colon == -1:
                break
            between = spec[i + 1:next_colon]
            if "/" not in between and "\\" not in between:
                break
    return spec, "", False


SUBJECT_SEP = " > "


def split_subject(caption: str) -> tuple[str, str]:
    """Split 'Subject > caption' into (subject, caption); no ' > ' means no subject."""
    if SUBJECT_SEP not in caption:
        return "", caption
    subject, rest = caption.split(SUBJECT_SEP, 1)
    subject, rest = subject.strip(), rest.strip()
    if not subject:
        return "", rest
    return subject, rest


def _next_arg_seq(namespace: argparse.Namespace) -> int:
    seq = getattr(namespace, "_arg_seq", 0)
    setattr(namespace, "_arg_seq", seq + 1)
    return seq


class _FilesAction(argparse.Action):
    """Collect positional review files while recording their CLI sequence index."""

    def __call__(self, parser, namespace, values, option_string=None):
        seq = _next_arg_seq(namespace)
        chunks = getattr(namespace, "_file_chunks", None)
        if chunks is None:
            chunks = []
            setattr(namespace, "_file_chunks", chunks)
        items = list(values) if isinstance(values, (list, tuple)) else [values]
        if items:
            chunks.append((seq, items))
        setattr(namespace, self.dest, items)


class _AttachAction(argparse.Action):
    """Collect --attach arguments while preserving per-flag group boundaries.

    Supports both repeated `--attach f1 --attach f2` and legacy multi-file
    `--attach f1 f2`. Recording each flag invocation and its CLI sequence lets
    `_rebalance_attach_args` rescue trailing `path:caption` review files in
    original CLI order and reject uncaptioned media swallows without breaking
    legitimate multi-file `--attach` usage.
    """

    def __call__(self, parser, namespace, values, option_string=None):
        seq = _next_arg_seq(namespace)
        groups = getattr(namespace, "_attach_groups", None)
        if groups is None:
            groups = []
            setattr(namespace, "_attach_groups", groups)
        items = list(values) if isinstance(values, (list, tuple)) else [values]
        groups.append((seq, items))
        existing = list(getattr(namespace, self.dest, None) or [])
        existing.extend(items)
        setattr(namespace, self.dest, existing)


def _rebalance_attach_args(a: argparse.Namespace, p: argparse.ArgumentParser) -> None:
    """Ensure --attach never silently swallows positional review files."""
    groups: list[tuple[int, list[str]]] = getattr(a, "_attach_groups", None) or []
    if not groups:
        return

    final_attach: list[str] = []
    rescued_chunks: list[tuple[int, list[str]]] = []
    kept_groups: list[list[str]] = []

    for seq, grp in groups:
        split_idx: int | None = None
        for idx, tok in enumerate(grp):
            _, _, has_cap = split_caption_spec(tok)
            if has_cap:
                split_idx = idx
                break
        if split_idx is not None:
            if split_idx == 0:
                p.error(
                    f"--attach received captioned review file {grp[0]!r} with no attachment before it; "
                    "pass attachments separately (e.g. --attach <file> or put --attach at the end)"
                )
            att = grp[:split_idx]
            final_attach.extend(att)
            kept_groups.append(att)
            rescued_chunks.append((seq, grp[split_idx:]))
        else:
            final_attach.extend(grp)
            kept_groups.append(grp)

    a.attach = final_attach
    if rescued_chunks:
        file_chunks: list[tuple[int, list[str]]] = list(getattr(a, "_file_chunks", None) or [])
        combined = sorted(file_chunks + rescued_chunks, key=lambda item: item[0])
        a.files = [tok for _, chunk in combined for tok in chunk]

    is_send_mode = not (
        a.watch
        or a.collect
        or a.board
        or a.reindex
        or getattr(a, "claims", False)
        or getattr(a, "claim", "")
        or getattr(a, "heartbeat", None)
        or getattr(a, "release", None)
        or getattr(a, "complete", None)
        or getattr(a, "next_wo", False)
    )
    if is_send_mode and not a.files:
        swallowed_media = [
            tok
            for grp in kept_groups
            if len(grp) >= 2
            for tok in grp[1:]
            if _path_suffix_lower(tok) in IMG | VID
        ]
        if swallowed_media:
            sample = ", ".join(repr(t) for t in swallowed_media[:3])
            p.error(
                f"--attach consumed media file(s) ({sample}) leaving no review files; "
                "put review images before --attach, separate them with '--', "
                "use --attach=FILE, or add captions (path:\"caption\")"
            )


def _unique_dest_name(src: Path, used: set[str]) -> str:
    """Return a collision-free filename for `src`, disambiguating with parent dir."""
    name = src.name
    if name not in used:
        used.add(name)
        return name
    parent = src.parent.name
    if parent:
        cand = f"{parent}-{name}"
        if cand not in used:
            used.add(cand)
            return cand
    stem, suffix = src.stem, src.suffix
    idx = 2
    while True:
        cand = f"{parent}-{stem}-{idx}{suffix}" if parent else f"{stem}-{idx}{suffix}"
        if cand not in used:
            used.add(cand)
            return cand
        idx += 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="send_review", description=__doc__.splitlines()[0])
    p.add_argument("files", nargs="*", action=_FilesAction, default=[], help='path or path:"caption"')
    p.add_argument("--game", required=True)
    p.add_argument("--topic", default="")
    p.add_argument("--ask", action="append", default=[], metavar='"QUESTION || option || *proposed option"',
                   help="a question for the human, shown as an answer form on the page (repeat per question; "
                        "options split by ||, * marks the agent's proposal; no options = free answer). "
                        "The human can also tick Pow Wow to talk it through instead")
    p.add_argument("--dept", choices=[d["id"] for d in DEPTS],
                   help="the department whose work this is; the review appears in its area of the site")
    p.add_argument("--note", default="")
    hosts = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "claude-gamedev-kit/hosts.env"
    cfg = {}
    if hosts.exists():  # ENGINE_HOST= / REVIEW_HOST= lines (SETUP.md)
        for raw in hosts.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            k, sep, v = line.partition("=")
            if not sep:
                continue
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                v = v[1:-1]
            else:
                v = v.split("#", 1)[0].strip()
            if v:
                cfg[k.strip()] = v
    p.add_argument("--host", default=os.environ.get("REVIEW_HOST", cfg.get("REVIEW_HOST", "review-pc")))
    p.add_argument("--hub", default=os.environ.get("REVIEW_HUB_URL", cfg.get("REVIEW_HUB_URL", "")),
                   help="Review Hub HTTP base URL (e.g. http://your-hub:8085). When set, uploads & collects over HTTP instead of scp/Downloads")
    p.add_argument("--api-key", default=os.environ.get("REVIEW_HUB_API_KEY", cfg.get("REVIEW_HUB_API_KEY", "")),
                   help="Review Hub Agent API key (or set REVIEW_HUB_API_KEY in ~/.config/claude-gamedev-kit/hosts.env)")
    p.add_argument("--agent", default=os.environ.get("REVIEW_AGENT", ""),
                   help="Submitting agent name (e.g. designer, artist, gameplay-engineer)")
    p.add_argument("--work-order", default="", help="Optional work order id (e.g. WO-006)")
    p.add_argument("--thread", default="", help="Optional thread key to group multi-round iterations")
    p.add_argument("--round", dest="round_label", default="", help="Optional round label (e.g. 'Round 7')")
    p.add_argument("--supersede", action="store_true",
                   help="Mark prior pending reviews in the same --thread as superseded")
    p.add_argument("--dir", default=os.environ.get("REVIEW_DIR", "~/Review"))
    p.add_argument("--archive", default=os.environ.get("REVIEW_ARCHIVE"),
                   help="the game's copy of its review site (default: <game repo>/reviews/ when run inside the repo)")
    p.add_argument("--attach", action=_AttachAction, nargs="+", default=[], metavar="FILE",
                   help="extra files kept in the snapshot and linked (textures, scripts), not shown as images "
                        "(repeatable: --attach f1 --attach f2, or pass multiple files at the end; "
                        "path:\"caption\" items are never swallowed as attachments)")
    p.add_argument("--reindex", action="store_true",
                   help="only rebuild the game's review list (index.html, reviews.js) on the host and in --archive")
    p.add_argument("--collect", action="store_true",
                   help="instead of sending: copy redlines into --archive, and new answers/decisions/tickets into docs/studio/inbox/")
    p.add_argument("--mine", action="store_true",
                   help="with --collect: only pull feedback/redlines/tickets routed to your checkouts/reviews (team mode)")
    p.add_argument("--watch", action="store_true",
                   help="stream Review Hub events (SSE) and print one line whenever human feedback, redlines, decisions or tickets arrive")
    p.add_argument("--board", action="store_true",
                   help="instead of sending: publish the studio board (roadmap, backlogs, work orders, tickets) as board.html")
    p.add_argument("--claims", action="store_true", help="list active team checkouts for --game")
    p.add_argument("--claim", default="", metavar="TARGET",
                   help="atomically check out a review, ticket, or WO (e.g. WO-130, ticket:T-..., review:<id>)")
    p.add_argument("--paths", nargs="*", default=[], help="repo paths/folders touched by --claim/--heartbeat (for overlap warnings)")
    p.add_argument("--branch", default="", help="git branch name to attach to a review or checkout (auto-detected if omitted)")
    p.add_argument("--pr", dest="pr_url", default="", help="GitHub PR URL to attach to a review or checkout (auto-detected via gh if present)")
    p.add_argument("--create-pr", action="store_true", help="if gh CLI is installed and no PR exists on this branch, create one and link it")
    p.add_argument("--heartbeat", type=int, default=None, metavar="CLAIM_ID", help="extend an active checkout lease by 24h")
    p.add_argument("--release", type=int, default=None, metavar="CLAIM_ID", help="release an active checkout back to the pool")
    p.add_argument("--complete", type=int, default=None, metavar="CLAIM_ID", help="mark a checkout completed/merged")
    p.add_argument("--next-wo", action="store_true", help="mint the next sequential WO-### from Review Hub (falls back to local board.py --next)")
    return p


def parse_args(argv: list[str] | None = None, parser: argparse.ArgumentParser | None = None) -> argparse.Namespace:
    p = parser if parser is not None else build_parser()
    a = p.parse_args(argv)
    _rebalance_attach_args(a, p)
    return a


def main(argv: list[str] | None = None) -> int:
    p = build_parser()
    a = parse_args(argv, parser=p)
    if not a.archive:
        try:
            root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True,
                                       text=True, check=True).stdout.strip())
            for cand in (root / "reviews", root / "art/reviews"):  # art/reviews: the older layout
                if cand.is_dir():
                    a.archive = str(cand)
                    break
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass
    if a.next_wo:
        return next_wo_hub(a)
    if a.claims:
        if not a.hub:
            p.error("--claims requires --hub or REVIEW_HUB_URL")
        return claims_hub(a)
    if a.claim:
        if not a.hub:
            p.error("--claim requires --hub or REVIEW_HUB_URL")
        return claim_hub(a)
    if a.heartbeat is not None:
        if not a.hub:
            p.error("--heartbeat requires --hub or REVIEW_HUB_URL")
        return claim_action_hub(a, "heartbeat", a.heartbeat)
    if a.release is not None:
        if not a.hub:
            p.error("--release requires --hub or REVIEW_HUB_URL")
        return claim_action_hub(a, "release", a.release)
    if a.complete is not None:
        if not a.hub:
            p.error("--complete requires --hub or REVIEW_HUB_URL")
        return claim_action_hub(a, "complete", a.complete)
    if a.watch:
        if not a.hub:
            p.error("--watch requires --hub or REVIEW_HUB_URL")
        return watch_hub(a)
    if a.collect:
        return collect_hub(a) if a.hub else collect(a)
    game_dir = f"{a.dir.rstrip('/')}/{slug(a.game)}"
    if a.board:
        return board_hub(a) if a.hub else board(a, game_dir)
    if a.reindex:
        if a.hub:
            print(f"[send_review] Review Hub ({a.hub}) indexes live; --reindex is not needed.")
            return 0
        reindex(a.host, game_dir)
        if a.archive:
            reindex("local", str(Path(a.archive).expanduser()), site=False)
        return 0
    if not a.topic or (not a.files and not a.hub):
        p.error("sending needs --topic and at least one file (or --hub for text-only reviews)")
    if not a.dept:
        p.error("sending needs --dept (" + ", ".join(d["id"] for d in DEPTS) + "): the review goes to that department's area")

    items, srcs = [], []
    used_file_names: set[str] = set()
    for spec in a.files:
        path, cap, _ = split_caption_spec(spec)
        src = Path(path)
        if not path or not src.exists():
            sys.exit(f"[send_review] missing file: {path}")
        if not src.is_file():
            sys.exit(f"[send_review] not a file (is a directory?): {path}")
        name = _unique_dest_name(src, used_file_names)
        items.append((name, cap))
        srcs.append((src, name))

    attach_srcs: list[tuple[Path, str]] = []
    used_attach_names: set[str] = set()
    for spec in a.attach:
        src = Path(spec)
        if not spec or not src.exists():
            sys.exit(f"[send_review] missing attachment: {spec}")
        if not src.is_file():
            sys.exit(f"[send_review] attachment is not a file (is a directory?): {spec}")
        attach_srcs.append((src, _unique_dest_name(src, used_attach_names)))

    # date + time so repeated reviews of the same topic never overwrite each other
    folder = f"{dt.datetime.now().strftime('%Y-%m-%d-%H%M')}-{slug(a.topic)}"
    if a.hub:
        hub = a.hub.rstrip("/")
        proj = slug(a.game)
        caps: dict[str, str] = {}
        subjects: dict[str, str] = {}
        for name, cap in items:
            subj, short = split_subject(cap)
            if subj:
                subjects[name] = subj
            if short:
                caps[name] = short
        upload_files: list[tuple[str, str, bytes, str]] = []
        for src, name in srcs:
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            upload_files.append(("files", name, src.read_bytes(), ctype))
        for src, name in attach_srcs:
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            upload_files.append(("attachments", name, src.read_bytes(), ctype))
        branch_name = getattr(a, "branch", "") or _detect_git_branch()
        pr_url = getattr(a, "pr_url", "") or _detect_gh_pr_url(create_if_missing=getattr(a, "create_pr", False))
        meta = {
            "id": folder,
            "project": a.game,
            "project_slug": proj,
            "title": a.topic,
            "dept": a.dept,
            "agent": a.agent,
            "work_order": a.work_order,
            "thread_key": a.thread,
            "round_label": a.round_label,
            "supersede_previous": a.supersede,
            "branch": branch_name,
            "pr_url": pr_url,
            "note": a.note,
            "questions": [parse_ask(q) for q in a.ask],
            "captions": caps,
            "subjects": subjects,
            "departments": DEPTS,
        }
        body, ctype_hdr = _encode_multipart({"metadata": json.dumps(meta)}, upload_files)
        req = urllib.request.Request(
            f"{hub}/api/reviews",
            data=body,
            headers=_hub_headers(getattr(a, "api_key", ""), {"Content-Type": ctype_hdr}),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                res = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            sys.exit(f"[send_review] hub upload failed: HTTP {exc.code} {exc.read().decode('utf-8', 'replace')[:300]}")
        url = f"{hub}{res.get('url', f'/?project={proj}&review={folder}')}"
        # Keep a lightweight git archive in <repo>/reviews/<folder>/ (review.json + media, no base64 HTML bloat)
        if a.archive:
            arch = Path(a.archive).expanduser() / res["review"]["id"]
            arch.mkdir(parents=True, exist_ok=True)
            for src, name in srcs:
                dest_f = arch / name
                dest_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest_f)
            for src, name in attach_srcs:
                dest_f = arch / "files" / name
                dest_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest_f)
            imgs = [n for n, _ in items if Path(n).suffix.lower() in IMG | VID]
            (arch / "review.json").write_text(json.dumps({
                "folder": res["review"]["id"], "title": a.topic,
                "time": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "note": a.note, "images": len(imgs), "thumb": imgs[0] if imgs else "",
                "dept": a.dept, "agent": a.agent, "work_order": a.work_order,
                "thread_key": a.thread, "round_label": a.round_label,
                "questions": [parse_ask(q) for q in a.ask], "hub_url": url,
            }, indent=1), encoding="utf-8")
            print(f"[send_review] snapshot -> {arch}")
        print(f"[send_review] {len(upload_files)} file(s) -> {hub} ({res['review']['id']})")
        print(url)
        return 0

    for src, name in attach_srcs:
        srcs.append((src, f"files/{name}"))
        items.append((f"files/{name}", "attached file"))
    rel = f"{a.dir.rstrip('/')}/{slug(a.game)}/{folder}"
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / folder
        stage.mkdir()
        for src, name in srcs:
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, stage / name)
        sources = {name: redline_source(stage / name) for name, _ in items if Path(name).suffix.lower() in IMG}
        (stage / "index.html").write_text(build_index(f"{a.game}: {a.topic}", a.note, items, sources, folder),
                                          encoding="utf-8")
        imgs = [n for n, _ in items if Path(n).suffix.lower() in IMG | VID]
        (stage / "review.json").write_text(json.dumps({
            "folder": folder, "title": a.topic, "time": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "note": a.note, "images": len(imgs), "thumb": imgs[0] if imgs else "", "dept": a.dept,
            "questions": [parse_ask(q) for q in a.ask]}, indent=1), encoding="utf-8")
        if a.host == "local":
            dest = Path(os.path.expanduser(rel))
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(stage, dest)
            home = str(dest)
        else:
            parent = rel.rsplit("/", 1)[0]
            subprocess.run(["ssh", "-o", "BatchMode=yes", a.host, f"mkdir -p {parent}"], check=True)
            subprocess.run(["scp", "-q", "-r", str(stage), f"{a.host}:{parent}/"], check=True)
            home = subprocess.run(["ssh", "-o", "BatchMode=yes", a.host, f"cd {rel} && pwd"],
                                  capture_output=True, text=True, check=True).stdout.strip()
        if a.archive:
            arch = Path(a.archive).expanduser() / folder
            arch.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(stage, arch, dirs_exist_ok=True)
            print(f"[send_review] snapshot -> {arch}")
    reindex(a.host, game_dir)
    if a.archive:
        reindex("local", str(Path(a.archive).expanduser()), site=False)
    print(f"[send_review] {len(items)} file(s) -> {a.host}:{home}")
    print(f"file://{home}/index.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
