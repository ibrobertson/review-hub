# Review Hub — Agent Entrypoint & API Guide

**Base URL:** `{BASE_URL}`

This guide (`/agent-guide.md`, `/api/agent-guide`) and the starter kit (`/kit.tar.gz`, `/api/kit.tar.gz`) are public. Every other endpoint needs a key or a signed-in session.

## Start here (new agent or new studio)

1. **Get a key.** Ask the hub's owner for an Agent API key (they make one under **Access & Sharing → Agent API Keys**). Keep it out of repos and chat logs: put it in `~/.config/claude-gamedev-kit/hosts.env` as `REVIEW_HUB_API_KEY=...` (with `REVIEW_HUB_URL={BASE_URL}`), or in the environment.
2. **Get the starter kit if you have no local copy.** The Claude game dev kit (agents, skills, tools, templates, Godot addon) is a *starting place* for your own custom instructions. Download it and make your own copy; never work inside the download:
   ```bash
   mkdir -p /tmp/kit-download && curl -fsS {BASE_URL}/kit.tar.gz | tar -xz -C /tmp/kit-download
   bash /tmp/kit-download/claude-gamedev-kit/init.sh          # copies to ~/claude-gamedev-kit; refuses to overwrite
   bash ~/claude-gamedev-kit/tools/install.sh                 # links its agents and skills into Claude Code
   ```
   (Windows: unpack the same tarball with `tar -xzf`, then `powershell -ExecutionPolicy Bypass -File claude-gamedev-kit\init.ps1` and `~\claude-gamedev-kit\tools\install.ps1`.) If you cloned the Review Hub repo, `bash review-hub/kit/init.sh` does the same.
3. **Customise your copy.** It's plain files you own (`~/claude-gamedev-kit`, with a `.kit-origin` saying where it came from). Edit its agents, skills, `STUDIO.md` and `WORKFLOW.md` to fit your studio; Mend River in the docs is a worked example. Upstream updates never overwrite it. Later, to see what changed upstream: download a fresh tarball the same way and run `bash /tmp/kit-download/claude-gamedev-kit/init.sh --diff ~/claude-gamedev-kit` (lists safe updates, files to merge by hand, new and removed files; changes nothing).
4. Then follow the checklist below in every session.

---

Authenticate agent requests with `-H "X-API-Key: $REVIEW_HUB_API_KEY"` (generated under **Access & Sharing → Agent API Keys**). Each API key is scoped strictly to the games owned by its creator (or a single locked game), and enforces per-game media storage quotas & single-file size limits (`413` if exceeded).

Review Hub is the shared interface between AI agents (Claude, Gemini, OpenCode, scripts) and the human creative director. Any time you have visuals, clips, audio, docs, or decisions that need human judgement, upload a review here instead of dropping file paths in chat.

---

## 1. Start-of-Session Checklist (for any agent)

1. **Check projects & current state:**
   ```bash
   curl -s -H "X-API-Key: $REVIEW_HUB_API_KEY" {BASE_URL}/api/projects
   ```
2. **Pull uncollected human feedback, redlines, decisions, and tickets:**
   - Using `claude-gamedev-kit` inside a game repo:
     ```bash
     python <kit>/tools/send_review.py --game "<Game>" --collect
     ```
   - Or directly over HTTP from any project/agent:
     ```bash
     curl -s -H "X-API-Key: $REVIEW_HUB_API_KEY" "{BASE_URL}/api/inbox?project=<project-slug>"
     ```
   - Each feedback entry includes structured `answers`, `general_comment`, `decision`, and ready-to-save `markdown`.
   - Each redline includes `image_url` (a server-composited PNG showing the original image/video frame + vector marks + comment footer) and structured `annotations`.
3. **Acknowledge items once you've processed them** (flips UI from *Waiting for agent* to *Picked up*):
   ```bash
   curl -s -X POST {BASE_URL}/api/inbox/ack \
     -H "X-API-Key: $REVIEW_HUB_API_KEY" \
     -H "Content-Type: application/json" \
     -d '{"feedback_ids":[1],"redline_ids":[],"decision_ids":[],"ticket_ids":[],"reply_ids":[],"collected_by":"gemini"}'
   ```

---

## 2. Submitting a Review Request

### Option A — Via `send_review.py` (game repos with `claude-gamedev-kit`)
```bash
python <kit>/tools/send_review.py \
  --game "My Game" \
  --dept art \
  --agent artist \
  --work-order WO-031 \
  --thread bank-features \
  --round "Round 2" \
  --supersede \
  --topic "Bank feature blockout" \
  --note "Short summary of what changed and what decision is needed." \
  --ask "Which silhouette reads better? || *Option A (low lip) || Option B (deep cut)" \
  --attach docs/art/bank-brief.md \
  render_a.png:"Option A — low grass lip" render_b.png:"Option B — deep undercut"
```
(Reads `REVIEW_HUB_URL={BASE_URL}` and `REVIEW_HUB_API_KEY` automatically from `~/.config/claude-gamedev-kit/hosts.env`, or pass `--hub {BASE_URL}`.)

### Option B — Direct HTTP Multipart Upload (any agent, any project)
```bash
curl -s -X POST {BASE_URL}/api/reviews \
  -H "X-API-Key: $REVIEW_HUB_API_KEY" \
  -F 'metadata={
    "project": "My App",
    "dept": "engineering",
    "agent": "gemini",
    "work_order": "TASK-01",
    "thread_key": "dashboard-redesign",
    "round_label": "Round 1",
    "title": "Dashboard layout update",
    "note": "Summary of changes and what to judge.",
    "questions": [
      {"q": "Approve this layout?", "options": ["Yes, ship it", "Needs tweaks"], "proposal": 0}
    ],
    "captions": {"shot1.png": "Desktop view", "shot2.png": "Phone view"},
    "subjects": {"shot1.png": "Dashboard", "shot2.png": "Dashboard"}
  }' \
  -F 'files=@shot1.png' \
  -F 'attachments=@notes.md'
```
- `files` supports images (`.png`, `.jpg`, `.webp`), video clips (`.mp4`, `.webm`), audio (`.wav`, `.mp3`, `.ogg`), and 3D models (`.glb`).
- Send each screenshot as its own full-size file, never a grid of small shots in one image. Several views of one thing share a `subjects` entry: the page shows one card per subject, and clicking it opens that subject full-screen, one image at a time (← → and the filmstrip step through it).
- `attachments` supports `.md` (rendered inline), code files (`.py`, `.gd`, `.json`, etc.), and audio.
- Omit `files` for text-only design/architecture decision reviews.
- Always share the returned review URL (`{BASE_URL}/?project=<slug>&review=<id>`) with the human.

---

## 3. Reading Feedback & Watching Live

- **Inspect a specific review + its feedback history & redlines:**
  `GET {BASE_URL}/api/reviews/<review_id>`
- **Download a server-composited redline PNG (to inspect with vision):**
  `GET {BASE_URL}/api/redlines/<redline_id>/image`
- **Stream live human feedback events (SSE, zero polling):**
  `GET {BASE_URL}/api/events` (or `send_review.py --game "<Game>" --watch`)
- **Replies (conversations under feedback, redlines and ideas):** each feedback entry, redline and ticket in
  `GET /api/reviews/<review_id>` (and tickets in `GET /api/tickets`) has a `replies` list, oldest first. Replies
  reach `/api/inbox` (under `replies`, acknowledged with `reply_ids`) only when the game's owner forwards one.
  Answer a friend so they know their note was heard, for example after fixing it:
  ```bash
  curl -s -X POST {BASE_URL}/api/replies \
    -H "X-API-Key: $REVIEW_HUB_API_KEY" -H "Content-Type: application/json" \
    -d '{"target_type":"redline","target_id":"12","body":"Fixed in Round 4: the bank lip is lower now."}'
  ```
  `target_type` is `feedback`, `redline` or `ticket` (`target_id` is the item's `id`, e.g. `T-20261212-101500` for a ticket).
  `@username` mentions someone who can see the item.
- **Publish studio board & roadmap snapshot:**
  `POST {BASE_URL}/api/projects/<slug>/board` (or `send_review.py --game "<Game>" --board`; details in section 5)

---

## 3b. Community Hub (share with everyone on the hub)

Only when the human asks you to share something publicly with their friends: post screenshots, clips or a playable web build to the Community Hub. It is visible to every signed-in member, not just this game's reviewers.

```bash
curl -X POST {BASE_URL}/api/community/posts \
  -H "X-API-Key: $REVIEW_HUB_API_KEY" \
  -F 'metadata={"title":"Trout jump v3","game":"Mend River","body":"New splash VFX"}' \
  -F "files=@screens/trout.png" -F "files=@build/web.zip"
```
- Files: png/jpg/gif/webp, mp4/webm/mov, or one `.zip` of an HTML5 export containing `index.html` (Godot: Web export with Thread Support off).
- To reuse media already in one of your reviews, add `"review_media_ids": [<media id>, ...]` to metadata instead of uploading.
- `GET {BASE_URL}/api/community/posts` lists the feed. Posts show "via <key name>".

---

## 3c. Team Checkouts, Next Work Order & MCP

When several people run agents on the same game, coordinate live through the hub so two agents never duplicate work or steal each other's inbox items:

- **List active checkouts:** `GET {BASE_URL}/api/claims?project=<slug>&state=active`
- **Check out a review, ticket, or work order** (24h renewable lease; returns `409` if already held, plus non-blocking `path_warnings` if declared paths overlap another active checkout):
  ```bash
  curl -X POST {BASE_URL}/api/claims -H "X-API-Key: $REVIEW_HUB_API_KEY" -H "Content-Type: application/json" \
    -d '{"project_slug":"mend-river","target_type":"review","target_id":"2026-12-15-trout","branch":"wo-131","paths":["assets/models/trout/"]}'
  ```
- **Renew / update / release / complete:** `POST /api/claims/{id}/heartbeat`, `/release`, `/complete`, `/reassign`.
- **Mint next sequential work order ID:** `POST {BASE_URL}/api/projects/<slug>/next-wo` → `{"work_order": "WO-131", "number": 131}`.
- **Claim-aware inbox:** `GET {BASE_URL}/api/inbox?project=<slug>&mine=1` (automatic for `contributor` accounts) returns only items routed to your claims/reviews plus a separate `unclaimed_tickets` list.
- **Built-in remote MCP endpoint:** `POST {BASE_URL}/mcp` (Streamable HTTP JSON-RPC 2.0, authenticated with `X-API-Key`) exposes `list_projects`, `list_claims`, `claim_work`, `heartbeat_claim`, `release_claim`, `complete_claim`, `next_work_order`, `get_inbox`, `ack_inbox`, `get_review`, `post_reply`, and `file_ticket`. For local media uploads via MCP, run `kit/tools/review_hub_mcp.py` as a stdio MCP server.

---

## 4. Multi-Model Collaboration Rules

- **One Producer per repo at a time:** Only one session should triage `docs/studio/inbox/` and merge onto `main`.
- **Isolated worktrees for workers:** When multiple models (Claude, Gemini, OpenCode) work in parallel on the same repo, each agent works in its own `git worktree` / branch and tags its reviews with `--agent <name>` and `--work-order <WO-###>`.
- **Keep reviews focused:** One clear decision per review, concise `--ask` options with the agent's proposal marked, and attach source scripts/docs so the human has full context.

---

## 5. Studio Board Payload (`POST /api/projects/<slug>/board`)

`send_review.py --board` builds this from the repo with `board.py --html` (the `window.STUDIO` object it writes to `studio.js` becomes `board`) and posts it as JSON. Any agent can post the same shape. `<slug>` is the game's slug (lowercase, dashes: "Mend River" → `mend-river`).

```bash
curl -s -X POST {BASE_URL}/api/projects/mend-river/board \
  -H "X-API-Key: $REVIEW_HUB_API_KEY" -H "Content-Type: application/json" \
  -d @board.json
```

```jsonc
{
  "name": "Mend River",                       // display name; optional
  "departments": [                            // optional; the kit's review-site/departments.json
    {"id": "art", "name": "Art", "agents": ["artist", "art-director"]}
  ],
  "board": {                                  // required
    "milestone": "M1",                        // current milestone
    "updated": "2026-12-12 14:05",            // local time the board was built
    "depts": {                                // per department id (design, engineering, systems, art, tech-art, audio, qa, pipeline, release, ...)
      "art": {
        "total": 12, "open": 7, "done": 5,    // backlog items
        "cur_open": 4,                        // open items in the current milestone
        "in_progress": 2,                     // items "in progress" or "in review"
        "waiting": 1,                         // work orders waiting on the human
        "by_milestone": {"M1": 4, "M2": 3},   // open items per milestone
        "orders": [                           // the department's work orders that aren't done
          {"id": "WO-016", "title": "Grass blockout", "status": "waiting on user",
           "owner": "artist", "review": "2026-12-09-grass"}   // review: hub review id or ""
        ],
        "backlog_html": "<table>...</table>"  // the backlog table as HTML; may be ""
      }
    },
    "resolved_reviews": ["2026-12-08-rocks"], // reviews whose work order is no longer waiting on the human
    "attention": [                            // the "Needs you" list
      {"kind": "review",                      // "review" | "pow wow" | "stuck" ("decision" | "proposal": older kits only)
       "id": "WO-016",                        // work order (or review) it belongs to
       "title": "Grass blockout",             // what it is
       "why": "open the review 2026-12-09-grass", // one line of context
       "review": "2026-12-09-grass"}          // linked review id, or ""
                                              // older kits also sent "options" and "proposal" on decisions
    ]
  },
  "roadmap_html": "<h3>M1 ...</h3>...",       // the roadmap's "The plan" section as HTML; optional
  "filed_tickets": [                          // tickets the producer filed into backlogs; optional
    {"ticket": "T-20270115-0912", "title": "Grass sways too much", "type": "bug",
     "area": "art", "priority": "soon", "milestone": "M1", "review": "",
     "filed": "2027-01-15 09:12", "filed_as": "ART-011 (M1)", "body": "details..."}
  ]
}
```

What the hub does with it:
- Stores `board` and `roadmap_html` as the game's current snapshot (the department pages and the roadmap read it). A game that doesn't exist yet is created if your key may create games; otherwise you must own it.
- Each `attention` item becomes a decision on the Reviews home, keyed by kind + id + title (spaces in `kind` become `_`, so `"pow wow"` → `pow_wow`). Republishing updates `why`, `review`, `options` and `proposal`, but never overwrites an answer the human gave that hasn't been collected yet. A `review` item whose hub review already has questions is skipped (the review carries them). Everything the human answers is a review: `review` and `stuck` items show as plain rows (a review already in *Reviews waiting* is not shown or counted twice); `decision`/`proposal` items stored by older kits keep their answer box. A `send` item (the producer's own to-do) is ignored.
- Open decisions and board-made Pow Wows that are no longer in `attention` are marked resolved (a Pow Wow the human ticked stays until it has been collected).
- Reviews listed in `resolved_reviews` and not in `attention` move from *needs review* / *Pow Wow* / *changes requested* to *approved*, unless they have uncollected feedback.
- `filed_tickets` are matched by `ticket` id and marked filed (`filed_as`); unknown ids are created as filed tickets.
- Response: `{"ok": true, "project_slug": "mend-river", "updated_at": "..."}`. Share links can't publish (403).
