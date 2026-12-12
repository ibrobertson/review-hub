#!/usr/bin/env python3
"""reddit_dump: Reddit threads and searches as Markdown Claude can read.

Uses the Arctic Shift archive API (https://arctic-shift.photon-reddit.com),
which mirrors Reddit and needs no login. reddit.com itself blocks fetching.

    python reddit_dump.py thread 1ydhog9                    # post + full comment tree
    python reddit_dump.py thread https://www.reddit.com/r/ClaudeAI/comments/1ydhog9/...
    python reddit_dump.py search ClaudeGameDev --query "blender" --after 2026-01-01
    python reddit_dump.py search godot --title claude --after 2026-06-01 --threads 5
    python reddit_dump.py comments godot --body "claude code" --after 2026-09-01
    python reddit_dump.py latest ClaudeGameDev --limit 50

Options common to all: --out FILE (default stdout), --min-score N.
`search --threads N` also dumps the full comment trees of the top N results.
Search over a whole large subreddit can time out; narrow it with --after/--before
(the tool retries with backoff and, on repeated timeouts, splits the date range).
No dependencies beyond the Python standard library.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://arctic-shift.photon-reddit.com/api"
UA = "reddit-dump/0.1 (claude-gamedev-kit)"


# ---------------------------------------------------------------- http

def get(path: str, params: dict, tries: int = 5) -> list | dict:
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    url = f"{API}/{path}?{q}"
    delay = 2.0
    last = ""
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = json.load(r)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = str(e)
        else:
            if body.get("error"):
                last = body["error"]
                if "requires" in last or "invalid" in last.lower():
                    raise SystemExit(f"API error: {last}")
            else:
                return body.get("data") or []
        time.sleep(delay)
        delay *= 2
    raise TimeoutError(last or "request failed")


def to_epoch(s: str | None) -> int | None:
    if not s:
        return None
    if s.isdigit():
        return int(s)
    return int(dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp())


def day(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d")


def windowed(path: str, params: dict, after: int | None, before: int | None, limit: int) -> list:
    """Run a search; on timeouts split [after, before) in half and retry each part."""
    try:
        return get(path, {**params, "after": after, "before": before, "limit": limit}, tries=3)
    except TimeoutError:
        lo = after or to_epoch("2015-01-01")
        hi = before or int(time.time())
        if hi - lo < 7 * 86400:
            print(f"[reddit_dump] giving up on {day(lo)}..{day(hi)}", file=sys.stderr)
            return []
        mid = (lo + hi) // 2
        print(f"[reddit_dump] timeout; splitting {day(lo)}..{day(hi)}", file=sys.stderr)
        # newest half first, since results are sorted newest first
        out = windowed(path, params, mid, hi, limit)
        if len(out) < limit:
            out += windowed(path, params, lo, mid, limit - len(out))
        return out


# ---------------------------------------------------------------- formatting

def clean(text: str) -> str:
    text = (text or "").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = text.replace("&#x200B;", "").strip()
    return text


def quote(text: str, depth: int) -> str:
    prefix = "> " * depth
    return "\n".join(prefix + line if line else prefix.rstrip() for line in clean(text).splitlines())


def post_md(p: dict, heading: str = "#") -> str:
    url = f"https://www.reddit.com{p.get('permalink', '')}" if p.get("permalink") else ""
    lines = [
        f"{heading} {clean(p.get('title', ''))}",
        "",
        f"r/{p.get('subreddit')} · u/{p.get('author')} · {day(p['created_utc'])} · "
        f"score {p.get('score', '?')} · {p.get('num_comments', '?')} comments · id {p.get('id')}",
    ]
    if url:
        lines.append(url)
    if p.get("url") and "reddit.com" not in p["url"] and "redd.it" not in p["url"]:
        lines.append(f"Link: {p['url']}")
    body = clean(p.get("selftext", ""))
    if body and body not in ("[removed]", "[deleted]"):
        lines += ["", body]
    return "\n".join(lines)


def tree_md(nodes: list, min_score: int, depth: int = 0) -> list[str]:
    out = []
    for n in nodes:
        if n.get("kind") != "t1":
            continue  # "more" stubs
        c = n["data"]
        replies = c.get("replies")
        kids = replies.get("data", {}).get("children", []) if isinstance(replies, dict) else []
        body = clean(c.get("body", ""))
        keep = (c.get("score") or 0) >= min_score and body not in ("[removed]", "[deleted]", "")
        if keep:
            op = " (OP)" if c.get("is_submitter") else ""
            out.append(quote(f"**u/{c.get('author')}{op}** · {c.get('score', '?')} pts\n{body}", depth + 1))
            out.append("")
        out += tree_md(kids, min_score, depth + 1 if keep else depth)
    return out


def thread_md(post_id: str, min_score: int) -> str:
    post = get("posts/ids", {"ids": post_id})
    if not post:
        return f"# {post_id}\n\n(not in the archive)\n"
    flat = all_comments(post_id)
    lines = [post_md(post[0]), "",
             f"## Comments ({len(flat)} archived of {post[0].get('num_comments', '?')})", ""]
    lines += tree_md(build_tree(flat, post_id), min_score)
    return "\n".join(lines)


def all_comments(post_id: str) -> list[dict]:
    """Every archived comment of a thread, oldest first (paged by time)."""
    out, after, seen = [], None, set()
    while True:
        page = get("comments/search", {"link_id": post_id, "limit": 100, "sort": "asc", "after": after})
        new = [c for c in page if c["id"] not in seen]
        if not new:
            return out
        out += new
        seen.update(c["id"] for c in new)
        if len(page) < 100:
            return out
        after = page[-1]["created_utc"] - 1  # inclusive overlap; dupes dropped by id
        time.sleep(0.5)


def build_tree(flat: list[dict], post_id: str) -> list[dict]:
    """Nest flat comments into the comments/tree shape tree_md expects."""
    nodes = {c["id"]: {"kind": "t1", "data": {**c, "replies": {"data": {"children": []}}}} for c in flat}
    roots = []
    for c in flat:
        parent = (c.get("parent_id") or "")
        pid = parent[3:] if parent.startswith("t1_") else None
        if pid and pid in nodes:
            nodes[pid]["data"]["replies"]["data"]["children"].append(nodes[c["id"]])
        else:
            roots.append(nodes[c["id"]])
    key = lambda n: -(n["data"].get("score") or 0)
    for n in nodes.values():
        n["data"]["replies"]["data"]["children"].sort(key=key)
    return sorted(roots, key=key)


def post_id_of(s: str) -> str:
    m = re.search(r"comments/([a-z0-9]+)", s) or re.search(r"redd\.it/([a-z0-9]+)", s)
    return m.group(1) if m else s.removeprefix("t3_")


# ---------------------------------------------------------------- commands

def cmd_thread(a) -> str:
    return "\n\n---\n\n".join(thread_md(post_id_of(t), a.min_score) for t in a.ids)


def cmd_search(a) -> str:
    params = {"subreddit": a.subreddit, "author": a.author, "query": a.query,
              "title": a.title, "selftext": a.selftext, "sort": "desc"}
    posts = windowed("posts/search", params, to_epoch(a.after), to_epoch(a.before), a.limit)
    posts = [p for p in posts if (p.get("score") or 0) >= a.min_score]
    desc = " ".join(f"{k}={v}" for k, v in params.items() if v and k != "sort")
    lines = [f"# Reddit search: {desc}", "",
             f"{len(posts)} posts, {a.after or 'start'} → {a.before or 'now'}", ""]
    for p in posts:
        lines += [post_md(p, "##"), ""]
    if a.threads:
        top = sorted(posts, key=lambda p: (p.get("num_comments") or 0) + (p.get("score") or 0),
                     reverse=True)[: a.threads]
        lines += ["", "# Full threads", ""]
        for p in top:
            lines += [thread_md(p["id"], a.min_score).replace("\n# ", "\n## ", 1), "", "---", ""]
            time.sleep(1)
    return "\n".join(lines)


def cmd_comments(a) -> str:
    params = {"subreddit": a.subreddit, "author": a.author, "body": a.body, "sort": "desc"}
    cs = windowed("comments/search", params, to_epoch(a.after), to_epoch(a.before), a.limit)
    cs = [c for c in cs if (c.get("score") or 0) >= a.min_score]
    lines = [f"# Reddit comments: r/{a.subreddit} body={a.body!r}", "", f"{len(cs)} comments", ""]
    for c in cs:
        pid = (c.get("link_id") or "").removeprefix("t3_")
        lines += [f"## u/{c.get('author')} · {day(c['created_utc'])} · {c.get('score', '?')} pts · "
                  f"thread {pid}", f"https://www.reddit.com/comments/{pid}/_/{c.get('id')}", "",
                  clean(c.get("body", "")), ""]
    return "\n".join(lines)


def cmd_latest(a) -> str:
    a.author = a.query = a.title = a.selftext = None
    a.threads = a.threads or 0
    return cmd_search(a)


def main() -> int:
    p = argparse.ArgumentParser(prog="reddit_dump", description=__doc__.splitlines()[0])
    p.add_argument("--out", help="write Markdown here instead of stdout")
    p.add_argument("--min-score", type=int, default=-1000, help="drop posts/comments below this score")
    sub = p.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("thread", help="post + comment tree, by id or URL")
    t.add_argument("ids", nargs="+")

    def search_args(sp):
        sp.add_argument("subreddit")
        sp.add_argument("--after", help="YYYY-MM-DD or epoch")
        sp.add_argument("--before", help="YYYY-MM-DD or epoch")
        sp.add_argument("--limit", type=int, default=100, help="max results (API max 100)")
        sp.add_argument("--threads", type=int, default=0, help="also dump top N full threads")

    s = sub.add_parser("search", help="search posts in a subreddit")
    search_args(s)
    s.add_argument("--query", help="words in title or body")
    s.add_argument("--title", help="words in title")
    s.add_argument("--selftext", help="words in body")
    s.add_argument("--author")

    c = sub.add_parser("comments", help="search comments in a subreddit")
    c.add_argument("subreddit")
    c.add_argument("--body", required=True)
    c.add_argument("--author")
    c.add_argument("--after")
    c.add_argument("--before")
    c.add_argument("--limit", type=int, default=100)

    lt = sub.add_parser("latest", help="newest posts in a subreddit")
    search_args(lt)

    a = p.parse_args()
    if a.cmd in ("search", "latest", "comments"):
        a.limit = max(1, min(a.limit, 100))
    md = {"thread": cmd_thread, "search": cmd_search, "comments": cmd_comments,
          "latest": cmd_latest}[a.cmd](a)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(md + "\n")
        print(f"[reddit_dump] wrote {a.out} ({len(md) // 1024} KB)", file=sys.stderr)
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
