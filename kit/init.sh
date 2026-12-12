#!/usr/bin/env bash
# Make your own copy of the Claude game dev starter kit.
#
#   bash kit/init.sh [DEST] [--force]     copy kit/ to DEST (default ~/claude-gamedev-kit)
#   bash kit/init.sh --diff [DEST] [--full]
#                                         run from a newer kit: what changed upstream
#                                         since your copy (nothing is changed)
#
# Your copy is plain files you own: customise its agents, skills and rules.
# Upstream updates never overwrite it. DEST/.kit-origin records where it came
# from (version or commit, date, file hashes) for --diff. Then run
# DEST/tools/install.sh to link its agents and skills into Claude Code.
# Needs python3 (3.10+). Last line: KIT-INIT: / KIT-DIFF: PASS|FAIL.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
py="$(command -v python3 || command -v python || true)"
if [ -z "$py" ]; then
  echo "KIT-INIT: FAIL (python3 not found; the kit's tools need Python 3.10+)"
  exit 1
fi
mode=init
args=()
for a in "$@"; do
  case "$a" in
    --diff) mode=diff ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) args+=("$a") ;;
  esac
done
exec "$py" "$here/tools/kit_origin.py" "$mode" ${args[@]+"${args[@]}"}
