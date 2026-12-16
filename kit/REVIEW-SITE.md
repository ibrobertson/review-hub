# The review site: where the human and the studio meet

The review site is the **main interface between the human and the agents**.
Everything the human must look at, decide, or ask for passes through it:
renders and screenshots to judge, decisions waiting on them, the state of the
studio, and the tickets they file. Chat is for conversation; the site is the
record. Every game has its own site.

**The site is part of the kit** (one site spanning every game); each game
owns only its content. Its code is in the kit's `review-site/` (menu, ticket
form, Redline, styles, indexer; see its README); `tools/send_review.py`
copies that code into each game's site as `_site/` and writes the pages,
`tools/board.py` writes the roadmap page and the numbers, and the human opens them in a browser
with the `review` command. Plain files, no server; works over `file://`.

## What the human sees

```
~/Review/                          on the review machine (SETUP.md)
  index.html                       All games
  games.js                         the game list behind the game menu
  <game>/
    index.html                     Reviews: Needs you, a tile per department (its numbers), then every review
    dept-<id>.html                 A department's work area: backlog numbers, its work orders,
                                   its backlog (fold-out), its reviews
    roadmap.html                   Roadmap: backlog summary, work orders in progress, the human's
                                   tickets, then ROADMAP.md
    reviews.js, studio.js          the data behind the menu, numbers and the Needs-you badge
    _site/                         the kit's site code (copied from review-site/)
    <date-time-topic>/index.html   one review (images, clips, files)
    <date-time-topic>/redlines/    (in the repo copy) the human's marked-up images and clip comments
```

**Departments** come from the kit's `review-site/departments.json` (Design,
Engineering, Systems, Art, Tech art, Audio, QA, Pipeline, Release; each with
its agents). Every review belongs to one: `send_review.py --dept <id>`.

**The menu bar** (on every page of a game's site):

| Item | What |
|---|---|
| **Game name ▾** | Every game on the review site (newest activity first), and All games |
| **Reviews ▾** | Reviews home, or straight to a department's area (with its review count). Shows the department you're in |
| **Roadmap** | The backlog summary (open per milestone, in progress, waiting on you, done; per department and in total), work orders in progress, the human's tickets (→ backlog id), then the roadmap |
| Department · ◀ Older · jump list · Newer ▶ | On review pages: within that department; the arrow keys too |
| **Needs you: N** (red) | Only when something waits on the human; hover lists the items, click opens the list at the top of the Reviews home |
| **+ Ticket** | File work for the studio (below); on a department's pages its area is preselected |

**A department's area**: numbers on top (open, current-milestone open, in
progress, waiting on you, done, total), its open work orders, its backlog
(fold-out), then its reviews, newest first.

**A review page**: title, time, the note (what was done and **the decision
the human must make**, written as questions), then images, clips and files
with captions.
- **Clicking an image** opens it large, ready to mark up: Draw (red pen),
  Highlight (yellow), Text (click the image, type, Enter), Undo, Clear, an
  overall comment. Esc or × closes it; ← → move between images. A redline
  is saved only if something was marked: on Save, or automatically on
  closing or moving on. It downloads as one PNG (image, marks, labels,
  comment).
- **Clips** loop muted on the page; clicking one opens it large with
  controls, speed (¼x, ½x, 1x), frame step (`,` `.`), space to pause, and
  **Comment at 0:03** (timestamped comments, saved as a `.md`).

**Reviews home**: what needs the human first (each item with "open
review"), then the department tiles, then every review newest first.

**Answering.** A review that asks something carries its questions
(`send_review.py --ask "Question || option || *proposal"`, one per
question). The page shows **Your answers** under the note: the options with
the agent's proposal preselected, **Other** (type your own), a comment box,
and a **Pow Wow** checkbox: tick it instead of answering to talk that
question through with Claude in chat (skill `pow-wow`). **Save answers**
downloads `answers_<review>.md`. On the Reviews home, Needs-you items that
aren't reviews (toolkit proposals: Approve / Decline; decisions: a short
answer) can be answered in place, with the same Pow Wow box; **Save**
downloads `decisions_<stamp>.md`. Answered items leave Needs you **as soon
as they're saved** (the browser remembers them, per game, in localStorage;
they show under "Submitted, waiting for Claude to collect" and the review
page says when it was submitted) until the producer collects and republishes
the board, which is the truth again from then on. Pow Wow items move to the
top of Needs you until discussed. **Every Needs-you item has a reply box** on
the Reviews home (a review with `--ask` questions is answered on its own page,
linked as "answer N questions there"): proposals Approve/Decline, decisions
with their options, reviews without questions Looks good / Changes needed,
Pow Wows and stuck items a free-text reply. A work order that waits on the
human says what it asks in `Question for the user: <question> || <option> ||
*<proposal>` lines, which become the decision's options. While a producer session is open it
watches Downloads and collects new files within seconds.

**+ Ticket**: title, type (bug, idea, art note, task, question), area
(department or unsure), priority (now, soon, later), milestone, details;
linked to the review it was filed from. Save → a ticket file in Downloads.

## How the human uses it

| To | Do |
|---|---|
| See the newest review | `review` (or `review N`, `review list`) |
| See everything | `review all` (Reviews home: Needs you, departments, every review), `review roadmap`, `review art` (a department) |
| Answer a review | The answer form on the page (or redline the images, or answer in chat); say "answered" or "redlined" |
| Talk something through | Tick **Pow Wow** on the question, or say "pow wow" in chat |
| Ask for something | **+ Ticket** on any page, or "ticket: ..." in chat |
| Know what's waiting | The red **Needs you** badge, or the top of the Reviews home |

## How the studio uses it

Every agent result the human must judge goes through the site, never only a
path in chat.

| Who | When | Command (inside the game repo) |
|---|---|---|
| Any agent with images, clips, sounds or files to judge (via the producer) | Every art stage of an element not yet locked; locked-style variants before they ship; feel changes (as clips: skill `video-capture`); milestone builds | `python <kit>/tools/send_review.py --game "<Game>" --dept <its department> --topic "<what>" --note "<what was done>" --ask "<question> \|\| <option> \|\| *<proposed option>" ... a.png:"caption" clip.mp4:"caption" ... --attach <files shown>` |
| Producer | Start of every session; when the human says "redlined" or "answered" | `send_review.py --game "<Game>" --collect` (redlines and clip comments into the review's folder; tickets, answers and decisions into `docs/studio/inbox/`) |
| Producer | Whenever a work order, a backlog or Needs you changes, and at the end of every session | `send_review.py --game "<Game>" --board` (roadmap page, department numbers, Needs you) |
| Anyone | After moving or fixing review folders | `send_review.py --game "<Game>" --reindex` |

Rules for a good review:
- **Every question as `--ask`** (so it becomes the answer form), the
  agent's proposal marked `*`; options short and plain. Few questions per
  review; one decision is best.
- **Plain English for a non-programmer** (STUDIO.md "Asking the human"):
  each question says what changes in the game, each option its effect and
  cost ("slower game", "harder to see fish because..."), no code words.
- **One decision per review**, asked as a question ("Is the
  grass density right? A or B?"). The art-director has already run
  `docs/ART-CHECKLIST.md` on every image.
- Captions match the images (left-to-right order worked out from the
  camera). Third-party images are labelled "reference (not ours)" and never
  committed unless their licence allows.
- Attach what was shown (textures, sound files, the script that made it). `--attach` can be repeated (`--attach a.py --attach b.json`) or placed at the end (`--attach a.py b.json`); `path:"caption"` review items are never silently swallowed into `--attach`.
- **One full-size image per view, never a grid of small shots.** Contact
  sheets and side-by-side montages are for your own checks; the human can't
  judge tiny tiles. Several views of one thing (angles of a model, key
  frames of a clip, options for one choice) go as a **subject gallery**:
  start each caption with the subject and ` > `, e.g.
  `fin_side.png:"Trout fins > side" fin_top.png:"Trout fins > top"`. The page
  shows one card per subject; clicking it opens that subject full screen, one
  image at a time (← → step through it). Different subjects in one review
  each get their own name.
- Something that moves is a clip, not a row of stills (skill `video-capture`);
  if stills help too, send a few full-size key frames as a subject gallery,
  not the contact sheet.
- Link it to its work order: set the work order's `Review` row to the review
  folder and its status to `waiting on user`, so it appears under Needs you.
- Sounds: the human judges sounds by listening, not by looking at graphs.
  Send each sound file itself as a review item with a caption saying what to
  listen for (`hammer_1.wav:"Hammer 1: listen for a dull wooden knock"`), not
  with `--attach` (attachments are folded away). The site shows a player for
  each, at the top. A spectrogram is optional: name it after its sound
  (`hammer_1.png` or `hammer_1_spectrogram.png`) and the site folds it into
  that sound's player behind a Graph button.

## Each game's site

- **Live copy**: `~/Review/<game>/` on the review machine (`<game>` is the
  `--game` name, lowercased with dashes).
- **Repo copy**: `<game repo>/reviews/`, the same pages plus redlines,
  versioned in git (commit it with the work). `send_review.py` finds it when
  run inside the repo. The folder has a `.gdignore` so Godot doesn't import
  it, and `remote_godot.sh` doesn't mirror it.
- Third-party screenshots used for comparison stay out of git
  (`.gitignore`: `reviews/**/<prefix>_*.png` per source).
- `apply-kit` creates `reviews/` for a new game; the first review creates
  the live site.

## Setup

On the review machine: SSH from the control machine with keys, a browser,
and the `review` command (its source is in SETUP.md, "Review machine"). The
host name comes from `~/.config/claude-gamedev-kit/hosts.env`
(`REVIEW_HOST`; `local` when the human works on the control machine).

### Review Hub mode (HTTP server, recommended)

Set `REVIEW_HUB_URL=http://your-hub:8085` in `~/.config/claude-gamedev-kit/hosts.env`
(or pass `--hub <url>` to `send_review.py`). In Hub mode:
- `send_review.py` uploads reviews, media, attachments, and questions over HTTP
  (`POST /api/reviews`) and supports `--agent`, `--work-order`, `--thread`,
  `--round`, and `--supersede` (plus text-only reviews with no files).
- `send_review.py --board` publishes the Roadmap, department backlogs, and
  attention items directly to the Hub (`POST /api/projects/<slug>/board`).
- `send_review.py --collect` pulls uncollected answers, decisions, redlines
  (server-composited PNGs and paused-video-frame redlines), and tickets from
  `GET /api/inbox` and acknowledges them (`POST /api/inbox/ack`), avoiding
  `~/Downloads` dead-drops and browser `(1).md` filename collisions.
- **Team checkouts & MCP:**
  - `send_review.py --game "<Game>" --claims` lists active checkouts; `--claim <WO|ticket:...|review:...>`
    atomically claims an item for 24h (accepting `--branch`, `--pr`, `--paths`, `--note`), `--heartbeat` /
    `--release` / `--complete` manage the lease, `--next-wo` mints the next sequential `WO-###`,
    and `--collect --mine` collects only items routed to your claims/reviews.
  - **MCP support:** agents can connect directly to the Hub's remote Streamable HTTP MCP endpoint
    (`POST <REVIEW_HUB_URL>/mcp` with `X-API-Key`) for checkouts, inbox, WO minting, replies, and tickets,
    or run the local stdlib stdio server `python3 <kit>/tools/review_hub_mcp.py` which adds `create_review`
    for direct local file uploads.

## Limits (legacy `file://` mode only)

When running in **Review Hub HTTP mode** (`REVIEW_HUB_URL`, above), these
limitations no longer apply: feedback/redlines/tickets persist live in SQLite,
paused video frames can be redlined directly, `--watch` streams events over SSE
instead of polling `~/Downloads`, and pages work from any LAN/VPN browser.

In legacy static `file://` mode (without `REVIEW_HUB_URL`):
- Files only: the pages can't send anything back. Redlines and tickets are
  downloads that `--collect` picks up; tell the human to say when they've
  added some (or the producer collects at the start of each session).
- The roadmap page, Needs you and department numbers are a snapshot from the last
  `--board`, not live.
- Clips can be commented on by timestamp but not drawn on (browsers won't
  export frames of a `file://` video); for a drawing, send the frame as a
  still.
- Claude can't open `file://` pages in Claude in Chrome; it checks pages with
  a headless browser screenshot when needed.
