---
name: apply-kit
description: Install or update the Claude game dev kit in a game repo - CLAUDE.md, the docs index, design/art/audio docs, the studio folders (roadmap, backlogs, work orders), test runner, the ClaudeKit Godot addon and .gitignore entries - then verify and commit. Use when the user says "apply the game dev kit", "set this game up for Claude", or asks to update the kit in a game.
---

# Apply the kit to a game repo

Run from the game repo's root. `<kit>` is the kit clone
(`~/claude-gamedev-kit` or `%USERPROFILE%\claude-gamedev-kit`); `git -C <kit> pull` first.

## 1. Look before writing

- `git status`: if there are uncommitted changes, stop and ask (commit them
  first or leave them).
- Read `project.godot`: engine version (`config/features`), main scene,
  existing `[autoload]` and `[editor_plugins]`.
- Read any existing `CLAUDE.md`, `AGENTS.md`, `docs/`, `.claude/`. Never
  overwrite them; merge.

## 2. Game brief first

Run the `game-brief` skill before anything else in this list is written to
the game: for an existing game, draft `docs/GAME_BRIEF.md` from its docs and
code, play it back and get the user's approval. If the user isn't available to
approve, install the rest with the brief left as **Draft**, and make the first
line of the summary "Game brief needs your approval before any game work".

## 2b. CLAUDE.md

If none exists, copy `<kit>/templates/CLAUDE.md` and fill every `<...>`:
game name, exact Godot version (from `godot --version`, e.g. 4.7.2), main scene, how to run, target hardware and
fps, key systems (from reading the code and docs), known pitfalls in this
codebase (ask the user and read git log for repeated fixes).
If one exists, add only the missing kit sections (The studio and its
ownership map, Verification, Art, Machines, Bug notes), keeping the user's
content as is. The ownership map lists the game's real `scripts/` folders;
if scripts sit in one flat folder, propose grouping them by area (one folder
per system) as a separate commit, verified with a Godot check before and after.

## 3. Docs

- `docs/README.md` from the template: the index. List every doc that exists.
- `docs/design/`: README (index) plus one file per system from
  `_system-template.md`. An existing `docs/DESIGN.md` is **split verbatim**
  into `docs/design/<system>.md` files (move text, don't rewrite it; vision
  and pillars already live in the brief), and `DESIGN.md` becomes a short
  pointer to `docs/design/README.md`. Ask before splitting a design doc the
  human wrote.
- `docs/art/STYLE.md` from `<kit>/templates/docs/art/STYLE.md` if missing; fill
  what DESIGN.md already decides, and suggest running `visual-style` for the rest.
- `docs/art/_template.md` from `<kit>/templates/docs/art/scene-brief.md`.
- `art/src/inspect_model.py` from `<kit>/skills/reference-study/scripts/` if missing,
  and `.gitignore` lines keeping reference downloads local:
  `art/reference/**/*.glb`, `*.gltf`, `*.bin`, `*.zip` under `art/reference/**/models/`.
- `docs/art/PIPELINE.md` from `<kit>/templates/docs/art/PIPELINE.md` if missing
  (the game's exact render/review commands; machines in the kit's SETUP.md).
- `docs/ASSETS.md` from the template (third-party and AI-generated assets, licences).
- `docs/PLAN.md` and `docs/LEARNINGS.md` from the templates, if missing.
- `docs/audio/SOUND.md` from the template (draft; the sound-designer fills it).
- `docs/studio/`: `ROADMAP.md`, `BOARD.md`, `backlog/` (one file per
  department from `_template.md`: design, engineering, systems, art, tech-art,
  audio, qa, pipeline), `work-orders/WO-000-template.md`. The producer fills
  the roadmap and backlogs next (`producer` skill); for an existing game,
  backlog items come from the design's gaps and the code.
- **The game's review site** (`REVIEW-SITE.md`): create `reviews/` with a
  `.gdignore`; the first `send_review.py` run inside the repo fills it and
  creates the live site on the review machine. Commit it with the work.
- `test/run_tests.gd` and `test/perf_probe.gd` from `<kit>/templates/test/`,
  plus `test/unit/` and `test/scenarios/`.
- `.gitattributes`: add `*.sh text eol=lf` and `*.py text eol=lf` so scripts
  keep working across Windows worktrees.
- `.gitignore`: add `screenshots/`, `art/build/`; put a `.gdignore` in
  `screenshots/` and `art/` so Godot doesn't import them.
- Create `art/src/`, `art/renders/` with a `.gitkeep`; add `art/build/` to
  `.gitignore` (build outputs).

## 4. Godot addon

- Copy `<kit>/addons/claude_kit/` to `addons/claude_kit/` (replace on update).
- In `project.godot` add under `[autoload]`:
  `ClaudeKit="*res://addons/claude_kit/claude_kit.gd"`
  and add `"res://addons/claude_kit/plugin.cfg"` to `[editor_plugins] enabled`.
  Edit only those lines; keep everything else byte-for-byte. If the game
  already binds F9, change `NOTE_KEY` in the copied script and say so in CLAUDE.md.
- Check the game doesn't already have an autoload named `ClaudeKit`.

## 5. Agents

Copy `<kit>/templates/AGENTS.md` to `AGENTS.md` (replacing `<Game>` with the
game name) so non-Claude models (Gemini, OpenCode, Codex) have the same
entrypoint into `CLAUDE.md`, `board.py`, and Review Hub.

If the game has `.claude/agents/`, leave its agents alone; the kit's agents
are installed user-wide by the kit's installer. If the game has a
project-specific agent with the same name as a kit agent (e.g.
`code-reviewer`), the project one wins; that's intended.

## 6. Verify

Run the godot-run import check and a headless smoke run. Zero new errors, and
the output should show no ClaudeKit errors. If a desktop session is available,
do a `--capture` run and open the PNG.

## 7. Commit

One commit: "Apply Claude game dev kit <kit commit short hash>". Show the user
the file list and what they should fill in or decide themselves. Then
`python <kit>/tools/board.py --check` should pass, and the producer can start.
