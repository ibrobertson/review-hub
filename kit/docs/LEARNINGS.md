# Kit learnings

Strange behaviour, traps and fixes found while using the kit, newest last.
**Claude adds to this file in the same session whenever something behaves
unexpectedly** (a hang, a silent failure, a misleading exit code, a tool that
can't do what it claims) and the finding is general, not specific to one game.
Game-specific findings go in that game's `docs/LEARNINGS.md`. Each entry: what
happened, how it was verified, what to do instead, and where the kit now
handles it.

## Godot

- **2026-12-05 · `--import` can hang on a script syntax error (Godot 4.7.2,
  Windows).** With one `.gd` file containing `func broken(:`,
  `godot --headless --path . --import` printed nothing and was still running
  after 7 minutes (killed). Other reports say it exits 0 silently (4.5+).
  Either way an import proves nothing about scripts. → Always run Godot with a
  timeout; check scripts by loading each one. Handled by
  `tools/godot_check.py run` (verified: a syntax error gives
  `GODOT-RUN: FAIL` naming `strain_meter.gd:70`; the clean project gives PASS
  with 41 scripts parsed).
- **2026-12-05 · A `--script` harness that loads every `.gd` hung when it also
  loaded itself.** The first version of godot_check's parse harness walked
  `res://`, loaded its own file with `CACHE_MODE_IGNORE` and timed out (240 s)
  on a clean project. Skipping its own file and calling `quit.call_deferred()`
  instead of `quit()` in `_init` fixed it (both changed together; which one
  mattered is unconfirmed). → Harness scripts must skip themselves.
- **2026-12-05 · `--capture` waits forever under `--headless`.**
  `RenderingServer.frame_post_draw` never fires with the dummy renderer, so a
  capture-and-quit script never quits. → The ClaudeKit addon now exits with an
  error under `--headless`; screenshots need a real window (desktop session).
- **2026-12-05 · Leak noise at exit.** A `--script` that loads a scene and
  doesn't free it prints `ERROR: N RID allocations ... leaked at exit` and
  `resources still in use at exit`. Harmless for checks; godot_check ignores
  these lines (`NOISE_RE`). Free instantiated nodes in harnesses to avoid it.
- **2026-12-05 · Godot windows can't open from an SSH session on Windows**
  (no desktop in that session). Headless checks work over SSH; captures and
  the shader gate need Claude Code running on the machine's desktop.

## Blender

- **2026-12-05 · blender.org blocks scripted downloads** (HTTP 403 bot check;
  `winget install BlenderFoundation.Blender` failed the same way). → Use an
  official mirror, e.g. `https://mirrors.ocf.berkeley.edu/blender/release/`,
  and check the SHA-256 against the mirror's `.sha256` file.
- **2026-12-05 · Godot collision suffixes: `-convcol` keeps the mesh
  visible.** A hull named `crate-convcol` imported as a visible box plus
  collision. → Use `-convcolonly` / `-colonly` for invisible hulls (template
  fixed).
- **2026-12-05 · An EEVEE world volume blacks out the whole render** (Blender
  5.3). A Principled Volume on the World output, even at density 0.004, gave
  completely black frames: EEVEE treats a world volume as infinite, so it
  occludes the sky and all world light. → Put fog in a bounded volume box
  around the scene, and set its absorption colour to white. Verify every
  render with `tools/review_image.py stats` (catches all-black output).
- **2026-12-05 · Moss/grass masks driven by "faces pointing up" also cover the
  riverbed.** Multiply such masks by a height-above-water term.
- **2026-12-05 · EEVEE renders work from an SSH session on Windows** (Blender
  5.3.0 rendered all review views over SSH on the engine machine), unlike Godot windows.
- **2026-12-08 · Double-sided alpha cards shade differently per side in
  EEVEE** (Blender 5.x) when their normal comes from an attribute through the
  Principled Normal input: one side lit, the other black or brown depending on
  the view (Mend River grass clumps; flipping by `Backfacing` fixed one view
  and broke another). → Make each card two one-sided faces (back-face culling
  on) with the same normal. In Godot: one face, `cull_disabled`, set `NORMAL`
  on both sides.
- **2026-12-08 · Fur shells shadowing their own lower layers turn blades into
  dark-ringed dots.** → Shell layers don't cast shadows; let trees and props
  shade them.
- **2026-12-05 · `Material.use_nodes` is deprecated in Blender 5.3** (removed
  in 6.0); export_glb.py still uses it. Update before Blender 6.

## Painting from photos (paint-over textures)

- **2026-12-05 · Painting a fish texture from a real photo works**: a
  4-quadrant Kuwahara filter (numpy, radius 6 at ~2000 px) plus a slight warm
  grade keeps spots, bands and gill plates while reading as paint. Projected
  from the side onto a body lofted from the photo's own outline it gave the
  detail procedural spots couldn't (Mend River style test, 2026-12-05).
- **Cutting pale fins out of white studio photos by brightness fails**: fins
  are nearly white, so they vanish or leave white halos; motion-blurred fins
  leave ghosts. → Hand-mask fins once per species, or paint fins separately.
- **Outline profiles taken from a photo spike at fins**; fit a low-order
  polynomial to the top/bottom edges before building the mesh.
- **The game camera sees fish from above**: a side-projected texture must
  still read along the back; check a top-down render, not just the side.

- **2026-12-05 · `ImageDraw.floodfill` silently does nothing on an image
  made with `Image.fromarray`** (Pillow 12: those images are read-only). Call
  `.copy()` first. Symptom: the whole photo kept, no background removed.
- **2026-12-05 · Textures with transparent areas can render black on solid
  meshes** in EEVEE when the mesh samples just outside the alpha. → Pad
  colours outward from a few pixels *inside* the outline (the paint filter mixes
  background into edge pixels), iterate the padding on the already-padded
  image, and give opaque meshes a separate RGB texture with no alpha.
- **Remove fins from a body texture with a big morphological opening** (about
  1/6 of the image height, done at quarter resolution for speed); smaller
  kernels leave dorsal fins painted along the back.
- **Fish reading as "in water" needs more than a tinted surface:** the water
  surface must not cast shadows (it hid the fish's shadow on the bed), and a
  tinted water *volume* (depth tint) did the most; caustics help. Vibrance
  (boosting muted colours more) makes photo-based fish pop without going garish.

- **2026-12-05 · The `fromarray` read-only trap bit twice** (fin labelling
  loop rebuilt its working image each pass, so only the first fin was found).
  Any image rebuilt from an array inside a loop needs `.copy()` too.
- **Separate fins from a fish body with a disk opening, not a square one**:
  square Min/Max kernels leave blocky fin stubs on the body. A chamfer distance
  transform (`chamfer(mask) >= r`, then `chamfer(~core) <= r`) at quarter
  resolution gives a clean disk opening without scipy. Cut the body at the
  caudal peduncle (narrowest column in the tail third) so the tail is a fin.
- **Fins placed by photo coordinates float off a smoothed body.** Attach each
  fin to the body outline at its x (dorsal/adipose base on the back, anal on
  the belly, tail overlapping the peduncle, paired fins hinged on the flank).
- **AgX "Base Contrast" dulls saturated colour; "Punchy" keeps it** (Blender
  5.3). Use Punchy when colour should pop.
- **Depth colour: blend toward the deep colour, don't multiply** (multiplying
  turned clear water murky green); a 50-55% blend toward a bright turquoise by
  depth read as clear river water.

- **2026-12-05 · A fish that looked see-through was a pattern, not alpha.**
  Transparent fish were reported three times; I kept tweaking fin cut-outs. The real
  cause: caustics and depth tint applied *to the fish's material* gave the fish
  the same ripple pattern as the riverbed, so it read as a window onto the bed.
  → When the user reports transparency, **measure first**: check texture alpha
  (count partial pixels) and render the object alone with
  `film_transparent` and count interior pixels with alpha < 1. Then look for
  patterns shared with the background. Keep environment light patterns off
  hero objects, or make them clearly different.
- **2026-12-05 · A blended plane's back faces don't render in EEVEE**
  (`use_backface_culling = False` wasn't enough). For a water surface seen from
  below, add a separate downward-facing mesh with its own (dithered) material.
  Real water from below: see-through looking up (Snell's window), mirror-like
  at grazing angles; use Layer Weight "Facing" to drive opacity/colour.

- **2026-12-05 · Fin shapes: take them from a real fish, not a photo cut-out.**
  Pale fins vanish against a white studio background, so photo-traced fins
  came out small and ragged. Rendering a CC0 photogrammetry scan (ffish.asia
  has many trout-family scans) as an orthographic side silhouette gave clean,
  full-size outlines. Find each fin as "mask outside a smooth body envelope"
  (polynomial fit of the top/bottom edges that iteratively drops points pushed
  out by fins), not with a morphological opening (broad-based dorsal fins
  survive openings). Map photo colour onto the scan through both envelopes
  (snout, tail base, back, belly), not by bounding box.
- **Reference fish construction (9 models):** body = closed volume to the
  caudal peduncle; fins = flat sheets (stylised) or thin shells thick at the
  root (pro); opaque fins with outline in geometry are the norm for stylised.
- **2026-12-05 · Committing photogrammetry scans to git warns on GitHub**
  (files over 50 MB; over 100 MB is rejected). Keep big reference scans out of
  git (or use LFS) and record their source URL in ASSETS.md instead.
- **2026-12-05 · Rolling an "is it see-through" fix:** a Moore-neighbour trace
  followed by RDP on a closed loop collapses to one point (start == end);
  split the loop at its farthest point and simplify each half.

- **2026-12-05 · Flat sky-coloured patches in an underwater view were EEVEE
  reflection fallback.** A glossy water underside reflected the riverbed;
  where the reflected surface was off-screen, screen-space reflection fell back
  to the world colour (flat yellow-orange). Ruled out first by debug renders
  (underside hidden / forced opaque, fog hidden, terrain hidden). Fix: no true
  specular on the underside (roughness 1, specular 0); fake the mirror with
  colour. General rule: flat, untextured patches that match the sky colour =
  reflection fallback or the world showing through.
- **Anchor paired fins on the body surface**, not on their own outline's edge
  (they float). Root on the body's lower-flank ellipse, buried ~8%, swing out.

## Blender scripting

- **2026-12-05 · `obj.matrix_world` is stale right after setting
  `rotation_euler`/`location`** in a script; call
  `bpy.context.view_layer.update()` before using it (a camera placed from it
  pointed at the old orientation).

## Animation review

- **2026-12-05 · A 5 Hz motion captured at 30 fps looks jagged** (six samples
  per cycle) in curve plots. → Capture fast motion at `--fixed-fps 60`.

## Windows remote work (Claude on Linux driving a Windows box over SSH)

- **2026-12-05 · `git push`/`pull` from an SSH session on Windows hangs or
  fails silently** (Git for Windows + Win32-OpenSSH, no console). → Move
  commits with a bundle: `git bundle create x.bundle main`, copy it over,
  `git fetch x.bundle main` + `git merge --ff-only FETCH_HEAD`; push from the
  other machine.
- **2026-12-05 · A bundle of just `main` has no HEAD, so `git clone x.bundle`
  checks nothing out** ("remote HEAD refers to nonexistent ref"). → Clone with
  `git clone -b main x.bundle`, or bundle `HEAD main`.
- **2026-12-05 · PowerShell over SSH:** send scripts as
  `powershell -NoProfile -EncodedCommand <base64 of UTF-16LE>` to avoid
  quoting problems; set `$ProgressPreference='SilentlyContinue'` to cut CLIXML
  progress noise; `2>&1` on a native command wraps stderr lines in
  `NativeCommandError` records, so redirect through `cmd /c "... > file 2>&1"`
  for clean logs.
- **2026-12-05 · `pkill -f PATTERN` (or `kill $(pgrep -f PATTERN)`) kills
  Claude's own shell** when the pattern appears in the command line, because
  Claude Code runs each command inside `bash -c '<command>'` (exit 144). →
  Look up PIDs in one call, kill by number in the next.
- **2026-12-05 · A local LLM server can hold the whole GPU** (a local model
  server had ~11 GB of a 12 GB card; a benchmark kept reloading it). `lanes.py status`
  shows VRAM free; free it before Blender/Godot GPU work.

- **2026-12-05 · The engine machine's SSH shell is Windows PowerShell 5.1.** `&`, `&&`
  and nested quoting fail ("The ampersand (&) character is not allowed").
  → Send scripts as `-EncodedCommand` (base64 of UTF-16LE) and filter the
  `#< CLIXML` noise; `tools/remote_blender.sh` does both.
- **2026-12-05 · The render script lived only in a scratchpad and was lost**
  when the session ended; the next session had to dig the commands out of
  the old transcript. → Reusable commands go in the repo
  (`tools/remote_blender.sh`, the game's `docs/art/PIPELINE.md`).
  Verified: remote_blender.sh re-rendered the Mend River style test
  (exit 0, 4 PNGs) and returned exit 1 on a missing texture.

## Reviewing with the user

- **2026-12-05 · The user reviews on a different machine** (the review
  machine) than Claude runs on (control) or where Godot/Blender run
  (engine). → `tools/send_review.py` copies files to the review machine as a
  gallery page (or uploads them to Review Hub).
- **2026-12-05 · Claude in Chrome can't open `file://` URLs** ("Can't interact
  with browser-internal or unparseable URLs"), so Claude can't open the local
  gallery for the user. → Give the path; the user opens it
  (`xdg-open ~/Review/...`).

## Research tooling

- **2026-12-05 · reddit.com blocks fetching;** `tools/reddit_dump.py` (Arctic
  Shift archive) works, but broad full-text searches over big subreddits time
  out and parallel researchers share one rate limit. → Narrow with
  `--after/--before`, run one query at a time, prefer `thread` and `latest`.
- **2026-12-09 · Wikimedia Commons API quirks** (Mend River WO-024 / WO-027):
  generic `User-Agent` strings get blocked or rate-limited (HTTP 429),
  `generator=search` returns `pages` in arbitrary page-ID order unless sorted
  by `page["index"]`, `extmetadata.Artist` often embeds a duplicate
  `<span style="display: none;">` copy of the author name, and `thumbwidth` can
  exceed the original width when Commons serves `thumbnail_unscaled`. →
  `tools/ref_search.py commons` sends a descriptive Wikimedia-compliant
  `User-Agent`, retries HTTP 429/503 with `Retry-After` / exponential back-off,
  sorts by `index`, strips hidden HTML spans via `HTMLParser`, validates JPEG/PNG/WebP
  magic bytes, and writes `LINKS.md` rows + `commons_meta.json`.

## Running the studio

- **2026-12-06 · Claude Code subagents can't start subagents.** A "manager
  agent" dispatching department agents doesn't work as a subagent. → The
  producer is the main session (`producer` skill); department agents report
  back to it (STUDIO.md).
- **2026-12-06 · Windows gives SSH sessions no desktop,** so Godot windowed
  runs (`godot_check shot`, `shaders`, the perf probe) through
  `remote_godot.sh` come back UNVERIFIED, while headless checks and Blender
  renders (GPU, no window) work. → Report UNVERIFIED as such; ask the human
  to run windowed checks there until the kit can launch into the logged-in
  session. (Solved the same day: scheduled task, below.)
- **2026-12-06 · Windowed Godot runs on the engine machine work as a
  one-off scheduled task** with an interactive logon for the SSH user
  (`New-ScheduledTaskPrincipal -LogonType Interactive`, no password): it runs
  in their desktop session if they are logged in, and not at all otherwise.
  `remote_godot.sh shot|shaders|movie` does this. Launch through `pythonw`
  plus `CREATE_NO_WINDOW` so no console window flashes up; only the game
  window opens.
- **2026-12-06 · A windowed run on a fresh mirror fails with `Identifier
  "X" not declared`** for every `class_name` (no global class cache yet). →
  `--headless --import` first; godot_check's windowed commands now do.
- **2026-12-06 · The engine machine's SSH shell is PowerShell, so `ssh host
  "powershell -EncodedCommand ..."` turns any non-zero exit into 1**: an
  UNVERIFIED (2) looked like FAIL (1). → Append `; exit $LASTEXITCODE` to
  the remote command (`remote_godot.sh` does; `test` mode too since WO-025).
- **2026-12-06 · Moving Godot scripts:** `git mv` each `.gd` with its
  `.gd.uid` and rewrite `res://scripts/...` paths (Mend River: only
  `main.tscn` referenced them); a Godot check before and after proves it
  (41 scripts, PASS both times).

## Headless MultiMesh keeps no instance data (Godot 4.7, from Mend River WO-014)
Run headless, a MultiMesh keeps its `instance_count` but
`get_instance_transform()` returns identity for every instance. A headless
test can't check instanced visuals (grass, rocks, debug arrows) through the
MultiMesh: put the per-instance maths in a function and test that.
- **2026-12-06 · `remote_godot.sh test` on a fresh mirror failed with
  class_name parse errors, and a runner that never called `quit()` hung the
  caller** (WO-009, WO-018). → `test` now goes through `godot_check.py test`:
  it imports when `.godot/global_script_class_cache.cfg` is missing or lacks
  a `class_name` declared in the project, and kills the runner's process tree
  after `--timeout` (`TESTS: UNVERIFIED`, exit 2). Also: in the runner,
  `t.call(name)` on a test that awaits returns a `GDScriptFunctionState`;
  `await` it. A runtime error after an `await` still ends the coroutine (the
  await returns null; the runner does not hang). Verified on the engine machine (WO-025).
- **2026-12-06 · `remote_godot.sh` windowed copy-back hid `scp` failures and
  printed `GODOT-MOVIE: PASS` after deleting the local folder** (Mend River
  WO-007). Line ~267 ran `scp -q -r ... 2>/dev/null` and `rmdir`ed the local
  folder on failure while still echoing the host's `GODOT-MOVIE: PASS`. →
  `tools/remote_godot.sh` now retries copy-back `GODOT_COPY_TRIES` times
  (default 3, `GODOT_COPY_DELAY` s apart, default 5), keeps `scp` stderr,
  leaves the local folder with `copy-failed.txt` (error + manual retry
  command) and keeps the host folder intact, prints `<MODE>-COPY: FAIL
  (<stderr>)`, and turns a host `PASS` into `GODOT-<MODE>: UNVERIFIED`
  (exit 2). Verified in WO-033 with `GODOT_COPY_SRC=out/does-not-exist-wo033`
  (3 retries, `MOVIE-COPY: FAIL`, `GODOT-MOVIE: UNVERIFIED`, exit 2, local
  `copy-failed.txt` + host frames preserved) and a normal `movie` run
  (`MOVIE-COPY: OK`, `GODOT-MOVIE: PASS`, exit 0).
- **2026-12-06 · `known_bug_*` tests that return early on setup hide their
  own bug measurement, and bare "event happened" checks pass on the wrong
  reason** (Mend River WO-007). A `known_bug_*` that returned before
  measuring looked like the same recorded bug; a regression test asserting
  only that `shoot_end` occurred missed that it closed by `loop_slowed`
  instead of `fly_on_surface`. → `templates/test/run_tests.gd` now requires
  every `known_bug_*` to call `set_meta("measured", true)` after setup checks
  and before deciding/returning; returning without it prints
  `KNOWN-BUG-INCOMPLETE` and fails the run (even if it returned `""`), and
  every measured known bug prints its failure message. Scripted rigs should
  provide `event_where(name, key, value)` to assert event reasons. Verified
  in WO-033 on the engine machine with a deliberately incomplete `known_bug_*` probe
  (`KNOWN-BUG-INCOMPLETE`, `TESTS: FAIL`, exit 1) and the Mend River suite
  (`TESTS: PASS`).

## 2026-12-07: Pow Wows never cleared on Review Hub
Work orders store `Review | reviews/<folder>/ |`, but Review Hub ids are the bare folder name, so `board.py`'s `resolved_reviews` never matched and a discussed Pow Wow stayed on the site (and board-made decisions duplicated). Also the hub only resolved `pending` decisions on board publish, never `pow_wow`. Fixed: `board.py` sends bare ids; Review Hub v1.0.3 normalises ids and resolves collected Pow Wows the board no longer lists. Verify after a Pow Wow with `curl -s <hub>/api/projects/<slug>/overview` (pow_wow lists empty).

## 2026-12-07: work-order header conflicts on every merge
The producer set Status/Review on main's copy of a work order while the agent edited the same file on its branch (reports, Progress), so WO-005, WO-034, WO-037 and WO-040 each conflicted on the header at merge. Resolution each time: take the branch's file and re-apply the producer's rows. Rule added to the producer skill: while an order has a worktree, edit its work-order file on the branch.

## 2026-12-07: Godot 4.7.2 can't read the JPEG textures Blender embeds in .glb
Mend River WO-037: a boulder .glb exported with JPEG textures made `GODOT-RUN: FAIL (48 problems)`; the same export with PNG textures is the fix. Export game assets from Blender with `export_image_format='AUTO'`/PNG, never JPEG.

## 2026-12-10: dead engine machine hung remote jobs
When the engine machine's sshd stopped answering (TCP up, no banner), remote_godot.sh and lanes.py status calls hung for 25+ minutes past their own limits, holding lanes. Fixed: both remote scripts use ConnectTimeout/ServerAlive options and probe the host first, ending `GODOT-<MODE>: UNVERIFIED (engine machine ... unreachable over ssh)`, exit 2, in ~15 s.

## 2026-12-10: remote_godot.sh takes its own lane (WO-055)
Five agents wrapped remote_godot.sh in home-made lane holders (a lanes.py job on the engine machine waiting for a flag file the agent deletes afterwards); when ssh hung, the flag was never removed and a lane blocked others for ~30 minutes, and perf numbers were taken with other jobs running. Now remote_godot.sh runs Godot inside `lanes.py run --limit ... --watch-ssh` on the engine machine (windowed modes: inside the desktop task, watching the ssh session's sshd pid), and `GODOT_EXCLUSIVE=1` holds the whole machine for perf runs. Traps found on the way:
- **Windows OpenSSH does not stop the remote command when the client dies**: killing the local ssh left lanes.py and its child running (the session's sshd-session.exe exits, its powershell children don't). Hence `--watch-ssh`.
- **From a desktop-session task, `OpenProcess` on an exited SYSTEM-owned sshd-session says "access denied"**, like a live one, so a liveness check through OpenProcess never saw the session end. The watch uses the process list (Toolhelp snapshot) instead.
- **lanes.py's lock file could stay behind on Windows** when a waiter was reading it at the moment the holder deleted it (`PermissionError`, swallowed), stalling every other lane until the 30 s lock break. The unlink and the state file replace now retry briefly.
- **remote_godot's output reached the caller in bursts**: the `grep -v` that strips PowerShell CLIXML noise was block-buffered into a pipe; now `--line-buffered`, so a `[lanes] waiting` line shows when it happens.
- **`ENGINE_HOST=x remote_godot.sh` was ignored**: hosts.env was sourced after it and overwrote it. An ENGINE_HOST given on the command line now wins (remote_blender.sh still has the old order; it takes RENDER_HOST).

## `remote_godot.sh test` skipped the import for newly added models (2026-12-10, Mend River)

After merging main (which had added a `.glb`) into a worktree whose engine-machine mirror was
already imported, `test` saw an up-to-date class cache and ran without importing: 26 tests
failed with "Cannot open file res://.godot/imported/<model>.glb-....scn", which looks like
broken code. `godot_check.py` now also imports when any `.import` file's imported copy is
missing (`missing_import`). If tests fail with that message, the tool has missed a case:
run `remote_godot.sh run` (it always imports) and fix the check.

## 2026-12-12: review clips opened on the wrong shot
A redline on the trout clip: frame 0 was the wide river view from before the capture camera jumped to the fish (one or two frames). The review site uses frame 0 as the thumbnail and the paused picture, so every clip like this looks wrong at first sight. `make_clip.py` now drops a hard cut in the first 3 s (ffmpeg scene score > 0.3), unless `--no-trim` is given, and reports it in the verdict. The video-capture skill says to check frame 0 and start recording after the camera settles.

## 2026-12-12: ssh in a tool swallowed the rest of a piped script (WO-030)
`bug_notes.py` first ran `ssh`/`scp` with the caller's stdin, so inside `ssh control-pc 'bash -s' <<EOF ... EOF` its first remote call read the rest of the script, and every later line silently never ran (no error). Tools that call ssh pass `stdin=subprocess.DEVNULL` (Python) or `ssh -n` / `< /dev/null` (shell); a hand-written `ssh engine-pc "powershell ..."` inside a piped script needs `-n` too. For bug notes, use `tools/bug_notes.py` instead of scp/PowerShell recipes.

## 2026-12-12: the engine machine's kit clone was 100 commits behind (WO-023)
The engine machine's kit clone sat at a 2026-12-05 commit while every agent used the current kit from the control machine, so its skills and agents (used by Claude sessions there) were a week stale: `git pull` hangs inside an SSH login on Windows (Git for Windows <-> Win32-OpenSSH pipes without a console; HTTPS needs the desktop credential manager), so nobody pulled. Don't try `git pull/fetch/push` over SSH there: each hung attempt leaves git/sh/ssh processes only an administrator can kill. `tools/sync_engine_kit.sh` updates the clone from the control machine with a git bundle (local fetch there, no network), and the remote scripts run it before each job. A git bundle is the general way to move commits to a machine whose git can't reach the remote.

## 2026-12-12: Blender on the control machine as well as the engine machine (WO-064)
- **Same Blender, same picture.** Blender 5.3.0 on Linux (EEVEE headless
  through EGL) and on Windows rendered Mend River's
  `style_test.py` shots to within 1/255 (5 border pixels in one shot apart).
  No script needed a path change: they use repo-relative paths and
  `pathlib`; only printed paths differ (`C:\Users\...` vs `/home/...`).
- **`--factory-startup` leaves Cycles on the CPU everywhere**: the
  preference `compute_device_type` is NONE, so a script's
  `scene.cycles.device = "GPU"` silently renders and bakes on the CPU (on
  Windows too). Set the preference in the script if the GPU is wanted.
- **Other GPU services may react to Blender**: a service that pauses
  itself while a "game" uses the GPU can count a render as one. Harmless
  with the lanes VRAM floor; don't edit such machine services from a game
  work order.
- **The PowerShell SSH shell turned remote_blender's exit codes into 1**
  (the 2026-12-06 trap above; only remote_godot.sh had the fix): lanes' 75
  "no lane in time" came back as 1. remote_blender.sh now appends
  `; exit $LASTEXITCODE` too.
- **Logs from Windows are UTF-16** (`Tee-Object` in PowerShell 5.1), so
  `grep` calls them binary; `iconv -f UTF-16 -t UTF-8` first. Local logs are
  plain UTF-8.
- **A hang-up killed lanes.py on Linux but not its job**: SIGHUP/SIGTERM
  ended lanes.py without its cleanup, and the job (started in its own
  session) ran on with nobody waiting for it. lanes.py now treats them like
  Ctrl-C (kill the job's tree, free the lane); local `remote_blender.sh` runs
  started over ssh also pass `--watch-ssh`.
