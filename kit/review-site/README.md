# review-site: the review site's code

The review site (docs: `../REVIEW-SITE.md`) is part of the kit: one site
spanning every game, each game with its own reviews. This folder is its
code; the content (reviews, redlines, the roadmap page) belongs to each game.

| File | What |
|---|---|
| `site.js` | The menu bar on every page (the game menu, Reviews by department, Roadmap, Older/Newer within a department, Needs you, + Ticket), the department numbers, the Needs-you list, and the ticket form |
| `viewer.js` | Review pages: click an image to mark it up (Draw, Highlight, Text, comment; Esc/× closes; saved only if marked); clips play large with speed, frame step and timestamped comments |
| `answers.js` | The answer box: a form for a review's questions (`--ask`) and for Needs-you items on the Reviews home; each answer can be **Pow Wow** instead; downloads `answers_*.md` / `decisions_*.md` |
| `site.css` | Page styles (review pages, Reviews home, department pages) |
| `departments.json` | The departments (id, name, agents); `send_review.py --dept` and `board.py` use it |
| `indexer.py` | Rebuilds a game's `reviews.js`, Reviews home and department pages, and (on the live site) the All-games page |

Written by the kit's tools, never edited by hand on the review machine:
- `tools/send_review.py` copies `site.js`, `viewer.js`, `site.css` and `departments.json` into
  each game's site as `_site/` (live: `~/Review/<game>/_site/`; repo copy:
  `<game>/reviews/_site/`) every time it sends or reindexes, and pipes
  `indexer.py` to the review machine. So a kit update reaches every page of
  every game at the next `send_review.py --reindex` (or the next review).
- `tools/board.py --html` writes `roadmap.html` and
  `studio.js` (department numbers, Needs you); `send_review.py --board`
  publishes them.

Every page loads `reviews.js` (the game's review list), which loads
`_site/site.js` and `_site/site.css`; site.js loads `studio.js`, and on
review pages `_site/viewer.js` (which also takes over the old inline
Redline on pages made before it). Pages work over `file://` with no
server. Change the site here, test with a throwaway site
(`send_review.py --game "Test" --host local --dir /tmp/rv ...`), look at
it in a browser (or a headless screenshot), then reindex the real games.
