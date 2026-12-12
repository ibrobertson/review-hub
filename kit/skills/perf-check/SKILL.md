---
name: perf-check
description: Measure Godot performance on the engine machine against the budget in STYLE.md (resolution, fps, frame time, draw calls, triangles, memory) with a probe scene, before and after changes. Use for any visual or world change, before milestones, and when something feels slow.
---

# Performance check

Measure, don't guess. The budget is in the game's `docs/art/STYLE.md`
("Technical budgets"): for Mend River, 1080p at 60 fps on a mid-range PC.

## The probe

The kit ships `templates/test/perf_probe.gd`; copy it to `res://test/` once.
Added as an autoload named PerfProbe, idle unless the game starts with
`-- --perf-probe [--perf-warmup=5] [--perf-seconds=10] [--perf-quit]`; it waits for warm-up, samples
`Performance` monitors for N seconds and prints one JSON line:

```
PERF {"fps_avg":..,"fps_1pct_low":..,"frame_ms_p95":..,"draw_calls":..,"primitives":..,"objects":..,"vram_mb":..,"static_mem_mb":..}
```

Run it with a real renderer (headless reports nothing useful), at the
target resolution, from the game camera at the standard spots
(`docs/art/shots.json`, the busiest view first).

**Known gap:** `remote_godot.sh` can now run windowed jobs in the engine
machine's logged-in desktop session (`shot`, `shaders`, `movie`; SETUP.md),
but has no `perf` mode yet. Until it does, ask the producer to have the
human run the probe there, or run it where Claude has a desktop. Never
report a perf number you didn't measure.

**Measure alone.** Any number you take on the engine machine (a probe scene
through `shot`, a bench) runs exclusive: `GODOT_EXCLUSIVE=1
<kit>/tools/remote_godot.sh shot --scene res://test/probe_x.tscn ...` (or
`--exclusive` among the arguments). It waits until no other lane is held
there and holds the whole machine while it runs, so another agent's render
can't skew it. Take before and after the same way, and say in the report
that they were exclusive.

## Reading it

- Compare before vs after the change on the same view; report both lines.
- Over budget: find the cost before fixing. Godot's monitors split it
  (draw calls → batching/MultiMesh; primitives → LOD/density; transparent
  overdraw → alpha-scissor, fewer cards; shadows → fewer casters, distance).
- The engine machine's GPU is faster than the target: keep headroom
  (Mend River: aim for ≤ 8 ms frame time there for a 16.7 ms target).
