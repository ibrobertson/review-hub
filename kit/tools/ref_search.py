#!/usr/bin/env python3
"""ref_search: find reference models and photos before building an asset
(WORKFLOW.md, "References before every asset").

    python ref_search.py sketchfab "ponderosa pine" "low poly pine" [--count 24] [--all-licences]
    python ref_search.py sketchfab-info <uid> [<uid> ...]
    python ref_search.py polyhaven pine fir rock boulder [--type models|textures]
    python ref_search.py polyhaven-get <asset_id> --out art/reference/<asset>/scans [--res 1k]
    python ref_search.py commons "riverbank grass" --out art/reference/<asset>/photos [--limit 8] [--width 1280]

Sketchfab: public search API, downloadable models only, sorted by likes. It
lists licence, faces, animations and archive sizes; downloading needs the
user's own login on the site, if they use it (Claude in Chrome on the review machine: Download ->
glTF/.glb, lands in ~/Downloads). NonCommercial models are fine to *study*
(references are never shipped) but are flagged.
Poly Haven: CC0 scans and models, downloaded directly (glTF + textures).
Wikimedia Commons: licensed real-world photos, downloaded with HTTP 429/503
back-off and written with licence, author and source URL into LINKS.md (and
commons_meta.json).
No third-party dependencies.
"""
from __future__ import annotations

import argparse
import email.utils
import http.client
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

UA = {
    "User-Agent": (
        f"claude-gamedev-kit-ref-search/1.1 "
        f"(local reference-study tool; non-commercial study) "
        f"Python-urllib/{sys.version_info.major}.{sys.version_info.minor}"
    )
}

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
RETRYABLE_HTTP_CODES = {429, 503}
ALLOWED_PHOTO_MIMES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
_VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_BLOCK_TAGS = {"br", "p", "div", "li", "tr", "td", "th"}


class _TextExtractor(HTMLParser):
    """Strip HTML tags to plain text while skipping hidden/style/script spans."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_stack: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._skip_stack:
            if t not in _VOID_TAGS:
                self._skip_stack.append(t)
            return
        style = ""
        for k, v in attrs:
            if k.lower() == "style" and v:
                style = v
                break
        if t in ("style", "script") or re.search(r"display\s*:\s*none", style, re.I):
            if t not in _VOID_TAGS:
                self._skip_stack.append(t)
            return
        if t in _BLOCK_TAGS:
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._skip_stack:
            for idx in range(len(self._skip_stack) - 1, -1, -1):
                if self._skip_stack[idx] == t:
                    del self._skip_stack[idx:]
                    break
            return
        if t in _BLOCK_TAGS:
            self._parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skip_stack:
            self._parts.append(data)

    def text(self) -> str:
        return " ".join("".join(self._parts).split())


def strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    parser = _TextExtractor()
    parser.feed(str(raw))
    parser.close()
    return parser.text()


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    text = value.strip()
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        return None


def _close_http_error(exc: BaseException) -> None:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            exc.close()
        except Exception:
            pass


def fetch_with_retry(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 60.0,
    max_retries: int = 5,
    base_backoff: float = 2.0,
    max_backoff: float = 60.0,
    opener=None,
    sleep_fn=None,
    log_fn=None,
) -> bytes:
    """Fetch URL bytes with exponential back-off on HTTP 429/503 and HTTPException."""
    if max_retries < 0:
        raise ValueError("max_retries must be >= 0")

    open_url = opener or urllib.request.urlopen
    do_sleep = sleep_fn or time.sleep
    log = log_fn or (lambda msg: print(msg, file=sys.stderr))
    req_headers = dict(UA)
    if headers:
        req_headers.update(headers)

    for attempt in range(max_retries + 1):
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with open_url(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP_CODES or attempt >= max_retries:
                raise
            retry_after = _parse_retry_after(exc.headers.get("Retry-After") if exc.headers else None)
            exp_wait = min(max_backoff, base_backoff * (2 ** attempt))
            if retry_after is not None and retry_after > 0:
                wait = min(retry_after, max(max_backoff, 120.0))
            else:
                wait = exp_wait
            _close_http_error(exc)
            log(f"  HTTP {exc.code} — retrying in {wait:.1f}s (attempt {attempt + 1}/{max_retries})")
            do_sleep(wait)
        except http.client.HTTPException as exc:
            if attempt >= max_retries:
                raise
            wait = min(max_backoff, base_backoff * (2 ** attempt))
            log(f"  HTTP error ({exc}) — retrying in {wait:.1f}s (attempt {attempt + 1}/{max_retries})")
            do_sleep(wait)
    raise RuntimeError("unreachable")


def detect_image_ext(data: bytes) -> str | None:
    """Return canonical image extension from magic bytes, or None if not JPEG/PNG/WebP."""
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _sanitize_stem(title: str, max_len: int = 80) -> str:
    name = title
    if name.lower().startswith("file:"):
        name = name[5:]
    stem = Path(name).stem or name
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
    slug = re.sub(r"_+", "_", slug)
    if not slug:
        slug = "commons_image"
    return slug[:max_len].rstrip("._-") or "commons_image"


def _md_cell(text: str) -> str:
    return " ".join(text.split()).replace("\\", "\\\\").replace("|", "\\|")


def _md_link_text(text: str) -> str:
    return _md_cell(text).replace("[", "\\[").replace("]", "\\]")


def _md_url(url: str) -> str:
    return url.strip().replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _extract_commons_meta(page: dict, width: int) -> dict | None:
    ii_list = page.get("imageinfo") or []
    if not ii_list:
        return None
    ii = ii_list[0]
    mime = (ii.get("mime") or "").lower()
    if mime not in ALLOWED_PHOTO_MIMES:
        return None
    download_url = (ii.get("thumburl") if width > 0 else None) or ii.get("url")
    if not download_url:
        return None

    extmeta = ii.get("extmetadata") or {}

    def meta_val(*keys: str) -> str:
        for k in keys:
            entry = extmeta.get(k)
            if isinstance(entry, dict):
                val = strip_html(entry.get("value"))
                if val:
                    return val
        return ""

    raw_title = page.get("title") or ""
    clean_file_title = raw_title[5:] if raw_title.lower().startswith("file:") else raw_title
    title = meta_val("ObjectName") or Path(clean_file_title).stem or clean_file_title or "Untitled"
    author = meta_val("Artist", "Attribution", "Credit") or "Unknown"
    licence = meta_val("LicenseShortName", "UsageTerms", "License") or "Unknown"
    source_url = ii.get("descriptionurl") or (
        f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(raw_title.replace(' ', '_'))}"
    )

    return {
        "page_title": raw_title,
        "title": title,
        "author": author,
        "licence": licence,
        "source_url": source_url,
        "download_url": download_url,
        "mime": mime,
        "width": ii.get("width"),
        "height": ii.get("height"),
        "thumb_width": ii.get("thumbwidth"),
        "thumb_height": ii.get("thumbheight"),
    }


def _load_commons_meta(meta_path: Path) -> list[dict]:
    if not meta_path.exists():
        return []
    try:
        loaded = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return []
    if not isinstance(loaded, list):
        return []
    valid: list[dict] = []
    for item in loaded:
        if not isinstance(item, dict):
            continue
        src_url = item.get("source_url")
        fname = item.get("file")
        if not isinstance(src_url, str) or not src_url.strip():
            continue
        if not isinstance(fname, str) or not fname.strip():
            continue
        safe_name = Path(fname).name
        if not safe_name or safe_name in (".", ".."):
            continue
        cleaned = dict(item)
        cleaned["file"] = safe_name
        valid.append(cleaned)
    return valid


def _resolve_output_path(
    dest: Path,
    stem: str,
    ext: str,
    existing_for_url: str | None,
) -> tuple[Path, Path | None]:
    """Return (out_path, stale_path_to_remove).

    Reuses `existing_for_url` only when its extension matches `ext`. When the
    format changed on a rerun, writes to a matching-extension path and flags
    the old mismatched file for removal.
    """
    stale: Path | None = None
    if existing_for_url:
        safe_existing = Path(existing_for_url).name
        if safe_existing and safe_existing not in (".", ".."):
            existing_path = dest / safe_existing
            if existing_path.suffix.lower() == ext.lower():
                return existing_path, None
            stale = existing_path
            stem = existing_path.stem or stem

    candidate = dest / f"{stem}{ext}"
    if not candidate.exists():
        return candidate, stale
    n = 2
    while True:
        candidate = dest / f"{stem}_{n}{ext}"
        if not candidate.exists():
            return candidate, stale
        n += 1


def _extract_md_link_urls(text: str) -> set[str]:
    urls: set[str] = set()
    for match in re.findall(r"\]\(([^)\s]+)\)", text):
        urls.add(match)
        urls.add(_md_url(match))
    return urls


def _write_commons_metadata(dest: Path, records: list[dict]) -> None:
    meta_path = dest / "commons_meta.json"
    existing_records = _load_commons_meta(meta_path)
    prev_file_by_url = {r["source_url"]: r["file"] for r in existing_records}

    by_url = {r["source_url"]: r for r in existing_records}
    for rec in records:
        by_url[rec["source_url"]] = rec
    merged = list(by_url.values())
    meta_path.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    links_path = dest / "LINKS.md"
    if not links_path.exists():
        header = (
            "# Wikimedia Commons references (study only)\n\n"
            "| File | Source | Author | Licence | Why picked |\n"
            "|---|---|---|---|---|\n"
        )
        links_path.write_text(header, encoding="utf-8")
    existing_links = links_path.read_text(encoding="utf-8")
    existing_urls = _extract_md_link_urls(existing_links)

    # Update filename in existing LINKS.md row if an image's extension changed on rerun.
    updated_links = existing_links
    for rec in records:
        md_dest = _md_url(rec["source_url"])
        prev_file = prev_file_by_url.get(rec["source_url"])
        if prev_file and prev_file != rec["file"] and (
            md_dest in existing_urls or rec["source_url"] in existing_urls
        ):
            lines = updated_links.splitlines(keepends=True)
            for i, line in enumerate(lines):
                if f"]({md_dest})" in line or f"]({rec['source_url']})" in line:
                    lines[i] = line.replace(f"`{prev_file}`", f"`{rec['file']}`", 1)
            updated_links = "".join(lines)

    new_lines: list[str] = []
    for rec in records:
        md_dest = _md_url(rec["source_url"])
        if md_dest in existing_urls or rec["source_url"] in existing_urls:
            continue
        existing_urls.add(md_dest)
        existing_urls.add(rec["source_url"])
        row = (
            f"| `{rec['file']}` "
            f"| [{_md_link_text(rec['title'])}]({md_dest}) "
            f"| {_md_cell(rec['author'])} "
            f"| {_md_cell(rec['licence'])} "
            f"| Wikimedia Commons search: \"{_md_cell(rec['query'])}\" |"
        )
        new_lines.append(row)

    if new_lines:
        sep = "" if updated_links.endswith("\n") else "\n"
        updated_links = updated_links + sep + "\n".join(new_lines) + "\n"
    if updated_links != existing_links:
        links_path.write_text(updated_links, encoding="utf-8")


def commons(
    query: str,
    out: str,
    limit: int = 8,
    width: int = 1280,
    delay: float = 0.5,
    max_retries: int = 5,
    *,
    opener=None,
    sleep_fn=None,
) -> int:
    if limit <= 0:
        print("REF-SEARCH-COMMONS: FAIL (--limit must be > 0)")
        return 1
    if width < 0:
        print("REF-SEARCH-COMMONS: FAIL (--width must be >= 0)")
        return 1
    if delay < 0:
        print("REF-SEARCH-COMMONS: FAIL (--delay must be >= 0)")
        return 1
    if max_retries < 0:
        print("REF-SEARCH-COMMONS: FAIL (--max-retries must be >= 0)")
        return 1

    do_sleep = sleep_fn or time.sleep
    dest = Path(out)
    dest.mkdir(parents=True, exist_ok=True)

    # Load previously recorded URL -> safe filename mapping so reruns don't create duplicates.
    existing_url_to_file = {
        item["source_url"]: item["file"]
        for item in _load_commons_meta(dest / "commons_meta.json")
    }

    params = {
        "action": "query",
        "format": "json",
        "formatversion": "2",
        "generator": "search",
        "gsrnamespace": "6",
        "gsrsearch": query,
        "gsrlimit": str(min(50, max(limit * 3, 15))),
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|mime|size",
    }
    if width > 0:
        params["iiurlwidth"] = str(width)
    search_url = f"{COMMONS_API}?{urllib.parse.urlencode(params)}"

    try:
        raw = fetch_with_retry(
            search_url,
            headers={"Accept": "application/json"},
            max_retries=max_retries,
            opener=opener,
            sleep_fn=do_sleep,
        )
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("unexpected non-object JSON payload")
    except (urllib.error.URLError, http.client.HTTPException, UnicodeDecodeError, ValueError, OSError) as exc:
        _close_http_error(exc)
        print(f"REF-SEARCH-COMMONS: FAIL (search failed: {exc})")
        return 1

    pages = data.get("query", {}).get("pages", [])
    if not isinstance(pages, list):
        pages = []
    pages.sort(key=lambda p: p.get("index", 999999) if isinstance(p, dict) else 999999)

    candidates = []
    for p in pages:
        if not isinstance(p, dict):
            continue
        meta = _extract_commons_meta(p, width)
        if meta is not None:
            candidates.append(meta)

    if not candidates:
        print(f"REF-SEARCH-COMMONS: FAIL (0 usable JPEG/PNG/WebP images found for {query!r})")
        return 1

    downloaded: list[dict] = []
    failed = 0
    for idx, cand in enumerate(candidates):
        if len(downloaded) >= limit:
            break
        if idx > 0 and delay > 0:
            do_sleep(delay)
        try:
            img_bytes = fetch_with_retry(
                cand["download_url"],
                max_retries=max_retries,
                opener=opener,
                sleep_fn=do_sleep,
            )
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            _close_http_error(exc)
            failed += 1
            print(f"  skip {cand['page_title']}: download error ({exc})", file=sys.stderr)
            continue

        ext = detect_image_ext(img_bytes)
        if ext is None:
            failed += 1
            print(f"  skip {cand['page_title']}: response is not a valid JPEG/PNG/WebP image", file=sys.stderr)
            continue

        stem = _sanitize_stem(cand["page_title"] or cand["title"])
        out_path, stale_path = _resolve_output_path(
            dest, stem, ext, existing_url_to_file.get(cand["source_url"])
        )
        out_path.write_bytes(img_bytes)
        if stale_path is not None and stale_path != out_path and stale_path.exists():
            try:
                stale_path.unlink()
            except OSError:
                pass
        existing_url_to_file[cand["source_url"]] = out_path.name

        rec = {
            "file": out_path.name,
            "title": cand["title"],
            "author": cand["author"],
            "licence": cand["licence"],
            "source_url": cand["source_url"],
            "download_url": cand["download_url"],
            "mime": cand["mime"],
            "width": cand["width"],
            "height": cand["height"],
            "thumb_width": cand["thumb_width"],
            "thumb_height": cand["thumb_height"],
            "bytes": len(img_bytes),
            "query": query,
        }
        downloaded.append(rec)
        if cand["thumb_width"] and cand["width"] and cand["thumb_width"] <= cand["width"]:
            out_w, out_h = cand["thumb_width"], cand["thumb_height"]
        else:
            out_w, out_h = cand["width"], cand["height"]
        dims = f"{out_w}x{out_h}"
        print(f"  {out_path.name}  ({dims}, {mb(len(img_bytes))})  [{cand['licence']}]  by {cand['author']}")
        print(f"    {cand['source_url']}")

    if not downloaded:
        print(f"REF-SEARCH-COMMONS: FAIL (0 files downloaded, {failed} failed)")
        return 1

    _write_commons_metadata(dest, downloaded)
    extra = f", {failed} skipped" if failed else ""
    print(f"Metadata: {dest / 'LINKS.md'} and {dest / 'commons_meta.json'}")
    print(f"REF-SEARCH-COMMONS: PASS ({len(downloaded)} files downloaded{extra} -> {dest})")
    return 0


def get(url: str):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def mb(n):
    return f"{n / 1e6:.1f}MB" if n else "-"


def sketchfab(queries, count, all_licences):
    seen = set()
    rows = []
    for q in queries:
        url = ("https://api.sketchfab.com/v3/search?type=models&downloadable=true&sort_by=-likeCount"
               f"&count={count}&q={urllib.parse.quote(q)}")
        for m in get(url).get("results", []):
            if m["uid"] in seen:
                continue
            seen.add(m["uid"])
            lic = (m.get("license") or {}).get("label", "?")
            if not all_licences and "NoDerivs" in lic:
                continue
            glb = ((m.get("archives") or {}).get("glb") or {}).get("size")
            rows.append((m.get("likeCount", 0), m["uid"], m["name"][:48], m["user"]["username"][:18], lic,
                         m.get("faceCount") or 0, m.get("animationCount") or 0, glb, q))
    rows.sort(reverse=True)
    print(f"{'likes':>5}  {'uid':32}  {'name':48}  {'author':18}  {'faces':>7}  anim  {'glb':>7}  licence")
    for likes, uid, name, author, lic, faces, anim, glb, q in rows:
        flag = "  [NC: study only]" if "NonCommercial" in lic else ""
        print(f"{likes:5}  {uid}  {name:48}  {author:18}  {faces:7}  {anim:4}  {mb(glb):>7}  {lic}{flag}")
    print(f"\n{len(rows)} models. Page: https://sketchfab.com/3d-models/<uid>")


def sketchfab_info(uids):
    for uid in uids:
        m = get(f"https://api.sketchfab.com/v3/models/{uid}")
        lic = (m.get("license") or {}).get("label", "?")
        arch = {k: mb((v or {}).get("size")) for k, v in (m.get("archives") or {}).items() if v}
        desc = " ".join((m.get("description") or "").split())[:300]
        print(f"{m['name']}  ({uid})\n  by {m['user']['username']}  licence: {lic}  faces {m.get('faceCount')}"
              f"  vertices {m.get('vertexCount')}  animations {m.get('animationCount')}\n  archives: {arch}"
              f"\n  tags: {', '.join(t['name'] for t in m.get('tags', [])[:15])}\n  {desc}\n  {m.get('viewerUrl')}\n")


def polyhaven(words, kind):
    d = get(f"https://api.polyhaven.com/assets?t={kind}")
    hits = []
    for aid, a in d.items():
        hay = " ".join([aid, a.get("name", ""), *a.get("categories", []), *a.get("tags", [])]).lower()
        if any(w.lower() in hay for w in words):
            hits.append((aid, a.get("name", ""), a.get("polycount", "-"), ", ".join(a.get("categories", [])[:4])))
    for aid, name, poly, cats in sorted(hits):
        print(f"{aid:28}  {name:32}  polys {poly!s:>9}  {cats}")
    print(f"\n{len(hits)} assets, all CC0. Page: https://polyhaven.com/a/<id>")


def polyhaven_get(aid, out, res):
    files = get(f"https://api.polyhaven.com/files/{aid}")
    gl = files.get("gltf", {}).get(res, {}).get("gltf")
    if not gl:
        sys.exit(f"no {res} glTF for {aid}; available: {list(files.get('gltf', {}))}")
    dest = Path(out) / aid
    dest.mkdir(parents=True, exist_ok=True)

    def fetch(url, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=300) as r:
            path.write_bytes(r.read())

    fetch(gl["url"], dest / Path(urllib.parse.urlparse(gl["url"]).path).name)
    for rel, inc in (gl.get("include") or {}).items():
        fetch(inc["url"], dest / rel)
    (dest / "SOURCE.txt").write_text(f"https://polyhaven.com/a/{aid}\nLicence: CC0 (Poly Haven)\nResolution: {res}\n")
    total = sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())
    print(f"{aid}: {mb(total)} -> {dest}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sketchfab")
    s.add_argument("queries", nargs="+")
    s.add_argument("--count", type=int, default=24)
    s.add_argument("--all-licences", action="store_true", help="include NoDerivs")
    s = sub.add_parser("sketchfab-info")
    s.add_argument("uids", nargs="+")
    s = sub.add_parser("polyhaven")
    s.add_argument("words", nargs="+")
    s.add_argument("--type", default="models", choices=["models", "textures", "hdris"])
    s = sub.add_parser("polyhaven-get")
    s.add_argument("asset")
    s.add_argument("--out", required=True)
    s.add_argument("--res", default="1k")
    s = sub.add_parser("commons", help="search Wikimedia Commons and download licensed photos")
    s.add_argument("query", help='search query (e.g. "riverbank grass")')
    s.add_argument("--out", required=True, help="output directory for photos and LINKS.md")
    s.add_argument("--limit", type=int, default=8, help="max photos to download (default 8)")
    s.add_argument("--width", type=int, default=1280,
                   help="target thumbnail width in px, 0 for original (default 1280)")
    s.add_argument("--delay", type=float, default=0.5,
                   help="polite delay in seconds between downloads (default 0.5)")
    s.add_argument("--max-retries", type=int, default=5,
                   help="max retries on HTTP 429/503 (default 5)")
    a = p.parse_args()
    if a.cmd == "sketchfab":
        sketchfab(a.queries, a.count, a.all_licences)
    elif a.cmd == "sketchfab-info":
        sketchfab_info(a.uids)
    elif a.cmd == "polyhaven":
        polyhaven(a.words, a.type)
    elif a.cmd == "polyhaven-get":
        polyhaven_get(a.asset, a.out, a.res)
    else:
        return commons(
            a.query,
            a.out,
            limit=a.limit,
            width=a.width,
            delay=a.delay,
            max_retries=a.max_retries,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
