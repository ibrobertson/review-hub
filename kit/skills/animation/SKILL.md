---
name: animation
description: Plan, build and review game animation with Claude - procedural motion in Godot (vertex shaders, SkeletonModifier3D, spring bones, IK, tweens, verlet chains, boids), keyframed/rigged animation in Blender exported as glTF, and bought/CC0 clips - and verify motion Claude can't watch via fixed-timestep frame captures, contact sheets and numeric checks. Use for any moving thing: creatures, characters, foliage, water, ropes/lines, UI motion, VFX timing.
---

# Animation

Read first: `docs/GAME_BRIEF.md` (approved; if not, stop and run game-brief),
the **Animation** section of `docs/art/STYLE.md` (timing, frame rate or
stepped, squash/stretch, secondary motion), and the relevant `docs/design/` file.
Before building, state what will move, which approach (below), and the
style rules it follows.

## 1. Choose the approach

| What moves | Default approach | Why |
|---|---|---|
| Many simple creatures (fish schools, insects), foliage, grass, water | **Vertex shader** in Godot, often on a MultiMeshInstance3D | Thousands cheaply; no rig; Claude writes it well |
| One hero creature (a hooked trout), tails, fins, antennae | **Skeleton + procedural modifiers** (SpringBoneSimulator3D, LookAtModifier3D, custom SkeletonModifier3D) driven by gameplay state | Reacts to the simulation; no keyframes to author |
| Ropes, fly line, leaders, chains | **Verlet/PBD chain in GDScript** (no maintained 3D GDScript rope addon fits) | Physical feel, full control |
| Swarms, flocks | **Boids** (GDScript for <~300 agents; compute shader beyond, watch for NaNs) | Emergent motion |
| UI, cameras, props popping/opening | **Tween** from code (`create_tween()`, transition/ease per STYLE) | Fast, tweakable |
| Humanoid character (angler) | **Bought/CC0 clips** (Quaternius UAL, Mixamo) retargeted, plus procedural layers (look-at, IK feet/hands on rod) | Claude is weak at keyframed human motion |
| Authored one-off actions on a rig | **Blender keyframes/shape keys via bpy**, exported in .glb | When procedural can't express it |

Claude is good at procedural animation and simple keyframes (rotations,
bobbing, opening, cycles). It is weak at rigging, skin weights, and polished
organic keyframe animation: buy, use CC0, or keep it procedural. AI
motion-generation tools only produce humanoid motion (fish and insects stay
procedural); open text-to-motion models need ~24 GB VRAM, so not locally on
modest consumer GPUs. Mark subscription tools (Cascadeur paid, DeepMotion,
Rokoko beyond its free tier) as such. Licensing: prefer clips you may ship
and redistribute (CC0 or permissive), and check each tool's terms before
paying for or relying on it.

## 2. Procedural recipes (Godot 4.7)

- **Fish swim (vertex shader)**: follow Godot's "Animating thousands of fish
  with MultiMeshInstance3D" tutorial: a body mask (0 at head, 1 at tail) from
  vertex position or colour, a travelling sine wave in `VERTEX.x` driven by
  `TIME`, plus a per-instance phase (`INSTANCE_CUSTOM`) so a school isn't in
  lockstep. Trout swim **subcarangiform**: wave length ≈ 0.76 body lengths,
  tail amplitude peaking ≈ 0.175 body length at the tail, ≈ 5 tail beats/s when
  cruising-to-fast; speed scales with beat frequency (Webb, 1970s). Expose
  amplitude/frequency as uniforms so gameplay (holding vs darting vs fighting)
  can drive them.
- **Foliage/grass sway**: vertex colour (or UV.y) as a sway mask so roots stay
  put; wind direction and strength as global uniforms shared by all foliage;
  per-instance phase from world position.
- **Skeleton modifiers**: custom `SkeletonModifier3D` overrides
  `_process_modification_with_delta(delta)` and writes poses at full strength;
  blending is the skeleton's job (`influence`). SpringBoneSimulator3D works on
  single unbranched chains and breaks if the skeleton/bones are scaled (apply
  scale in Blender). IK: TwoBoneIK3D, ChainIK3D, LookAtModifier3D.
- **Verlet chains**: keep positions and previous positions in parallel arrays;
  any teleport/clamp of a point must move its previous point by the same delta
  (or it injects velocity); fixed substeps in `_physics_process`; constraints
  iterated a fixed number of times.
- **Timing per STYLE.md**: anticipation before fast actions (a trout strike
  dips before it rises), overshoot and settle after, ease curves not linear.
  For a hand-made "on twos" look, quantise animation time:
  `t = floor(TIME * 12.0) / 12.0` in shaders, or step a tween's progress.

## 3. Blender keyframes → Godot

- Build with bpy (actions, shape keys) in `art/src/<asset>_anim.py`; one
  action per clip, named clearly. A name **starting or ending in `loop` or
  `cycle`** (e.g. `swim-loop`) imports into Godot as looping. Blender's
  "Cyclic" setting does nothing in Godot.
- Export **.glb** (skills/blender-build export_glb.py), not a `.blend`
  import (that path has lost loop flags). Apply scale before export.
- After import, check in Godot: the AnimationPlayer's clip list, each clip's
  loop mode and length, and that the first and last frames match for loops.
  Use import options or an `EditorScenePostImport` script to save clips into
  an AnimationLibrary resource if they'll be shared.
- Procedural motion made in Blender (drivers, simulations) must be **baked to
  keys** before export.

## 4. Review: Claude can't watch, so measure and look

1. **Capture frames at a fixed timestep** from a small test scene that shows
   the motion from the game camera and close up:
   `godot --path . res://test/anim_<thing>.tscn --write-movie <abs>/frames/f.png --fixed-fps 30 --quit-after 90`
   (never with `--headless`; it aborts). Capture fast motion (≥ 4 Hz, e.g. a
   trout tail beat) at `--fixed-fps 60`: at 30 fps a 5 Hz wave gets only six
   samples per cycle and looks jagged in curves. For Blender clips, render the
   action's frame range as PNGs.
2. **Contact sheet**: `python <kit>/skills/animation/scripts/contact_sheet.py <frames dir> --every 3 --cols 6 --out sheet.png`
   and open it. Check silhouettes, arcs, spacing (ease vs linear), and that
   the loop's last frame flows into the first.
3. **Curves**: have the test scene print the key values per frame as JSON
   lines (tail tip lateral offset, body yaw, bone angle, line point height);
   `python <kit>/skills/animation/scripts/plot_curves.py log.jsonl --out curves.png`
   and open it. Check amplitude, frequency (count peaks), smoothness, and
   discontinuities (pops).
4. **Numeric checks** where possible: loop seam (first vs last frame pose
   difference ≈ 0), amplitude and frequency against the targets above, foot
   sliding (foot bone world velocity while planted ≈ 0), joint limits, no NaNs.
5. Show the user a clip (skill `video-capture`) plus a few full-size key
   frames as one subject gallery (`f08.png:"Trout swim > tail left"`), not
   just numbers and not the contact sheet (its tiles are too small to judge).
   Feel is their call.

The `art-director` agent can review contact sheets against STYLE.md's
animation rules.

## 5. Sources of clips

Record every external clip in `docs/ASSETS.md` with licence:
- **Quaternius Universal Animation Library** (UAL 1/2): CC0; UAL2 ships set up
  for Godot. First choice for humanoid basics.
- **Mixamo**: free with an Adobe ID (no subscription); use in games allowed,
  but raw files can't be redistributed (don't commit them to a public repo).
- Kenney animated packs: CC0 (check each pack).
- Retarget to the game's skeleton with Godot's BoneMap/retargeting on import.

## Showing the user

Send images for review with `tools/send_review.py` (see WORKFLOW.md,
"Showing the user things"); don't assume the user can see files on the
machine where the work ran.
