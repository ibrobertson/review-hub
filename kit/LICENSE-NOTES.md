# Licence notes

The starter kit in `kit/` is published under the Review Hub repository's
**MIT licence** (`../LICENSE`). Your copy (made with `init.sh`) is yours to
change; keep the MIT notice if you redistribute it.

## What was checked (December 2026)

| Part | Origin | Status |
|---|---|---|
| `agents/`, `skills/`, `templates/`, `docs/`, the top-level guides | Written for this kit | MIT |
| `tools/` (Python, shell, PowerShell) | Written for this kit; stdlib, plus optional Pillow/numpy installed by the user (not bundled) | MIT |
| `review-site/` (JS, CSS, Python indexer) | Written for this kit; no bundled libraries | MIT |
| `addons/claude_kit/` (Godot plug-in) | Written for this kit; no bundled assets or fonts | MIT |
| Ideas listed in `CREDITS.md` | Other open-source kits, all MIT; **no files copied**, only ideas, credited there | MIT-compatible |

No third-party files (code, fonts, images, models, sounds) are bundled, so
nothing had to be excluded for licence reasons.

## Mentioned, not bundled

- `SETUP.md` names other MCP servers and skill packs (one of them GPL-3.0)
  as options you might install yourself. None of their code is here; check
  their licences before you use them.
- `tools/ref_search.py` downloads reference material (Sketchfab, Poly Haven,
  Wikimedia Commons) into **your** game repo and records each file's licence
  in `LINKS.md`. Those downloads are study material under their own licences;
  the kit's rule is never to ship them.
- Godot, Blender, Python, ffmpeg and Claude Code are installed separately
  under their own licences.

## Left out of the public copy

Two internal documents were left out because they are about one private
setup rather than the method: a December 2026 research survey and a token
efficiency review. The rules they produced are already in the agents, skills
and `docs/TOOLKIT-LOG.md`.
