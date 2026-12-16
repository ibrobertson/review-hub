# Upgrade plan: team collaboration & agent checkouts

Status: **Phases 1–3 implemented in v1.14.0** (2026-12-15), including built-in Streamable HTTP `/mcp` and local stdio `kit/tools/review_hub_mcp.py`. Phase 4 (optional GitHub webhook / approval policy toggle) remains future work.

Goal: let a small team (2–6 people) each run their own AI agents on the same game without overlapping work, stealing each other's inbox items, minting duplicate work-order numbers, or colliding in Git—while letting every team shape its own permission hierarchy and keeping ReviewStudio's single-container SQLite design.

Ground rules:
- **Zero regression for solo creators.** Single-owner games keep working identically with no extra clicks or flags.
- **Git stays the source of truth for code, assets, and specs; ReviewStudio owns live coordination.** Git is eventually consistent (synced on push/merge), whereas ReviewStudio is the one always-online server every teammate's agents talk to.
- **No outside services required.** GitHub PR linking via `gh` is optional and degrades cleanly to plain branch names.

---

## Where things stand (v1.13.2) vs. Target

| Area | Now (v1.13.2) | Target |
|---|---|---|
| Project roles | Single `owner_user_id`; friends get `viewer` / `commenter` / `trusted` (advisory only) | Add **`contributor`**, **`lead`**, **`co_owner`** roles + **`dept` scope** so teams can configure solo-director, dept-lead, or flat co-founder orgs |
| Role assignment UI | Role dropdown with no explanation | Clear **plain-English description of every role** (human + agent permissions) right on the role assignment page |
| Agent API keys | Only access projects the key's user owns | Also access projects/departments where the user holds `contributor`, `lead`, or `co_owner` |
| Work overlap prevention | None; two producers can pick the same review, ticket, or WO | **Atomic checkout (`claims`) table** covering Reviews, Tickets, and Work Orders, with **24h renewable leases** and optional **path-overlap warnings** |
| Inbox pickup (`--collect`) | First `--collect` drains and acks the entire project inbox | **Claim/author-scoped inbox** (`--mine` routes review feedback to the claim holder or review author; unclaimed tickets stay in a shared pool until claimed) |
| Work-order numbering | `board.py --next` scans local disk (two branches both mint `WO-141`) | **Server-minted sequential `WO-###`** (`POST /api/projects/{slug}/next-wo`), with automatic fallback to local scan when offline |
| Git & branch handoff | `STUDIO.md` assumes one producer merging to `main` and writing `BOARD.md` | **Branch per checkout** + optional GitHub PR link on the review; `BOARD.md` updated on `main` only (no merge-conflict magnets on branches) |

---

## Phase 1: Flexible Team Permissions (`v1.14.0`, size: M)

### 1.1 Role hierarchy & `dept` scope
Extend `user_grants` (`backend/db.py`, `backend/auth.py`, `backend/app.py`):
- Keep existing `scope_type` values (`project`, `thread`, `review`) and add **`dept`** (`project_slug = <slug>`, `scope_value = <dept_id>`, e.g. `art`, `design`, `engineering`, `audio`).
- Extend role precedence in `auth._stronger()`:
  `viewer` < `commenter` < `trusted` < **`contributor`** < **`lead`** < **`co_owner`** < `owner`

| Role | Human in the UI | Their Agent (`X-API-Key`) |
|---|---|---|
| `viewer` | Read-only access to the scoped game/dept/review | No access |
| `commenter` | Leave advisory feedback, redlines, replies, and ideas (a Lead/Owner forwards them to agents) | No access |
| `trusted` | Same as `commenter`, except feedback & redlines go straight into the inbox without forwarding | No access |
| `contributor` | Check out & release their own items; leave advisory feedback (cannot officially approve reviews) | Check out items, upload reviews/rounds, mint `WO-###`, collect inbox for items they own/claimed, post replies |
| `lead` | Everything in `contributor` **+** officially approve/request changes, answer questions, forward friends' feedback, triage tickets, force-release/reassign checkouts in their scope | Same as `contributor` + publish board updates |
| `co_owner` | Project-wide `lead` **+** manage team grants, share links, and project settings (only the original `owner` or Site Admin can delete the game) | Full project agent access |

**How teams map their org onto this:**
- **1 Creative Director + Builders:** Give teammates `contributor` on `project`. Their agents check out tasks, build, and upload reviews; only the Director approves.
- **Department Leads:** Give Alice `contributor` on `project` + `lead` on `dept:art` (she can build anywhere, approve Art, and leave advisory notes on Engineering).
- **Flat Co-Founders:** Give partners `co_owner` on `project`.
- **Guest Artist / Contractor:** Give `contributor` on `dept:art` only; their agent key cannot read or upload outside Art.

### 1.2 Backend changes
- **`backend/auth.py`**:
  - Update `Grant` matching in `permission_for_project()` and `permission_for_review()` to evaluate `dept` grants (`review_row["dept"]`) and compute the highest matching role.
  - Add helper checks: `can_contribute(perm)` (`contributor`+), `can_decide(perm)` (`lead`+), `can_manage_project(perm)` (`co_owner`+), `can_delete_project(actor, slug)` (`owner` or Site Admin only).
  - Update `resolve_actor()` / API-key resolution so a user's `X-API-Key` inherits all projects/depts where that user holds `contributor`+ (still respecting `api_keys.project_slug` if the key is locked to one game).
- **`backend/db.py` & `backend/app.py`**:
  - Add `created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL` to `reviews` (migration via `ALTER TABLE`, null for legacy rows = project owner) so every review knows which teammate's agent uploaded it.
  - Allow `contributor`+ on `POST /api/reviews` (checking `dept` grant if not project-wide) and `POST /api/replies`.
  - Allow `lead`+ on official feedback decisions (`POST /api/reviews/{id}/feedback` when not advisory), status changes (`PATCH /api/reviews/{id}`), forwarding friend feedback/redlines/tickets, and ticket updates.
  - Allow `co_owner`+ on grant & share-link management for their projects.

### 1.3 Role assignment UI (`frontend/src/components/AdminView.tsx`)
- Allow `co_owner` (not just `owner`) to see and manage team members on their projects.
- Add **Scope** picker when adding a grant: `Whole game` or `Department` (populated from the project's `departments_json`).
- **Role descriptions on the role assignment page:**
  - Directly under the role dropdown, show a live plain-English summary of the currently selected role (both **What they can do** and **What their agents can do**).
  - Include a clean **Role Guide** card right on the page listing all six roles in plain English plus 3 quick examples (*One director + builders*, *Department leads*, *Equal co-founders*), so owners never have to guess the difference between `trusted`, `contributor`, `lead`, and `co_owner`.

### 1.4 Tests (Phase 1)
- New `backend/test_team_permissions.py`:
  - `contributor` agent uploads review & replies, cannot officially approve review, cannot manage grants.
  - `dept:art` `contributor` agent can upload to `art`, gets `403` on `engineering`.
  - `dept:art` `lead` can approve `art` reviews and forward friend feedback on `art`, remains advisory on `engineering`.
  - `co_owner` can add/remove grants & share links, gets `403` on `DELETE /api/projects/{slug}`.

---

## Phase 2: Atomic Checkout / Lease System & Claim-Aware Inbox (`v1.15.0`, size: L)

### 2.1 Unified `claims` table (`backend/db.py`)
One table covers **Reviews**, **Tickets**, and **Work Orders**:

```sql
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_slug TEXT NOT NULL REFERENCES projects(slug) ON DELETE CASCADE,
    target_type TEXT NOT NULL,          -- 'review' | 'ticket' | 'wo'
    target_id TEXT NOT NULL,            -- review.id, ticket.id, or 'WO-130'
    work_order TEXT NOT NULL DEFAULT '',-- linked WO-### if target is a review/ticket
    dept TEXT NOT NULL DEFAULT '',
    claimed_by_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    claimed_by_name TEXT NOT NULL DEFAULT '',
    agent_name TEXT NOT NULL DEFAULT '',-- e.g. 'producer', 'artist', 'gameplay-engineer'
    branch TEXT NOT NULL DEFAULT '',
    pr_url TEXT NOT NULL DEFAULT '',
    paths_json TEXT NOT NULL DEFAULT '[]', -- optional declared repo paths for overlap warnings
    note TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'active',  -- 'active' | 'in_review' | 'completed' | 'released' | 'expired'
    claimed_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,           -- default: claimed_at + 24h
    closed_at TEXT,
    closed_by_user_id INTEGER
);
```

**Atomic conflict prevention (SQLite partial unique indexes):**
- `CREATE UNIQUE INDEX idx_claims_active_target ON claims(project_slug, target_type, target_id) WHERE state IN ('active', 'in_review')`
- `CREATE UNIQUE INDEX idx_claims_active_wo ON claims(project_slug, work_order) WHERE work_order != '' AND state IN ('active', 'in_review')`

Why this works so cleanly:
- Checking out a Review automatically populates `work_order = review.work_order` (if set), so another agent trying to check out `wo:WO-130` (or another review in the same WO) atomically receives `409 Conflict` with the current holder's name, branch, and expiry time.
- Two agents racing at the same millisecond cannot both succeed.

### 2.2 Lease lifecycle (24h renewable) & path-overlap warnings
- **Default TTL:** 24 hours from `claimed_at`.
- **Auto-renewal:**
  - `POST /api/claims/{id}/heartbeat` extends `expires_at` by 24h (and optionally updates `branch`, `pr_url`, `paths`, `note`, or `state`).
  - Uploading a new review round matching an active claim's `work_order` or `thread_key` automatically extends `expires_at`, attaches `branch`/`pr_url`, and flips `state` from `active` → `in_review`.
- **Expiry:** Before any claim read or create, mark rows with `state = 'active' AND expires_at < utc_now()` as `state = 'expired'` (`closed_at = expires_at`). *(Note: claims in `in_review`—where the agent already uploaded Round 2 and is waiting on human approval—do not expire while waiting on the reviewer!)*
- **Release / Reassign / Complete:**
  - Holder can release (`DELETE /api/claims/{id}` or `POST /api/claims/{id}/release`) or mark `completed` (e.g. after merge).
  - Any `lead` / `co_owner` / `owner` in scope can force-release or reassign to another teammate from the UI.
  - When a review is `approved`, its claim shows a **Ready to merge** indicator (with the linked `branch` / `pr_url`) until marked merged/completed.
- **Optional path-overlap warnings (non-blocking):**
  - Agents may pass `paths: ["scenes/river.tscn", "scripts/fish/"]` when claiming or heartbeating.
  - Server normalizes paths and checks all other active claims in the project for prefix/exact overlap (`a == b`, `a` starts with `b/`, or `b` starts with `a/`).
  - Returns `path_warnings: [{claim_id, target_type, target_id, work_order, claimed_by_name, branch, overlapping_paths}]` in the response and surfaces a warning banner on the claim badge. Never blocks the checkout (unless the caller explicitly requests `strict_paths: true`).

### 2.3 Claim-aware `/api/inbox` & `/api/inbox/ack`
- Add optional query parameter `mine=1` (and `include_unclaimed=1`):
  - **Feedback & redlines on a review** route to:
    1. The active claim holder for that review/WO (if claimed), else
    2. The review's `created_by_user_id` (if set), else
    3. The project owner (backward-compatible default).
  - **Tickets**:
    - Claimed tickets appear in the claim holder's `tickets` list.
    - Unclaimed tickets appear in `unclaimed_tickets` (visible to all `contributor`+ producers so anyone can inspect and atomically claim one, without `--collect` accidentally marking them collected).
  - **Solo compatibility:** When a project has no other `contributor`+ members (or when the project owner omits `mine=1`), `/api/inbox` behaves exactly as before.
- `POST /api/inbox/ack` checks that the caller is either the routed owner/claimer of each item or a `lead`+ in scope, preventing accidental ack theft.

### 2.4 Server-minted `WO-###` counter & Review branch/PR metadata
- Add `next_wo_number INTEGER NOT NULL DEFAULT 1` to `projects`.
  - Migration seeds `next_wo_number` from `max(parsed WO numbers in reviews) + 1`.
  - `POST /api/projects/{slug}/board` advances `next_wo_number = max(next_wo_number, max_board_wo + 1)` so existing repo WOs are always respected.
  - New endpoint: `POST /api/projects/{slug}/next-wo` (`contributor`+) atomically increments and returns `{"work_order": "WO-131", "number": 131}`.
- Add `branch TEXT NOT NULL DEFAULT ''` and `pr_url TEXT NOT NULL DEFAULT ''` columns to `reviews` (populated on `POST /api/reviews` or inherited from the matching active claim) so reviewers see the exact branch and clickable PR link right on the review page.

### 2.5 Frontend UI & live SSE updates
- New SSE events (`claim_created`, `claim_updated`, `claim_closed`) keep every open browser tab live.
- **Review Detail (`ReviewDetail.tsx`)**:
  - Header pill showing checkout status (*Checked out by Alice · `wo-130` · 22h left* or *Ready to merge · PR #42*) with **Check Out** / **Release** / **Reassign** controls.
  - Clickable `branch` / `PR` link right beside the status selector / **Approve** button.
  - Path-overlap warning callout if another active checkout touches overlapping paths.
- **Needs You, Tickets, and Studio Board**:
  - Show who currently holds each checked-out review, ticket, or work order, plus filter toggles (*All*, *Mine*, *Unclaimed*).
  - Live active checkouts section at the top of the Studio Board (also covers roadmap item [#17 Agent presence and work status](README.md#17-agent-presence-and-work-status)).
- **Notifications (v1.11.0 bell)**:
  - Notify claim holder when new feedback/redlines land on their checked-out review, or when a Lead reassigns/releases their checkout.
  - Notify Leads/Owner when a checked-out item moves to `in_review` (new round uploaded) or `approved` (ready to merge).

### 2.6 Endpoints summary (Phase 2)

| Method & Path | Role | Purpose |
|---|---|---|
| `GET /api/claims?project=<slug>&state=active` | `viewer`+ | List active (or recent) checkouts in a project |
| `POST /api/claims` | `contributor`+ | Atomically check out a `review`, `ticket`, or `wo` (returns `409` if already held; returns `path_warnings`) |
| `POST /api/claims/{id}/heartbeat` | holder / `lead`+ | Renew 24h lease; optionally update `branch`, `pr_url`, `paths`, `note`, `state` |
| `POST /api/claims/{id}/release` | holder / `lead`+ | Release checkout back to the pool |
| `POST /api/claims/{id}/reassign` | holder / `lead`+ | Hand off checkout to another `contributor`+ user |
| `POST /api/claims/{id}/complete` | holder / `lead`+ | Mark checkout completed/merged |
| `POST /api/projects/{slug}/next-wo` | `contributor`+ | Atomically mint the next sequential `WO-###` |

### 2.7 Tests (Phase 2)
- New `backend/test_claims.py`:
  - Atomic double-claim race returns `409` with holder metadata.
  - Claiming a review blocks claiming its linked `WO-###` and vice versa.
  - Path-overlap warning detects exact and parent/child folder overlaps without blocking.
  - 24h expiry releases abandoned `active` claims; `in_review` claims do not expire while awaiting human approval; heartbeat extends expiry.
  - `GET /api/inbox?mine=1` routes feedback to the claim holder and keeps unclaimed tickets in `unclaimed_tickets`; cross-user `ack` is rejected for `contributor`.
  - `POST /api/projects/{slug}/next-wo` never returns duplicates and respects higher WOs published via `--board`.

---

## Phase 3: Starter Kit (`kit/`) Team Workflow & Git Hygiene (`v1.15.1`, size: M)

### 3.1 `kit/tools/send_review.py`
Add checkout and team-aware flags (stdlib-only, matching existing style):
- `--claims` — print active checkouts for the game (target, holder, branch, paths, time left).
- `--claim <target>` (accepts `WO-130`, `ticket:<id>`, or `review:<id>`) with optional `--paths p1 p2 ...`, `--branch <name>`, `--pr <url>`, `--agent <name>`, `--note "..."`. Prints any path-overlap warnings clearly and exits non-zero on `409 Conflict`.
- `--heartbeat <claim_id>` / `--release <claim_id>` / `--complete <claim_id>`.
- `--next-wo` — calls `POST /api/projects/{slug}/next-wo`; falls back cleanly to local `board.py --next` if `--hub` / `REVIEW_HUB_URL` isn't configured or is unreachable.
- `--collect --mine` — collects only feedback/redlines/tickets routed to the current API key's user/claims, and prints a summary of `unclaimed_tickets` without acking them.
- On review upload (`send_review.py ...`):
  - Auto-detect current git branch (`git rev-parse --abbrev-ref HEAD`, skipped if `main`/`HEAD`) and pass `branch` (overridable via `--branch`).
  - If `gh` CLI is installed and authenticated, optionally detect an existing open PR for the current branch (`gh pr view --json url -q .url`) and attach `pr_url` (or create one when `--create-pr` is passed). Never fails if `gh` isn't installed.

### 3.2 `kit/tools/board.py` & Git conflict prevention
To eliminate guaranteed merge conflicts when multiple people push branches at once:
- **Feature branches (`wo-###`) only add/edit their own `docs/studio/work-orders/WO-###.md`** and **do not commit edits to `docs/studio/BOARD.md`** (and avoid editing shared `docs/studio/backlog/*.md` until merge/triage on `main`, or keep backlog updates on `main`).
- Add a guard in `board.py --write`: if the current branch is not `main` (and `--force` isn't passed), warn that `BOARD.md` should only be regenerated on `main` after merging branches.
- `board.py --next` queries `send_review.py --next-wo` when `REVIEW_HUB_URL` is configured, falling back to local file scanning offline.
- `send_review.py --board` should normally run from `main`; ReviewStudio overlays live `claims` on top of the published board so everyone sees in-flight branch work in real time.

### 3.3 Kit docs (`kit/STUDIO.md`, `kit/skills/producer/SKILL.md`, `kit/REVIEW-SITE.md`)
Add a **Team Mode (multiple people's agents)** section to `STUDIO.md` and `producer/SKILL.md`:
1. **Sync before starting:** `git fetch origin` and branch each work order from `origin/main` (`git worktree add ../<game>-wo131 -b wo-131 origin/main`).
2. **Check active checkouts first:** Run `send_review.py --claims`. Never start work on an item already claimed by someone else, and avoid starting work whose paths overlap an active checkout touching a Godot `.tscn`/`.tres` or binary `.glb`/`.blend` asset.
3. **Claim atomically:** Run `send_review.py --claim ... --paths ... --branch wo-131` before dispatching a department agent. For brand-new WOs, mint the number with `send_review.py --next-wo` first.
4. **Collect safely:** Always use `send_review.py --collect --mine` in team mode so you only pull feedback for your own/claimed items.
5. **Deliver on a branch (+ PR):** Agent verifies in Godot/Blender, commits to `wo-131`, pushes `origin/wo-131`, optionally opens a GitHub PR (`gh pr create --fill`), and uploads the review round (`send_review.py ...`). The claim automatically moves to `in_review`.
6. **Approve & merge:** Lead/Owner approves in ReviewStudio, merges the PR/branch into `main`, closes the claim (`--complete`), and refreshes `BOARD.md` + `--board` on `main`.
7. **Scene/asset hygiene for teams:** Favor modular sub-scenes (`.tscn` per prop/character/system) over everyone editing one monolithic main scene; keep WOs to ~1 session so branches merge quickly and stay close to `main`.

---

## Phase 4: Optional Follow-ups (Later)

- **Review Hub MCP server (roadmap item #8):** Expose `claim_work`, `list_claims`, `heartbeat_claim`, `release_claim`, and `next_wo` as native MCP tools so agents don't need CLI boilerplate.
- **Optional GitHub webhook:** When a linked PR is merged on GitHub, automatically mark its ReviewStudio claim `completed` (and optionally post a reply on the review: *"Merged in PR #42"*).
- **Per-project approval policy toggle** (if a team ever asks for it): let an owner choose between *Any Lead in scope* vs *Owner only* vs *2 Leads required*.

---

## Rollout Order

1. **Phase 1 (`v1.14.0`):** Roles (`contributor`, `lead`, `co_owner`), `dept` scope, `reviews.created_by_user_id`, role descriptions in `AdminView.tsx`, and `test_team_permissions.py`.
2. **Phase 2 (`v1.15.0`):** `claims` table + atomic checkout API + 24h leases + path-overlap warnings + claim-aware `/api/inbox?mine=1` + `next-wo` + UI checkout badges/PR links + `test_claims.py`.
3. **Phase 3 (`v1.15.1`):** `kit/` updates (`send_review.py`, `board.py`, `STUDIO.md`, `producer/SKILL.md`, `REVIEW-SITE.md`) + `test_send_review.py` + `scrub_check.py`.
