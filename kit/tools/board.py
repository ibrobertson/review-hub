#!/usr/bin/env python3
"""board.py: the studio board, built from the work-order files (the single
source of truth), plus a backlog summary. See STUDIO.md.

    python <kit>/tools/board.py                 # print the board (run inside a game repo)
    python <kit>/tools/board.py --write         # also rewrite docs/studio/BOARD.md
    python <kit>/tools/board.py --next          # print the next free WO number
    python <kit>/tools/board.py --check         # problems: missing fields, unknown status/owner, untriaged tickets
    python <kit>/tools/board.py --attention     # only what needs the human: reviews/decisions waiting, proposals, stuck work
    python <kit>/tools/board.py --html dir/roadmap.html  # roadmap.html and studio.js for the review site
                                                         # (send_review.py --board publishes them)

A work order's header table (template: templates/docs/studio/work-orders/
WO-000-template.md) holds `| Status | ... |`, `| Owner | ... |`,
`| Backlog | ... |`, `| Milestone | ... |`, `| Gate | ... |`.
Backlogs are markdown tables in docs/studio/backlog/*.md with columns
id | item | pillar | size | depends | milestone | status.
Tickets the human files from the review site land in docs/studio/inbox/
(send_review.py --collect); the producer files each one as a backlog or
roadmap item and moves it to inbox/filed/ with a "Filed as" line.
Stdlib only.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

STATUSES = ["proposed", "ready", "in progress", "in review", "waiting on user", "blocked", "done"]
AGENTS = {"designer", "gameplay-engineer", "systems-engineer", "artist", "tech-artist",
          "art-director", "sound-designer", "qa", "code-reviewer", "producer"}


def repo_root() -> Path:
    try:
        out = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True)
        return Path(out.stdout.strip())
    except Exception:
        return Path.cwd()


def rows(text: str) -> list[list[str]]:
    out = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|") and not re.match(r"^\|[\s:|-]+\|$", s):
            out.append([c.strip() for c in s.strip("|").split("|")])
    return out


def status_of(s: str) -> str:
    s = s.lower().strip("` *")
    for st in STATUSES:
        if s.startswith(st):
            return st
    return s or "?"


def branch_copy(root: Path, f: Path) -> str | None:
    """The work order as committed on its own branch, if it names one.

    Agents and the producer update an order on its branch (`| Worktree | ../Game-wo036
    (branch wo-036) |`) while it is in flight; main's copy only catches up at merge.
    Reading main alone left the board saying "waiting on user" after the user had
    answered, so the review site showed waiting items with nothing behind them.
    """
    m = re.search(r"\(branch\s+([\w./-]+)\)", f.read_text(encoding="utf-8").split("\n## ", 1)[0])
    if not m:
        return None
    try:
        out = subprocess.run(["git", "-C", str(root), "show", f"{m.group(1)}:{f.relative_to(root).as_posix()}"],
                             capture_output=True, text=True, encoding="utf-8")
    except OSError:
        return None
    return out.stdout if out.returncode == 0 and out.stdout.strip() else None


def read_orders(root: Path) -> list[dict]:
    orders = []
    for f in sorted((root / "docs/studio/work-orders").glob("WO-*.md")):
        if f.name.startswith("WO-000"):
            continue
        text = branch_copy(root, f) or f.read_text(encoding="utf-8")
        m = re.search(r"^#\s*(WO-\d+)\s*[:\-]?\s*(.*)$", text, re.M)
        wo = {"file": f.relative_to(root).as_posix(), "id": m.group(1) if m else f.stem[:6],
              "title": m.group(2).strip() if m else f.stem}
        for r in rows(text.split("\n## ", 1)[0]):
            if len(r) >= 2 and r[0]:
                wo[r[0].lower()] = r[1]
        wo["status_n"] = status_of(wo.get("status", ""))
        wo["reported"] = "\n## Report (" in text
        orders.append(wo)
    return orders


def read_backlog(root: Path) -> list[dict]:
    items = []
    for f in sorted((root / "docs/studio/backlog").glob("*.md")):
        if f.name.startswith("_"):
            continue
        head = None
        for r in rows(f.read_text(encoding="utf-8")):
            if r and r[0].lower() == "id":
                head = [h.lower() for h in r]
                continue
            if head and len(r) == len(head):
                d = dict(zip(head, r))
                d["dept"] = f.stem
                items.append(d)
    return items


STUCK_DAYS = 2


def last_change(root: Path, rel: str) -> float:
    """Days since the file last changed (git commit, or mtime if newer/uncommitted)."""
    import time
    p = root / rel
    t = p.stat().st_mtime if p.exists() else time.time()
    try:
        out = subprocess.run(["git", "-C", str(root), "log", "-1", "--format=%ct", "--", rel],
                             capture_output=True, text=True).stdout.strip()
        if out:
            t = max(t, float(out)) if p.exists() and subprocess.run(
                ["git", "-C", str(root), "diff", "--quiet", "--", rel]).returncode else float(out)
    except Exception:
        pass
    return (time.time() - t) / 86400


def read_answers(root: Path) -> list[dict]:
    """The human's answers waiting in docs/studio/inbox/ (from the review
    site's answer box): answers_<review>.md and decisions_<stamp>.md. Each
    section is {"file", "review" or "", "head", "answer", "pow_wow"}."""
    out = []
    d = root / "docs/studio/inbox"
    for f in sorted(list(d.glob("answers_*.md")) + list(d.glob("decisions_*.md"))):
        text = f.read_text(encoding="utf-8")
        fm = text.split("\n---\n", 1)[0]
        review = (re.search(r"(?m)^answers:\s*(\S+)", fm) or [None, ""])[1]
        for m in re.finditer(r"(?ms)^## (.+?)\n(.*?)(?=^## |\Z)", text):
            head, body = m.group(1).strip(), m.group(2)
            ans = (re.search(r"(?m)^Answer:\s*(.*)$", body) or [None, ""])[1].strip()
            out.append({"file": f.name, "review": review, "head": head, "answer": ans,
                        "pow_wow": ans.upper().startswith("POW WOW")})
    return out


def attention(root: Path, orders: list[dict]) -> list[dict]:
    """What the producer must put in front of the human, most urgent first.
    Items the human has answered (inbox) drop out; questions they ticked
    Pow Wow come first, as topics to talk through with the producer."""
    out = []
    answers = read_answers(root)
    answered_reviews = {a["review"] for a in answers if a["review"]}
    answered_full = {a["head"].strip().lower() for a in answers if not a["review"]}
    answered_heads = {a["head"].split(":", 1)[0].strip().lower() for a in answers if not a["review"]}   # "proposal WO-009"
    for a in answers:
        pid = a["review"] or a["head"].split(":", 1)[0].split(" ", 1)[-1]
        if a["pow_wow"] and f"pow wow {pid}".lower() not in answered_heads:   # a reply on the Reviews home clears it
            out.append({"kind": "pow wow", "id": pid,
                        "title": re.sub(r"^\d+\.\s*", "", a["head"])[:140],
                        "why": "you asked to talk this through: say \"pow wow\"", "review": a["review"]})
    for o in orders:
        text = (root / o["file"]).read_text(encoding="utf-8")
        age = last_change(root, o["file"])
        st = o["status_n"]
        review = o.get("review", "").strip("` ")
        # "Question for the user: <question> || <option> || *<proposal>" lines in a work order become
        # decision items with an answer box on the Reviews home (instead of a bare "open the review").
        qs = [] if st != "waiting on user" else [
            [p.strip() for p in m.group(1).split("||")]
            for m in re.finditer(r"(?im)^Question for the user:\s*(.+)$", text)]
        if qs:
            for parts in qs:
                q_key = f"decision {o['id']}: {parts[0]}".lower()
                if q_key in answered_full or (len(qs) == 1 and f"decision {o['id']}".lower() in answered_heads):
                    continue
                opts = [p.lstrip("*").strip() for p in parts[1:]]
                prop = next((k for k, p in enumerate(parts[1:]) if p.startswith("*")), -1)
                out.append({"kind": "decision", "id": o["id"], "title": parts[0], "why": o["title"],
                            "review": review, "options": opts, "proposal": prop})
        elif st == "waiting on user" and not (review and review in answered_reviews) and f"decision {o['id']}".lower() not in answered_heads \
                and f"review {o['id']}".lower() not in answered_heads:
            out.append({"kind": "review" if review else "decision", "id": o["id"], "title": o["title"],
                        "why": ("open the review " + review if review else "a decision is waiting in the work order")
                               + (f" (waiting {age:.0f} days)" if age >= 1 else ""), "review": review})
        if st == "blocked":
            out.append({"kind": "stuck", "id": o["id"], "title": o["title"],
                        "why": "blocked: " + (o.get("status", "").split("(", 1)[-1].rstrip(")") or "see the work order"), "review": ""})
        elif st in ("in progress", "in review") and age >= STUCK_DAYS:
            out.append({"kind": "stuck", "id": o["id"], "title": o["title"],
                        "why": f"{st} with no change for {age:.0f} days", "review": ""})
        gates = re.findall(r"(?im)^(?:#+\s*)?gate\b.*\b(PASS|FAIL)", text)
        last_pass = max((k for k, g in enumerate(gates) if g.upper() == "PASS"), default=-1)
        fails = sum(1 for g in gates[last_pass + 1:] if g.upper() == "FAIL")   # only fails since the last pass
        if fails >= 2 and st != "done":
            out.append({"kind": "stuck", "id": o["id"], "title": o["title"],
                        "why": f"failed its gate {fails} times: the producer should ask you how to proceed", "review": ""})
        for m in re.finditer(r"(?im)^Toolkit proposal:(?![ \t]*none\b)[ \t]*(.*)$", text):
            title = m.group(1).strip() or next((re.sub(r"^[-*\s]*(\*\*)?What:(\*\*)?\s*", "", l).strip()
                                                for l in text[m.end():].splitlines() if l.strip()), "")
            if f"proposal {o['id']}".lower() in answered_heads:
                continue
            if not re.search(r"(?im)^Toolkit decision:", text[m.end():]):
                out.append({"kind": "proposal", "id": o["id"], "title": title[:120],
                            "why": "toolkit proposal: approve or decline", "review": ""})
    order = {"pow wow": 0, "review": 1, "decision": 2, "stuck": 3, "proposal": 4}
    return sorted(out, key=lambda a: order[a["kind"]])


def read_tickets(root: Path, filed: bool = False) -> list[dict]:
    d = root / "docs/studio/inbox" / ("filed" if filed else "")
    out = []
    for f in sorted(d.glob("ticket_*.md")):
        text = f.read_text(encoding="utf-8")
        fm, _, body = text.partition("\n---\n")
        tk = {"file": f.name, "body": body.strip()}
        for line in fm.splitlines():
            k, _, v = line.partition(":")
            if v:
                tk[k.strip()] = v.strip()
        m = re.search(r"Filed as:?\s*(.+)", text)
        tk["filed_as"] = m.group(1).strip() if m else ""
        out.append(tk)
    return out


def render(orders: list[dict], backlog: list[dict]) -> str:
    out = ["# Studio board", "",
           "Generated by `python <kit>/tools/board.py --write` from the work orders; edit those, not this.", ""]
    need = attention(ROOT, orders)
    if need:
        out += [f"## Needs you ({len(need)})", ""] + [f"- **{a['kind']}** {a['id']} {a['title']}: {a['why']}" for a in need] + [""]
    inbox = read_tickets(ROOT)
    if inbox:
        out += [f"## Inbox: {len(inbox)} tickets to file", "", "| ticket | title | type | area | priority |", "|---|---|---|---|---|"]
        out += [f"| {t.get('ticket', '')} | {t.get('title', '')} | {t.get('type', '')} | {t.get('area', '')} | {t.get('priority', '')} |" for t in inbox]
        out.append("")
    for st in STATUSES:
        group = [o for o in orders if o["status_n"] == st]
        if not group or st == "done":
            continue
        out += [f"## {st.capitalize()}", "", "| WO | title | owner | backlog | milestone | gate |", "|---|---|---|---|---|---|"]
        for o in group:
            out.append(f"| [{o['id']}](work-orders/{Path(o['file']).name}) | {o['title']} | "
                       f"{o.get('owner', '')} | {o.get('backlog', '')} | {o.get('milestone', '')} | {o.get('gate', '')} |")
        out.append("")
    done = [o for o in orders if o["status_n"] == "done"]
    out += [f"## Done ({len(done)})", ""] + [f"- {o['id']} {o['title']} ({o.get('owner', '')})" for o in done[-15:]] + [""]
    if backlog:
        out += ["## Backlog by department", "", "| department | open | M1 open | done |", "|---|---|---|---|"]
        for dept in sorted({b["dept"] for b in backlog}):
            items = [b for b in backlog if b["dept"] == dept]
            open_ = [b for b in items if status_of(b.get("status", "")) != "done"]
            m1 = [b for b in open_ if b.get("milestone", "").upper().startswith("M1")]
            out.append(f"| {dept} | {len(open_)} | {len(m1)} | {len(items) - len(open_)} |")
        out.append("")
    return "\n".join(out)


def check(orders: list[dict], backlog: list[dict]) -> list[str]:
    probs = []
    ids = {b.get("id") for b in backlog}
    for o in orders:
        for k in ("status", "owner", "gate"):
            if not o.get(k):
                probs.append(f"{o['id']}: no {k}")
        if o["status_n"] not in STATUSES:
            probs.append(f"{o['id']}: unknown status '{o.get('status')}'")
        if o.get("owner") and o["owner"].strip("` ") not in AGENTS:
            probs.append(f"{o['id']}: unknown owner '{o['owner']}'")
        for bid in re.findall(r"[A-Z]+-\d+", o.get("backlog", "")):
            if bid not in ids:
                probs.append(f"{o['id']}: backlog item {bid} not found")
        if o["status_n"] in ("in review", "done") and not o["reported"]:
            probs.append(f"{o['id']}: status {o['status_n']} but no '## Report' section")
    for tk in read_tickets(ROOT):
        probs.append(f"ticket {tk.get('ticket', tk['file'])} not filed yet ({tk.get('title', '')})")
    for f in sorted({a["file"] for a in read_answers(ROOT)}):
        probs.append(f"answers {f} not applied yet (apply them, then move the file to inbox/filed/)")
    seen = set()
    for b in backlog:
        if b.get("id") in seen:
            probs.append(f"backlog id {b.get('id')} used twice")
        seen.add(b.get("id"))
    return probs


ROOT = Path(".")


def md_html(md: str) -> str:
    """Just enough Markdown for the studio docs: headings, tables, lists, paragraphs, code, bold."""
    import html as H
    def inline(s: str) -> str:
        s = H.escape(s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s)
        return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1", s)
    out, para, table, lst = [], [], [], []
    def flush():
        if para:
            out.append("<p>" + inline(" ".join(para)) + "</p>"); para.clear()
        if lst:
            out.append("<ul>" + "".join(f"<li>{inline(x)}</li>" for x in lst) + "</ul>"); lst.clear()
        if table:
            rs = rows("\n".join(table)); table.clear()
            if rs:
                out.append("<table><tr>" + "".join(f"<th>{inline(c)}</th>" for c in rs[0]) + "</tr>"
                           + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rs[1:]) + "</table>")
    for line in md.splitlines():
        s = line.rstrip()
        if s.startswith("|"):
            if para or lst: flush()
            table.append(s); continue
        if table: flush()
        m = re.match(r"^(#{1,4})\s+(.*)", s)
        if m:
            flush(); n = len(m.group(1)) + 1
            hid = re.sub(r"[^a-z0-9]+", "-", re.sub(r"\(.*?\)|:.*", "", m.group(2)).lower()).strip("-")
            out.append(f'<h{n} id="{hid}">{inline(m.group(2))}</h{n}>'); continue
        m = re.match(r"^\s*(?:[-*]|\d+\.)\s+(?:\[[ x]\]\s*)?(.*)", s)
        if m:
            if para: flush()
            lst.append(m.group(1)); continue
        if not s.strip():
            flush(); continue
        if lst and line.startswith("  "):
            lst[-1] += " " + s.strip(); continue
        para.append(s.strip())
    flush()
    return "\n".join(out)


DEPT_FILE = Path(__file__).resolve().parent.parent / "review-site/departments.json"


def departments() -> list[dict]:
    import json
    return json.loads(DEPT_FILE.read_text(encoding="utf-8"))


def current_milestone(root: Path) -> str:
    road = root / "docs/studio/ROADMAP.md"
    if road.exists():
        for r in rows(road.read_text(encoding="utf-8")):
            if len(r) > 1 and re.match(r"M\d+$", r[0]) and any("current" in c.lower() for c in r[1:]):
                return r[0]
    return "M1"


def studio_data(root: Path, orders: list[dict], backlog: list[dict]) -> dict:
    """Everything the review site shows that comes from the repo (studio.js)."""
    import datetime as dt
    ms = current_milestone(root)
    owner_dept = {ag: d["id"] for d in departments() for ag in d.get("agents", [])}
    depts = {}
    names = [d["id"] for d in departments()] + sorted({b["dept"] for b in backlog} - {d["id"] for d in departments()})
    for dep in names:
        items = [b for b in backlog if b["dept"] == dep]
        f = root / "docs/studio/backlog" / f"{dep}.md"
        st = [status_of(b.get("status", "")) for b in items]
        opn = [b for b, s in zip(items, st) if s != "done"]
        mine = [o for o in orders if owner_dept.get(o.get("owner", "").strip("` ")) == dep
                or any(bid.split("-")[0] == {"engineering": "ENG", "systems": "SYS", "design": "DES", "art": "ART",
                       "tech-art": "TA", "audio": "AUD", "qa": "QA", "pipeline": "PIPE", "release": "REL"}.get(dep)
                       for bid in re.findall(r"[A-Z]+-\d+", o.get("backlog", "")))]
        if not items and not mine and not f.exists():
            continue
        depts[dep] = {
            "total": len(items), "open": len(opn), "done": st.count("done"),
            "cur_open": len([b for b in opn if b.get("milestone", "").strip().upper().startswith(ms)]),
            "in_progress": len([s for s in st if s in ("in progress", "in review")]),
            "waiting": len([o for o in mine if o["status_n"] == "waiting on user"]),
            "by_milestone": {m: len([b for b in opn if b.get("milestone", "").strip().upper().startswith(m)])
                             for m in sorted({b.get("milestone", "").strip().upper()[:2] for b in opn if b.get("milestone")})},
            "orders": [{"id": o["id"], "title": o["title"], "status": o["status_n"], "owner": o.get("owner", ""),
                        "review": o.get("review", "").strip("` ")}
                       for o in mine if o["status_n"] != "done"],
            "backlog_html": md_html("\n".join(l for l in f.read_text(encoding="utf-8").splitlines() if l.startswith("|")))
                            if f.exists() else "",
        }
    need = attention(root, orders)
    def _rid(v: str) -> str:   # "reviews/<folder>/" in work orders; the hub's id is <folder>
        v = (v or "").strip("` ")
        return (v[len("reviews/"):] if v.startswith("reviews/") else v).strip("/")
    resolved_reviews = sorted({
        _rid(o.get("review", ""))
        for o in orders
        if _rid(o.get("review", "")) and o["status_n"] != "waiting on user"
    })
    return {"milestone": ms, "updated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "depts": depts,
            "resolved_reviews": resolved_reviews,
            "attention": [{k: x[k] for k in ("kind", "id", "title", "why", "review", "options", "proposal") if k in x}
                          for x in need]}


def shell(game: str, title: str, cls: str, body: str) -> str:
    import html as H
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{H.escape(game)}: {H.escape(title)}</title>
<link rel="stylesheet" href="_site/site.css">
<style>
.rv-board, .rv-roadmap {{ max-width: 84rem; }} .rv-board h2, .rv-roadmap h2 {{ font-size: 1.15rem; margin-top: 1.5rem; }}
.rv-board table, .rv-roadmap table {{ border-collapse: collapse; background: #fff; margin: .5rem 0; font-size: 14px; }}
.rv-board td, .rv-board th, .rv-roadmap td, .rv-roadmap th {{ border: 1px solid #ddd3c4; padding: 3px 8px; text-align: left; vertical-align: top; }}
.rv-board th, .rv-roadmap th {{ background: #efe8dc; }} .rv-roadmap td.n {{ text-align: right; }}
.rv-roadmap .sumt a {{ color: inherit; }}
</style></head><body class="{cls}">
<div id="rvnav"></div>
<h1>{H.escape(game)}: {H.escape(title)}</h1>
{body}
<script src="reviews.js"></script>
<script>
function openHash() {{ const d = document.getElementById(location.hash.slice(1));
  if (d && d.tagName === 'DETAILS') d.open = true; if (d) d.scrollIntoView(); }}
window.addEventListener('hashchange', openHash); openHash();
</script>
</body></html>
"""


def in_flight_html(root: Path, orders: list[dict]) -> str:
    """Work orders (by status) and the human's filed tickets, for the roadmap page."""
    import html as H
    body = render(orders, []).split("\n", 3)[-1]
    body = re.sub(r"(?s)## Needs you.*?(?=\n## |\Z)", "", body)
    body = re.sub(r"(?s)## Backlog by department.*?(?=\n## |\Z)", "", body)
    out = '<h2 id="work-orders">In progress: work orders</h2>' + (md_html(body) if orders and body.strip() else "<p>None yet.</p>")
    filed = read_tickets(root, filed=True)
    waiting = read_tickets(root)
    out += "<h2 id='tickets'>Your tickets</h2>"
    if waiting:
        out += f"<p>{len(waiting)} waiting to be filed by the producer.</p>"
    out += ("<table><tr><th>ticket</th><th>title</th><th>filed as</th></tr>" + "".join(
        f"<tr><td>{H.escape(t.get('ticket', ''))}</td><td>{H.escape(t.get('title', ''))}</td><td>{H.escape(t['filed_as'])}</td></tr>"
        for t in filed[-30:]) + "</table>" if filed else "<p>None filed yet: use <b>+ Ticket</b> on any page.</p>")
    return out


def roadmap_html(root: Path, game: str, data: dict, orders: list[dict]) -> str:
    import html as H
    ms = data["milestone"]
    allms = sorted({m for d in data["depts"].values() for m in d["by_milestone"]})
    names = {d["id"]: d["name"] for d in departments()}
    head = "<tr><th>department</th><th>open</th>" + "".join(f"<th>{m} open</th>" for m in allms) + "<th>in progress</th><th>waiting on you</th><th>done</th><th>total</th></tr>"
    body, tot = [], {"open": 0, "in_progress": 0, "waiting": 0, "done": 0, "total": 0, **{m: 0 for m in allms}}
    for dep, x in data["depts"].items():
        for k in ("open", "in_progress", "waiting", "done", "total"):
            tot[k] += x[k]
        for m in allms:
            tot[m] += x["by_milestone"].get(m, 0)
        body.append(f'<tr><td><a href="dept-{H.escape(dep)}.html">{H.escape(names.get(dep, dep))}</a></td><td class="n">{x["open"]}</td>'
                    + "".join(f'<td class="n">{x["by_milestone"].get(m, 0) or ""}</td>' for m in allms)
                    + f'<td class="n">{x["in_progress"] or ""}</td><td class="n">{x["waiting"] or ""}</td><td class="n">{x["done"]}</td><td class="n">{x["total"]}</td></tr>')
    body.append("<tr><th>all</th>" + "".join(f'<th class="n">{tot[k]}</th>' for k in ["open", *allms, "in_progress", "waiting", "done", "total"]) + "</tr>")
    road = root / "docs/studio/ROADMAP.md"
    text = md_html(road.read_text(encoding="utf-8")) if road.exists() else "<p>No ROADMAP.md yet.</p>"
    text = re.sub(r"^<h2[^>]*>Roadmap[^<]*</h2>", "", text)
    return shell(game, "roadmap", "rv-overview rv-roadmap",
                 f"<p>Current milestone: <b>{H.escape(ms)}</b>. Numbers as of {H.escape(data['updated'])}.</p>"
                 f'<h2 id="summary">Backlog summary</h2><table class="sumt">{head}{"".join(body)}</table>'
                 + in_flight_html(root, orders)
                 + f'<h2 id="plan">The plan</h2>{text}')


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--root", help="game repo (default: git root of cwd)")
    p.add_argument("--write", action="store_true")
    p.add_argument("--force", action="store_true", help="allow --write on non-main branches in team repos")
    p.add_argument("--next", action="store_true")
    p.add_argument("--hub", default="", help="optional Review Hub URL for server-minted --next WO numbers")
    p.add_argument("--check", action="store_true")
    p.add_argument("--attention", action="store_true")
    p.add_argument("--html", help="write the board as an HTML page here")
    p.add_argument("--game", help="title for --html or hub --next (default: repo folder name)")
    a = p.parse_args()
    global ROOT
    root = ROOT = Path(a.root) if a.root else repo_root()
    if not (root / "docs/studio").is_dir():
        print(f"no docs/studio in {root} (apply the kit first)", file=sys.stderr)
        return 2
    orders, backlog = read_orders(root), read_backlog(root)
    if a.next:
        hub_url = (a.hub or os.environ.get("REVIEW_HUB_URL", "")).strip()
        if hub_url and a.game:
            sr = Path(__file__).with_name("send_review.py")
            if sr.is_file():
                env = {**os.environ, "REVIEW_HUB_NO_LOCAL_FALLBACK": "1"}
                r = subprocess.run([sys.executable, str(sr), "--game", a.game, "--hub", hub_url, "--next-wo"], env=env)
                if r.returncode == 0:
                    return 0
        n = max([int(re.sub(r"\D", "", o["id"]) or 0) for o in orders] + [0]) + 1
        print(f"WO-{n:03d}")
        return 0
    if a.check:
        probs = check(orders, backlog)
        for pr in probs:
            print("BOARD:", pr)
        print(f"BOARD-CHECK: {'PASS' if not probs else 'FAIL'} ({len(orders)} work orders, {len(backlog)} backlog items, {len(probs)} problems)")
        return 1 if probs else 0
    text = render(orders, backlog)
    if a.attention:
        need = attention(root, orders)
        for x in need:
            print(f"NEEDS-YOU: {x['kind']} {x['id']} {x['title']}: {x['why']}")
        print(f"ATTENTION: {len(need)} item(s) for the human")
        return 0
    if a.html:
        import json
        out = Path(a.html)
        out.parent.mkdir(parents=True, exist_ok=True)
        game = a.game or root.name
        data = studio_data(root, orders, backlog)
        out.write_text(roadmap_html(root, game, data, orders), encoding="utf-8")
        out.with_name("studio.js").write_text("window.STUDIO = " + json.dumps(data) + ";\n", encoding="utf-8")
        print(f"wrote {out}, studio.js", file=sys.stderr)
        return 0
    print(text)
    if a.write:
        branch = ""
        try:
            branch = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
        except Exception:
            pass
        if branch and branch not in ("main", "master", "HEAD") and not a.force:
            print(
                f"note: on branch '{branch}' — in team repos, avoid committing docs/studio/BOARD.md on feature branches "
                "(regenerate on main after merge, or pass --force)",
                file=sys.stderr,
            )
        (root / "docs/studio/BOARD.md").write_text(text + "\n", encoding="utf-8")
        print(f"wrote docs/studio/BOARD.md", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
