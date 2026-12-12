---
name: blender-build
description: Build game assets and scenes in Blender from versioned Python (bpy) scripts, render multi-angle previews to review against a scene brief, bake materials, and export .glb into a Godot project. Use for any 3D modelling, set dressing, preview render or asset export task.
---

# Blender build

Assets are **source code**: `art/src/<asset>.py` builds the asset from an
empty scene. The `.blend`, renders and `.glb` are outputs. Never hand-edit an
output and leave the script behind.

## Find Blender

`$BLENDER`, else `blender` on PATH, else
`C:\Program Files\Blender Foundation\Blender <ver>\blender.exe`. Check
`blender --version`; the bpy API changes between versions, so write for the
installed one and expect to fix a call or two.

**Blender on another machine** (the usual setup: Claude on the control machine,
Blender on the engine machine): run scripts with `<kit>/tools/remote_blender.sh
<script.py> <out-dir> [args]` from the game repo. It syncs the sources,
applies the lanes gate on the render host and copies the output back.
`RENDER_HOST=auto` renders on the control machine when the engine machine has no
free lane (`RENDER_HOST=local`: always the control machine). The pictures match; say in the
review which machine made them only if they differ. See SETUP.md.

Run every local Blender job through the lanes gate:
```
python <kit>/tools/lanes.py run --mem 4G --vram 2G --tag blender -- \
  blender -b --factory-startup --python-exit-code 1 --python art/src/<asset>.py -- --out art/build
```
`--python-exit-code 1` makes a Python error fail the run (otherwise Blender
exits 0). `--factory-startup` keeps the user's add-ons and prefs out of it.

## The build script

Use palette colours by name, never ad-hoc hex: load `docs/art/palette.json`
(written by visual-style from STYLE.md) and fail the build on an unknown
name, so off-palette colours can't creep in:
```python
PALETTE = json.load(open("docs/art/palette.json"))
def pal(name): return hex_color(PALETTE[name])   # KeyError = not in the bible
```

Read `art/reference/<asset>/STUDY.md` first (if there is none, run the
`reference-study` skill before building), then `docs/art/STYLE.md`; its palette, bevels and budgets are the
defaults for every script, and its style suffix describes the target look.


Start from `skills/blender-build/scripts/asset_template.py`. It gives you:
`reset_scene()`, `parse_args()`, `save_blend()`, units in metres, and a `build()`
function to fill. Rules:

- **Real units, exact numbers.** Metres, explicit dimensions, explicit bevel
  widths/segments, an explicit triangle budget from the brief. Print the final
  triangle count.
- **Stages, not one shot**: blockout (proportions only) → render → secondary
  forms → render → detail and materials → render. Get a yes on the blockout
  before detailing.
- **Beyond primitives**: bevel modifiers on hard edges, booleans for cuts,
  array/curve modifiers for repetition, geometry nodes or bmesh for organic
  variation (noise displacement, random scale/rotation per instance), and
  vertex-colour or texture variation so surfaces aren't flat.
- **Light comes from the scene, not the texture.** Textures carry albedo
  only: the surface's own colour and its real variation (hue shifts, new
  growth lighter, lichen, wet or worn patches, older/darker parts). Don't
  paint highlights, shadows, top-lit gradients, rim light or ambient
  occlusion into the colour; model form with geometry, normals (e.g. foliage
  normals bent outward from the trunk), and the engine's lights, shadows and
  AO. Keep the value range in a texture narrow so the light does the
  modelling. **Only paint light in when STYLE.md says so** (its "Light in
  textures" line, e.g. a deliberately baked hand-painted look), and then
  exactly as it specifies. (Mend River, 2026-12-06: pine tufts painted
  lit-top/dark-bottom read wrong under the scene light.)
- **Spell out techniques**, don't just name effects: "duplicate, scale 1.03,
  flip normals, black emissive back-face material" rather than "add an outline".
- **References**: orthographic, one view per image (front, side, top). Claude
  can see a perspective photo but can't measure from it.
- Name objects meaningfully. For Godot collision, model a simple hull and name
  it `<name>-convcolonly` (invisible convex collision) or `<name>-colonly`
  (invisible trimesh). `-convcol`/`-col` on a mesh keep it **visible** and add
  collision. Don't generate trimesh collision from detailed meshes (frame rate
  collapses).
- Set a fixed random seed so rebuilds are identical.

## The art rule (STUDIO.md)

Check `docs/art/STYLE.md`'s **Locked elements** first. If the element you're
building isn't there, the human hasn't approved its style: deliver **one
stage at a time** (references → blockout, shape only, flat grey →
forms → materials → in-engine) and send each stage for review before
starting the next. No polishing an unapproved direction. Before anything
goes to the human, run the kit's `docs/ART-CHECKLIST.md` (the art-director
agent does this as a gate too). Claude is known to miss transparency,
floating, painted-in light and wrong silhouettes: be strict.

## Review renders

`scripts/render_views.py` renders front, side, top, three-quarter and the
**game camera** view (from the brief) to PNGs:
```
blender -b art/build/<asset>.blend --python-exit-code 1 --python <kit>/skills/blender-build/scripts/render_views.py -- --out art/renders/<asset> --engine EEVEE --res 960
```
Open every PNG. Then add numbers where a reference exists:
`python <kit>/tools/review_image.py silhouette art/renders/<asset>_front.png ref/front.png`
(IoU ≥ 0.85, each of 10 width bands within 0.05 for a blockout; tighten to
0.90/0.03 for final) and
`python <kit>/tools/review_image.py palette art/renders/<asset>_game_cam.png --palette docs/art/palette.json`.
Looking and deciding "it seems fine" isn't accepted on its own: every gate has
a rendered image from the reference camera, and a number where one exists.
Compare with the references and the brief (use the
`art-direction` review checklist, or the `art-director` agent with the kit's `docs/ART-CHECKLIST.md`). Fix, rebuild,
re-render. Show the user only renders you'd defend.

Use EEVEE for iteration and Cycles (`--engine CYCLES --samples 64`) for the
approved "target look" render that the in-engine version is matched against.
Use the AgX view transform in both Blender and Godot (Godot's tonemapper
supports AgX; Filmic doesn't match).

## Materials that survive export

glTF (and Godot) carry a **Principled BSDF fed by image textures**. Procedural
node materials don't export. So:
1. Iterate with procedural materials if you like.
2. Before export, bake to images with `scripts/bake_textures.py` (Cycles:
   base colour, roughness, normal, optionally AO/metallic) and rewire the
   material to the baked images.
3. Share texture atlases / trim sheets between props where the brief says so.

## Export to Godot

`scripts/export_glb.py` exports the scene (or one collection) to `.glb`:
```
blender -b art/build/<asset>.blend --python-exit-code 1 --python <kit>/skills/blender-build/scripts/export_glb.py -- --out <game>/assets/models/<asset>.glb
```
It applies modifiers, re-imports the result to check triangles, size and names (`EXPORT-ROUNDTRIP: PASS`), exports +Y up, enables backface culling on materials,
and keeps the collision suffixes. Then in the game:
1. Run `godot --headless --path . --import` (godot-run) and read the output.
2. Place the model in a test scene and capture a screenshot from the game
   camera; compare against the Cycles target render.
3. Godot import options (in the `.glb.import` file or the Import dock):
   generate LODs, lightmap UV2 if baking light, root scale. Lights exported from
   Blender come in far too bright; light scenes in Godot instead.

## What to buy or download instead

Claude's modelling is good at hard-surface, architectural, terrain, rocks,
props, foliage cards and anything parametric. It's weak at characters,
rigging, animation and complex organic forms. For those, use CC0 libraries
(Poly Haven, ambientCG, Kenney, Quaternius) or bought assets, and spend the
effort on placement, materials and lighting. Record every third-party asset
and its licence in `docs/ASSETS.md`.

## Showing the user

Send images for review with `tools/send_review.py` (see WORKFLOW.md,
"Showing the user things"); don't assume the user can see files on the
machine where the work ran.
