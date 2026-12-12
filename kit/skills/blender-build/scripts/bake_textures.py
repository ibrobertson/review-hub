"""Bake each mesh's materials to image textures (Cycles) and rewire them as a
plain Principled BSDF, so they survive glTF export.

  blender -b asset.blend --python-exit-code 1 --python bake_textures.py -- \
      --out art/build/textures --size 1024 [--passes color,roughness,normal] [--save]

Needs UVs: objects without a UV map get a Smart UV Project. With --save the
.blend is saved with the baked materials (otherwise only images are written).
"""
import argparse
import sys
from pathlib import Path

import bpy

COLLISION_SUFFIXES = ("-col", "-convcol", "-colonly", "-convcolonly")


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--size", type=int, default=1024)
    p.add_argument("--passes", default="color,roughness,normal")
    p.add_argument("--samples", type=int, default=16)
    p.add_argument("--save", action="store_true")
    return p.parse_args(argv)


PASS = {"color": ("DIFFUSE", {"use_pass_direct": False, "use_pass_indirect": False}, "sRGB"),
        "roughness": ("ROUGHNESS", {}, "Non-Color"),
        "normal": ("NORMAL", {}, "Non-Color"),
        "ao": ("AO", {}, "Non-Color")}


def ensure_uv(ob):
    if ob.data.uv_layers:
        return
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(island_margin=0.02)
    bpy.ops.object.mode_set(mode="OBJECT")


def main():
    a = args()
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    s.cycles.samples = a.samples
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    passes = a.passes.split(",")

    for ob in [o for o in s.objects if o.type == "MESH" and o.data.materials
               and not o.name.endswith(COLLISION_SUFFIXES)]:
        ensure_uv(ob)
        images = {}
        for p in passes:
            img = bpy.data.images.new(f"{ob.name}_{p}", a.size, a.size)
            img.colorspace_settings.name = PASS[p][2]
            images[p] = img
            for m in ob.data.materials:
                nodes = m.node_tree.nodes
                n = nodes.new("ShaderNodeTexImage")
                n.image = img
                n.name = "_bake_target"
                nodes.active = n
            bpy.ops.object.select_all(action="DESELECT")
            ob.select_set(True)
            bpy.context.view_layer.objects.active = ob
            kind, extra, _ = PASS[p]
            for k, v in extra.items():
                setattr(s.render.bake, k, v)
            bpy.ops.object.bake(type=kind, margin=8)
            path = out / f"{ob.name}_{p}.png"
            img.filepath_raw = str(path)
            img.file_format = "PNG"
            img.save()
            for m in ob.data.materials:
                m.node_tree.nodes.remove(m.node_tree.nodes["_bake_target"])
            print(f"[bake] {path}")

        # One baked material replaces the object's materials.
        m = bpy.data.materials.new(f"{ob.name}_baked")
        m.use_nodes = True
        nt = m.node_tree
        bsdf = nt.nodes["Principled BSDF"]
        if "color" in images:
            t = nt.nodes.new("ShaderNodeTexImage"); t.image = images["color"]
            nt.links.new(t.outputs["Color"], bsdf.inputs["Base Color"])
        if "roughness" in images:
            t = nt.nodes.new("ShaderNodeTexImage"); t.image = images["roughness"]
            nt.links.new(t.outputs["Color"], bsdf.inputs["Roughness"])
        if "normal" in images:
            t = nt.nodes.new("ShaderNodeTexImage"); t.image = images["normal"]
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nt.links.new(t.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        ob.data.materials.clear()
        ob.data.materials.append(m)

    if a.save:
        bpy.ops.wm.save_mainfile()
        print(f"[bake] saved {bpy.data.filepath}")


main()
