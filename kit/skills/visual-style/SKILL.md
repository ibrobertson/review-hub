---
name: visual-style
description: Work out a game's overall visual style with the user - style family, shape language, palette, materials, lighting, animation feel, VFX/UI, and the technical budgets that follow - by asking structured questions and rendering style tests to choose between, then lock it into docs/art/STYLE.md (the art bible). Use at the start of a game, before the first model/animation/scene brief, when the look feels inconsistent, or when the user asks "what should this look like?".
---

# Visual style

STYLE.md is law for every asset: models, textures, animation, VFX, UI. Scene
briefs (`art-direction`) inherit from it. When something should break the
style, amend STYLE.md first (with the user), never make a one-off exception.

Taste is the user's. Your job is to make the choices concrete, show them, and
write down what was chosen precisely enough that every later session produces
the same look.

## 0. Read what exists

`docs/GAME_BRIEF.md` (must be approved first: if not, run `game-brief`), `docs/design/` (camera and art notes; the game's camera script is the truth for camera facts), any `docs/art/STYLE.md` or
briefs, `docs/LEARNINGS.md`, and screenshots of the game as it is. If a style
is already partly decided (e.g. "low-poly, hand-painted, A Short Hike"), start
from it: confirm, then fill the gaps. Don't reopen settled decisions unless asked.

## 1. Interview (a few questions at a time, with options)

Ask with concrete options (and an "other"), not open questions. Cover:

1. **Feeling**: three words for how the game should feel to look at. The
   player's mood after an hour.
2. **References**: games, films, illustrators, photos the user loves, and for
   each, *what* to take from it (colour? light? shapes? texture?). Also
   references for what it must **not** look like.
3. **Style family**: flat-shaded low-poly · low-poly with hand-painted
   textures · stylised PBR (Zelda BotW/Ghibli-ish) · toon/cel with outlines ·
   painterly/watercolour post · realistic PBR · pixel art/2.5D · other.
4. **Camera and read distance**: what the player sees most of the time and how
   big things are on screen. Detail nobody sees at that distance is wasted.
5. **Shape language**: round/soft vs angular; chunky exaggerated proportions vs
   realistic; edge treatment (sharp, bevelled, wobbly hand-made).
6. **Colour**: saturated vs muted; warm vs cool; how many hues; is colour
   used for gameplay meaning (e.g. fish species, water depth)?
7. **Light and atmosphere**: time-of-day range, soft vs hard shadows, fog/haze,
   bloom, colour grading, how dark nights get.
8. **Surfaces**: texture approach (vertex colour, flat colour, hand-painted
   atlas/trim sheet, procedural, photo-sourced PBR), how much wear/noise,
   and **light in textures**: default none (albedo only, the scene lights
   it); ask only whether any asset class should have light painted in.
9. **Animation feel**: snappy/exaggerated (squash and stretch, anticipation,
   overshoot) vs naturalistic; full frame rate vs stepped ("on twos") for a
   handmade feel; how much secondary motion (cloth, foliage sway, water).
10. **VFX and UI**: particle style (shapes, flipbooks, stylised splashes vs
    realistic), UI style (diegetic, painted, minimal) and fonts.
11. **Constraints**: target hardware and fps, solo budget (what's affordable to
    make many of), which assets will be bought/CC0 and must be restyled to fit.

## 2. Candidates

Write **2-3 style candidates** that fit the answers, each a short paragraph plus
the key numbers (palette swatch hexes, edge bevel, texel density, outline yes/no,
shadow softness, animation timing). Make them genuinely different, and say what
each costs to produce.

## 3. Style tests (show, don't tell)

For each candidate, build the **same small test set** with `blender-build`, so
the comparison is fair:
- one hero object from the game (for the fishing game: a trout, a boulder with
  moss, a pine, a patch of water/bank),
- in the game camera view, at the game's lighting,
- one image per candidate, same framing, labelled.

Put them in `art/style-tests/<date>/`, open every image yourself first, then
show the user side by side. For animation feel, render a short turntable or a
2-second motion test (a fish tail swish, grass sway) as a PNG sequence or GIF.

If the user wants a mix ("A's colours with B's shapes"), make that a new
candidate and test it. Iterate until the user picks one.

## 3b. Fixed shot list

Define the cameras every render and capture uses, in `docs/art/shots.json`
(name, position, target, FOV, and which scene for Godot), e.g. `game_cam`
(the third-person default), `close`, `wide`, `low_water`. Blender renders and
Godot captures both use these, so images are comparable round to round.
**Never move a camera to hide a problem**; add a shot instead.

## 4. Lock it: docs/art/STYLE.md

Copy `<kit>/templates/docs/art/STYLE.md` and fill every section with **numbers
and rules**, not adjectives: hex palette with roles, value range, bevel widths,
texel density, texture sizes, triangle budgets by asset class, outline width,
light angles and colours by time of day, post-processing settings (tonemapper
AgX, exposure, bloom, fog), animation timing rules, the approved test images,
the reference list, and the not-this list. Fill **Light in textures** under
Surfaces: "none, albedo only" unless the user chose a baked-light look.

Write a **style suffix**: 2-4 lines appended to every asset request and every
AI image/texture prompt so they all aim at the same look (e.g. "low-poly,
chunky rounded silhouettes, 2 cm bevels, hand-painted texture atlas from the
STYLE palette, soft warm key light, no photo textures").

Also write `docs/art/palette.json` (`{"name": "#hex", ...}`) from the
palette table; build scripts and `review_image.py palette` read it.

Get an explicit yes. The **Approved** line in STYLE.md is written only after
the user says so, with their words (same rule as the game brief). Commit
STYLE.md, palette.json, shots.json and the test images. Add a line to
the brief's change log pointing to it.

## 5. Using it afterwards

- Every scene brief starts from STYLE.md and only adds what's scene-specific.
- the `artist` agent and `blender-build` read STYLE.md before modelling; the
  numbers there (bevels, budgets, palette) are defaults in build scripts.
- `art-director` pre-checks against STYLE.md first, the brief second.
- Bought/CC0/AI-generated assets get a restyle pass (palette remap, material
  swap, bevel/silhouette tweaks) before they go in; note it in ASSETS.md.
- When an approved render reveals a rule worth keeping, add it to STYLE.md.

## Showing the user

Send images for review with `tools/send_review.py` (see WORKFLOW.md,
"Showing the user things"); don't assume the user can see files on the
machine where the work ran.
