"""Template for an asset build script. Copy to art/src/<asset>.py and fill in build().

Run:
  blender -b --factory-startup --python-exit-code 1 --python art/src/<asset>.py -- --out art/build
Writes art/build/<asset>.blend and prints the triangle count.
"""
import argparse
import math
import random
import sys
from pathlib import Path

import bpy
import bmesh

ASSET = Path(__file__).stem
SEED = 1
TRI_BUDGET = 2000  # from the scene brief


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--out", default="art/build")
    return p.parse_args(argv)


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.unit_settings.system = "METRIC"
    s.unit_settings.scale_length = 1.0
    random.seed(SEED)


def material(name, color, roughness=0.8, metallic=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    return m


def hex_color(h):
    """'#7a8b5c' -> linear RGB tuple (Blender works in linear)."""
    h = h.lstrip("#")
    srgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb)


def bevel(obj, width=0.01, segments=2):
    mod = obj.modifiers.new("Bevel", "BEVEL")
    mod.width = width
    mod.segments = segments
    mod.limit_method = "ANGLE"
    return mod


def tri_count():
    deps = bpy.context.evaluated_depsgraph_get()
    n = 0
    for ob in bpy.context.scene.objects:
        if ob.type == "MESH":
            me = ob.evaluated_get(deps).to_mesh()
            me.calc_loop_triangles()
            n += len(me.loop_triangles)
            ob.evaluated_get(deps).to_mesh_clear()
    return n


def build():
    """Make the asset here. Example: a bevelled crate."""
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))
    crate = bpy.context.active_object
    crate.name = ASSET
    crate.dimensions = (0.8, 0.6, 0.6)
    bpy.ops.object.transform_apply(scale=True)
    bevel(crate, 0.02, 2)
    crate.data.materials.append(material("wood", hex_color("#8a6a45")))
    # Invisible convex collision hull for Godot. "-convcolonly" = collision only;
    # "-convcol"/"-col" would also keep the hull as a visible mesh.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 0.5))
    col = bpy.context.active_object
    col.name = f"{ASSET}-convcolonly"
    col.dimensions = (0.8, 0.6, 0.6)
    bpy.ops.object.transform_apply(scale=True)


def save_blend(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{ASSET}.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path.resolve()))
    return path


if __name__ == "__main__":
    args = parse_args()
    reset_scene()
    build()
    tris = tri_count()
    path = save_blend(args.out)
    print(f"[build] {ASSET}: {tris} triangles (budget {TRI_BUDGET}) -> {path}")
    if tris > TRI_BUDGET:
        print(f"[build] WARNING: over triangle budget by {tris - TRI_BUDGET}")
