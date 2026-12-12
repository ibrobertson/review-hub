# The workflow (master guide)

How we make games with Claude Code, from the first conversation to release.
Claude reads this at the start of game work; the human reads it once.

- **`SETUP.md`**: install, machine roles (control, engine, review), the
  remote runners. Once per machine.
- **`REVIEW-SITE.md`**: the review site, where the human and the studio
  meet: each department's reviews, marking up images and clips, tickets, the roadmap, Needs you. One per game.
- **`STUDIO.md`**: the organisation: the human as creative director, the
  producer (main session), nine department agents, work orders, gates, the
  art rule.
- **This file**: a game's life, phase by phase, and the rules for each kind
  of work.

Roles in one line: **the human directs** (taste, goals, what's fun, what's
wrong); **the studio builds** (code, scenes, shaders, assets, audio, tools)
and verifies its own work before showing it. Neither skips the review step.

---

## The kit at a glance

| Layer | Where | What |
|---|---|---|
| Method | `WORKFLOW.md`, `STUDIO.md`, `REVIEW-SITE.md`, `SETUP.md` | This guide, the organisation, the human/studio interface, the setup |
| Roles | `agents/` | `designer`, `gameplay-engineer`, `systems-engineer`, `artist`, `tech-artist`, `art-director`, `sound-designer`, `qa`, `code-reviewer` |
| Capabilities | `skills/` | How each kind of work is done (table below) |
| Tools | `tools/` | Scripts that run, render, verify, review and search (README lists them) |
| Review site | `review-site/`, `REVIEW-SITE.md` | The human/studio interface: one site, every game |
| Engine plug-in | `addons/claude_kit/` | In-game bug notes (F9) and `--capture` screenshots |
| Game skeleton | `templates/` | Everything `apply-kit` puts in a game repo |
| Knowledge | `docs/` | `LEARNINGS.md` (traps), `ART-CHECKLIST.md` (art blind spots), research |

Skills by department (they all live flat in `skills/`, which is how Claude
Code loads them):

| Department | Skills |
|---|---|
| Producer | `producer`, `game-brief`, `apply-kit` |
| Design | `design-spec` (game and level design), `game-brief` (drafts) |
| Engineering | `gameplay-feature`, `godot-run`, `test-writing`, `bug-notes`, `resource-lanes` |
| Art | `visual-style`, `art-direction`, `reference-study`, `blender-build`, `animation` |
| Tech art | `tech-art` |
| Audio | `sound-design` |
| QA | `test-writing`, `perf-check`, `godot-run`, `bug-notes` |

Each game repo has its own docs (brief, design, style, studio board); the
kit holds only the method. They connect through `templates/` + `apply-kit`
(the kit stamps the game's skeleton), the game's `CLAUDE.md` (points to the
kit and to `docs/README.md`), and learnings flowing upward: game-specific
surprises go in the game's `docs/LEARNINGS.md`, general ones in the kit's
(and the kit's skill or tool gets fixed); art misses go in the kit's
`docs/ART-CHECKLIST.md`.

## Ground rules (everyone)

- Read the game repo's `CLAUDE.md`, `docs/GAME_BRIEF.md`, `docs/README.md`
  and the relevant `docs/design/` file before changing anything. No approved
  brief → run `game-brief` first.
- **Read the existing code before asking the human a design question**; ask
  only about what the code doesn't settle. Take camera, scale and timing facts
  from the game's code, not from test scenes.
- Never claim something looks right without looking at it. Render it or
  screenshot it, then open the image. For art, run `docs/ART-CHECKLIST.md`.
- Never claim something runs without running it: `godot_check` (locally or
  through `tools/remote_godot.sh`) must end `GODOT-RUN: PASS` for any code
  change. Report verdict lines verbatim; UNVERIFIED is not a pass.
- Heavy jobs (Blender, Godot, exports) go through `tools/lanes.py`.
- **Record surprises the same session**: general findings in the kit's
  `docs/LEARNINGS.md` (and fix the kit), game-specific ones in the game's.
  Say what happened, how it was verified, what to do instead.
- Decisions go in the docs the moment they're made (`docs/design/`, STYLE.md,
  the brief's change log). Scrollback is not a record.
- Small commits, one idea each, with a message that says why.
- The kit's value is **verification**: every working AI game-dev account has
  a channel where the agent sees its own result (screenshot, state dump, test,
  log, spectrogram); every failure story has a step where it couldn't. Build
  that channel first for anything new.

### Never keep the pipeline in a scratchpad

Scratchpads and `/tmp` are wiped. On 2026-12-05 the PowerShell script that
rendered every Mend River review was lost with one. Any command run twice
belongs in the repo: build scripts in `<game>/art/src/`, reusable tools in
`<kit>/tools/`, the exact commands a game uses in its `docs/art/PIPELINE.md`.

---

## Phase 0: apply the kit

"Apply the game dev kit" runs `apply-kit`: CLAUDE.md, the docs skeleton
(`docs/README.md`, design, art, audio, studio folders), the Godot addon,
`.gitignore` lines. It starts with the brief.

## Phase 1: the game brief (always first)

No code, models, style tests or prototypes until `docs/GAME_BRIEF.md` exists
and the human has approved it (`game-brief` skill). Claude interviews the
human (or, for an existing game, drafts the brief from the docs and code),
plays it back, and revises until the human says yes. The brief changes only
with the human's input and explicit approval, each change logged with their
words. Before every feature or asset, say what will be built, which pillar
it serves and any assumption; if it isn't covered or conflicts, stop and ask.

## Phase 2: visual style (once per game)

Settle the look with the `visual-style` skill: structured questions, 2-3
candidate styles rendered as the same test set, the human picks, the choice
goes into `docs/art/STYLE.md` as numbers and rules (palette hexes, bevels,
budgets, light, post, animation timing) plus a style suffix used in every
asset request. Changing the look means amending STYLE.md, not exceptions.
Each element the human approves (trees, rocks, a fish) is recorded in
STYLE.md's **Locked elements** table.

**Textures are albedo only**: lighting comes from the scene, not painted into
textures, unless STYLE.md's "Light in textures" says otherwise.

## Phase 3: plan the studio's work

The producer (`producer` skill) turns the brief into
`docs/studio/ROADMAP.md` (milestones: usually M1 smallest playable slice, M2
MVP, M3 stretch) and per-department backlogs, shows the human the M1 plan,
and starts issuing work orders (`STUDIO.md`).

## Phase 4: milestones (the main loop)

Work orders flow through the departments; each kind of work follows its own
rules below. A milestone ends with the human's playtest.

### Art

1. **References first** (`reference-study`, before every asset or asset
   type): search Sketchfab, Poly Haven and Wikimedia Commons (`tools/ref_search.py`), triage
   thumbnails, pick 5-8 references (mostly style matches and construction
   answers), download (Poly Haven directly; sites that need an account only with
   the user's own login on a site they use, via Claude in Chrome), inspect in Blender (`inspect_model.py` through
   `remote_blender.sh`), write `art/reference/<asset>/STUDY.md`, review one
   large captioned image per reference with the human. References are
   **study only**: never ship their geometry or textures. Downloads stay on
   disk, git-ignored, links in `LINKS.md`.
2. **Brief** (`art-direction`): for a scene or a new element,
   `docs/art/<name>.md` from the template: purpose in play, mood, light,
   palette hexes, materials, references, camera view, what the player must
   read, a **not-this** list. Don't invent taste; get a yes.
3. **Build from scripts** (`blender-build`): assets are generated by Python
   in `art/src/<asset>.py`, rerunnable and diffable; `.blend`/`.glb` are
   build outputs. Stages: blockout → forms → materials. Render on the engine
   machine (`remote_blender.sh`), **look at every image**, run the art
   checklist.
4. **The art rule** (`STUDIO.md`): until the human has approved the
   element's style, every stage goes to them through the review tool. After
   approval, art-director pre-check, then the human sees it before it ships.
5. **Match the render in-engine** (`tech-art`): the approved render is the
   reference. Import the `.glb`, match light, shadow softness, fog, grade,
   AO and water; screenshot from the same camera (`shots.json`); list the
   differences, fix the biggest first; repeat until the human says close
   enough. Watch the performance budget in STYLE.md (`perf-check`).
6. **Animation** (`animation`): procedural in Godot by default (vertex
   shaders, skeleton modifiers, spring bones, verlet, boids); keyframe in
   Blender only when procedural can't express it; CC0/bought clips for
   humanoids. Claude can't watch motion: review through fixed-timestep
   captures, contact sheets, plotted curves and numbers, then the human.

Low-poly and stylised work is where scripted modelling is strongest. For
characters and anything organic and complex, prefer CC0 or bought assets
(`docs/ASSETS.md`) and spend the effort on placing, materials and light.

### Engineering

- `gameplay-feature`: read the work order and the design file, state the
  pillar, implement in the owning `scripts/<area>/`, add tests for logic that
  can be isolated (`test-writing`: assert event reasons, not just presence;
  `known_bug_*` tests must mark `set_meta("measured", true)` after setup
  checks or the runner fails them as `KNOWN-BUG-INCOMPLETE`), verify with
  `godot_check` (remote on the engine machine; copy-back failures surface as
  `<MODE>-COPY: FAIL` and `UNVERIFIED`), log values for anything a playtester
  must check.
- Godot 4 only, static typing, the game's CLAUDE.md pitfalls checked.
- `code-reviewer` on every non-trivial diff before merge; `qa` before a
  feature is called done; the human for anything touching the crux mechanic's
  feel.

### Audio

`sound-design`: the audio bible (`docs/audio/SOUND.md`), CC0 or generated
sounds (licences in `docs/ASSETS.md`), Godot buses and 3D players. Claude
can't hear: every sound is checked with `tools/audio_check.py` (loudness,
clipping, length, a spectrogram image) and the human listens at review.

### QA and bug notes

`qa` plays features against the design's checkable outcomes (scripted test
scenes, logged state, screenshots) and checks performance against budget.
The `claude_kit` addon gives in-game bug notes: **F9** pauses, the human
clicks what's wrong and types a note; it saves the last ~30 s (frames,
camera, inputs, clicked node, state from `ClaudeKit.state_providers`). An id
like `bn-20261205-213301` in a message means: read the note (`bug-notes`),
reproduce, fix, mark fixed. Notes are evidence; don't fix from the comment
alone.

## Phase 5: release (later)

Export presets, builds, store page, AI-content disclosure (from
`docs/ASSETS.md`). Not yet built into the kit.

---

## Showing the user things

**The review site** (`REVIEW-SITE.md`) is the interface between the human
and the studio: every image, sound or build the human must judge goes there,
never only a path in chat. Each game has its own site: live on the review
machine (`~/Review/<game>/`), versioned in the game repo (`reviews/`). Inside
the game repo:
```
python <kit>/tools/send_review.py --game "<Game>" --dept <department> --agent <agent> --work-order WO-### \
    --topic "<what>" --note "<what was done; the decision needed>" --ask "Question || opt A || *proposed opt B" \
    --attach <files shown> a.png:"caption" ...
python <kit>/tools/send_review.py --game "<Game>" --collect   # answers, decisions, redlines and tickets
python <kit>/tools/send_review.py --game "<Game>" --watch     # stream live Review Hub events (Producer Monitor)
python <kit>/tools/send_review.py --game "<Game>" --board     # board, roadmap, department numbers, Needs you
```
Each department has its own area of the site (its reviews, with its backlog
numbers on top), so every review names its `--dept`. Anything that moves
(a mechanic, animation, VFX) goes as a short clip (skill `video-capture`).
Every page has one menu (the game, Reviews by department, Roadmap, Needs
you, + Ticket); clicking an image opens it for marking up. Tell the
human to run `review` (`review all`, `review roadmap`) and say exactly what
decision is needed. Label third-party images "reference (not ours)".

## Documents

| File | Owner | What |
|---|---|---|
| `docs/README.md` | producer | Index of every doc |
| `docs/GAME_BRIEF.md` | producer, changes only with the human's approval | Premise, pillars, core loop, mechanics, scope, not-this, change log |
| `docs/design/<system>.md` | designer; the human decides | Rules as events and checkable outcomes ("when the fly lands in a seam cell, drift speed = cell speed ± 10%"), not feelings |
| `docs/art/STYLE.md` and friends | art-director; the human decides | The art bible, locked elements, palette, shots, pipeline commands, scene briefs |
| `docs/audio/SOUND.md` | sound-designer; the human decides | The audio bible |
| `docs/studio/` | producer | ROADMAP, BOARD, backlogs, work orders |
| `docs/PLAN.md` | producer | The current phase's next steps |
| `docs/LEARNINGS.md` | everyone | Append-only: verified fixes, gotchas |
| `docs/ASSETS.md` | everyone | Every third-party or AI-generated asset: source, licence, AI yes/no |

Art files in a game repo: `art/src/` (build scripts), `art/build/` (textures
and data the scripts read; git-ignored outputs), `art/reference/` (study
material; big downloads on disk, git-ignored), `art/style-tests/<date>/`,
`art/renders/`; the game's review site in `reviews/<date-time-topic>/` (with
redlines).

## Sessions

- **One phase or milestone chunk per session.** Plan it, do it, diff the
  result against the plan (Claude has been seen silently dropping planned
  work), then `/clear`.
- **Commit before every session.** If a session goes off track, roll back and
  re-prompt with what was learned rather than patching on top.
- For big phases, a Planner/Challenger pass: draft the plan, then argue
  against it before building.
- Batch playtest notes into one fix pass.

## When stuck

- Same failure twice → stop, write down what's known, ask the human.
- Visual problem you can't describe → bug note or screenshot, not prose.
- Performance problem → measure first (Godot's profiler and monitors), then fix.
