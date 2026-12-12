# Credits

Ideas adopted from other open-source Claude/Godot/Blender kits (all MIT).
No files were copied; the kit's implementations are its own.

| Idea | Where in this kit | From |
|---|---|---|
| PASS / FAIL / UNVERIFIED verdict lines; parse every script because `--import` is silent on syntax errors; shader compile gate; blank-frame check; lambda-capture trap | `tools/godot_check.py`, `skills/godot-run` | [hibi/godot-claude-kit](https://github.com/hibi/godot-claude-kit) |
| Numeric silhouette gate (IoU + band widths) against a reference view; export round-trip check | `tools/review_image.py`, `export_glb.py` | [majidmanzarpour/blender-game-skills](https://github.com/majidmanzarpour/blender-game-skills) |
| Blind-first scoring by a reviewer that didn't build the asset; fixed versioned shot list; owner-only approval line | `agents/art-director.md`, `skills/visual-style` | [stahura/claude-gamedev-kit](https://github.com/stahura/claude-gamedev-kit) |
| Palette enforced in build code | `skills/blender-build` (`pal()`) | [PageMastr/Gatekeeper](https://github.com/PageMastr/Gatekeeper) |
| Verify from state not screenshots; set up the moment; screenshot-heavy checks in a subagent | `skills/bug-notes`, `agents/qa.md` | [satelliteoflove/godot-mcp](https://github.com/satelliteoflove/godot-mcp) |
| One Godot per checkout (shared `.godot/` corrupts) | `tools/godot_check.py` lock, `skills/resource-lanes` | [slobdell/game-foundation](https://github.com/slobdell/game-foundation) |
| LF line endings for scripts across Windows worktrees | `.gitattributes`, `skills/apply-kit` | [Dennishagstrom/godot-claude-kit](https://github.com/Dennishagstrom/godot-claude-kit) |

Our own (no equivalent found in Dec 2026): in-game bug notes with a 30 s
frame/input buffer (`addons/claude_kit`), the RAM/VRAM gate (`tools/lanes.py`),
matching a Cycles target render in Godot, and the approval-gated game brief.

Complementary packs worth installing alongside (MIT, mature): GodotPrompter
(Godot skills) and EL4CTEO/blender-skills (Blender skills).
