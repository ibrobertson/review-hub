# indexer.py: rebuilds one game's review site: reviews.js (the review list
# and departments), index.html (Reviews home: one tile per department, then
# every review), dept-<id>.html (one department's work area), and with
# --site also ~/Review/index.html (All games). Part of the game dev kit
# (review-site/). send_review.py pipes it to the review machine as
# `python3 - <game dir> [--site]` after copying the site code into
# <game dir>/_site/, or runs it locally on a game repo's reviews/ copy.
# Docs: REVIEW-SITE.md.
import html, json, os, re, sys
from pathlib import Path

root = Path(os.path.expanduser(sys.argv[1]))
SITE = "--site" in sys.argv[2:]   # the live site on the review machine (not a repo copy)
NAV = '<div id="rvnav"></div><script src="../reviews.js"></script>'
E = html.escape
DEPTS = json.loads((root / "_site/departments.json").read_text(encoding="utf-8"))
NAMES = {d["id"]: d["name"] for d in DEPTS}


def meta(d: Path) -> dict | None:
    j = d / "review.json"
    if j.exists():
        try:
            m = json.loads(j.read_text(encoding="utf-8"))
            m.setdefault("dept", "unsorted")
            return m
        except ValueError:
            pass
    page = d / "index.html"
    if not page.exists():
        return None
    t = page.read_text(encoding="utf-8", errors="replace")
    def grab(pat, default=""):
        m = re.search(pat, t, re.S)
        return html.unescape(m.group(1)).strip() if m else default
    title = grab(r"<h1>(.*?)</h1>", d.name)
    when = grab(r"<small>(\d{4}-\d\d-\d\d \d\d:\d\d)</small>") or d.name[:10] + " 00:00"
    imgs = re.findall(r'<img src="([^"]+)"', t)
    m = {"folder": d.name, "title": title.split(": ", 1)[-1], "time": when, "dept": "unsorted",
         "note": grab(r'<div class="note">(.*?)</div>'), "images": len(imgs),
         "thumb": html.unescape(imgs[0]) if imgs else ""}
    j.write_text(json.dumps(m, indent=1), encoding="utf-8")  # backfill once
    return m


items = [m for d in sorted(root.iterdir()) if d.is_dir() and not d.name.startswith("_") for m in [meta(d)] if m]
items.sort(key=lambda m: (m["time"], m["folder"]), reverse=True)
if any(m["dept"] not in NAMES for m in items):
    for x in sorted({m["dept"] for m in items if m["dept"] not in NAMES}):
        DEPTS.append({"id": x, "name": x.replace("-", " ").capitalize(), "agents": []})
        NAMES[x] = DEPTS[-1]["name"]

LOADER = r"""
(function () {
  // load the kit's site code from this game's _site/ (review-site/ in the kit)
  var root = document.currentScript.src.replace(/[^/]*$/, '');
  window.RV_ROOT = root;
  if (!document.querySelector('link[href$="_site/site.css"]')) {
    var l = document.createElement('link'); l.rel = 'stylesheet'; l.href = root + '_site/site.css';
    document.head.appendChild(l);
  }
  var s = document.createElement('script'); s.src = root + '_site/site.js';
  document.head.appendChild(s);
})();
"""
(root / "reviews.js").write_text("window.REVIEWS = " + json.dumps(items, indent=0) + ";\n"
                                 + "window.DEPTS = " + json.dumps(DEPTS) + ";\n"
                                 + f"window.REVIEW_SITE = {'true' if SITE else 'false'};\n" + LOADER, encoding="utf-8")

game = root.name.replace("-", " ").title()


VID = (".mp4", ".webm")


def thumb(folder: str, name: str) -> str:
    if not name:
        return '<div class="no"></div>'
    if name.lower().endswith(VID):  # a clip: its first frames, muted
        return f'<video src="{E(folder)}/{E(name)}#t=0.5" muted preload="metadata"></video>'
    return f'<img src="{E(folder)}/{E(name)}" loading="lazy">'


def card(m: dict, chip: bool) -> str:
    f = E(m["folder"])
    th = thumb(m["folder"], m.get("thumb", ""))
    note = E(m["note"][:220] + ("..." if len(m["note"]) > 220 else ""))
    dep = f'<span class="chip">{E(NAMES.get(m["dept"], m["dept"]))}</span> ' if chip else ""
    return (f'<a class="c" href="{f}/index.html">{th}<b>{E(m["title"])}</b>'
            f'<small>{dep}{E(m["time"])} \u00b7 {m["images"]} images</small><p>{note}</p></a>')


def page(fname: str, title: str, cls: str, body: str) -> None:
    (root / fname).write_text(f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{E(game)}: {E(title)}</title>
<link rel="stylesheet" href="_site/site.css"></head><body class="rv-overview {cls}">
<div id="rvnav"></div>
{body}
<script>
const q = document.getElementById('q');
if (q) q.oninput = e => {{ const v = e.target.value.toLowerCase();
  document.querySelectorAll('.c').forEach(c => c.style.display = c.textContent.toLowerCase().includes(v) ? '' : 'none'); }};
</script><script src="reviews.js"></script></body></html>
""", encoding="utf-8")


# Reviews home: department tiles, then every review
tiles = []
for d in DEPTS:
    mine = [m for m in items if m["dept"] == d["id"]]
    th = thumb(mine[0]["folder"], mine[0].get("thumb", "")) if mine else '<div class="no"></div>'
    latest = f' \u00b7 latest {E(mine[0]["time"])}' if mine else ""
    tiles.append(f'<a class="c tile" href="dept-{E(d["id"])}.html">{th}<b>{E(d["name"])}</b>'
                 f'<small>{len(mine)} reviews{latest}</small><div class="sum" data-dept="{E(d["id"])}"></div></a>')
page("index.html", "reviews", "rv-home", f"""<h1>{E(game)}: reviews by department</h1>
<div id="rvneeds"></div>
<div class="g tiles">
{chr(10).join(tiles)}
</div>
<h2>Every review ({len(items)})</h2>
<input id="q" placeholder="Filter by title, department or note...">
<div class="g">
{chr(10).join(card(m, True) for m in items)}
</div>""")

# one page per department
for d in DEPTS:
    mine = [m for m in items if m["dept"] == d["id"]]
    who = ", ".join(d.get("agents", [])) or "the producer"
    cards = "\n".join(card(m, False) for m in mine) if mine else (
        f'<p class="empty">No reviews yet. {E(who)} send them with '
        f'<code>send_review.py --dept {E(d["id"])}</code>.</p>')
    page(f'dept-{d["id"]}.html', d["name"], "rv-dept", f"""<h1>{E(game)}: {E(d["name"])}</h1>
<div id="rvdept" data-dept="{E(d["id"])}"></div>
<h2>Reviews ({len(mine)})</h2>
{'<input id="q" placeholder="Filter by title or note...">' if len(mine) > 6 else ''}
<div class="g">
{cards}
</div>""")
for old in root.glob("dept-*.html"):
    if old.stem[5:] not in NAMES:
        old.unlink()

# give older pages the nav bar (once)
for m in items:
    p = root / m["folder"] / "index.html"
    t = p.read_text(encoding="utf-8", errors="replace")
    if 'id="rvnav"' not in t and "<body>" in t:
        st = os.stat(p)
        p.write_text(t.replace("<body>", "<body>\n" + NAV, 1), encoding="utf-8")
        os.utime(p, (st.st_atime, st.st_mtime))  # keep `review`'s newest-first order

if SITE:  # one page above the games: ~/Review/index.html
    games, glist = [], []
    for g in sorted(root.parent.iterdir()):
        if not (g / "reviews.js").exists():
            continue
        revs = [m for d in g.iterdir() if d.is_dir() for m in [json.loads((d / "review.json").read_text(encoding="utf-8"))
                if (d / "review.json").exists() else None] if m]
        revs.sort(key=lambda m: m["time"], reverse=True)
        th = f'<img src="{g.name}/{revs[0]["folder"]}/{E(revs[0]["thumb"])}">' if revs and revs[0].get("thumb") else '<div class="no"></div>'
        extra = "".join(f' \u00b7 <a href="{g.name}/{f}">{t}</a>' for f, t in (("roadmap.html", "roadmap"),)
                        if (g / f).exists())
        latest = (" \u00b7 latest " + E(revs[0]["time"])) if revs else ""
        name = E(g.name.replace("-", " ").title())
        glist.append({"slug": g.name, "name": g.name.replace("-", " ").title(), "reviews": len(revs),
                      "latest": revs[0]["time"] if revs else ""})
        games.append(f'<div class="c"><a href="{g.name}/index.html">{th}<b>{name}</b></a>'
                     f'<small>{len(revs)} reviews{latest}{extra}</small></div>')
    (root.parent / "index.html").write_text(f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Review site: all games</title>
<style>body {{ font: 16px/1.45 system-ui, sans-serif; margin: 2rem; background: #f6f3ee; color: #2b2620; }}
.g {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 1rem; }}
.c {{ background: #fff; border-radius: 8px; padding: .5rem; box-shadow: 0 1px 3px #0002; }} .c a {{ color: inherit; text-decoration: none; }}
.c img, .c .no {{ width: 100%; aspect-ratio: 16/9; object-fit: cover; border-radius: 4px; background: #ddd; display: block; }}
.c b {{ display: block; margin-top: .4rem; font-size: 1.1rem; }} small {{ color: #7a7064; }} small a {{ text-decoration: underline; }}</style>
</head><body><h1>Games</h1><div class="g">{"".join(games)}</div></body></html>
""", encoding="utf-8")
    # the game menu on every page (site.js): newest activity first
    glist.sort(key=lambda x: x["latest"], reverse=True)
    (root.parent / "games.js").write_text("window.GAMES = " + json.dumps(glist) + ";\n", encoding="utf-8")
print(f"[reindex] {len(items)} reviews, {len(DEPTS)} departments -> {root}/index.html")
