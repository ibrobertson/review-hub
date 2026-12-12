"""Inspect how a reference model is built (study only, nothing is reused).

  blender -b --factory-startup --python-exit-code 1 --python art/src/inspect_model.py -- \
      --model art/reference/models/x.glb --out art/reference/models/x_study

Writes <out>/report.json and report.txt (objects, mesh parts and whether each
part is flat or solid, materials and transparency settings, textures, UV
layers, armature bones, animations, shape keys) and renders wireframe-over-
solid views (side, top, front, three-quarter) plus the texture images.
"""
import argparse
import json
import math
import sys
from pathlib import Path

import bpy
import bmesh
from mathutils import Vector


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--res", type=int, default=1100)
    return p.parse_args(argv)


def mesh_parts(ob):
    """Connected pieces of a mesh, each with size, thinnest extent and a guess
    whether it's a flat sheet (fin-like) or a solid volume."""
    deps = bpy.context.evaluated_depsgraph_get()
    me = ob.evaluated_get(deps).to_mesh()
    bm = bmesh.new()
    bm.from_mesh(me)
    bm.verts.ensure_lookup_table()
    seen, parts = set(), []
    for v in bm.verts:
        if v.index in seen:
            continue
        stack, comp = [v], []
        seen.add(v.index)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for e in cur.link_edges:
                o = e.other_vert(cur)
                if o.index not in seen:
                    seen.add(o.index)
                    stack.append(o)
        pts = [ob.matrix_world @ c.co for c in comp]
        n = len(pts)
        cen = sum(pts, Vector()) / n
        # principal extents via covariance eigen-decomposition (numpy ships with Blender)
        import numpy as np
        arr = np.array([[p.x - cen.x, p.y - cen.y, p.z - cen.z] for p in pts])
        if n >= 3:
            w, vec = np.linalg.eigh(arr.T @ arr / n)
            proj = arr @ vec
            ext = sorted((proj.max(axis=0) - proj.min(axis=0)).tolist())
        else:
            ext = [0, 0, 0]
        faces = {f.index for c in comp for f in c.link_faces}
        flat = ext[2] > 0 and ext[0] / ext[2] < 0.04
        parts.append({"verts": n, "faces": len(faces), "center": [round(c, 4) for c in cen],
                      "extents_sorted": [round(e, 4) for e in ext],
                      "thinness": round(ext[0] / ext[2], 4) if ext[2] else None,
                      "kind": "flat sheet (fin-like)" if flat else "solid volume"})
    bm.free()
    ob.evaluated_get(deps).to_mesh_clear()
    parts.sort(key=lambda p: -p["verts"])
    return parts


def material_info(m):
    info = {"name": m.name}
    for attr in ("surface_render_method", "blend_method", "use_backface_culling", "alpha_threshold"):
        if hasattr(m, attr):
            info[attr] = getattr(m, attr)
    imgs, alpha_linked = [], False
    if m.use_nodes:
        for n in m.node_tree.nodes:
            if n.type == "TEX_IMAGE" and n.image:
                imgs.append({"image": n.image.name, "size": list(n.image.size),
                             "alpha_mode": n.image.alpha_mode,
                             "feeds": sorted({l.to_socket.name for o in n.outputs for l in o.links})})
            if n.type == "BSDF_PRINCIPLED":
                info["alpha_input_linked"] = n.inputs["Alpha"].is_linked
                info["alpha_value"] = round(n.inputs["Alpha"].default_value, 3)
    info["images"] = imgs
    return info


def main():
    a = args()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(Path(a.model).resolve()))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rep = {"model": Path(a.model).name, "objects": [], "armatures": [], "actions": [], "materials": []}
    for ob in bpy.context.scene.objects:
        o = {"name": ob.name, "type": ob.type, "parent": ob.parent.name if ob.parent else None,
             "dimensions": [round(d, 4) for d in ob.dimensions]}
        if ob.type == "MESH":
            me = ob.data
            o.update({"verts": len(me.vertices), "faces": len(me.polygons),
                      "uv_layers": [u.name for u in me.uv_layers],
                      "materials": [s.material.name for s in ob.material_slots if s.material],
                      "vertex_groups": len(ob.vertex_groups),
                      "shape_keys": [k.name for k in me.shape_keys.key_blocks] if me.shape_keys else [],
                      "modifiers": [md.type for md in ob.modifiers],
                      "parts": mesh_parts(ob)})
        rep["objects"].append(o)
        if ob.type == "ARMATURE":
            bones = [{"name": b.name, "parent": b.parent.name if b.parent else None,
                      "length": round(b.length, 4)} for b in ob.data.bones]
            rep["armatures"].append({"name": ob.name, "bone_count": len(bones), "bones": bones})
    for act in bpy.data.actions:
        rep["actions"].append({"name": act.name, "frames": [round(f, 1) for f in act.frame_range],
                               "fcurves": len(getattr(act, "fcurves", []) or [])})
    rep["materials"] = [material_info(m) for m in bpy.data.materials if m.users]
    (out / "report.json").write_text(json.dumps(rep, indent=1))

    # export texture images for viewing
    for img in bpy.data.images:
        if img.size[0] > 0 and img.has_data or img.packed_file:
            try:
                img.filepath_raw = str((out / f"tex_{bpy.path.clean_name(img.name)}.png").resolve())
                img.file_format = "PNG"
                img.save()
            except Exception as e:
                print("[inspect] couldn't save", img.name, e)

    # renders: workbench, textured solid + wireframe overlay via a wireframe modifier copy
    s = bpy.context.scene
    s.render.engine = "BLENDER_WORKBENCH"
    s.display.shading.light = "STUDIO"
    s.display.shading.color_type = "TEXTURE"
    s.display.shading.show_cavity = False
    s.render.resolution_x = a.res
    s.render.resolution_y = int(a.res * 0.6)
    s.render.film_transparent = False
    meshes = [ob for ob in s.objects if ob.type == "MESH"]
    # frame on skinned meshes (the fish); files from sharing sites can carry
    # extra environment geometry (e.g. a huge sphere) that ruins framing
    skinned = [ob for ob in meshes if len(ob.vertex_groups) > 0]
    for ob in meshes:
        if skinned and ob not in skinned:
            ob.hide_render = True
    meshes = skinned or meshes
    for ob in meshes:  # black wire copy
        w = ob.copy()
        w.data = ob.data
        s.collection.objects.link(w)
        md = w.modifiers.new("wire", "WIREFRAME")
        md.thickness = 0.0015 * max(ob.dimensions)
        md.use_replace = True
        wm = bpy.data.materials.new("wire_black")
        wm.diffuse_color = (0, 0, 0, 1)
        w.data = ob.data.copy()
        w.data.materials.clear()
        w.data.materials.append(wm)
        w.active_material_index = 0
    pts = [ob.matrix_world @ Vector(c) for ob in meshes for c in ob.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    c, size = (lo + hi) / 2, (hi - lo).length
    views = {"side_x": Vector((1, 0, 0)), "side_y": Vector((0, 1, 0)), "top": Vector((0, 0, 1)),
             "three_quarter": Vector((1, -1, 0.7)).normalized()}
    for name, d in views.items():
        cam = bpy.data.objects.new(name, bpy.data.cameras.new(name))
        s.collection.objects.link(cam)
        cam.location = c + d * size * 2
        up = "Y" if name != "top" else "X"
        cam.rotation_euler = (c - cam.location).to_track_quat("-Z", "Y").to_euler()
        cam.data.type = "ORTHO"
        cam.data.ortho_scale = size * 1.05
        cam.data.clip_end = size * 10
        s.camera = cam
        s.render.filepath = str((out / f"view_{name}.png").resolve())
        bpy.ops.render.render(write_still=True)
    # text summary
    lines = [f"MODEL {rep['model']}"]
    for o in rep["objects"]:
        if o["type"] == "MESH":
            lines.append(f"mesh {o['name']}: {o['verts']} verts {o['faces']} faces, uv {o['uv_layers']}, "
                         f"materials {o['materials']}, vgroups {o['vertex_groups']}, shapekeys {len(o['shape_keys'])}")
            for prt in o["parts"]:
                lines.append(f"   part {prt['verts']:>6} verts  {prt['kind']:<22} extents {prt['extents_sorted']}  centre {prt['center']}")
        else:
            lines.append(f"{o['type'].lower()} {o['name']} parent={o['parent']}")
    for ar in rep["armatures"]:
        lines.append(f"armature {ar['name']}: {ar['bone_count']} bones: " + ", ".join(b['name'] for b in ar['bones'][:40]))
    for ac in rep["actions"]:
        lines.append(f"action {ac['name']} frames {ac['frames']}")
    for m in rep["materials"]:
        lines.append(f"material {m}")
    (out / "report.txt").write_text("\n".join(lines))
    print("\n".join(lines))


main()
