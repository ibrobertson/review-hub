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

## Status (2026-12-06)

| Part | State |
|---|---|
| `tools/lanes.py` | Tested on Linux and Windows. `--limit`, `--watch-ssh`/`--watch-pid`, `--exclusive`, `--once` and stale-lane expiry added 2026-12-10 (WO-055); `tools/test_lanes.py` passes on the control and engine machines. `vram_floor`, `check` and the SIGHUP/SIGTERM release added 2026-12-12 (WO-064); 16 tests pass on the control machine (not rerun on the engine machine). |
| `addons/claude_kit` | Loads in Mend River (Godot 4.7.2) with zero new errors. `--capture` works in a window (2026-12-06); bug-note UI not yet tried. |
| `skills/blender-build/scripts` | Tested on Windows with Blender 5.3.0 (build, render, bake, .glb into Godot). |
| `tools/remote_blender.sh` | In daily use for Mend River (control machine → engine machine). Sends its own `lanes.py` since 2026-12-10 (WO-055): a smoke job queued behind a waiting and then a held exclusive Godot run. `RENDER_HOST=local|auto` tested 2026-12-12 (WO-064) on the control machine: the same `style_test.py` render on both machines (6 shots, mean difference 0.001/255), the same exit codes (0, a script error 2, no lane in time 75: from Windows it came back as 1 before), `auto` choosing the engine machine, the control machine when the engine machine can't fit the job, and queueing on the engine machine when the control machine's VRAM is under its floor (simulated with `RENDER_VRAM_FLOOR=9G` and a 40G RAM ask); an unreachable engine machine; a dropped ssh during a local run (Blender killed, lane freed in under 5 s). Not yet tried: two real artists' jobs at once. |
| `tools/remote_godot.sh` | Tested on Mend River: `run` PASS (50 scripts). Windowed `shot`, `shaders`, `movie` tested 2026-12-06 from the control machine into the engine machine's desktop session (real frames, 150-frame clip); "nobody logged in" and timeout paths tested (UNVERIFIED, nothing left running). `test` (2026-12-06, WO-025): fresh mirror passes without a prior `run`, a stale class cache is re-imported, a never-quitting runner is killed after the timeout (`TESTS: UNVERIFIED`, exit 2). Locked-screen and disconnected-session cases untested. Lanes (2026-12-10, WO-055): every mode takes a lane on the engine machine (all five modes PASS through it); two concurrent `test` runs from two worktrees queue, a `--exclusive` run waits for both and holds the machine, killing the local ssh mid-run (headless and windowed) leaves no lane or Godot process behind within seconds; lane-wait timeout and lane time-limit paths end `UNVERIFIED`. No `perf` mode yet. |
| `tools/sync_engine_kit.sh` | Tested 2026-12-12 (WO-023) from the control machine: the engine machine's clone fast-forwarded 100 commits (b97f3e1 -> 81aee1b) and `install.ps1` rerun; second run `already at origin/main`; on a throwaway clone there: changed file, local commit, other branch (all FAIL, left alone), an untracked file in the way (FAIL at merge, file kept), unreachable host (UNVERIFIED, exit 2), called from a piped `bash -s` script (later lines still ran); the `remote_godot.sh` hook (up to date: +0.8 s, silent; behind: one `[kit sync]` line). The `remote_blender.sh` hook is the same code, not run (no Blender job in this order). |
| `tools/godot_check.py` | PASS/FAIL tested on the engine machine. `test` tested on the engine machine through `remote_godot.sh` (Windows process-tree kill); the Linux kill path is untested. `shot`, `shaders`, `movie` tested in the engine machine's desktop session (through `remote_godot.sh`). |
| `tools/send_review.py` | In daily use. Departments, the new viewer and clips tested 2026-12-06 on a test site and Mend River. |
| `tools/bug_notes.py` | Tested 2026-12-12 (WO-030) from the control machine against the engine machine: list/fetch/mark/delete on a real F9 test note made by `remote_godot.sh movie` (57 frames, screenshot), then deleted; refusal of a non-test note, a bad id and an unreachable host (`UNVERIFIED`, exit 2); `tools/test_bug_notes.py` (local backend, 16 tests). `--host local` on Windows/macOS and `use_custom_user_dir` against a real game are untested. |
| `tools/make_clip.py` | Tested on the control machine with generated frames (speed, trim, label, sheet) and a Mend River Movie Maker clip from the engine machine. |
| `tools/audio_check.py` | Tested on generated WAVs (clean, clipped, clicking loop). |
| `tools/ref_search.py` | `commons` tested on the control machine (2026-12-09, WO-027): real Wikimedia Commons run (4 JPEGs + `LINKS.md` + `commons_meta.json`, `REF-SEARCH-COMMONS: PASS`) and stdlib unit tests (`tools/test_ref_search.py`) covering mocked HTTP 429/503 back-off and `Retry-After`. |
| `tools/board.py` | Tested on Mend River's studio folders. |
| `tools/review_image.py` | Tested on Linux. |
| `tools/sketch.py` | Tested on Linux (the control machine, 2026-12-09, WO-026): self-test, unit tests (`tools/test_sketch.py`), and redraws of Mend River WO-001 & WO-002 schematics (`SKETCH: PASS`). |
| Studio (agents, producer, new skills) | Written 2026-12-06; first real use is Mend River's M1. |
