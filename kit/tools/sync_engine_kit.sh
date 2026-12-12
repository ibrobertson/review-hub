#!/usr/bin/env bash
# sync_engine_kit.sh: bring the engine machine's kit clone up to the kit's
# published main (origin/main) without any git network command there.
#
#   <kit>/tools/sync_engine_kit.sh [--check] [--no-install] [--quiet]
#
#   --check       report how far behind the clone is; change nothing
#   --no-install  don't rerun the clone's tools/install.ps1 after an update
#                 (by default it reruns when skills/ or agents/ changed, so
#                 new skills are linked and agent copies refreshed)
#   --quiet       print only the verdict line (used by remote_godot.sh and
#                 remote_blender.sh before each job)
#
# Why: on a Windows engine machine, git fetch/pull/push inside an SSH login
# hang (Git for Windows <-> Win32-OpenSSH pipes with no console), and HTTPS
# needs the desktop credential manager. So this machine (whose git reaches
# GitHub) fetches origin, packs the new commits of origin/main into a git
# bundle, copies it with scp into the clone's .git folder, and the engine
# machine fetches from that file (local, no network) into its
# refs/remotes/origin/main and fast-forwards main. Its origin/main then
# matches GitHub, so a later `git pull` at its desktop has nothing to do.
#
# Never discards anything: a clone with changes to tracked files, local
# commits, or another branch checked out is left alone (FAIL, listing what is
# there). Untracked files stay; git refuses the fast-forward if one would be
# overwritten.
#
# Environment: ENGINE_HOST (default engine-pc; also read from
# ~/.config/claude-gamedev-kit/hosts.env, a value set in the environment wins;
# "local" means the engine is this machine: nothing to do), ENGINE_KIT (the
# clone's folder under %USERPROFILE%, default claude-gamedev-kit),
# KIT_SYNC_FETCH=0 (don't fetch origin first; send the last fetched
# origin/main: what the remote scripts use, so a job doesn't wait on GitHub).
#
# Every ssh/scp here reads /dev/null, so a caller's piped script is never
# swallowed (LEARNINGS 2026-12-12).
#
# Last line: KIT-SYNC: PASS (...) exit 0 | FAIL (...) exit 1 |
# UNVERIFIED (...) exit 2.
set -euo pipefail

check=0; install=1; quiet=0
for a in "$@"; do
  case "$a" in
    --check) check=1 ;;
    --no-install) install=0 ;;
    --quiet) quiet=1 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "sync_engine_kit: unknown option $a" >&2; echo "KIT-SYNC: FAIL (usage)"; exit 1 ;;
  esac
done

hosts="${XDG_CONFIG_HOME:-$HOME/.config}/claude-gamedev-kit/hosts.env"
env_host=${ENGINE_HOST:-}
[ -f "$hosts" ] && . "$hosts"   # ENGINE_HOST / REVIEW_HOST (SETUP.md)
host=${env_host:-${ENGINE_HOST:-engine-pc}}
kitdir=${ENGINE_KIT:-claude-gamedev-kit}
kit=$(cd "$(dirname "$0")/.." && pwd)

say() { [ "$quiet" = 1 ] || printf '%s\n' "$*"; }
verdict() { echo "KIT-SYNC: $1"; exit "$2"; }

[ "$host" = local ] && verdict "PASS (engine is this machine; its kit is this one)" 0

# One sync per engine host at a time (several agents' remote jobs call this).
lock="${XDG_RUNTIME_DIR:-/tmp}/kit-sync-$host.lock"
exec 9>"$lock"
flock -w 120 9 || verdict "UNVERIFIED (another sync to $host still running after 120 s)" 2

if [ "${KIT_SYNC_FETCH:-1}" != 0 ]; then
  if ! err=$(timeout 60 git -C "$kit" fetch -q origin 2>&1); then
    say "warning: git fetch origin failed here (${err:-timeout}); sending the last fetched origin/main"
  fi
fi
target=$(git -C "$kit" rev-parse --verify -q 'refs/remotes/origin/main^{commit}') \
  || verdict "FAIL (no origin/main in $kit)" 1
short() { git -C "$kit" rev-parse --short "$1" 2>/dev/null || echo "${1:0:7}"; }

SSHO=(-o BatchMode=yes -o ControlMaster=no -o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=4)  # never hang on a dead engine machine (LEARNINGS 2026-12-10)
if ! timeout 25 ssh -n "${SSHO[@]}" "$host" exit >/dev/null 2>&1; then
  verdict "UNVERIFIED (engine machine $host unreachable over ssh)" 2
fi
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT

keep_rc='; exit $LASTEXITCODE'
ps() {  # run a PowerShell script read from stdin on the engine host
  local enc rc
  enc=$(iconv -t UTF-16LE | base64 -w0)
  set +e
  timeout 300 ssh "${SSHO[@]}" "$host" "powershell -NoProfile -NonInteractive -EncodedCommand $enc$keep_rc" </dev/null 2>&1 \
    | grep --line-buffered -v -e '#< CLIXML' -e '^<Objs'  | tr -d '\r'
  rc=${PIPESTATUS[0]}; set -e
  return "$rc"
}
psq() { printf "'%s'" "${1//\'/\'\'}"; }   # PowerShell single-quoted literal

# 1. What is there now (local git commands only).
state=$(ps <<EOF || true
\$ErrorActionPreference = 'Continue'
\$k = Join-Path \$env:USERPROFILE $(psq "$kitdir")
if (-not (Test-Path (Join-Path \$k '.git'))) { Write-Output "STATE missing \$k"; exit 0 }
Set-Location \$k
\$head = git rev-parse HEAD
\$br = git rev-parse --abbrev-ref HEAD
\$ch = @(git status --porcelain --untracked-files=no)
Write-Output "STATE ok \$head \$br \$(\$ch.Count)"
\$ch | Select-Object -First 20 | ForEach-Object { Write-Output "CHANGED \$_" }
exit 0
EOF
)
line=$(printf '%s\n' "$state" | grep -m1 '^STATE ' || true)
[ -n "$line" ] || { printf '%s\n' "$state" >&2; verdict "UNVERIFIED (could not read the kit clone on $host)" 2; }
read -r _ ok head branch changed <<<"$line"
[ "$ok" = ok ] || verdict "FAIL (no kit clone at %USERPROFILE%\\$kitdir on $host; clone it there once, see SETUP.md)" 1

if [ "$head" = "$target" ]; then
  verdict "PASS ($host kit clone already at origin/main $(short "$target"))" 0
fi
if [ "$branch" != main ]; then
  verdict "FAIL ($host kit clone has branch '$branch' checked out, not main; left alone)" 1
fi
if [ "$changed" != 0 ]; then
  printf '%s\n' "$state" | sed -n 's/^CHANGED /  changed: /p'
  verdict "FAIL ($host kit clone has $changed changed tracked file(s); left alone: commit or stash them at $host's desktop first)" 1
fi
if ! git -C "$kit" cat-file -e "$head^{commit}" 2>/dev/null \
   || ! git -C "$kit" merge-base --is-ancestor "$head" "$target"; then
  verdict "FAIL ($host kit clone at ${head:0:7} has commits origin/main lacks; left alone: push them from its desktop)" 1
fi
behind=$(git -C "$kit" rev-list --count "$head..$target")
if [ "$check" = 1 ]; then
  verdict "FAIL ($host kit clone ${head:0:7} is $behind commit(s) behind origin/main $(short "$target"); run without --check to update)" 1
fi

# 2. Bundle only the missing commits, copy it into the clone's .git folder.
git -C "$kit" bundle create "$tmp/kit.bundle" "$head..refs/remotes/origin/main" >/dev/null 2>&1 \
  || verdict "FAIL (git bundle create failed here)" 1
say "bundle: $behind commit(s), $(stat -c %s "$tmp/kit.bundle") bytes"
scp_err=$(timeout 120 scp -q "${SSHO[@]}" "$tmp/kit.bundle" "$host:$kitdir/.git/kit-sync.bundle" </dev/null 2>&1) \
  || verdict "UNVERIFIED (scp of the bundle to $host failed: ${scp_err:-timeout})" 2

# 3. Fetch from the file and fast-forward (no network on the engine host).
apply=$(ps <<EOF || true
\$ErrorActionPreference = 'Continue'
\$k = Join-Path \$env:USERPROFILE $(psq "$kitdir")
Set-Location \$k
\$b = (Join-Path \$k '.git\kit-sync.bundle') -replace '\\\\','/'
function Run([string[]]\$a) { \$o = & git @a 2>&1; \$script:rc = \$LASTEXITCODE; \$o | ForEach-Object { "GIT \$_" } }
try {
  Run @('bundle','verify','-q',\$b); if (\$script:rc -ne 0) { 'APPLY fail bundle-verify'; exit 1 }
  Run @('fetch','--no-write-fetch-head','--no-auto-gc',\$b,'+refs/remotes/origin/main:refs/remotes/origin/main'); if (\$script:rc -ne 0) { 'APPLY fail fetch'; exit 1 }
  if ((git rev-parse refs/remotes/origin/main) -ne '$target') { 'APPLY fail origin-main-mismatch'; exit 1 }
  Run @('merge','--ff-only','-q','refs/remotes/origin/main'); if (\$script:rc -ne 0) { 'APPLY fail merge'; exit 1 }
  Write-Output "APPLY ok \$(git rev-parse HEAD)"
} finally { Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path \$k '.git\kit-sync.bundle') }
exit 0
EOF
)
res=$(printf '%s\n' "$apply" | grep -m1 '^APPLY ' || true)
case "$res" in
  "APPLY ok $target") ;;
  "APPLY fail"*)
    printf '%s\n' "$apply" | sed -n 's/^GIT /  git: /p'
    verdict "FAIL (update on $host stopped at ${res#APPLY fail }; main left at ${head:0:7}, nothing discarded)" 1 ;;
  *)
    printf '%s\n' "$apply" >&2
    verdict "UNVERIFIED (no result from the update on $host)" 2 ;;
esac
say "fast-forwarded ${head:0:7} -> $(short "$target")"

# 4. Rerun install.ps1 when skills or agents changed (junctions for new
#    skills, fresh agent copies). It only touches kit links and kit copies.
note=""
if [ "$install" = 1 ] && [ -n "$(git -C "$kit" diff --name-only "$head" "$target" -- skills agents)" ]; then
  inst=$(ps <<EOF || true
\$k = Join-Path \$env:USERPROFILE $(psq "$kitdir")
& powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path \$k 'tools\install.ps1') 2>&1 | ForEach-Object { Write-Output "INSTALL \$_" }
Write-Output "INSTALL-RC \$LASTEXITCODE"
exit 0
EOF
)
  irc=$(printf '%s\n' "$inst" | sed -n 's/^INSTALL-RC //p' | tail -1)
  if [ "$irc" != 0 ]; then
    printf '%s\n' "$inst" | sed -n 's/^INSTALL /  install: /p' | tail -20
    verdict "FAIL (clone updated ${head:0:7} -> $(short "$target"), but install.ps1 on $host failed (rc ${irc:-none}))" 1
  fi
  [ "$quiet" = 1 ] || printf '%s\n' "$inst" | sed -n 's/^INSTALL /  install: /p' | grep -v -e '^  install: link ' -e '^  install: copy ' || true
  note="; install.ps1 rerun"
elif [ "$install" = 1 ]; then
  note="; skills/agents unchanged, install.ps1 not needed"
else
  note="; install.ps1 skipped (--no-install)"
fi
verdict "PASS ($host kit clone ${head:0:7} -> $(short "$target"), $behind commit(s)$note)" 0
