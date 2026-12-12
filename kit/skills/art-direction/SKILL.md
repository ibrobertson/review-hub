---
name: art-direction
description: Turn the user's art direction for a game scene or asset into a written scene brief (docs/art/<scene>.md), and review renders or screenshots against it. Use before building any new scene or asset, when the user describes a mood/look, or when asked "does this look right?".
---

# Art direction

The brief is the contract between the user's taste and what gets built. No
modelling starts without one the user has agreed to.

In the studio this is the `art-director` agent's skill. It also owns
STYLE.md's **Locked elements** (add a row only after the human approves an
element, with their words) and pre-checks every art delivery with the kit's
`docs/ART-CHECKLIST.md`. It never approves art: that's the human (STUDIO.md,
"The art rule"). Every miss the human catches becomes a checklist line.

## Writing a brief

1. Copy `templates/docs/art/scene-brief.md` from the kit (or the game's
   `docs/art/_template.md`) to `docs/art/<scene-slug>.md`.
2. Fill in what the user gave you. Quote their words where they described mood.
3. For every field still empty, ask. Taste questions are the user's call:
   palette, mood, references, what it must *not* look like. Offer 2-3 concrete
   options (with hex colours or reference descriptions) rather than an open
   question.
4. Read `docs/art/STYLE.md` (the art bible) and the relevant `docs/design/` file; the brief
   inherits the style and only adds what's specific to this scene. If there's
   no STYLE.md yet, run the `visual-style` skill first. Flag conflicts instead of resolving them silently.
5. Show the brief; get an explicit yes. Then commit it.

## Reviewing an image against a brief

Open the image (Read the PNG) and the brief. Report, in this order:
1. **Readability**: can the player read what the brief says they must, from the
   game camera, at a glance?
2. **Mood and light**: time of day, light direction and colour, contrast.
3. **Palette**: dominant colours vs the brief's hex values.
4. **Shapes and scale**: silhouettes, density, proportions vs the player/camera.
5. **Not-this list**: anything that drifts toward a "not this".

Give at most five changes, biggest impact first, each concrete enough to act on
("raise sun elevation from 15° to 30°", not "brighter"). For a second opinion,
run the `art-director` agent (it runs the kit's `docs/ART-CHECKLIST.md`).

## Keeping it current

When the user approves a look, append to the brief's **Decisions** section what
was settled and the image path of the approved render. When an in-engine match
is done, record the light/post settings that got it there.

## Showing the user

Send images for review with `tools/send_review.py` (see WORKFLOW.md,
"Showing the user things"); don't assume the user can see files on the
machine where the work ran.
