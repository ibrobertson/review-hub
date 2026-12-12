"""Render review views of the open .blend: front, side, top, three-quarter, and
optionally the game camera.

  blender -b asset.blend --python-exit-code 1 --python render_views.py -- \
      --out art/renders/asset --engine EEVEE --res 960 \
      [--game-cam "pitch,yaw,distance,fov"] [--samples 64]

Ortho views frame the meshes' bounding box. --game-cam takes degrees/metres/
degrees and looks at the bounds centre, matching the brief's camera.
Prints the PNG paths; open them.
"""
import argparse
import math
import sys
from pathlib import Path

import bpy

COLLISION_SUFFIXES = ("-col", "-convcol", "-colonly", "-convcolonly")
from mathutils import Vector


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True, help="path prefix, e.g. art/renders/crate")
    p.add_argument("--engine", default="EEVEE", choices=["EEVEE", "CYCLES", "WORKBENCH"])
    p.add_argument("--res", type=int, default=960)
    p.add_argument("--samples", type=int, default=32)
    p.add_argument("--game-cam", help="pitch,yaw,distance,fov")
    p.add_argument("--views", default="front,side,top,three_quarter")
    return p.parse_args(argv)


def bounds():
    pts = []
    for ob in bpy.context.scene.objects:
        if ob.type == "MESH" and not ob.name.endswith(COLLISION_SUFFIXES):
            pts += [ob.matrix_world @ Vector(c) for c in ob.bound_box]
    if not pts:
        return Vector((0, 0, 0)), 1.0
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return (lo + hi) / 2, max((hi - lo).length, 0.01)


def setup(a):
    s = bpy.context.scene
    eng = {"EEVEE": "BLENDER_EEVEE_NEXT", "CYCLES": "CYCLES", "WORKBENCH": "BLENDER_WORKBENCH"}[a.engine]
    try:
        s.render.engine = eng
    except TypeError:  # Blender versions name EEVEE differently
        s.render.engine = "BLENDER_EEVEE"
    if a.engine == "CYCLES":
        s.cycles.samples = a.samples
        s.cycles.use_denoising = True
    s.render.resolution_x = a.res
    s.render.resolution_y = int(a.res * 9 / 16)
    s.render.film_transparent = False
    try:
        s.view_settings.view_transform = "AgX"
    except TypeError:
        pass
    # Hide collision hulls.
    for ob in s.objects:
        if ob.name.endswith(COLLISION_SUFFIXES):
            ob.hide_render = True
    if not s.world:
        s.world = bpy.data.worlds.new("World")
    s.world.use_nodes = True
    bg = s.world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs[0].default_value = (0.6, 0.65, 0.7, 1)
        bg.inputs[1].default_value = 0.6
    if not any(o.type == "LIGHT" for o in s.objects):
        sun = bpy.data.objects.new("ReviewSun", bpy.data.lights.new("ReviewSun", "SUN"))
        sun.data.energy = 3.0
        sun.rotation_euler = (math.radians(50), 0, math.radians(35))
        s.collection.objects.link(sun)


def camera(name, loc, target, ortho_scale=None, fov=None):
    cam = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    bpy.context.scene.collection.objects.link(cam)
    cam.location = loc
    cam.rotation_euler = (target - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    if ortho_scale:
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = ortho_scale
    if fov:
        cam.data.angle = math.radians(fov)
    cam.data.clip_end = 10000
    return cam


def main():
    a = args()
    setup(a)
    c, size = bounds()
    d = size * 2
    views = {
        "front": ((c.x, c.y - d, c.z), size * 1.15),
        "side": ((c.x + d, c.y, c.z), size * 1.15),
        "top": ((c.x, c.y, c.z + d), size * 1.15),
    }
    shots = []
    wanted = a.views.split(",")
    for name, (loc, scale) in views.items():
        if name in wanted:
            shots.append((name, camera(name, loc, c, ortho_scale=scale)))
    if "three_quarter" in wanted:
        loc = c + Vector((d * 0.75, -d * 0.75, d * 0.55))
        shots.append(("three_quarter", camera("three_quarter", loc, c, fov=40)))
    if a.game_cam:
        pitch, yaw, dist, fov = (float(x) for x in a.game_cam.split(","))
        p, y = math.radians(pitch), math.radians(yaw)
        off = Vector((math.sin(y) * math.cos(p), -math.cos(y) * math.cos(p), math.sin(p))) * dist
        shots.append(("game_cam", camera("game_cam", c + off, c, fov=fov)))

    s = bpy.context.scene
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for name, cam in shots:
        s.camera = cam
        s.render.filepath = str(Path(f"{out}_{name}.png").resolve())
        bpy.ops.render.render(write_still=True)
        print(f"[render] {s.render.filepath}")


main()
