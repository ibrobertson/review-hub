---
name: godot-run
description: Run a Godot 4 project from the command line to verify changes - headless error checks, script parse checks, tests (GUT/gdUnit4), and real-window screenshots via the ClaudeKit --capture args. Use after any code or scene change, before saying something works, and whenever you need to see the game.
---

# Running Godot

A change isn't done until the game has run with it and you've read the output.

## Find Godot

Use `$GODOT` if set. Otherwise look on PATH for `godot`, `godot4`, or on
Windows the winget install:
`%LOCALAPPDATA%\Microsoft\WinGet\Packages\GodotEngine.GodotEngine_*\Godot_v*_win64_console.exe`.
On Windows always use the **`_console.exe`** build; the plain one detaches and
prints nothing. Check the version matches `config/features` in `project.godot`.

Wrap runs in the lanes gate when other sessions may be running:
`python <kit>/tools/lanes.py run --mem 2G --vram 1G --tag godot -- <godot ...>`

Wrap every Godot call in a timeout (`timeout 300 ...` on Linux; on Windows
the Bash tool's own timeout): a fatal error can hang instead of exiting. **The
exit code is 0 even when scripts error**, so always grep the output.

## 0. Use godot_check (one verdict line)

**Godot on another machine** (the usual studio setup: repo on the control
machine, Godot on the engine machine): run the same checks with
`<kit>/tools/remote_godot.sh run [args]` and tests with
`<kit>/tools/remote_godot.sh test res://test/run_tests.gd` from the game
repo. It mirrors the repo to a private copy there and prints the same
verdict line (tests: the runner's `TESTS:` line; it imports first when the
copy has no class cache, and a runner past `GODOT_TEST_TIMEOUT`, default
300 s, is killed: `TESTS: UNVERIFIED`). Windowed checks work there too, launched into the logged-in
desktop session (SETUP.md "Windowed runs"); the output comes back to
`<repo>/screenshots/remote/<mode>-<time>/`:
```
<kit>/tools/remote_godot.sh shot [--scene res://x.tscn] [--after 3]   # -> shot.png, then Read it
<kit>/tools/remote_godot.sh shaders
<kit>/tools/remote_godot.sh movie <res://x.tscn | main> <frames> [--fps 30]   # -> frames/, clip.mp4
```
Only where the human allowed windows on that machine. If nobody is logged
in there, nothing runs: `UNVERIFIED (nobody is logged in ...)`; report it,
don't retry in a loop. Copy-back from the engine machine retries
`GODOT_COPY_TRIES` times (default 3), `GODOT_COPY_DELAY` seconds apart
(default 5), and prints `<MODE>-COPY: OK (N files in <out>)` or
`<MODE>-COPY: FAIL (<scp stderr>)`. If copy-back fails, the local folder
stays with `copy-failed.txt` (error + retry command), the host keeps its
output, and a host `PASS` becomes `GODOT-<MODE>: UNVERIFIED (...)`, exit 2
(never a silent `PASS`). No perf mode yet: perf runs still need the human.

`remote_godot.sh` takes its own `lanes.py` lane on the engine machine for
every mode (SETUP.md "Lanes"): don't wrap it in a lane holder of your own. A
wait prints one `[lanes] waiting for ...` line. Sizes: `GODOT_MEM` /
`GODOT_VRAM` (defaults 3G/2G; shot 3G/3G; movie 4G/3G). Any performance
number (frame times, GPU ms, a perf probe in a shot) is taken with
`GODOT_EXCLUSIVE=1` (or `--exclusive`): it waits for every other lane to end
and holds the whole machine while it runs. `UNVERIFIED (no lane ...)` or
`(killed ... at the lane's time limit)` are verdicts like any other: report
them, don't loop.

```
python <kit>/tools/godot_check.py --project . run            # import + parse every script + smoke run
python <kit>/tools/godot_check.py --project . run --scene res://test/x.tscn --frames 900
python <kit>/tools/godot_check.py --project . shaders        # compile every .gdshader (desktop session)
python <kit>/tools/godot_check.py --project . shot --out <abs>.png --after 3
python <kit>/tools/godot_check.py --project . movie --out <abs>/frames --frames 150 [--fps 30] [--scene res://...]
```
The last line is always `GODOT-RUN|SHADERS|SHOT|MOVIE: PASS`, `FAIL (...)` or
`UNVERIFIED (...)`, exit 0/1/2. **Report that line verbatim; never say
"works" on UNVERIFIED.** UNVERIFIED means nothing was proven (timeout, no
window, harness didn't run). It holds a per-checkout lock, because two Godots
in one project corrupt `.godot/`. `--ignore REGEX` adds project-specific
harmless lines (record them in LEARNINGS.md). The sections below explain
what it does and the manual commands.

Traps it exists for (all exit 0):
- **`--import` prints nothing for a script with a syntax error (4.5+).** An
  import alone proves nothing about scripts; every `.gd` must be loaded.
- A runtime `SCRIPT ERROR` in `_ready`/`_process` still exits 0.
- A test that counts with `hits += 1` inside a lambda: lambdas capture locals
  by value, so the count stays 0 and an "assert hits > 0" style check can
  silently test nothing; use an Array or a member variable.
- `--user-data-dir` doesn't exist in Godot 4 (use `--path`, or the project's
  custom user dir setting).
- A shader with a compile error only reports in a rendering window
  (`shaders`), never headless.
- A screenshot can be written and still be blank: `shot` checks size and
  variance.

## 1. Import / parse check (fast, always)

```
godot --headless --path . --import
```
Re-imports changed assets. **It does not reliably report script syntax errors (4.5+)**; godot_check's parse step loads every script to catch them. Then treat as failures any
line containing `SCRIPT ERROR`, `Parse Error`, `ERROR:`, or `Failed to load`.
For each changed script: `godot --headless --path . --check-only --script res://path.gd`.
Run `--import` once per worktree before anything else (each worktree has its own `.godot/`).

## 2. Headless smoke run

```
godot --headless --path . --quit-after 600
```
Runs the main scene for 600 frames with no window. Catches runtime errors in
`_ready`/`_process`, missing nodes (`Node not found`), bad `@onready` paths and
signal errors. Read the whole output; warnings matter too. To start in a
different scene: `godot --headless --path . res://scenes/test_x.tscn --quit-after 600`.

Headless uses a dummy renderer: no screenshots, and shader compile errors only
show in a real window.

## 3. Tests

- GUT: `godot --headless --path . -s res://addons/gut/gut_cmdln.gd -gdir=res://test -gexit`
- gdUnit4: `godot --headless --path . -s res://addons/gdUnit4/bin/GdUnitCmdTool.gd -a res://test --ignoreHeadlessMode`
  (or the `runtest` script shipped in the addon)

Both runners can report success when **no tests ran**: write a JUnit report
(GUT `-gjunit_xml_file=`, gdUnit4 writes `reports/`) and check the test count is
above zero. gdUnit4 exit 101 means a test leaked nodes. Simulated mouse clicks
don't press Buttons headless; those tests need a window (or `xvfb-run` on Linux
without a desktop).

Write a test for each bug you fix when the logic can be isolated (maths,
state machines, inventory, scoring, flow fields). Feel and visuals are checked
by screenshots and the user instead.

## 4. Screenshots (needs a real window)

With the ClaudeKit addon installed (`apply-kit`):
```
godot --path . -- --capture=<abs path>/shot.png --capture-after=3
godot --path . res://scenes/river_test.tscn -- --capture=<abs>/s.png --capture-after=2 --capture-count=4 --capture-interval=0.5
```
The game runs in a window, saves the PNG(s), and quits. Then **open the PNG**
and look at it. Save screenshots you show the user under `art/renders/` or
`docs/screens/`; scratch ones go in a temp folder.

To capture a specific situation, make a small test scene (or a debug spawn
setting) that sets it up, rather than trying to drive the full game by input.

Visual feedback tips that worked for others: a debug grid overlay (so
positions can be named exactly: "move it to cell D7" instead of "left a bit"),
debug-draw of collision shapes/flow vectors in the capture, and a state dump
printed as JSON alongside each screenshot.

For a video of a sequence, Godot's Movie Maker works:
`godot --path . --write-movie <abs>/out.png --fixed-fps 30 --quit-after 120`
writes numbered PNGs; look at a few. Never add `--headless` to it (it aborts).
On Linux with no desktop session, prefix with `xvfb-run -a`.

Windows note: a window can't open from an SSH session (no desktop).
`remote_godot.sh shot|shaders|movie` gets round it with a scheduled task in
the logged-in session (section 0).

## 5. Reading output

- `Node not found: "X/Y"` → a stale `@onready`/`get_node` path; grep the
  `.tscn` for the real path.
- `Invalid access to property or key` / `on a null instance` → lifecycle order
  (something used before `_ready` of its provider) or a freed node.
- `Cannot call method ... on a previously freed instance` → missing
  `is_instance_valid` or a signal outliving its target.
- `Resource file not found` / UID warnings → moved files; see below.

## Scene and resource files

- Prefer building and changing node trees **in code or through the editor**;
  edit `.tscn` text only for small, obvious changes (a property value, an
  added node at the end). Never hand-write `ExtResource`/`SubResource` ids or
  `uid://` values; reuse existing ones or let Godot generate them.
- Keep `.uid` files next to their scripts and commit them; when moving a
  script, move its `.uid` too.
- After moving or renaming files, run the import check and grep for the old
  path in `.tscn`/`.tres`/`.gd`.
- After editing a `.tscn`, run the headless smoke run with that scene.
