# Setup: install and where things run

Read once per machine. The method is in `WORKFLOW.md`, the organisation in
`STUDIO.md`.

## Requirements

- Claude Code
- Godot 4.x (the kit's engine-specific parts target Godot; the method doesn't)
- Blender 4.x or later, for the asset workflow
- Python 3.10+ (stdlib for most tools; Pillow for design sketches
  `tools/sketch.py` and image checks, numpy for audio checks:
  `python -m pip install pillow numpy`)
- `GODOT` and `BLENDER` environment variables pointing at the executables on
  the engine machine if they aren't on PATH. On Windows use Godot's
  `*_console.exe` build.

Note: blender.org blocks scripted downloads (403 bot check). Download Blender
from an official mirror (e.g. `mirrors.ocf.berkeley.edu/blender/release/`) or
install it by hand.

## Install

This kit ships inside the Review Hub repo (`kit/`) as a **starting place**:
make your own copy, then change it to suit your studio. Upstream updates
never overwrite your copy (`init.sh --diff` shows what changed upstream).

On each machine that runs Claude Code (once, and again after you change your
copy):

```bash
# Linux / macOS: from a clone of the Review Hub repo
bash review-hub/kit/init.sh                 # copies kit/ to ~/claude-gamedev-kit
# or, with only a running hub's URL:
mkdir -p /tmp/kit-download && curl -fsS http://your-hub:8085/kit.tar.gz | tar -xz -C /tmp/kit-download
bash /tmp/kit-download/claude-gamedev-kit/init.sh
bash ~/claude-gamedev-kit/tools/install.sh
```
```powershell
# Windows
powershell -ExecutionPolicy Bypass -File review-hub\kit\init.ps1
powershell -ExecutionPolicy Bypass -File $HOME\claude-gamedev-kit\tools\install.ps1
```

Keep your copy in git if you like (`git init` inside it): it's yours.

The installer links `skills/*` into `~/.claude/skills/` and `agents/*` into
`~/.claude/agents/` (removing links to agents or skills the kit no longer
has), so every Claude Code session on that machine has the studio.

Then, inside a game repo, ask Claude: **"apply the game dev kit"** (the
`apply-kit` skill). It starts with the game brief and builds nothing until the
human approves it, then sets up the docs, the studio folders and the Godot
addon.

## Machine roles

The kit names roles, not machines. One computer can play all three.

| Role | What happens there |
|---|---|
| **Control** | The game repos and the kit live here; all edits, worktrees, commits and pushes happen here. Claude's commands run here (directly, or over SSH when Claude itself runs on another machine). |
| **Engine** | Godot and Blender run here, with the GPU. Blender can also run on the control machine (a second render machine, `RENDER_HOST=local` or `auto`: see "Blender on the control machine too"). Nothing is edited here: it gets copies of the repo and returns renders, logs and verdicts. Has a kit clone (its skills and agents serve Claude sessions run there; the remote scripts send their own `lanes.py`, so every job honours exclusive lanes even if the clone lags). The control machine keeps that clone current: see "The engine machine's kit clone". |
| **Review** | The human looks at things here: `~/Review/<game>/...` galleries, the `review` command, redlines (PNG, clip comments) in `~/Downloads`. |

Hostnames go in **`~/.config/claude-gamedev-kit/hosts.env`** on the control
machine (the tools read it; environment variables override it):

```bash
ENGINE_HOST=engine-pc   # ssh name of the engine machine, or "local"
REVIEW_HOST=review-pc   # ssh name of the review machine, or "local"
# RENDER_HOST=auto      # optional: where remote_blender.sh runs (default ENGINE_HOST)
REVIEW_HUB_URL=http://your-hub:8085   # your Review Hub
# REVIEW_HUB_API_KEY=...              # your agent key from the hub; keep this file private
```

The setup the kit was built on (Mend River): a Linux server as the control
machine (repos in `~/projects/`), a Windows 11 PC with the faster GPU as the
engine machine, and a Linux laptop as the review machine (Claude Code also
runs there and drives the control machine over SSH). The control machine is
also a second Blender machine (Blender in `~/opt/blender/`, an 8 GB GPU
shared with other GPU programs).

### A Windows engine machine over SSH

Its SSH shell is **Windows PowerShell 5.1**, not bash: `&&` and `&` fail and
quoting through two shells breaks. Send anything non-trivial as an encoded
command:
```bash
iconv -t UTF-16LE script.ps1 | base64 -w0 > enc
ssh -o BatchMode=yes "$ENGINE_HOST" "powershell -NoProfile -NonInteractive -EncodedCommand $(cat enc)" \
  2>&1 | grep -v -e '#< CLIXML' -e '^<Objs'
```
`scp` paths there are relative to `C:\Users\<user>` (`host:render/x`) or
absolute with forward slashes. Git's network commands (`pull`, `fetch`,
`push`) don't work inside an SSH login there: see the next section.

### The engine machine's kit clone: `tools/sync_engine_kit.sh`

On a Windows engine machine, `git pull`, `fetch` and `push` **inside an SSH
login hang** (Git for Windows and Win32-OpenSSH lose each other's pipes when
the session has no console; seen with Git for Windows 2.50 and 2.56),
and HTTPS needs the desktop's credential manager. At the machine's own desktop
they work. So the control machine updates the clone instead, with no git
network command on the engine machine:

```bash
<kit>/tools/sync_engine_kit.sh            # update it now
<kit>/tools/sync_engine_kit.sh --check    # only say how far behind it is
```

It fetches `origin` here, packs the commits the clone lacks into a git bundle,
copies that into the clone's `.git` folder with `scp`, and there fetches from
the file into `origin/main` and fast-forwards `main` (both local). It then
reruns the clone's `tools/install.ps1` if `skills/` or `agents/` changed
(`--no-install` skips). The clone's `origin/main` then matches GitHub, so a
later `git pull` at its desktop has nothing to do. Last line
`KIT-SYNC: PASS/FAIL/UNVERIFIED`, exit 0/1/2.

It never discards anything: changed tracked files, local commits or another
branch checked out end in `KIT-SYNC: FAIL (... left alone ...)`, listing what
is there; deal with them at the engine machine's desktop. An untracked file in
the way stops the fast-forward (git's own refusal) and stays.

`remote_godot.sh` and `remote_blender.sh` run it (quietly, without fetching
from GitHub) before every job, so the clone is current whenever a remote tool
runs; it costs about one second when there is nothing to do, prints a
`[kit sync] KIT-SYNC: ...` line only when it changed something or failed, and
never fails the job. `KIT_SYNC=0` turns that off. The clone's folder is
`%USERPROFILE%\claude-gamedev-kit` (`ENGINE_KIT` changes it).

### Blender on the engine machine: `tools/remote_blender.sh`

```bash
<kit>/tools/remote_blender.sh <script.py> <local-out-dir> [script args...]
```
Run inside the game repo. Syncs `art/src`, `art/build`, `art/reference` and
`docs/art` to `%USERPROFILE%\render\<game>\` (incremental; `RENDER_FULL=1`
resends all), runs `blender -b --factory-startup --python-exit-code 1 --python
art/src/<script.py> -- <args> --out out/<run>` through this kit's `lanes.py`
(sent along to `render\<game>\lanes.py`), and
copies the output and full log back. Exit status is Blender's (75: no lane
within `RENDER_LANE_WAIT` seconds, nothing was run). Scripts must accept
`--out <folder>`. Settings: `RENDER_HOST` (where: the engine machine by
default, `local`, or `auto`; next section), `ENGINE_HOST`, `RENDER_GAME`
(default repo folder name, lowercased), `RENDER_SYNC`,
`RENDER_MEM`/`RENDER_VRAM` (default 4G/3G), `RENDER_LANE_WAIT` (default 0:
wait). An `ENGINE_HOST` or `RENDER_HOST` on the command line wins over
hosts.env. The log from a Windows host is UTF-16 (PowerShell 5.1's
`Tee-Object`); read it with `iconv -f UTF-16 -t UTF-8`.

### Blender on the control machine too: `RENDER_HOST=local | auto`

So two artists rendering at once don't queue on one machine, a Linux
control machine with Blender and a GPU can render as well. Same command,
same output folder, same `remote_blender: ...` lines and exit codes:

```bash
RENDER_HOST=local <kit>/tools/remote_blender.sh <script.py> <out> [args]   # here; waits for a lane here
RENDER_HOST=auto  <kit>/tools/remote_blender.sh <script.py> <out> [args]   # the free machine
```

- **local**: copies the synced folders to `~/render/<game>/` (`RENDER_DIR`
  changes `~/render`; the Linux twin of `%USERPROFILE%\render\<game>`), runs
  `$BLENDER` (default `~/opt/blender/blender`, then `blender` on PATH) through
  this kit's `lanes.py` here, with no `DISPLAY` (no window; EEVEE renders
  headless through EGL). Started over ssh, the lane watches that session:
  if it drops, Blender is killed and the lane freed within seconds. No
  Blender here: `remote_blender: UNVERIFIED (no Blender here ...)`, exit 2.
- **auto** asks `lanes.py check` (nothing is reserved) on the engine
  machine, then here, and says which it chose:
  `remote_blender: auto: engine-pc has a free blender lane`, or
  `remote_blender: auto: no lane on engine-pc now (<why>); running here (<this host>)`,
  or, when neither has room, `...; queueing on engine-pc`. An unreachable
  engine machine means here. The engine machine comes first: faster GPU, and
  every approved render so far was made there.
- **A shared GPU** (for example with a local AI model server, which doesn't
  take lanes). Set a **VRAM floor** in the machine's
  `~/.lanes/config.json`: a job asking for VRAM waits (or, under `auto`,
  goes to the engine machine) while the GPU's real free memory is under it.
  Mend River's control machine (8 GB GPU):
  ```json
  {"ram_reserve": "8G", "vram_reserve": "1G", "vram_floor": "6G",
   "slots": {"blender": 1, "godot": 3, "export": 1}, "poll": 3}
  ```
  About 7.2 GB is free when the other program holds nothing and anything it
  loads takes it well under 6 GB, so a render starts only when the GPU is
  otherwise idle; it never stops or unloads anything. `RENDER_VRAM_FLOOR`
  overrides it for one run (a floor above the card's size simulates a busy
  GPU). One blender slot: an 8 GB card fits one render.
- If another service on that machine pauses itself while a GPU-heavy
  program runs, a Blender render will trigger it too; the VRAM floor means
  nothing of its is loaded when a render starts.
- **Same picture on both machines** (WO-064, `style_test.py --variant B
  --water W4 --res 640 --samples 16 --boulder cut`): all six shots the same
  size, mean pixel difference 0.001/255, max 1/255 except 5 border pixels in
  one shot. Both run Blender 5.3.0 (same build hash). With
  `--factory-startup` Cycles has no compute device on either machine
  (`compute_device_type` NONE), so `cycles.device = "GPU"` renders and bakes
  on the CPU on both; a script that wants the GPU must set the preference
  (OPTIX/CUDA are available on both).
- Installing Blender on Linux needs no root: unpack the official
  `blender-<ver>-linux-x64.tar.xz` (from a mirror: blender.org blocks scripted
  downloads) into `~/opt/blender` and check `~/opt/blender/blender --version`
  matches the engine machine.

### Godot on the engine machine: `tools/remote_godot.sh`

```bash
<kit>/tools/remote_godot.sh run                       # import + parse every script + smoke run
<kit>/tools/remote_godot.sh run --scene res://test/x.tscn --frames 600
<kit>/tools/remote_godot.sh test res://test/run_tests.gd   # a headless test runner (imports first if needed; timeout)
<kit>/tools/remote_godot.sh shot [--scene res://x.tscn] [--after 3]   # screenshot (windowed)
<kit>/tools/remote_godot.sh shaders                    # compile every .gdshader (windowed)
<kit>/tools/remote_godot.sh movie res://test/clip_cast.tscn 150 [--fps 30]   # Movie Maker clip (windowed)
```
Mirrors the repo (tracked and untracked-not-ignored files, without `art/`)
to a private copy on the engine machine, deletions included, keeps its
`.godot/` import cache, runs the kit's current `godot_check.py` and ends with
its verdict line (`GODOT-RUN: PASS | FAIL | UNVERIFIED`), exit 0/1/2. Never
uses the human's own clone there.

**Tests** (`test <res://runner.gd>`) run headless through `godot_check.py
test`: it imports first when the copy's class cache is missing or lacks a
`class_name` (so a fresh worktree needs no `run` first), prints the runner's
output (the runner prints its own verdict, e.g. `TESTS: PASS`), and kills a
runner still going after `GODOT_TEST_TIMEOUT` seconds (default 300) with its
process tree: `TESTS: UNVERIFIED (...)`, exit 2. A runner that exits without
any `NAME: PASS|FAIL|UNVERIFIED` line is UNVERIFIED too.

**Lanes.** Every mode runs Godot inside a `lanes.py` lane (tag `godot`) taken
and released on the engine machine itself; the script sends its own
`lanes.py` along with `godot_check.py`. Default reservation (RAM/VRAM): `run`,
`test`, `shaders` 3G/2G; `shot` 3G/3G; `movie` 4G/3G; override with
`GODOT_MEM`/`GODOT_VRAM`. A wait prints one line, e.g. `[lanes] waiting for a
'godot' lane (3.0G RAM, 2.0G VRAM): all 3 'godot' slots busy`, then `[lanes]
granted after 40s`. The lane ends when Godot exits; at its time limit
(`GODOT_LANE_LIMIT`, default twice the test timeout + 60 s for `test`, three
times `run --timeout` + 100 s for `run` (1000 s by default), the window timeout + 10 s for windowed modes; the process tree is
killed, `UNVERIFIED (killed ... at the lane's time limit)`); and within
seconds when the ssh session that asked for it is gone (a dropped connection
or a killed ssh on the control machine: Windows OpenSSH would otherwise leave
the job running for nobody). No lane within `GODOT_LANE_WAIT` seconds
(default 1800): `UNVERIFIED (no lane ...; nothing was run)`, exit 2. Lanes
also record their limit, so one held by a reused process id expires on its
own. Don't wrap `remote_godot.sh` in your own lane holder.

**Exclusive runs** (performance numbers): `GODOT_EXCLUSIVE=1
<kit>/tools/remote_godot.sh shot ...` (or `--exclusive` among the arguments)
waits until no other lane is held on the engine machine, holds the whole
machine while Godot runs, and makes new lanes queue behind it while it waits.
Every perf-check / bench number is taken this way.

**Windowed runs** (`shot`, `shaders`, `movie`). An SSH session on Windows has
no desktop, so these run as a one-off **scheduled task in the SSH user's
logged-in desktop session** (interactive logon type: no password is stored
or needed). The script checks that user is at the desktop (`query user`
shows the session `Active`); if not (logged out, or a disconnected remote
session) nothing runs and the verdict is `UNVERIFIED (nobody is logged in
...)`, exit 2. Otherwise it registers the task, starts it, waits (limit
`GODOT_WINDOW_TIMEOUT`, default 300 s), kills the whole process tree if it
overruns, always deletes the task, and stops anything still running from
the mirror. The task runs `godot_check` through `pythonw` with a hidden
console: only the game window opens, placed off screen (`--position
-10000,-10000`), and it closes by itself (capture-then-quit, `--quit-after`).
The output comes back to `$GODOT_OUT` (default
`<repo>/screenshots/remote/<mode>-<time>/`: `shot.png`, `frames/`,
`godot_check.log`). `movie <scene|main> <frames>` writes Movie Maker PNGs at
a fixed fps and, where ffmpeg is installed, runs `make_clip.py` into
`clip.mp4` + `clip.sheet.png`. Windowed runs import headless first (a fresh
mirror has no class cache). Only open windows on the engine machine when the
human has allowed it; never on a machine whose screen is in use for
something else. A locked screen may give blank frames (the blank check then
says FAIL); untested.

### Review machine: the `review` command

`tools/send_review.py` builds each game's review site in `~/Review/<game>/`
on the review machine (`REVIEW-SITE.md`). Install
the `review` command there once, as `~/.local/bin/review`:

```bash
#!/usr/bin/env bash
# review: open galleries Claude sent to ~/Review (newest first).
#   review          open the newest gallery
#   review all      open the reviews home: every department, every review (newest game)
#   review art      open a department's area (design, engineering, systems, art,
#                   tech-art, audio, qa, pipeline, release)
#   review roadmap  open the roadmap with the backlog summary
#   review games    open the list of games
#   review board    same as review roadmap (the board page was folded into it)
#   review list     list galleries, newest first, numbered
#   review N        open the Nth newest (from the list)
# Every page has a menu bar: the game (all games), Reviews (by department), Roadmap, Older/Newer, Needs you, + Ticket.
set -euo pipefail
root="${REVIEW_DIR:-$HOME/Review}"
mapfile -t pages < <(find "$root" -mindepth 3 -maxdepth 3 -name index.html -printf "%T@ %p\n" 2>/dev/null | sort -rn | cut -d" " -f2-)
if [ ${#pages[@]} -eq 0 ]; then echo "No reviews in $root yet."; exit 0; fi
case "${1:-}" in
  list|-l)
    for i in "${!pages[@]}"; do d="${pages[$i]%/index.html}"; printf "%3d  %s\n" $((i+1)) "${d#$root/}"; done ;;
  games|-g)
    echo "Opening index.html"
    xdg-open "$root/index.html" >/dev/null 2>&1 & ;;
  board|-b|roadmap|-r)
    f=roadmap.html
    p="$(dirname "$(dirname "${pages[0]}")")/$f"
    [ -f "$p" ] || { echo "No $f yet (the producer publishes it with send_review.py --board)."; exit 1; }
    echo "Opening ${p#$root/}"
    xdg-open "$p" >/dev/null 2>&1 & ;;
  [a-z]*)
    p="$(dirname "$(dirname "${pages[0]}")")/dept-$1.html"
    [ -f "$p" ] || { echo "No department '$1' (try: review all)."; exit 1; }
    echo "Opening ${p#$root/}"
    xdg-open "$p" >/dev/null 2>&1 & ;;
  all|-a)
    p="$(dirname "$(dirname "${pages[0]}")")/index.html"
    echo "Opening ${p#$root/}"
    xdg-open "$p" >/dev/null 2>&1 & ;;
  ""|[0-9]*)
    n="${1:-1}"
    if [ "$n" -lt 1 ] || [ "$n" -gt ${#pages[@]} ]; then echo "No review #$n (have ${#pages[@]})."; exit 1; fi
    p="${pages[$((n-1))]}"
    echo "Opening ${p#$root/}"
    xdg-open "$p" >/dev/null 2>&1 & ;;
  *) echo "usage: review [all | <department> | roadmap | board | games | list | N]"; exit 1 ;;
esac
```

## Parallel work and memory

Several agents at once (the studio runs 2-3) work in separate git worktrees
on the control machine. Heavy jobs on the engine machine go through
`tools/lanes.py` (memory/VRAM gate with per-tag slots); `remote_blender.sh`
(on either render machine) and `remote_godot.sh` both take a lane there by themselves (and
`godot_check`'s per-project lock keeps one Godot run per mirror at a time).
`python <kit>/tools/lanes.py status` on the engine machine shows who holds
what, with each lane's time limit.

## MCP servers (optional)

Godot doesn't need one: text scenes, builder scripts and headless runs cover
most work. If a live editor or runtime view is wanted:
- Godot: **hi-godot/godot-ai** (MIT, active, Godot 4.7+). Coding-Solo/godot-mcp
  is stalled since April 2026; update past 0.1.1 (CVE-2026-25546) if used.
- Blender: the **official Blender Lab connector** (Blender 5.1+) or
  **ahujasid mcp-for-blender** (GPL-3.0, telemetry on by default). Both use
  port 9876: run only one. Both execute arbitrary Python.
Register per project in `.mcp.json` and check each with a real tool call.
