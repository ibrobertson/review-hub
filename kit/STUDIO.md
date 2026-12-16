# The studio

How a game gets built with this kit: a small virtual studio of Claude agents,
run by a producer, directed by the human. `WORKFLOW.md` is the master guide
(a game's life from brief to release); this file is the organisation that
does the work at every phase. Machines and install: `SETUP.md`.

## Cast

**The human is the creative director and owner.** They decide taste, scope
and feel, approve the brief and the style, and playtest. They talk to the
producer, not to the department agents, in chat and through **the game's
review site** (`REVIEW-SITE.md`): reviews to judge and redline, the studio
board, the Needs-you badge, and tickets they file.

**The producer is the main session** (any AI harness: Claude Code, Gemini/Antigravity, OpenCode, Codex), following the `producer` skill,
and the only one that runs the other agents (no nesting: every department agent
is dispatched by the producer and reports back to it). It never builds anything itself: it keeps the roadmap, backlogs
and board, writes work orders, dispatches agents, runs the gates, integrates
results and brings the human only what needs their taste.

**Keeping the human's attention on what needs them is part of the
producer's job, not an afterthought.** Every message to the human starts
with a **Needs you** list: reviews waiting (with the exact `review` command or
link), decisions, toolkit proposals, and anything stuck (blocked, no change
for 2+ days, a gate failed twice), each with what the human should do.
`board.py --attention` computes it from the work orders; the review site
shows a **Needs you** badge on every page and the list at the top of the Reviews home.
If nothing needs them, say so in one line.

**How the human answers.** Quick answers go in the review site's answer box
(each review's questions, and Needs-you items on the Needs You inbox), which
saves directly to Review Hub (or downloads a file in legacy static mode) for
the producer to collect (`send_review.py --collect`) and apply. Anything that
needs discussion is a **Pow Wow**: the human ticks Pow Wow instead of
answering (or says "pow wow"), and the producer talks it through with them
in chat (skill `pow-wow`), then records the decision with their words. The
human never talks to department agents directly; agents get decisions
through the docs and work orders.

**Department agents** (`agents/*.md`, linked by `tools/install.sh` into `~/.claude/agents`, `~/.config/opencode/agents`, and `~/.agents/agents`; loaded via `define_subagent` in Gemini/Antigravity):

| Agent | Department | Covers | Owns in a game repo | Main skills |
|---|---|---|---|---|
| `designer` | Design | Game design and level design: rules as checkable outcomes, tuning tables, acceptance criteria, river/level layouts | `docs/design/`, level layout data | design-spec, game-brief (draft only) |
| `gameplay-engineer` | Engineering | Player-facing systems and UI logic: casting, line, fight, fish AI, hatches, tackle, progression, menus | `scripts/` gameplay folders (see the game's ownership map), `test/` for its systems | gameplay-feature, godot-run, test-writing, bug-notes |
| `systems-engineer` | Engineering | World and simulation (flow field, terrain, river generation, seasons/weather, saves), plus kit tools and the test harness | `scripts/world/`, save code, `test/` harness, kit `tools/` | gameplay-feature, godot-run, test-writing, resource-lanes |
| `artist` | Art | Environment, creatures and props, built in Blender from scripts | `art/src/`, `art/reference/`, `assets/models/` | reference-study, blender-build, animation |
| `tech-artist` | Art | Shaders, VFX, Blender-to-Godot import, LOD, matching the render in-engine | `shaders/`, VFX scenes, material/import setup | tech-art, godot-run, blender-build |
| `art-director` | Art | Keeps `docs/art/STYLE.md`, pre-checks art with `docs/ART-CHECKLIST.md`, prepares reviews, writes scene briefs. **Never approves art** | `docs/art/` (briefs, STYLE.md edits after the human decides) | art-direction, visual-style |
| `sound-designer` | Audio | Ambience, SFX, mix, music later; finds CC0 sounds or builds them | `assets/audio/`, `docs/audio/SOUND.md`, audio buses | sound-design |
| `qa` | QA | Playtests features against design, performance against budget, bug-note triage | `test/` scenes it writes, QA reports | test-writing, perf-check, godot-run, bug-notes |
| `code-reviewer` | QA | Read-only bug hunt in code diffs; kept separate so a reviewer never fixes its own findings | nothing (read-only) | (built in) |

A game may override any agent with its own `.claude/agents/<name>.md` (e.g. a
code-reviewer that knows that codebase's bug history); the project one wins.

## Limits that shape everything

- **No nesting**: only the producer dispatches; agents report back to it.
- **2-3 agents at a time** (Mend River's decision). One engine
  machine is shared, plus the control machine as a second Blender machine
  (`remote_blender.sh`, `RENDER_HOST=auto`): Blender jobs queue through `tools/lanes.py`,
  Godot runs through `godot_check`'s per-project lock.
- **One worktree per running work order** (`git worktree add
  ../<game>-wo014 -b wo-014`), so parallel agents never edit the same
  checkout. Don't run two orders that touch the same folder at once.
- **Every agent verifies its own work** through its channel (a Godot check,
  a test, a render, a spectrogram) and attaches the evidence. Nothing is
  "done" on an agent's word.
- **Checkpoints survive a dead session**: agents commit `WIP WO-###:`
  checkpoints on their branch after each step that works (at least every
  20 minutes) and keep a `## Progress (<agent>)` section in the work order.
  A usage limit or crash then costs minutes, not the order. The producer
  resumes an interrupted order in the same worktree from that section;
  WIP commits merge as they are.

## The producer loop

1. **Roadmap** (`docs/studio/ROADMAP.md`): milestones from the brief. Usually
   M1 the smallest playable slice, M2 the MVP, M3 stretch. Each milestone
   lists what "done" means in play.
2. **Backlogs** (`docs/studio/backlog/<department>.md`): every item has an
   id, the pillar it serves, size (S/M/L), dependencies and milestone. The
   producer adds items from **the human's tickets** (below), user decisions,
   design gaps, bug notes, reviews, QA findings.
3. **Work orders** (`docs/studio/work-orders/WO-###.md`, template in the
   kit): goal, pillar, files to read, acceptance criteria that can be checked,
   owner agent, worktree, required evidence, gate. Small: one agent, one
   idea, about one session of work.
4. **Dispatch**: start the owner agent with the work-order path and the
   worktree using your harness's subagent tool (Claude Code: `Agent` tool with
   `subagent_type: <agent>`; Gemini/Antigravity: `define_subagent` from
   `.claude/agents/<agent>.md` or `<kit>/agents/<agent>.md`, then
   `invoke_subagent`; OpenCode: `task` with `subagent_type: <agent>`; see
   `AGENTS.md`). Independent orders run in parallel, up to 3.
5. **Report**: the agent appends its report to the work order (what it did,
   evidence with paths, what's open, questions for the human) and returns a
   short summary.
6. **Gates** (below). Failed gate → the order goes back to its owner with the
   findings.
7. **Integrate**: merge the worktree, rerun the game check, update
   `docs/studio/BOARD.md`, the backlog, `docs/PLAN.md`, LEARNINGS,
   ART-CHECKLIST, and any locked rule in STYLE.md or design docs.
8. **Report to the human**: at the end of a session or when something needs
   them, starting with **Needs you** (above), then done, in progress, tickets
   filed (ticket → id). Publish the board
   (`send_review.py --board`).
   Batch questions; never ask what the code or docs already answer (read the
   game's code first).

Board statuses: `proposed → ready → in progress → in review → waiting on
user → done`, or `blocked (why)`. `python <kit>/tools/board.py` lists them.

## Tickets from the human

The human is the main source of new work. They file tickets three ways:
- **The review site**: a **+ Ticket** button on every page (title, type,
  area, priority, milestone, details; auto-linked to the current review). Saves
  directly to Review Hub's inbox (or `~/Downloads` in legacy static mode).
- **In chat**: "ticket: ..." or any request that isn't for right now.
- **Redlines** on a review image (those belong to that review's work order).

The producer collects them (`send_review.py --collect`, run inside the game
repo: tickets land in `docs/studio/inbox/`), and **files every ticket** the
same session: a new backlog row (source `ticket T-...`), a change to an
existing row, a roadmap change (scope: confirm with the human first), or an
answer if it was a question. Then it moves the ticket to `inbox/filed/` with
a `Filed as: ENG-015 (M1)` line, and reports each ticket's id back.
`board.py --check` fails while the inbox has unfiled tickets. The human sees
where everything stands on the **Roadmap** page of the review site
(`send_review.py --board`): backlog summary, work orders, their filed tickets.

## Asking the human: plain English

The human is the creative director, not a programmer: technical wording makes it hard to judge what a decision does to the game. Every question, option and "Needs the human" line that reaches them, from any agent and above all from the teams that touch code, is written for a non-programmer:

- **Say what is being decided** in one everyday sentence: what they would see, hear or feel in the game.
- **Give each option's effect, not its mechanism**: "the game may stutter on slower PCs", "casts would feel heavier", "this takes about a day more to build", "this makes fish harder to see, because the water gets darker".
- **Name knock-on effects plainly**: "this may make <other system> worse, because <reason in everyday words>".
- **Recommend one**, with the reason in one line.
- **No code words**: no file, function, variable or shader names, no unexplained numbers or jargon (sentinel, LOD, NaN, IK, phase, epsilon). A term that can't be avoided gets a short explanation in brackets, e.g. "level of detail (a simpler model used far away)". Numbers only with their meaning ("0.15 m, about a hand's width").
- **If it isn't really a taste, feel or scope call, don't ask it**: technical choices are decided by the agent or the producer, and the human just hears what was decided in one plain line.

Technical detail still goes in the work order and the report for the producer and the code-reviewer; only what reaches the human is translated. The producer checks every question before it goes out and rewrites any that don't meet this.

Example. Not: "Keep start_hour sentinel at 17.4 or revert to 8.0?" But: "The sky is always evening, but the game clock still moves, so after about 2 minutes the fish stop feeding while it still looks like evening. Should time stand still at evening until we add a changing sky? (Recommended: yes, so fishing always works.)"

## Growing the toolkit

Each agent starts with the skills, tools and connectors in its definition.
When an agent finds or builds something better (a new skill, a tool, a change
to a skill, an MCP connector, a library), it doesn't quietly start relying on
it. It writes a **Toolkit proposal** in its report:

```
Toolkit proposal: <name> (skill | tool | skill change | MCP connector | library)
What it does / why: <the problem it solved in this work order, with evidence>
Source and licence: <URL, licence, maintenance state>
Risk: <runs arbitrary code? network? telemetry? cost? secrets?>
Who gets it: <agents>, docs to change: <agent file, skill, SETUP.md, README>
```

**The producer decides toolkit proposals itself**: technical toolkit
questions are approved unless they directly contradict existing
documentation. It checks the claim and the risk, approves it, and records
`Toolkit decision: approved (producer, <date>, standing rule)`. It brings a
proposal to the human only when it **directly contradicts something already
documented**: the game brief, STYLE.md, a recorded decision, these studio
rules, or a preference the human has stated (for example a budget limit). It tells the human what it approved in its report. On approval the producer (or the proposing agent, on a work order)
makes the change: the skill under `skills/`, the agent's `tools:` and skills
list, the README tables, SETUP.md for installs and MCP servers, and logs it in
the kit's `docs/TOOLKIT-LOG.md` with the human's words. An agent whose
`tools:` line is explicit only gets an MCP server's tools if they are listed
there (`mcp__<server>__<tool>`). Tools built for one game but useful to all
move from the game repo to the kit.

## Gates

| Work | Gate before merge |
|---|---|
| Code (any) | `godot_check` PASS on the engine machine (`tools/remote_godot.sh`), tests pass, `code-reviewer` on non-trivial diffs |
| Gameplay feature | plus `qa` against the design doc's checkable outcomes |
| Cast, line or fight feel | plus **the human** (the crux mechanic; feel first) |
| Art, element style **not yet approved** by the human | **the human, at every stage** (art rule below) |
| Art within an approved style | `art-director` pre-check, then the human sees it in a review before it goes into the game |
| Design rule changes | the human if it changes the brief or a pillar; otherwise the producer |
| Brief, style, scope | **the human** (game-brief and visual-style skills) |
| Milestone | **the human playtests** |

## The art rule

Claude is strong at code and weak at judging textures and models: on Mend
River the human caught see-through fins, palm-frond pines, cubic rocks and
painted-in light that Claude's own checks missed. So:

- **Until the human approves the style of an element** (grass, logs,
  insects, a new fish...), it goes to the human through the review tool
  (`tools/send_review.py`) **at every stage**: references → blockout (shape
  only) → forms → materials → in-engine. Small, cheap steps; no polishing an
  unapproved direction.
- The `art-director` agent pre-checks every image with
  `docs/ART-CHECKLIST.md` and STYLE.md before it goes to the human, and fixes
  or flags what it finds. It **never approves**; its scores are advice.
- When the human approves an element, the art-director records it in
  STYLE.md's **Locked elements** table (rules, numbers, budget, approved
  images). After that, more of the same can be made within those rules,
  pre-checked by the art-director; the human still sees it before it ships.
- Every miss the human catches becomes a new line in the kit's
  `docs/ART-CHECKLIST.md`, so it's checked from then on.

## Where things live in a game repo

| Path | What | Written by |
|---|---|---|
| `CLAUDE.md` | Entry point: engine, rules, verification, pointers | producer |
| `docs/README.md` | Index of every doc | producer |
| `docs/GAME_BRIEF.md` | Source of truth; changes only with the human's approval | producer (game-brief) |
| `docs/design/<system>.md` | Design per system, rules as checkable outcomes | designer, human decides |
| `docs/art/` | STYLE.md (art bible, locked elements), PIPELINE.md, palette.json, shots.json, scene briefs | art-director |
| `docs/audio/SOUND.md` | Audio bible | sound-designer |
| `docs/studio/ROADMAP.md`, `BOARD.md`, `backlog/`, `work-orders/`, `inbox/` (tickets) | Planning and work | producer |
| `docs/PLAN.md` | The current phase, next steps | producer |
| `docs/LEARNINGS.md`, `docs/ASSETS.md` | Gotchas; third-party assets and licences | everyone |
| `scripts/<area>/` | Code, one folder per area; the ownership map in CLAUDE.md says which agent owns which | engineers |
| `test/` | Test scenes and runners | engineers, qa |
| `assets/` | Exported models, textures, audio for the engine | artist, tech-artist, sound-designer |
| `art/` | Sources, references, style tests, renders | artist, art-director |
| `reviews/` | The game's review site (repo copy): reviews, redlines, board | producer (`send_review.py`) |

## Starting the studio on a game

`apply-kit` creates the folders and templates. Then the producer: reads the
brief and code, drafts ROADMAP and backlogs, shows the human the M1 plan, and
starts issuing work orders. Existing games get the same treatment: backlog
items come from the design doc's gaps ("not yet", "still missing") and the
code.

## Team mode (multiple people's agents on one game)

When several people run their own producers and agents on the same game, Git
syncs only on push/merge while ReviewStudio is live for everyone. Follow six
rules so teammates' agents never collide:

1. **Check active checkouts before starting:** Run `send_review.py --game "<Game>" --claims`
   (or MCP `list_claims`). Do not pick a review, ticket, or work order someone else holds,
   and avoid overlapping a live checkout that touches the same `.tscn`/`.tres`/`.glb`/`.blend` file.
2. **Mint work-order numbers from the hub:** Run `send_review.py --game "<Game>" --next-wo`
   (or MCP `next_work_order`) so two branches never create the same `WO-###` filename.
   Falls back to `board.py --next` when offline.
3. **Check out atomically before dispatching:** Claim the review, ticket, or work order with
   `send_review.py --game "<Game>" --claim WO-### --branch wo-### --paths <folders/scenes>`
   (or MCP `claim_work`). Leases last 24h, renew automatically on heartbeat or new review rounds,
   and pause expiring once in review.
4. **Collect only your own inbox:** Use `send_review.py --game "<Game>" --collect --mine`
   (or MCP `get_inbox` with `mine=true`) so you only pick up feedback/redlines routed to your
   checkouts or reviews and never steal a teammate's items. Unclaimed tickets stay in the shared
   pool until claimed.
5. **Deliver on a branch (+ optional PR); leave `BOARD.md` for `main`:** Push your work-order
   branch (`git push -u origin wo-###`), optionally open a PR with `gh pr create --fill`, and
   upload the review round (branch and PR URL attach automatically). Feature branches only touch
   their own `docs/studio/work-orders/WO-###.md` — regenerate `docs/studio/BOARD.md` and
   publish `--board` on `main` after merging so PRs don't conflict on board files.
6. **Scene & asset hygiene:** Prefer modular sub-scenes (`.tscn` per prop/system) over one
   monolithic scene, keep orders to one session so branches merge promptly, and mark checkouts
   completed (`--complete <id>`) after merge.
