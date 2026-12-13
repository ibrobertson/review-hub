# Art checklist (run before every art review)

Claude is good at code and poor at spotting what's wrong in its own renders.
Every line here is a kind of mistake a human had to catch. The `art-director`
agent runs the whole list on every image before it goes to the human (see
`STUDIO.md`, "The art rule"), and reports each line as OK / problem (where)
/ not applicable. **When the human catches something not on this list, add
it here** (what it looked like, which game and date, how to check).

How to look: open every image at full size, then a 2x crop of the subject,
then the game-camera view. Compare against STYLE.md's locked elements and the
approved references, not against the previous round.

## Surfaces and materials
- [ ] **Light baked into the albedo.** Measure the baked texture alone (on a
  grey card): no large area brighter than the palette's lit-side colour before
  any scene light (e.g. brightest 5 % of pixels at or below it). Bright ridge
  bands baked in read as stains and make the asset glow against darker
  surroundings. *(Mend River WO-037 boulders, 2026-12-08)*
- [ ] **Colour targets from the visible surface only.** Before setting or
  checking a colour target on a baked texture, mask out the parts nobody sees
  (underwater, cavities, lichen/decals). A whole-texture median skewed a rock
  28 % darker than its approved look. *(Mend River WO-037, 2026-12-08)*
- [ ] **Unwanted transparency.** Anything see-through that shouldn't be: fins,
  leaves, cards, edges of alpha cut-outs, back faces. Check against a light
  and a dark background. *(Mend River trout fins, 2026-12-05)*
- [ ] **Light painted into textures.** Lit tops, dark undersides, rim light
  or AO baked into a texture when STYLE.md says "Light in textures: none".
  Look at the texture alone on a flat grey card. *(pine tufts)*
- [ ] **Patterns that read as a texture**, not as the thing: tiling,
  camouflage blotches, regular stripes ("combs"), static caustic webs.
  *(riverbed A; procedural needle stripes; Voronoi caustics, 2026-12-05)*
- [ ] **Stains and odd marks.** Isolated dark or coloured blotches (lichen,
  moss, dirt) that read as damage or a bug. *(boulder lichen)*
- [ ] **Too much surface noise.** Busy detail on things that should be quiet
  (STYLE.md's detail hierarchy). *(round-1 rocks "too detailed")*
- [ ] **Colour drift.** Everything brown or orange because the warm light, a
  warm grade and warm materials stack; colours dull where STYLE.md asks for
  vivid (fish). Compare hexes with `tools/review_image.py palette`.

## Shape and silhouette
- [ ] **Reads as something else.** Squint at the silhouette: does it say the
  right thing? Long feathery sprays with a central rib read as palm fronds;
  round clumps as broccoli. *(pines, 2026-12-05/06)*
- [ ] **Wrong geometry for the material.** Natural stone with cubic or
  crystal facets and box corners reads as a mineral; real boulders mix hard
  and soft edges. *(boulders)*
- [ ] **Proportions against references.** Overlay or compare with the
  reference silhouette (`review_image.py silhouette`): thickness, taper,
  tail and fin sizes. *(trout too fat near the tail, 2026-12-05)*
- [ ] **Too simple or too real for the register.** Toy-like (STYLE.md's
  "not this") or photo-scan realistic.
- [ ] **Ends wrong.** Tapering forms (tree crowns, spires, horns) end in a
  point, not lopped off flat; check a 3x crop against the sky. The tip should
  match the detail below it, not be a smooth stuck-on cap. *(Mend River pines
  "lopped off right at the top", 2026-12-08)*

## Density and coverage
- [ ] **Sparse or bare areas.** Tops, edges, the far side, the base: are
  they as full as the rest? Bare poles above a crown. *(pine tops)*
- [ ] **Overcorrected.** After a fix, did it swing to the other extreme (too
  dense to see any structure, too dark)? *(pines round 5)*
- [ ] **Everything identical.** Several copies of an asset in shot: do they
  vary (versions, scale, rotation, hue)? *(pines)*
- [ ] **Speckled / pointillist.** Ground cover read as dots or blur (per-blade
  colour noise, self-shadowing layers, fat sparse blades) instead of a soft mass
  with patches. *(Mend River grass round 1, 2026-12-08)*
- [ ] **Scattered at random.** Clumps and props gather at features (water's
  edge, rock and tree feet, wet ground) and thin out away from them, rather
  than sprinkled evenly. *(Mend River grass round 1, 2026-12-08)*

## Placement and grounding
- [ ] **Floating or perched.** Does it sit in or on the ground/water with
  contact shadow and a buried base, or hover? Is the widest part above the
  surface? *(boulders, fish "feels like it's floating")*
- [ ] **Foliage into the ground.** Trees and shrubs: the lowest foliage
  clears the ground everywhere under the crown (slopes too), with a little
  bare trunk showing at the base. *(Mend River pines)*
- [ ] **Medium not evident.** Underwater things need visible water around
  and above them (surface, tint, light), or they float in air.
- [ ] **Scale.** Against the angler, the river width and other props.

## Framing and presentation
- [ ] **Visible from the game camera, not only close up.** In-engine reviews
  include the game-camera frame against the real water/ground plus a 2x crop
  with the subject's size in pixels stated. *(Mend River WO-046, 2026-12-10)*
- [ ] **Plain-English text in images.** Labels drawn into images that go to
  the user follow STUDIO.md "Asking the human" (no code words) and are not
  cut off at the edge. *(Mend River WO-054, 2026-12-10)*
- [ ] **Small gameplay subjects readable under new light.** Any lighting or
  water change shows the smallest things the player must read (e.g. a cast
  line and fly on the water) from the game camera, checked against near and
  far backgrounds. *(Mend River WO-045, 2026-12-10)*
- [ ] **Camera hides or cuts the subject.** Camera inside foliage, subject
  cropped, the thing under review too small to judge, foreground objects
  blocking. Add a shot rather than moving a fixed camera.
- [ ] **Full-size images, one view each.** No contact sheet, montage or
  grid of small shots sent to the human; views of one thing go as a subject
  gallery (caption `Subject > view`). *(user, 2026-12-12: many small
  screenshots on one screen are hard to see)*
- [ ] **Captions match the images.** Left-to-right order, version names,
  which file is which. Work out positions from the camera, don't assume.
  *(pine lineup caption order)*
- [ ] **Placeholder or approved asset, said in the caption.** Every
  in-engine image says whether it shows the approved (Locked) asset or a
  placeholder. A placeholder change is never presented as a change to a
  Locked element. *(Mend River WO-032 boulders)*
- [ ] **Shaded and backlit.** For any alpha-card or shell asset, render one
  shot with the asset in shadow; near-black spiky silhouettes count as
  "reads as something else". *(Mend River WO-035 grass)*
- [ ] **Captions claim only what the image shows.** A reference caption
  must not claim a look the image doesn't have ("painted", "quiet grey",
  "our boulder look"); check it against STYLE.md's not-this list, and show
  our own approved element beside references that are meant to match it.
  *(Mend River WO-061 path references, 2026-12-12)*
- [ ] **Options differ at sheet size.** Every option on a choice sheet looks
  different from the others at review size; if two need a zoom to tell
  apart, add the crop or drop the question. *(Mend River WO-063 flies, 2026-12-12)*
- [ ] **The brief's adjectives are visible.** If the user asked for "bright",
  "shiny" or "hand-painted", the proposed option's image shows it, or the
  note says it isn't there yet. *(Mend River WO-063 flies, 2026-12-12)*
- [ ] **Only our own work.** Third-party reference images in a review are
  labelled "reference (not ours)" and are never committed if their licence
  doesn't allow it.
