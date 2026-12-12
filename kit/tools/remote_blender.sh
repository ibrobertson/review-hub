#!/usr/bin/env bash
# remote_blender.sh: run a game's art/src Blender script on a render machine
# and bring the output back: the engine machine (a Windows PC with Blender and
# the GPU, reached over SSH), or this machine (Linux, RENDER_HOST=local), or
# whichever has room (RENDER_HOST=auto). See SETUP.md.
#
#   <kit>/tools/remote_blender.sh <script.py> <local-out-dir> [script args...]
#
# Run it from inside the game repo. Example (Mend River style test):
#   ~/projects/claude-gamedev-kit/tools/remote_blender.sh style_test.py /tmp/r10 \
#       --variant B --water W4 --res 1280 --samples 64 \
#       --trout-tex art/build/trout_rainbow_scan_paint.png
#   RENDER_HOST=auto ~/projects/claude-gamedev-kit/tools/remote_blender.sh ...
#
# Steps (the same on every machine; callers see the same lines and files):
#   1. copy the game's art/src, art/build, art/reference and docs/art
#      (whichever exist) to the render folder: %USERPROFILE%\render\<game>\
#      on Windows, ~/render/<game>/ here (RENDER_DIR) for local runs; same
#      layout as the repo, so repo-relative paths such as art/build/x.png work
#      as script args;
#   2. run  blender -b --factory-startup --python-exit-code 1
#           --python art/src/<script.py> -- <args> --out out/<run>
#      through the kit's lanes gate on that machine (lanes.py run --tag blender);
#   3. copy everything in out/<run>/ and the full log (<run>.log) to <local-out-dir>.
# The script must accept --out <folder>. Exit status is Blender's (non-zero on a
# Python error, thanks to --python-exit-code 1); 75 if RENDER_LANE_WAIT ran out
# before a lane was free (nothing was run).
#
# Environment:
#   RENDER_HOST   where to run: an ssh host (Windows engine machine), "local"
#                 (this machine, Linux/macOS), or "auto": the engine machine if
#                 a blender lane is free there now, else this machine if one is
#                 free here now (VRAM floor included), else queue on the engine
#                 machine. Default: ENGINE_HOST (engine-pc; also read from
#                 ~/.config/claude-gamedev-kit/hosts.env; "local" means here).
#   RENDER_GAME   folder name under render/ (default: repo dir name, lowercased)
#   RENDER_SYNC   space-separated repo paths to sync (default: see step 1)
#   RENDER_MEM / RENDER_VRAM   lane reservation (default 4G / 3G)
#   RENDER_VRAM_FLOOR  local runs: wait while the GPU's free VRAM is under this
#                 (default: the machine's lanes config "vram_floor")
#   RENDER_LANE_WAIT   give up after this many seconds without a lane (exit 75;
#                 default 0 = wait)
#   RENDER_FULL=1 resend every file (the sync is otherwise incremental)
#   BLENDER       local runs: the Blender executable (default ~/opt/blender/blender,
#                 then blender on PATH)
#
# The engine machine's SSH shell is Windows PowerShell 5.1, so the remote part
# is sent as a base64 UTF-16LE -EncodedCommand: no nested-quoting problems.
# Blender is $env:BLENDER (user env var) there; lanes.py is this kit's copy,
# sent to %USERPROFILE%\render\<game>\lanes.py with each run (the host's kit
# clone may be stale and would ignore exclusive lanes).
set -euo pipefail

if [ $# -lt 2 ]; then sed -n '2,14p' "$0"; exit 2; fi
script=$1; local_out=$2; shift 2
hosts="${XDG_CONFIG_HOME:-$HOME/.config}/claude-gamedev-kit/hosts.env"
env_engine=${ENGINE_HOST:-}; env_render=${RENDER_HOST:-}   # the command line wins over hosts.env
[ -f "$hosts" ] && . "$hosts"   # ENGINE_HOST / REVIEW_HOST / RENDER_HOST (SETUP.md)
engine=${env_engine:-${ENGINE_HOST:-engine-pc}}
host=${env_render:-${RENDER_HOST:-$engine}}
kit=$(cd "$(dirname "$0")/.." && pwd)
repo=$(git rev-parse --show-toplevel)
game=${RENDER_GAME:-$(basename "$repo" | tr '[:upper:]' '[:lower:]')}
mem=${RENDER_MEM:-4G}; vram=${RENDER_VRAM:-3G}
lane_wait=${RENDER_LANE_WAIT:-0}
run="$(date +%Y%m%d-%H%M%S)-${script%.py}"
me=$(hostname -s 2>/dev/null || hostname)
case "${host,,}" in localhost|"${me,,}") host=local ;; esac
case "${engine,,}" in localhost|"${me,,}") engine=local ;; esac

cd "$repo"
[ -f "art/src/$script" ] || { echo "remote_blender: no art/src/$script in $repo" >&2; exit 2; }
mkdir -p "$local_out"
local_out=$(cd "$local_out" && pwd)

sync=()
for p in ${RENDER_SYNC:-art/src art/build art/reference docs/art}; do
  [ -e "$p" ] && sync+=("$p")
done

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
SSHO=(-o BatchMode=yes -o ControlMaster=no -o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=4)  # never hang on a dead engine machine (LEARNINGS 2026-12-10)
lanes_args=(--mem "$mem" --vram "$vram" --tag blender)

# The host's SSH shell is PowerShell too: it turns any non-zero exit of the
# inner powershell into 1, so pass the real code on (LEARNINGS, PowerShell exit codes;
# lanes' 75 "no lane in time" came back as 1 before WO-064).
keep_rc='; exit $LASTEXITCODE'
ps() {  # run a PowerShell script read from stdin on the render host
  local enc rc
  enc=$(iconv -t UTF-16LE | base64 -w0)
  set +e
  ssh "${SSHO[@]}" "$host" "powershell -NoProfile -NonInteractive -EncodedCommand $enc$keep_rc" 2>&1 \
    | grep --line-buffered -v -e '#< CLIXML' -e '^<Objs'
  rc=${PIPESTATUS[0]}
  set -e
  return "$rc"
}

remote_prepare() {  # reachable? kit clone current, render folder and lanes.py there. 0 = ready.
  if ! timeout 25 ssh "${SSHO[@]}" "$host" exit >/dev/null 2>&1; then
    return 1
  fi
  # Keep the engine machine's kit clone current (SETUP.md "The engine machine's
  # kit clone"). Best effort: quiet when it is already current, never fails this job.
  if [ "${KIT_SYNC:-1}" != 0 ]; then
    { KIT_SYNC_FETCH=0 ENGINE_HOST="$host" timeout 150 "$kit/tools/sync_engine_kit.sh" --quiet 2>&1 \
        | grep -v 'already at origin/main' | sed 's/^/[kit sync] /'; } || true
  fi
  ps >/dev/null <<EOF
New-Item -ItemType Directory -Force "\$env:USERPROFILE\\render\\$game" | Out-Null
EOF
  # This kit's lanes.py, so the gate honours exclusive (perf) lanes and their
  # waiting marker like remote_godot.sh's copy does.
  scp "${SSHO[@]}" -q "$kit/tools/lanes.py" "$host:render/$game/lanes.py"
}

local_floor=()
[ -n "${RENDER_VRAM_FLOOR:-}" ] && local_floor=(--vram-floor "$RENDER_VRAM_FLOOR")

# auto: the engine machine if it has a blender lane free now, else here if
# this machine has one free now, else queue on the engine machine.
[ "$host" = auto ] && [ "${engine,,}" = local ] && host=local   # one machine does everything
if [ "$host" = auto ]; then
  host=$engine
  if remote_prepare; then
    prepared=1
    why=$(ps <<EOF || true
Set-Location "\$env:USERPROFILE\\render\\$game"
& python lanes.py check ${lanes_args[*]}
EOF
)
    why=$(printf '%s\n' "$why" | tr -d '\r' | grep -m1 'LANES-CHECK' || echo "LANES-CHECK: WAIT (no answer)")
  else
    prepared=0; why="LANES-CHECK: WAIT ($host unreachable over ssh)"
  fi
  if [ "${why#LANES-CHECK: FITS}" != "$why" ]; then
    echo "remote_blender: auto: $host has a free blender lane"
  else
    here=$(python3 "$kit/tools/lanes.py" check "${lanes_args[@]}" "${local_floor[@]}" || true)
    why=${why#LANES-CHECK: WAIT (}; why=${why%)}
    if [ "${here#LANES-CHECK: FITS}" != "$here" ]; then
      echo "remote_blender: auto: no lane on $host now ($why); running here ($me)"
      host=local
    else
      here=${here#LANES-CHECK: WAIT (}; here=${here%)}
      if [ "$prepared" = 1 ]; then
        echo "remote_blender: auto: no lane on $host now ($why), nor here ($here); queueing on $host"
      else
        echo "remote_blender: auto: $host unreachable, no lane here now ($here); queueing here ($me)"
        host=local
      fi
    fi
  fi
elif [ "$host" != local ]; then
  prepared=0
fi

# 1. sync sources and textures. Incremental: only files changed since the last
# successful run to this host are sent (stamp in .git/); RENDER_FULL=1 resends
# everything. Deletions are not mirrored.
stamp="$(git rev-parse --absolute-git-dir)/remote_blender.$host.stamp"
[ "${RENDER_FULL:-0}" = 1 ] && rm -f "$stamp"
dir=${RENDER_DIR:-$HOME/render}/$game
# Local copy deleted (or never made): the stamp would send nothing, so resend all.
[ "$host" = local ] && [ ! -e "$dir/${sync[0]}" ] && rm -f "$stamp"
touch "$tmp/start"
if [ -f "$stamp" ]; then
  find "${sync[@]}" -type f -newer "$stamp" -not -path "*/__pycache__/*" > "$tmp/list"
else
  find "${sync[@]}" -type f -not -path "*/__pycache__/*" > "$tmp/list"
fi
status=0

if [ "$host" = local ]; then
  # ---- this machine (Linux): same steps, no ssh ----
  blender=${BLENDER:-}
  [ -z "$blender" ] && [ -x "$HOME/opt/blender/blender" ] && blender=$HOME/opt/blender/blender
  [ -z "$blender" ] && blender=$(command -v blender || true)
  if [ -z "$blender" ]; then
    echo "remote_blender: UNVERIFIED (no Blender here: set BLENDER or install ~/opt/blender/blender)"
    exit 2
  fi
  echo "remote_blender: syncing $(wc -l < "$tmp/list") changed file(s) to local ($me)"
  mkdir -p "$dir/out/$run"
  [ -s "$tmp/list" ] && tar cf - -T "$tmp/list" | tar xf - -C "$dir"
  cd "$dir"
  wait_args=(); [ "$lane_wait" != 0 ] && wait_args=(--timeout "$lane_wait")
  # Started over ssh: end Blender and free the lane when that session ends.
  [ -n "${SSH_CONNECTION:-}" ] && wait_args+=(--watch-ssh)
  # No window, even when started from a desktop terminal (-b already opens
  # none; EEVEE renders through EGL without a display).
  set +e
  env -u DISPLAY -u WAYLAND_DISPLAY python3 "$kit/tools/lanes.py" run "${lanes_args[@]}" "${local_floor[@]}" \
      "${wait_args[@]}" --once -- \
      "$blender" -b --factory-startup --python-exit-code 1 --python "art/src/$script" -- "$@" --out "out/$run" 2>&1 \
    | tee "out/$run.log" | grep --line-buffered -i -E 'Error|Traceback|^\['
  status=${PIPESTATUS[0]}
  set -e
  [ "$status" = 0 ] && cp -p "$tmp/start" "$stamp"   # next run sends only newer files
  # 3. results
  cp -p "out/$run.log" "$local_out/" || true
  if [ -n "$(ls -A "out/$run" 2>/dev/null)" ]; then cp -pr "out/$run/." "$local_out/"
  else echo "remote_blender: no output came back" >&2; fi
  echo "remote_blender: exit $status; renders in $local_out; log $local_out/$run.log"
  exit "$status"
fi

# ---- the Windows engine machine over ssh ----
if [ "$prepared" != 1 ] && ! remote_prepare; then
  echo "remote_blender: UNVERIFIED (engine machine $host unreachable over ssh)"
  exit 2
fi
echo "remote_blender: syncing $(wc -l < "$tmp/list") changed file(s) to $host"
if [ -s "$tmp/list" ]; then   # scp paths are relative to the host's home
  tar czf "$tmp/sync.tgz" -T "$tmp/list"
  scp "${SSHO[@]}" -q "$tmp/sync.tgz" "$host:render/$game/sync.tgz"
fi

# 2. run Blender (each arg single-quoted for PowerShell)
psargs=""
for a in "$@"; do psargs+=" '${a//\'/\'\'}'"; done
wait_ps=""; [ "$lane_wait" != 0 ] && wait_ps="--timeout $lane_wait"
ps <<EOF || status=$?
\$ErrorActionPreference = 'Continue'
Set-Location "\$env:USERPROFILE\\render\\$game"
if (Test-Path sync.tgz) { tar -xzf sync.tgz; Remove-Item sync.tgz }
New-Item -ItemType Directory -Force 'out\\$run' | Out-Null
\$blender = \$env:BLENDER
if (-not \$blender) { \$blender = [Environment]::GetEnvironmentVariable('BLENDER', 'User') }
\$lanes = "\$env:USERPROFILE\\render\\$game\\lanes.py"
& python \$lanes run --mem $mem --vram $vram --tag blender $wait_ps --once -- \$blender -b --factory-startup --python-exit-code 1 --python 'art\\src\\$script' --$psargs --out 'out\\$run' *>&1 |
  ForEach-Object { "\$_" } | Tee-Object -FilePath 'out\\$run.log' |
  Select-String -Pattern 'Error|Traceback|^\[' | ForEach-Object { \$_.Line }
exit \$LASTEXITCODE
EOF

[ "$status" = 0 ] && cp -p "$tmp/start" "$stamp"   # next run sends only newer files

# 3. fetch results
scp "${SSHO[@]}" -q "$host:render/$game/out/$run.log" "$local_out/" || true
scp "${SSHO[@]}" -q -r "$host:render/$game/out/$run/*" "$local_out/" 2>/dev/null || echo "remote_blender: no output came back" >&2
echo "remote_blender: exit $status; renders in $local_out; log $local_out/$run.log"
exit "$status"
