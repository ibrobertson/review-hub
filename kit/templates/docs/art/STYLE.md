# Visual style (art bible)

Status: draft | locked <date>. Amend with the user; no one-off exceptions.

Approved: <written only after the user approves, with their words and the date>

## In one paragraph
<What the game looks like, for someone who has never seen it.>

Feeling: <three words>

## Style suffix
Appended to every asset request and every AI image/texture prompt:
> <2-4 lines>

## References
| Reference | What to take from it |
|---|---|

## Not this
- …

## Camera and read distance
Default view, FOV, typical distance; smallest detail that reads on screen.

## Shape language
Silhouettes, proportions, exaggeration, edge treatment (bevel widths in cm),
roundness vs angularity, how hand-made vs precise.

## Palette
| Role | Hex | Use |
|---|---|---|
| | | |
Value range (darkest/lightest), saturation limits, colours reserved for gameplay meaning.

## Surfaces and textures
Approach (vertex colour / atlas / trim sheet / procedural / baked), texel
density (px per metre), texture sizes per asset class, wear and noise level,
normal maps yes/no.
**Light in textures:** none. Textures are albedo only (colour and its real
variation); highlights, shading, AO and rim light come from the scene's
lights, shadows and normals. *(Change only on purpose, naming the asset
classes and exactly what light is painted in.)*

## Light and atmosphere
Key/fill/ambient by time of day (angles, colours, intensities), shadow
softness, fog, sky. Post: tonemapper (AgX), exposure, bloom, colour grade, AO.

## Animation
Timing (snappy vs naturalistic), frame rate or stepped, squash/stretch,
anticipation/overshoot, secondary motion, idle behaviour. Per class: fish,
insects, character, foliage, water.

## VFX
Particle shapes, flipbook vs mesh, colour and opacity rules, scale.

## UI
Style, fonts, colours, diegetic vs overlay.

## Technical budgets
| Asset class | Triangles | Texture | Materials | Notes |
|---|---|---|---|---|
Target hardware and fps.

## Locked elements
Elements whose style the human has approved (STUDIO.md, "The art rule").
Anything not listed here goes to the human through the review tool at every
stage. The art-director adds a row only after the human's yes.

| element | approved | rules and numbers | budget | approved images | the human's words |
|---|---|---|---|---|---|
| <pines> | <date> | <build script and settings> | <tris> | `art/style-tests/...` | "<quote>" |

## Approved style tests
- <date> `art/style-tests/<date>/<file>.png`: <what it settled>

## Change log
- <date>: <rule added/changed> — <why>
