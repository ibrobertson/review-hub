---
name: tech-art
description: Shaders, VFX, Blender-to-Godot import, materials, LOD, lighting presets and matching an approved render in Godot. Use when art meets the engine - water and foliage shaders, rise rings, wakes, splashes, importing an approved asset, time-of-day light, performance of visuals.
---

# Tech art

## Import an approved asset

1. Only assets marked approved (STYLE.md Locked elements) go into the game.
2. Export `.glb` from the asset's build script (`--export assets/models/<name>.glb`),
   with the budget checked (triangles, materials, texture size per STYLE.md).
3. Godot import settings: generate LODs, shadow meshes; alpha-scissor for
   cards (never alpha blend for foliage: sorting and see-through bugs).
4. Material in Godot matches the Blender material's intent: albedo only,
   roughness, normal; lighting comes from the scene.
5. Replace the placeholder where the world code spawns it (one work order
   per placeholder), keep the old one switchable until the human approves.

## Match the render

The approved render is the reference. Screenshot Godot from the same camera
(`docs/art/shots.json`; the game camera facts come from the camera script),
put them side by side (`review_image.py` sheet), list differences: light
direction and colour, shadow softness, fog/aerial perspective, grade, AO,
water. Fix the biggest first, one change per iteration, screenshot again.

## Shaders and VFX

- Drive them from game data (flow field, time of day, wind) through uniforms
  or textures the simulation writes; never a separate fake that can disagree.
- Unapproved looks follow the art rule: blockout (timing and size, flat
  colour) → form → material, a review per stage.
- Effects the human must judge in motion: capture a frame sequence at fixed
  timestep (`godot-run` capture), make a contact sheet and a GIF/MP4, plot
  the curve (size, alpha over time).
- Shader errors only show in a rendering window: `godot_check shaders`.
- Run `<kit>/docs/ART-CHECKLIST.md` on every screenshot.

## Performance

Every visual change: `perf-check` before/after on the engine machine,
against STYLE.md's budget. Overdraw (transparent cards, particles) and
shadow casters are the usual costs.
