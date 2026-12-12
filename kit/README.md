# Claude Game Dev Kit

How we make games with Claude Code: a small **virtual studio** of Claude
agents run by a producer and directed by the human, plus the skills, tools
and templates that make it repeatable. One kit, applied to every game repo.

> **This is a starting place, not a package.** This copy ships with
> [Review Hub](../README.md) under its MIT licence. Make your own copy
> (`kit/init.sh`, or download `/kit.tar.gz` from a running hub), then rewrite
> the agents, skills and rules to fit your studio. Upstream changes never
> overwrite your copy; `init.sh --diff` shows what changed since you copied it.
> Mend River, the fishing game the kit was built on, stays in as the worked
> example. Licences: [LICENSE-NOTES.md](LICENSE-NOTES.md).

## Start here

| Read | What |
|---|---|
| [WORKFLOW.md](WORKFLOW.md) | **The master guide**: a game's life, phase by phase (brief → style → plan → milestones → release), and the rules for each kind of work |
| [STUDIO.md](STUDIO.md) | The organisation: the human as creative director, the producer (main session), nine department agents, work orders, gates, the art rule |
| [REVIEW-SITE.md](REVIEW-SITE.md) | **The review site**: the interface between the human and the studio (each department's reviews and numbers, marking up images and clips, tickets, the roadmap, Needs you); one per game |
| [SETUP.md](SETUP.md) | Install, machine roles (control, engine, review), remote runners, the `review` command |
| [docs/ART-CHECKLIST.md](docs/ART-CHECKLIST.md) | The art mistakes Claude misses, checked before every art review |
| [docs/TOOLKIT-LOG.md](docs/TOOLKIT-LOG.md) | Approved additions to the toolkit (STUDIO.md, "Growing the toolkit") |
| [docs/LEARNINGS.md](docs/LEARNINGS.md) | Traps found while using the kit (Godot, Blender, Windows over SSH, research) |

The ideas that made the method work (from a solo dev who shipped a tactics
game in two months directing Claude, and from Mend River):

1. **Direct, don't draw.** The human gives direction; Claude builds from
   scripts; the human reviews; only then does it go in the game. Until the
   human approves an element's style, every stage goes to them.
2. **Every agent can see its own result.** A Godot check, a test, a render, a
   spectrogram. Nothing is done on an agent's word.
3. **Match the render in-engine.** The approved Blender render is the target
   for the real-time scene.
4. **Bug notes with context.** F9 in game saves the last 30 seconds with the
   note, so Claude gets the bug as the human saw it.
5. **Parallel work without collisions.** 2-3 agents in separate worktrees;
   heavy jobs queued by a memory/VRAM gate.
6. **Docs are the memory.** Decisions go in the game's docs the moment
   they're made, not in scrollback.

## What's in here

| Layer | Path | What |
|---|---|---|
| Method | `WORKFLOW.md`, `STUDIO.md`, `REVIEW-SITE.md`, `SETUP.md` | Above |
| Roles | `agents/` | `designer`, `gameplay-engineer`, `systems-engineer`, `artist`, `tech-artist`, `art-director`, `sound-designer`, `qa`, `code-reviewer` (STUDIO.md has the table) |
| Capabilities | `skills/` | Below, by department |
| Tools | `tools/` | Below |
| Review site | `review-site/` | The review site's code (menu, department areas, image/clip viewer with markup, tickets, styles, indexer, the department list), shared by every game's site |
| Engine plug-in | `addons/claude_kit/` | Godot 4 addon: in-game bug notes (F9) and `--capture` screenshots |
| Game skeleton | `templates/` | `CLAUDE.md` (with ownership map), `docs/` (README index, GAME_BRIEF, design/, art/, audio/, studio/ with ROADMAP, BOARD, backlog and the work-order template, PLAN, LEARNINGS, ASSETS), `test/` (test runner, perf probe) |
| Knowledge | `docs/` | `ART-CHECKLIST.md`, `LEARNINGS.md`, `TOOLKIT-LOG.md` |
| | `CREDITS.md` | Ideas adopted from other kits, and what's ours |

### Skills

| Department | Skill | What |
|---|---|---|
| Producer | `producer` | Run the studio: roadmap, backlogs, work orders, dispatch, gates, integration, reporting |
| | `pow-wow` | Talk a question through with the human in chat when the answer box isn't enough (they tick **Pow Wow** or say "pow wow"); record the decision |
| | `game-brief` | **Always first.** Write and get approval for `docs/GAME_BRIEF.md`; change it only with approval |
| | `apply-kit` | Install the kit into a game repo (docs, studio folders, tests, Godot addon) |
| Design | `design-spec` | Design per system as rules with checkable outcomes, tuning tables; level layouts |
| Engineering | `gameplay-feature` | Build a feature from a work order: plan, implement, test, verify |
| | `godot-run` | Run the game headless (local or remote) to catch errors; screenshots; tests |
| | `test-writing` | Headless test runner and scripted scenario scenes logging JSON |
| | `bug-notes` | Read a bug note by id (frames, camera, inputs, comment) and fix the bug |
| | `resource-lanes` | Queue heavy jobs so parallel sessions don't exhaust RAM/VRAM |
| Art | `visual-style` | Decide the game's look with the human; STYLE.md |
| | `reference-study` | Before every asset: find, download, inspect references; STUDY.md |
| | `art-direction` | Scene briefs; the art-director's pre-check and Locked elements |
| | `blender-build` | Assets from versioned Python scripts; renders; glTF export; the art rule |
| | `animation` | Procedural vs keyframed vs clips; review through captures and curves |
| Tech art | `tech-art` | Shaders, VFX, import, LOD, matching the render in-engine |
| Audio | `sound-design` | Audio bible, CC0/generated sounds, buses, verification without ears |
| QA | `perf-check` | Measure performance against the budget with the probe |
| Every department | `video-capture` | Short clips of what moves (mechanics, animation, VFX) for review: record, `make_clip.py`, check the contact sheet, send |

### Tools

| Tool | What |
|---|---|
| `tools/install.sh`, `install.ps1` | Link skills and agents into `~/.claude` (removes retired ones) |
| `tools/remote_godot.sh` | Check, smoke-run or test the game with Godot on the engine machine; windowed screenshot, shader compile and Movie Maker clips through the logged-in desktop session; takes its own lane there (`GODOT_EXCLUSIVE=1` for perf runs); one verdict line |
| `tools/remote_blender.sh` | Run a game's `art/src` Blender script on the engine machine, on this machine (`RENDER_HOST=local`) or on whichever has a free lane (`RENDER_HOST=auto`), and copy the output back |
| `tools/sync_engine_kit.sh` | Bring the engine machine's kit clone up to `origin/main` from the control machine (git bundle over scp; no git network there, which hangs over SSH on Windows); reruns `install.ps1` when skills or agents changed; never discards local changes; `KIT-SYNC: PASS/FAIL/UNVERIFIED`. The remote scripts run it before each job |
| `tools/godot_check.py` | Verify a Godot project: import, parse every script, smoke run, shader compile, screenshot, Movie Maker frames; `GODOT-RUN: PASS/FAIL/UNVERIFIED`. `test`: run a headless test runner (import first if needed, timeout) |
| `tools/board.py` | The studio board from the work orders and the ticket inbox; `--attention` (what needs the human), `--html` (the review site's roadmap page, department numbers and Needs-you list), `--write`, `--next`, `--check` |
| `tools/audio_check.py` | Loudness, peaks, clipping, DC, loop seams and a spectrogram PNG; `AUDIO-CHECK: PASS/WARN/FAIL` |
| `tools/send_review.py` | Send images, clips and files to a department's area of the review site (`--dept`); `--collect` redlines, clip comments and tickets; `--board` publishes the roadmap page, department numbers and Needs you |
| `tools/bug_notes.py` | In-game bug notes on the engine machine from the control machine: `list` (NEW = untriaged), `fetch`, `mark` (triage key or `--fixed`), `delete` (test notes only); `BUG-NOTES-<CMD>: OK/FAIL/UNVERIFIED` |
| `tools/make_clip.py` | Frames or a raw recording → a short browser-ready .mp4 (speed, trim, label, sound) plus a contact sheet; `CLIP: OK/WARN/FAIL` |
| `tools/review_image.py` | Numbers for renders: silhouette IoU vs a reference, palette share, blank check |
| `tools/sketch.py` | Pillow-only design schematic helper (timeline bands, side-view/top-down 2D views, line charts, callouts, tables); `SKETCH: PASS/FAIL` |
| `tools/lanes.py` | The memory/VRAM gate (Windows and Linux, no dependencies); `vram_floor` for a GPU shared with programs outside the lanes; `check` says whether a job would start now (`LANES-CHECK: FITS/WAIT`) |
| `tools/ref_search.py` | Search Sketchfab, Poly Haven and Wikimedia Commons for references; download Poly Haven assets and licensed Commons photos (with 429 back-off and `LINKS.md` rows); `REF-SEARCH-COMMONS: PASS/FAIL` |
| `tools/reddit_dump.py` | Reddit threads/searches as Markdown via the Arctic Shift archive |

## Install

See [SETUP.md](SETUP.md). In short: make your copy (`init.sh`), run `tools/install.sh` (or
`install.ps1`), then in a game repo ask Claude to **"apply the game dev
kit"**. It starts with the game brief and builds nothing until the human
approves it.

## Status

| Part | Tested |
|---|---|
| `tools/lanes.py` | Yes, on Linux and Windows (unit tests: `tools/test_lanes.py`) |
| `addons/claude_kit` | Loads in Godot 4.7 with no new errors; `--capture` yes; bug-note UI not yet |
| `skills/blender-build/scripts` | Yes, on Windows with Blender 5.3 (build, render, bake, .glb into Godot) |
| `tools/remote_blender.sh` | Yes, in daily use (Linux control, Windows engine), including `RENDER_HOST=local/auto`; two artists' jobs at once not yet |
| `tools/remote_godot.sh` | Yes: `run`, `test`, windowed `shot`, `shaders`, `movie`, lanes, timeouts; locked-screen and disconnected-session cases not yet; no `perf` mode |
| `tools/sync_engine_kit.sh` | Yes, including its refusal cases and the unreachable-host path |
| `tools/godot_check.py` | Yes on Windows; the Linux kill path not yet |
| `tools/send_review.py` | Yes, in daily use (unit tests: `tools/test_send_review.py`) |
| `tools/bug_notes.py` | Yes against a Windows engine machine (unit tests: `tools/test_bug_notes.py`); `--host local` on Windows/macOS not yet |
| `tools/make_clip.py` | Yes |
| `tools/audio_check.py` | Yes, on generated WAVs |
| `tools/ref_search.py` | `commons` yes (unit tests: `tools/test_ref_search.py`) |
| `tools/board.py` | Yes, on Mend River's studio folders |
| `tools/review_image.py` | Yes, on Linux |
| `tools/sketch.py` | Yes, on Linux (unit tests: `tools/test_sketch.py`) |
| `tools/kit_origin.py` (`init.sh`) | Yes, on Linux; `init.ps1` not yet run on Windows |
| Studio (agents, producer, skills) | Yes, in use on Mend River |
