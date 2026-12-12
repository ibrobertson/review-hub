---
name: design-spec
description: Write and maintain game and level design in docs/design/<system>.md as rules with checkable outcomes, tuning tables and acceptance criteria that engineers can build and QA can test. Use when defining how a system should behave, closing a design gap, tuning values, or laying out a level.
---

# Design specs

A design file is a contract between the human (who decides), engineers (who
build) and QA (who test). Write it so none of them has to guess.

## One file per system

`docs/design/<system>.md` (casting, line, water-flow, fish, hatch, tackle,
progression, world, ...), listed in `docs/design/README.md`. Each file:

```
# <System>
Pillar: <which brief pillar(s) this serves>
Status: what's built (with script paths) / what's designed but not built / open questions

## Rules
R1. When <event>, <outcome with numbers>. (Checkable: <what QA looks at>)
## Tuning
| value | default | range | low feels like | high feels like | where in code |
## Acceptance criteria (per milestone)
## Implementation notes   (engineers add these; the truth is the code)
## Decisions log           (date, the human's words, what changed)
```

## Writing rules

- **Event → outcome → check.** "When the fly lands in a seam cell, drift speed
  = cell speed ± 10% for the first 3 s (QA: log fly speed vs
  `flow_at(fly_pos)`)." Not "the drift should feel natural".
- Numbers have units and come from somewhere: the code's current value, a
  reference, a playtest. Mark guesses as `(guess, tune in playtest)`.
- Read the code first. The design file records the gap between what's built
  and what's wanted; never redesign something that works without being asked.
- Every rule serves a pillar. A rule that serves none is cut or asked about.
- The human's decisions are quoted verbatim in the decisions log with a date.
  Your proposals are marked **Proposal** until they say yes.
- Splitting or moving design text: move it verbatim; edits are separate
  commits.

## Level design

Describe layouts as data the game understands, plus a picture:
- the data (for a river: spline points, width, depth, bank archetype per
  stretch, boulders, logs, lies, gathering spots), in the format the world
  code reads;
- a top-down sketch PNG (`tools/sketch.py` or the game's own debug overlay
  through a Godot screenshot) with the flow field drawn on;
- the intent per stretch: what the player learns or does there, which pillar.
Layout is art-adjacent: the human sees a sketch before it's built.

## Design diagrams (`tools/sketch.py`)

Use the kit's Pillow-only schematic helper (`tools/sketch.py`, no matplotlib
or numpy required) for timing windows, mechanics diagrams, side-view /
top-down drawings, and simple line charts before anything is built.

Keep each diagram script next to its output in `docs/design/img/<name>.py`
and run it via:

```bash
python3 <kit>/tools/sketch.py run docs/design/img/<name>.py docs/design/img/<name>.png
```

`sketch.py run` puts `<kit>/tools` on `PYTHONPATH` so the script can
`import sketch` directly. Key building blocks:

- `s = sketch.Sketch(W, H, title="...", subtitle="...")` — warm schematic
  paper canvas, named palette (`BG`, `PANEL_BG`, `INK`, `BLUE`, `RED`,
  `GREEN`, `ORANGE`, `GOLD`, `WATER`, `BANK`, `BAND_*`), cross-platform font
  fallback (`sketch.font`), `section()`, `text()` / `pill()` with multiline
  `anchor` (`"lt"`, `"mm"`, `"rm"`, ...), `callout()`, `arrow()`,
  `dimension()`, `legend()`, `table()`, and `s.save(out)` (verifies non-blank
  PNG and prints `SKETCH: PASS`).
- `tl = s.timeline(box, t_range, tracks=(...))` — horizontal timeline band
  tracks (`band()`, `marker()`, `ticks()`).
- `ch = s.chart(box, x_range, y_range, frame="axes"|"box")` — line/scatter
  charts with vertical timeline bands (`x_band()`), horizontal threshold
  bands (`y_band()`), reference lines (`vline()`, `hline()`), clipped curves
  (`plot()`), single or dual-row ticks (`x_ticks(..., secondary=...)`),
  `draw_frame()`, and `legend()`.
- `v = s.view(box, x_range, y_range, y_up=True, aspect="equal"|None)` —
  world-coordinate 2D drawings for side views and top-down maps (`band_y()`,
  `polyline(..., dashed=...)`, `arrow()`, `circle()`, `dot()`, `pill()`,
  `callout()`, `dimension()`, `border()`).

Mark schematics clearly as proposal / model estimates (not game output),
visually inspect the PNG before sending it to review, and check for zero
label overlap. Run `python3 <kit>/tools/sketch.py check <out.png>` (or rely
on `s.save()`) for a `SKETCH: PASS` verdict line.
