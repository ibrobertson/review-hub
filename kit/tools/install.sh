#!/usr/bin/env bash
# Link the kit's skills and agents into every supported AI harness on this
# machine (Claude Code, Gemini/Antigravity, OpenCode, and ~/.agents for Codex /
# universal discovery). Safe to rerun after git pull: stale links to agents or
# skills the kit no longer has are removed, and existing non-symlink user files
# are never overwritten. See SETUP.md and AGENTS.md.
set -euo pipefail
KIT="$(cd "$(dirname "$0")/.." && pwd)"
CLAUDE_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
GEMINI_DIR="${GEMINI_CONFIG_DIR:-$HOME/.gemini/config}"
OPENCODE_DIR="${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/opencode}"
UNIVERSAL_DIR="${AGENTS_CONFIG_DIR:-$HOME/.agents}"

SKILL_TARGETS=(
  "$CLAUDE_DIR/skills"
  "$GEMINI_DIR/skills"
  "$OPENCODE_DIR/skills"
  "$UNIVERSAL_DIR/skills"
)
AGENT_TARGETS=(
  "$CLAUDE_DIR/agents"
  "$OPENCODE_DIR/agents"
  "$UNIVERSAL_DIR/agents"
)

for dir in "${SKILL_TARGETS[@]}" "${AGENT_TARGETS[@]}"; do
  mkdir -p "$dir"
done

link() {  # link <src> <dest>
  if [ -e "$2" ] && [ ! -L "$2" ]; then
    echo "skip  $2 (exists and is not a kit link; remove it to use the kit's)"
    return
  fi
  ln -sfn "$1" "$2"
  echo "link  $2 -> $1"
}

for target in "${SKILL_TARGETS[@]}"; do
  for d in "$KIT"/skills/*/; do
    link "${d%/}" "$target/$(basename "$d")"
  done
done

for target in "${AGENT_TARGETS[@]}"; do
  for f in "$KIT"/agents/*.md; do
    link "$f" "$target/$(basename "$f")"
  done
done

# Remove stale links into this kit (renamed or retired agents and skills).
for target in "${SKILL_TARGETS[@]}" "${AGENT_TARGETS[@]}"; do
  for l in "$target"/*; do
    if [ -L "$l" ] && [ ! -e "$l" ]; then
      case "$(readlink "$l")" in
        "$KIT"/*) rm "$l"; echo "unlink $l (no longer in the kit)" ;;
      esac
    fi
  done
done

echo
for tool in godot blender python3; do
  printf '%-8s %s\n' "$tool" "$(command -v "$tool" || echo 'not on PATH')"
done
echo "GODOT=${GODOT:-unset}  BLENDER=${BLENDER:-unset}"
hosts="${XDG_CONFIG_HOME:-$HOME/.config}/claude-gamedev-kit/hosts.env"
[ -f "$hosts" ] && echo "hosts: $(grep -v '^#' "$hosts" | tr '\n' ' ')" || echo "hosts: none ($hosts; see SETUP.md)"
echo "Kit: $KIT"
