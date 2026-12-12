#!/usr/bin/env bash
# remote_godot.sh: verify the game with Godot on the engine machine (a
# Windows PC with Godot, reached over SSH) from the machine where Claude runs.
# The engine-side twin of remote_blender.sh. See SETUP.md.
#
#   <kit>/tools/remote_godot.sh [godot_check args...]      (default: run)
#   <kit>/tools/remote_godot.sh run
#   <kit>/tools/remote_godot.sh run --scene res://test/flow_test.tscn --frames 600
#   <kit>/tools/remote_godot.sh test res://test/run_tests.gd   (headless SceneTree script; prints its output)
#   GODOT_TEST_TIMEOUT=600 <kit>/tools/remote_godot.sh test res://test/run_tests.gd
#   <kit>/tools/remote_godot.sh shot [--scene res://x.tscn] [--after 3]       (windowed)
#   <kit>/tools/remote_godot.sh shaders                                        (windowed)
#   <kit>/tools/remote_godot.sh movie <res://x.tscn | main> <frames> [--fps 30]
#   GODOT_EXCLUSIVE=1 <kit>/tools/remote_godot.sh shot --scene res://test/probe.tscn   (perf: machine to itself)
#
# Run it from inside the game repo. Steps:
#   1. mirror the repo's files (tracked + untracked-not-ignored, minus art/
#      and other non-Godot folders) to %USERPROFILE%\render\<game>\project on
#      the host: everything except .godot/ (the import cache) is replaced, so
#      moved or deleted files really disappear there;
#   2. copy this kit's godot_check.py next to it (the host's kit clone may be
#      stale) and run it; the last line is its verdict, e.g.
#      GODOT-RUN: PASS | FAIL (...) | UNVERIFIED (...). Exit 0/1/2 as godot_check.
#   `test <script>` runs `godot_check.py test <script>`: it imports first when
#   the mirror's class cache is missing or lacks a class_name (a fresh worktree),
#   then `godot --headless --script <script>` and prints everything (the runner
#   prints its own verdict, e.g. TESTS: PASS|FAIL). A runner still going after
#   GODOT_TEST_TIMEOUT seconds (default 300) is killed with its process tree:
#   TESTS: UNVERIFIED (...), exit 2. The runner's exit code is passed on.
#
# Lanes: every mode runs Godot inside a lanes.py lane on the engine machine
# (tag godot; this kit's lanes.py is copied there with godot_check.py, so a
# stale kit clone on the host doesn't matter). Default reservation per mode
# (RAM/VRAM): run, test, shaders 3G/2G; shot 3G/3G; movie 4G/3G; override with
# GODOT_MEM / GODOT_VRAM. While it waits it prints one line, e.g.
#   [lanes] waiting for a 'godot' lane (3.0G RAM, 2.0G VRAM): all 3 'godot' slots busy
# The lane is taken and released on the engine machine itself: it ends when
# Godot exits, at the lane's time limit (GODOT_LANE_LIMIT; default: twice the
# test timeout + 60 s for test, 3x godot_check's --timeout + 100 s for run
# (1000 s by default), the window timeout + 10 s for
# windowed modes; the Godot process tree is killed), and when the ssh session
# that asked for it is gone (a dropped connection or a killed ssh here: the
# job is killed and the lane freed within seconds; Windows OpenSSH would
# otherwise leave it running for nobody). A lane that can't be had within
# GODOT_LANE_WAIT seconds (default 1800) ends GODOT-<MODE>: UNVERIFIED (no
# lane ...; nothing was run), exit 2.
# Exclusive (perf measurements): GODOT_EXCLUSIVE=1 or --exclusive anywhere in
# the arguments waits until no other lane is held on the engine machine, then
# holds the whole machine while Godot runs; new lanes queue behind it while it
# waits. Use it for every perf-check / bench number.
#
# Windowed modes (shot, shaders, movie) need a desktop, which SSH doesn't have.
# They run godot_check as a one-off scheduled task in the host user's logged-in
# desktop session (interactive logon: no password stored), wait for it with a
# timeout, kill the whole process tree if it overruns, always delete the task,
# then copy the output back to $GODOT_OUT (default
# <repo>/screenshots/remote/<mode>-<time>/). Every window closes by itself
# (capture-then-quit, --quit-after). If that user isn't at the desktop (not
# logged in, or disconnected), nothing runs: GODOT-<MODE>: UNVERIFIED, exit 2.
# movie: frames come back in <out>/frames/; if ffmpeg is here, make_clip.py
# turns them into <out>/clip.mp4 and clip.sheet.png.
# The copy-back is tried GODOT_COPY_TRIES times (default 3), GODOT_COPY_DELAY
# seconds apart (default 5), and ends with one line: <MODE>-COPY: OK (N files
# in <out>) or <MODE>-COPY: FAIL (<scp's error>). On a failure the local
# folder stays, with copy-failed.txt (the error and the command to retry by
# hand), the host keeps its copy, and the last line is never a plain PASS:
# a run that passed there says GODOT-<MODE>: UNVERIFIED (... copy-back
# failed ...), exit 2. (WO-007 lost a clip's frames to a silent scp failure.)
#
# Environment: ENGINE_HOST (default engine-pc; also read from
# ~/.config/claude-gamedev-kit/hosts.env; a value set in the environment wins), RENDER_GAME (folder under
# %USERPROFILE%\render, default repo dir name lowercased), GODOT_SYNC_EXCLUDE
# (space-separated top-level paths not sent; default "art reviews images/reference
# screenshots"), GODOT_OUT (local folder for windowed output), GODOT_WINDOW_TIMEOUT
# (seconds a desktop run may take, default 300), GODOT_TEST_TIMEOUT (seconds a
# test runner may take, default 300), GODOT_SESSION_USER (testing:
# require this user's desktop instead of the SSH user's, to try the "nobody
# logged in" path), GODOT_COPY_TRIES / GODOT_COPY_DELAY (copy-back retries),
# GODOT_COPY_SRC (testing: copy back from this folder under render/<game>/
# instead of out/<run>, to try the copy-failure path), GODOT_MEM / GODOT_VRAM /
# GODOT_LANE_LIMIT / GODOT_LANE_WAIT / GODOT_EXCLUSIVE (lanes, above). Godot on the host is $env:GODOT
# (user env var).
# Never use the user's own clone on the host; this works on a private mirror.
set -euo pipefail

hosts="${XDG_CONFIG_HOME:-$HOME/.config}/claude-gamedev-kit/hosts.env"
env_host=${ENGINE_HOST:-}         # an ENGINE_HOST given on the command line beats hosts.env
[ -f "$hosts" ] && . "$hosts"   # ENGINE_HOST / REVIEW_HOST (SETUP.md)
host=${env_host:-${ENGINE_HOST:-engine-pc}}
repo=$(git rev-parse --show-toplevel)
game=${RENDER_GAME:-$(basename "$repo" | tr '[:upper:]' '[:lower:]')}
kit=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo"
exclusive=${GODOT_EXCLUSIVE:-0}
args=()
for a in "$@"; do
  if [ "$a" = --exclusive ]; then exclusive=1; else args+=("$a"); fi
done
set -- "${args[@]}"
mode=${1:-run}
case "$mode" in shot|shaders|movie) windowed=1 ;; *) windowed=0 ;; esac
case "$mode" in
  shot)  lane_mem=3G; lane_vram=3G ;;
  movie) lane_mem=4G; lane_vram=3G ;;
  *)     lane_mem=3G; lane_vram=2G ;;
esac
lane_mem=${GODOT_MEM:-$lane_mem}; lane_vram=${GODOT_VRAM:-$lane_vram}
lane_wait=${GODOT_LANE_WAIT:-1800}
lane_label="$game $mode"
for a in "$@"; do case "$a" in res://*) lane_label+=" ${a##*/}"; break ;; esac; done
case "$exclusive" in 1|yes|true) exclusive=1 ;; *) exclusive=0 ;; esac
verdict_prefix() { if [ "$mode" = test ]; then echo "TESTS"; else echo "GODOT-$(echo "$mode" | tr a-z A-Z)"; fi; }

SSHO=(-o BatchMode=yes -o ControlMaster=no -o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=4)  # never hang on a dead engine machine (LEARNINGS 2026-12-10)
if ! timeout 25 ssh "${SSHO[@]}" "$host" exit >/dev/null 2>&1; then
  echo "GODOT-$(echo "$mode" | tr a-z A-Z): UNVERIFIED (engine machine $host unreachable over ssh)"
  exit 2
fi

# Keep the engine machine's kit clone current (SETUP.md "The engine machine's
# kit clone"). Best effort: quiet when it is already current, never fails this job.
if [ "${KIT_SYNC:-1}" != 0 ]; then
  { KIT_SYNC_FETCH=0 ENGINE_HOST="$host" timeout 150 "$kit/tools/sync_engine_kit.sh" --quiet 2>&1 \
      | grep -v 'already at origin/main' | sed 's/^/[kit sync] /'; } || true
fi
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
# The host's SSH shell is PowerShell too: it turns any non-zero exit of the
# inner powershell into 1, so pass the real code on (0/1/2 verdict codes).
keep_rc='; exit $LASTEXITCODE'
ps() {
  local enc rc
  enc=$(iconv -t UTF-16LE | base64 -w0)
  set +e
  ssh "${SSHO[@]}" "$host" "powershell -NoProfile -NonInteractive -EncodedCommand $enc$keep_rc" 2>&1 \
    | grep --line-buffered -v -e '#< CLIXML' -e '^<Objs'
  rc=${PIPESTATUS[0]}; set -e
  return "$rc"
}
psq() { printf "'%s'" "${1//\'/\'\'}"; }   # PowerShell single-quoted literal

if [ "$mode" = movie ] && { [ $# -lt 3 ] || ! [[ $3 =~ ^[0-9]+$ ]]; }; then
  echo "usage: remote_godot.sh movie <res://scene.tscn | main> <frames> [--fps 30]" >&2
  exit 2
fi

excl=${GODOT_SYNC_EXCLUDE:-art reviews images/reference screenshots}
git ls-files -co --exclude-standard -z | tr '\0' '\n' > "$tmp/all"
cp "$tmp/all" "$tmp/list"
for e in $excl; do grep -v -e "^$e/" "$tmp/list" > "$tmp/l2" || true; mv "$tmp/l2" "$tmp/list"; done
grep -v -e '/__pycache__/' "$tmp/list" | while IFS= read -r f; do [ -f "$f" ] && echo "$f"; done > "$tmp/files"
tar czf "$tmp/project.tgz" -T "$tmp/files"
cp "$kit/tools/godot_check.py" "$kit/tools/lanes.py" "$tmp/"
echo "remote_godot: mirroring $(wc -l < "$tmp/files") files to $host:render/$game/project"
ps >/dev/null <<PSEOF
New-Item -ItemType Directory -Force "\$env:USERPROFILE\\render\\$game\\project" | Out-Null
PSEOF
scp "${SSHO[@]}" -q "$tmp/project.tgz" "$tmp/godot_check.py" "$tmp/lanes.py" "$host:render/$game/"

prelude="\$ErrorActionPreference = 'Continue'
Set-Location \"\$env:USERPROFILE\\render\\$game\"
Get-ChildItem project -Force | Where-Object { \$_.Name -ne '.godot' } | Remove-Item -Recurse -Force
tar -xzf project.tgz -C project; Remove-Item project.tgz
\$godot = \$env:GODOT
if (-not \$godot) { \$godot = [Environment]::GetEnvironmentVariable('GODOT', 'User') }
\$env:GODOT = \$godot"

# lanes.py run arguments (PowerShell literals); the command follows "--".
lane_args() {  # $1 = time limit (s), $2 = what to watch (--watch-ssh or --watch-pid <ps expr>)
  local out="'run', '--tag', 'godot', '--mem', $(psq "$lane_mem"), '--vram', $(psq "$lane_vram")"
  out+=", '--label', $(psq "$lane_label"), '--limit', '$1', '--timeout', '$lane_wait', '--once'"
  [ "$exclusive" = 1 ] && out+=", '--exclusive'"
  echo "$out, $2"
}
lane_verdict() {  # lanes' own exit codes -> a verdict line (other codes are Godot's)
  local vp; vp=$(verdict_prefix)
  case "$1" in
    75)  echo "$vp: UNVERIFIED (no lane on $host within ${lane_wait}s; see the [lanes] line above; nothing was run)"; return 2 ;;
    124) echo "$vp: UNVERIFIED (killed on $host at the lane's ${2}s time limit; see the [lanes] line above)"; return 2 ;;
    129) echo "$vp: UNVERIFIED (the ssh session ended; the job on $host was stopped)"; return 2 ;;
    255) echo "$vp: UNVERIFIED (the ssh connection to $host dropped; the job there stops and frees its lane by itself)"; return 2 ;;
  esac
  return "$1"
}

if [ "$windowed" = 0 ]; then
  if [ "$mode" = test ]; then
    script=${2:?usage: remote_godot.sh test res://path/to/runner.gd}
    t=${GODOT_TEST_TIMEOUT:-300}
    limit=${GODOT_LANE_LIMIT:-$((2 * t + 60))}
    gcargs="'--project', 'project', '--timeout', '$t', 'test', $(psq "$script")"
  else
    # godot_check run is up to 3 Godot calls (import, parse, smoke run), each
    # --timeout seconds (default 300). `run --timeout N` is accepted here and
    # passed where godot_check wants it (before the subcommand).
    t=300; rest=(); take=0
    for a in "$@"; do
      if [ "$take" = 1 ]; then t=$a; take=0; continue; fi
      case "$a" in --timeout) take=1 ;; --timeout=*) t=${a#--timeout=} ;; *) rest+=("$a") ;; esac
    done
    if ! [[ $t =~ ^[0-9]+$ ]]; then echo "$(verdict_prefix): UNVERIFIED (--timeout needs a number of seconds, got '$t')"; exit 2; fi
    limit=${GODOT_LANE_LIMIT:-$((3 * t + 100))}
    gcargs="'--project', 'project', '--timeout', '$t'"
    for a in "${rest[@]}"; do gcargs+=", $(psq "$a")"; done
    [ ${#rest[@]} = 0 ] && gcargs+=", 'run'"
  fi
  status=0
  ps <<PSEOF || status=$?
$prelude
\$lanesArgs = @($(lane_args "$limit" "'--watch-ssh'"))
\$gcArgs = @($gcargs)
\$cmd = @('--', 'python', 'godot_check.py') + \$gcArgs
& python lanes.py @lanesArgs @cmd *>&1 | ForEach-Object { "\$_" }
exit \$LASTEXITCODE
PSEOF
  lane_verdict "$status" "$limit" || status=$?
  exit "$status"
fi

# ---------------------------------------------------------------- windowed modes
kind=$(echo "$mode" | tr '[:lower:]' '[:upper:]')
run_id="$mode-$(date +%Y%m%d-%H%M%S)"
win_timeout=${GODOT_WINDOW_TIMEOUT:-300}
lane_limit=${GODOT_LANE_LIMIT:-$((win_timeout + 10))}
outer=$((lane_wait + lane_limit + 30))   # session_run's own backstop: lane wait + run
shift
gc=(--project @PROJECT@ --timeout "$((win_timeout - 20))" "$mode")
fps=30
case "$mode" in
  shot)    gc+=("$@" --out "out/$run_id/shot.png") ;;
  shaders) gc+=("$@") ;;
  movie)
    scene=$1; frames=$2; shift 2
    gc+=(--out "out/$run_id/frames" --frames "$frames" "$@")
    [ "$scene" != main ] && gc+=(--scene "$scene")
    prev=""; for a in "$@"; do [ "$prev" = --fps ] && fps=$a; prev=$a; done ;;
esac
gcargs=""; for a in "${gc[@]}"; do gcargs+="${gcargs:+, }$(psq "$a")"; done

# Launcher the task runs with pythonw (so no console window): runs godot_check
# with a hidden console (Godot's game window still opens), logs everything,
# kills the whole process tree on timeout, then writes the exit code.
cat > "$tmp/session_run.py" <<'PYEOF'
import os, subprocess, sys
log, done, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])
cmd = sys.argv[sys.argv.index("--") + 1:]
NOWIN = 0x08000000  # CREATE_NO_WINDOW
env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
rc = 2
with open(log, "w", encoding="utf-8", errors="replace") as f:
    try:
        p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, env=env, creationflags=NOWIN)
        try:
            rc = p.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True,
                           creationflags=NOWIN)
            f.write(f"[session_run] killed the process tree after {limit}s\n")
            rc = 124
    except Exception as e:  # report anything; never hang
        f.write(f"[session_run] launcher error: {e!r}\n")
with open(done + ".tmp", "w") as d:
    d.write(str(rc))
os.replace(done + ".tmp", done)
PYEOF
scp "${SSHO[@]}" -q "$tmp/session_run.py" "$host:render/$game/"

# Values first (expanded here), then the fixed script (quoted heredoc: no escaping).
cat > "$tmp/session.ps1" <<PSEOF
$prelude
\$kind = $(psq "$kind")
\$mode = $(psq "$mode")
\$runId = $(psq "$run_id")
\$limit = $win_timeout
\$outer = $outer
\$laneWait = $lane_wait
\$gcargs = @($gcargs)
\$lanesArgs = @($(lane_args "$lane_limit" "'--watch-pid', '@SSHPID@'"))
\$task = $(psq "claudekit-godot-$game-$run_id")
\$sessionUser = $(psq "${GODOT_SESSION_USER:-}")
PSEOF
cat >> "$tmp/session.ps1" <<'PSEOF'
function Unverified($why) { "GODOT-${kind}: UNVERIFIED ($why)"; exit 2 }

# 1. Is this user at the desktop? An interactive task only runs in their session.
$me = $env:USERNAME
if ($sessionUser) { $me = $sessionUser }   # testing only: check for another user's session
$rows = @(query user 2>$null | Select-Object -Skip 1)
if ($rows.Count -gt 0) {
  $mine = @($rows | Where-Object { $_ -match "^\s*>?$([regex]::Escape($me))\s" })
  if (-not ($mine | Where-Object { $_ -match '\sActive\s' })) {
    if ($mine.Count -gt 0) { Unverified "$me's session on $env:COMPUTERNAME is disconnected, not at the desktop; nothing was run" }
    Unverified "nobody is logged in as $me on $env:COMPUTERNAME's desktop; nothing was run"
  }
} else {
  $console = (Get-CimInstance Win32_ComputerSystem).UserName
  if (-not $console -or $console -notmatch "\\$([regex]::Escape($me))$") {
    Unverified "nobody is logged in as $me on $env:COMPUTERNAME's desktop; nothing was run"
  }
}
if (Get-Process LogonUI -ErrorAction SilentlyContinue) {
  "remote_godot: note: the desktop looks locked; the frame may come back blank"
}

# 2. A one-off task in that session; always deleted afterwards.
$here = (Get-Location).Path
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { Unverified "python not found on $env:COMPUTERNAME; nothing was run" }
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { Unverified "pythonw.exe not found next to $py; nothing was run" }
$out = Join-Path $here "out\$runId"
New-Item -ItemType Directory -Force $out | Out-Null
$log = Join-Path $out 'godot_check.log'
$done = Join-Path $out 'done.txt'
$gcargs = $gcargs | ForEach-Object { $_ -replace '^@PROJECT@$', "$here\project" }
# The lane is taken inside the desktop task (lanes.py wraps godot_check), so it
# is released when Godot ends even if this ssh session is gone; --watch-pid on
# this session's sshd stops the job (and frees the lane) if the client drops.
$sshPid = "$(& python "$here\lanes.py" ssh-pid)".Trim()
if ($sshPid -notmatch '^\d+$') { $sshPid = '0' }
if ($sshPid -eq '0') { "remote_godot: note: no ssh session found above this job; it won't stop if the connection drops (it still ends at its time limit)" }
$lanesArgs = $lanesArgs | ForEach-Object { $_ -replace '^@SSHPID@$', $sshPid }
$quoted = @("$here\session_run.py", $log, $done, "$outer", '--', $py, "$here\lanes.py") + $lanesArgs +
  @('--', $py, "$here\godot_check.py") + $gcargs |
  ForEach-Object { '"' + $_ + '"' }
$action = New-ScheduledTaskAction -Execute $pyw -Argument ($quoted -join ' ') -WorkingDirectory $here
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$me" -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds ($outer + 60)) `
  -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
$rc = 2
$why = $null
try {
  Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Settings $settings -ErrorAction Stop | Out-Null
  Start-ScheduledTask -TaskName $task -ErrorAction Stop
  "remote_godot: $mode running in $me's desktop session (task $task, limit ${limit}s)"
  $t0 = Get-Date
  $deadline = $t0.AddSeconds($outer + 40)
  $shown = @{}
  while (-not (Test-Path $done) -and (Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 500
    if (Test-Path $log) {   # the lane's wait line, live
      Get-Content $log -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object { $_ -match '^\[lanes\]' -and -not $shown[$_] } |
        ForEach-Object { $shown[$_] = 1; $_ }
    }
    if (-not (Test-Path $log) -and ((Get-Date) - $t0).TotalSeconds -gt 30) {
      $state = (Get-ScheduledTask -TaskName $task).State
      $last = (Get-ScheduledTaskInfo -TaskName $task).LastTaskResult
      $why = "the task didn't start in $me's desktop session within 30s (state $state, result $last); nothing was run"
      break
    }
  }
  if (Test-Path $log) { Get-Content $log -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*$' -and -not $shown[$_] } }
  if ($why) {
    "GODOT-${kind}: UNVERIFIED ($why)"
  } elseif (Test-Path $done) {
    $rc = [int](Get-Content $done)
    if ($rc -eq 124) { "GODOT-${kind}: UNVERIFIED (desktop run passed ${limit}s; its windows were killed)"; $rc = 2 }
    if ($rc -eq 129) { "GODOT-${kind}: UNVERIFIED (the job stopped because its ssh session looked gone; see the [lanes] line above)"; $rc = 2 }
    if ($rc -eq 75) { "GODOT-${kind}: UNVERIFIED (no lane on $env:COMPUTERNAME within ${laneWait}s; see the [lanes] line above; nothing was run)"; $rc = 2 }
  } else {
    "GODOT-${kind}: UNVERIFIED (no result within $($outer + 40)s; task stopped, windows killed)"
  }
} catch {
  "GODOT-${kind}: UNVERIFIED (could not run the desktop task: $($_.Exception.Message); nothing was run)"; $rc = 2
} finally {
  Stop-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
  # Never leave a window open: anything still running from this mirror is stopped.
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and (
      $_.CommandLine -like "*$here\project*" -or $_.CommandLine -like "*$here\session_run.py*" -or
      $_.CommandLine -like "*$here\godot_check.py*" -or $_.CommandLine -like "*$here\lanes.py*") } | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    "remote_godot: stopped leftover $($_.Name) ($($_.ProcessId))"
  }
}
exit $rc
PSEOF

status=0
# The host's verdict line is held back here and printed once, last, below:
# so a run whose copy-back fails never shows a plain PASS anywhere.
ps < "$tmp/session.ps1" | tee "$tmp/remote.log" | { grep -av --line-buffered "^GODOT-$kind:" || true; } || status=$?

# Extract the host verdict before copy-back so we only skip copy-back on a
# pre-launch UNVERIFIED abort (or missing verdict), never on arbitrary scene
# stdout, and never waste retries when nothing ran on the host.
v=$(grep -a "^GODOT-$kind:" "$tmp/remote.log" | tail -n 1 | tr -d '\r' || true)
no_verdict=0
if [ -z "$v" ]; then
  v="GODOT-$kind: UNVERIFIED (no verdict came back from $host)"
  [ "$status" = 255 ] && v="GODOT-$kind: UNVERIFIED (the ssh connection to $host dropped; the job there stops and frees its lane by itself)"
  status=2
  no_verdict=1
fi

# 3. Copy the output back (log, image or frames); clear the host copy only
#    once a non-empty transfer succeeds into a clean staging dir. Retried;
#    scp's stderr is kept and reported.
local_out=${GODOT_OUT:-$repo/screenshots/remote/$run_id}
src="render/$game/${GODOT_COPY_SRC:-out/$run_id}"
copy=skip
if [ "$no_verdict" = 1 ] || [[ $v == "GODOT-$kind: UNVERIFIED ("*"; nothing was run)" ]]; then
  :   # nothing ran on the host (or no verdict came back), so there is nothing to copy
else
  tries=${GODOT_COPY_TRIES:-3}; delay=${GODOT_COPY_DELAY:-5}
  copy=fail; err=""
  for i in $(seq 1 "$tries"); do
    rm -rf "$tmp/copy"
    mkdir -p "$tmp/copy"
    if scp "${SSHO[@]}" -q -r "$host:$src/*" "$tmp/copy/" 2>"$tmp/scp.err"; then
      if [ -n "$(ls -A "$tmp/copy")" ]; then copy=ok; break; fi
      err="scp exited 0 but nothing arrived"
    else
      err=$(tr '\r\n' '  ' < "$tmp/scp.err" | sed 's/^ //; s/  */ /g; s/ $//')
      [ -z "$err" ] && err="scp failed with no message"
    fi
    echo "remote_godot: copy-back try $i/$tries failed: $err" >&2
    [ "$i" -lt "$tries" ] && sleep "$delay"
  done
fi
if [ "$copy" = ok ]; then
  mkdir -p "$local_out"
  rm -f "$local_out/copy-failed.txt"
  cp -a "$tmp/copy/." "$local_out/"
  ps >/dev/null <<PSEOF || true
Remove-Item -Recurse -Force "\$env:USERPROFILE\\render\\$game\\out\\$run_id" -ErrorAction SilentlyContinue
PSEOF
  rm -f "$local_out/done.txt"
  echo "remote_godot: output in $local_out"
  [ -f "$local_out/shot.png" ] && echo "remote_godot: image $local_out/shot.png"
  if [ "$mode" = movie ] && [ "$status" = 0 ] && [ -d "$local_out/frames" ]; then
    if command -v ffmpeg >/dev/null; then
      python3 "$kit/tools/make_clip.py" "$local_out/frames" -o "$local_out/clip.mp4" --fps "$fps" 2>&1 | tail -n 1 || true
    else
      echo "remote_godot: no ffmpeg here; run make_clip.py on the frames where ffmpeg is"
    fi
  fi
  echo "$kind-COPY: OK ($(find "$local_out" -type f | wc -l) files in $local_out)"
elif [ "$copy" = fail ]; then
  mkdir -p "$local_out"
  {
    echo "copy-back from $host:$src failed after $tries tries: $err"
    echo "the host still has it; to retry by hand:"
    echo "  scp -r \"$host:$src/*\" \"$local_out/\""
  } > "$local_out/copy-failed.txt"
  echo "remote_godot: kept $local_out (see copy-failed.txt); the host still has $src"
  echo "$kind-COPY: FAIL ($err)"
fi
# The verdict is repeated as the last line.
if [ "$copy" = fail ] && [[ $v == "GODOT-$kind: PASS"* ]]; then
  v="GODOT-$kind: UNVERIFIED (passed on $host, but the copy-back failed: see $kind-COPY above; the output is still on $host)"
  status=2
fi
echo "$v"
exit "$status"
