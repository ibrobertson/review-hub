---
name: reference-study
description: Before building any asset (fish, tree, rock, prop, creature, terrain piece), find good reference models and photos, download them, inspect how they are built in Blender, and write a STUDY.md of what to learn from them, then show the user a reference review. Use at the start of every new asset or asset type, when a build keeps looking wrong, or when the user asks for references.
---

# Reference study (before every asset)

Every asset starts from references, not from primitives. Look at how good
artists built the same thing (geometry, texture layout, materials, rig), and
at the real thing (scans and photos), before writing the build script.
Mend River's trout went from a blob to a fish only after this step; do it
first next time.

**References are study material only.** Their geometry, textures, rigs and
animations are never used in the game, in whole or in part (the human's
decision on Mend River: download them as references, use them only to learn
from). That's why NonCommercial models are
fine to study. If a CC0/CC BY asset should actually ship, that is a separate
decision for the user, recorded in `docs/ASSETS.md`.

## 1. Search (`<kit>/tools/ref_search.py`)

```
python <kit>/tools/ref_search.py sketchfab "ponderosa pine" "stylized pine tree" "hand painted pine" ...
python <kit>/tools/ref_search.py sketchfab-info <uid> ...
python <kit>/tools/ref_search.py polyhaven pine fir rock boulder moss
python <kit>/tools/ref_search.py commons "riverbank grass" --out art/reference/<asset>/photos --limit 8
```
Cast wide: 5-8 queries per asset covering the real species or material
(ponderosa, granite boulder), the game's style family (from STYLE.md: "hand
painted", "stylized", "low poly") and the construction you're unsure about
("pine branch cards", "mossy rock"). Sketchfab lists licence, faces,
animations and download size; Poly Haven assets are all CC0 scans.

Triage by eye before downloading: fetch the thumbnails of 10-20 candidates
into one contact sheet and look at it. Pick **5-8 per asset**, mostly:
- **style matches**: stylised/hand-painted models in the game's register,
  to learn construction and texture painting at a game budget;
- **construction answers**: a model that solves the specific problem the
  last build failed at (fin planes, branch cards, moss on rocks);
- at most **one or two "truth" references** (scans, realistic models) and
  only for proportions or how moss/markings sit. For a stylised game, scans
  are usually too realistic to be useful (Mend River found this); real
  photos still help with markings and colour.
Skip models over ~100 MB, kitbash scenes where the asset is a small part,
and NoDerivs.

## 2. Download

- **Poly Haven** (no login): `python <kit>/tools/ref_search.py polyhaven-get <id> --out art/reference/<asset>/models --res 1k`
- **Sites that need an account** (e.g. Sketchfab downloads): only with the
  user's own login on a site they use. On the review machine with Claude in
  Chrome, open `https://sketchfab.com/3d-models/<uid>#download`, click the
  **glb** download (or glTF zip). Files land in that machine's `~/Downloads`;
  copy them to `<game>/art/reference/<asset>/models/` on the control machine.
  If Chrome isn't logged in, ask the user to log in (never type credentials).
- **Photos (Wikimedia Commons, no login)**:
  `python <kit>/tools/ref_search.py commons "<query>" --out art/reference/<asset>/photos [--limit 8] [--width 1280]`
  Downloads usable JPEG/PNG/WebP photos (1280 px copies by default; `--width 0`
  for originals), retries HTTP 429/503 with `Retry-After` / exponential
  back-off, writes exact attribution rows (file, title + source URL, author,
  licence) into `LINKS.md` plus `commons_meta.json`, and prints
  `REF-SEARCH-COMMONS: PASS/FAIL`. Re-running into the same folder appends new
  rows without duplicating existing source URLs. Copy the picked rows into
  `art/reference/<asset>/LINKS.md` with a note on why each photo was picked.

**Keep downloads on disk, git-ignored, never deleted**:
`.gitignore` has `art/reference/**/*.glb` (add `.gltf`, `.bin`, textures and
zips as needed). Every file gets a row in `art/reference/<asset>/LINKS.md`
(name, author, licence, link, why it was picked) so a fresh clone can
re-download it.

## 3. Inspect in Blender

Copy `scripts/inspect_model.py` (this skill) to `<game>/art/src/` once, then:
```
<kit>/tools/remote_blender.sh inspect_model.py /tmp/study-<name> \
    --model art/reference/<asset>/models/<file>.glb
```
It writes `report.json`/`report.txt` (objects, which parts are flat sheets
vs solid volumes, materials and transparency, textures, UV layers, bones,
animations, shape keys) and wireframe-over-solid views (side, top, front,
three-quarter) plus the texture images. Copy the reports and a small set of
views to `art/reference/<asset>/study/<model>/` (shrink views to ~800 px).
Open every view and texture yourself.

## 4. Write `art/reference/<asset>/STUDY.md`

Header: the study-only rule and the licence table. Then **findings by
topic**, comparing the models against each other (not one paragraph per
model): silhouette and proportions, geometry construction and triangle
counts, texture layout and painting technique, materials (alpha, two-sided,
vertex colour), rig and animation if any, and how each would read from the
game camera. End with **"What <game> takes from this (ideas only)"**: a
numbered list of concrete construction rules for the build script, and the
open questions for the user.

## 5. Review with the user

Show **one large image per reference** (the artist's own preview: the
biggest Sketchfab thumbnail, Poly Haven's primary render), each captioned
with a code (P1, P2, B1...) so the user can answer "P3 and P6 yes, P1 too
simple". Contact sheets and wireframe views are for you; the user judges
from the published images (Mend River). Record the verdict
verbatim in STUDY.md ("User verdict") and the chosen references in
STYLE.md's References and Not-this lists.

Send a reference review (`send_review.py`, run inside the game repo) with the
best views per model as full-size images, one subject gallery per model
(`p3_side.png:"P3 brook trout > side"`), and the STUDY.md summary, and ask
which references set the direction. Record the answer in STYLE.md (and in
the asset's brief), then build.

## Where it goes
```
art/reference/<asset>/LINKS.md        every reference: link, author, licence, why
art/reference/<asset>/STUDY.md        findings + what the game takes from them
art/reference/<asset>/models/         downloads (git-ignored, kept locally)
art/reference/<asset>/photos/         real-world photos (licence noted)
art/reference/<asset>/study/<model>/  report.txt/json + small views (committed)
```
