"""Export the open .blend (or one collection) to .glb for Godot.

  blender -b asset.blend --python-exit-code 1 --python export_glb.py -- \
      --out <game>/assets/models/asset.glb [--collection Name]

Applies modifiers, +Y up, turns on backface culling, keeps -col/-convcol/-colonly/-convcolonly
object names so Godot generates collision. Warns about materials glTF can't
carry (procedural nodes not fed by image textures): bake those first.
Then re-imports the .glb and compares triangle count, size and object names
(EXPORT-ROUNDTRIP: PASS/FAIL; --no-verify skips it).
"""
import argparse
import sys
from pathlib import Path

import bpy


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--collection")
    p.add_argument("--no-verify", action="store_true", help="skip the re-import round-trip check")
    return p.parse_args(argv)


SAFE_NODES = {"BSDF_PRINCIPLED", "OUTPUT_MATERIAL", "TEX_IMAGE", "NORMAL_MAP", "SEPARATE_COLOR",
              "SEPARATE_RGB", "UVMAP", "MAPPING", "TEX_COORD", "VERTEX_COLOR", "ATTRIBUTE"}


def check_materials():
    for m in bpy.data.materials:
        if m.users == 0 or not m.use_nodes:
            continue
        m.use_backface_culling = True
        odd = sorted({n.type for n in m.node_tree.nodes} - SAFE_NODES)
        if odd:
            print(f"[export] WARNING material '{m.name}' uses {odd}; glTF drops these. Bake it first.")


def main():
    a = args()
    check_materials()
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    kw = dict(filepath=str(out), export_format="GLB", export_apply=True, export_yup=True,
              export_extras=True, export_lights=False, export_cameras=False)
    if a.collection:
        kw["use_active_collection"] = True
        coll = bpy.data.collections[a.collection]
        layer = bpy.context.view_layer.layer_collection
        stack = [layer]
        while stack:
            lc = stack.pop()
            if lc.collection == coll:
                bpy.context.view_layer.active_layer_collection = lc
                break
            stack += list(lc.children)
    before = scene_facts([o for o in bpy.context.scene.objects if o.type == "MESH"])
    bpy.ops.export_scene.gltf(**kw)
    print(f"[export] {out} ({out.stat().st_size // 1024} KB)")
    if not a.no_verify:
        roundtrip(out, before)


def scene_facts(objs):
    """Triangle count, overall size (m) and mesh names, after modifiers."""
    deps = bpy.context.evaluated_depsgraph_get()
    tris, names, lo, hi = 0, set(), [1e9] * 3, [-1e9] * 3
    for ob in objs:
        ev = ob.evaluated_get(deps)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        tris += len(me.loop_triangles)
        for v in me.vertices:
            w = ob.matrix_world @ v.co
            for i in range(3):
                lo[i], hi[i] = min(lo[i], w[i]), max(hi[i], w[i])
        ev.to_mesh_clear()
        names.add(ob.name)
    size = [round(hi[i] - lo[i], 3) for i in range(3)] if tris else [0, 0, 0]
    return {"tris": tris, "size": size, "names": names}


def roundtrip(path, before):
    """Re-import the .glb into an empty scene and compare with what was exported."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path))
    after = scene_facts([o for o in bpy.context.scene.objects if o.type == "MESH"])
    problems = []
    if after["tris"] != before["tris"]:
        problems.append(f"triangles {before['tris']} -> {after['tris']}")
    # glTF is Y-up; Blender re-import converts back, so sizes should match
    if any(abs(x - y) > 0.002 for x, y in zip(sorted(before["size"]), sorted(after["size"]))):
        problems.append(f"size {before['size']} -> {after['size']}")
    missing = {n for n in before["names"] if not any(m.startswith(n) for m in after["names"])}
    if missing:
        problems.append(f"objects missing after re-import: {sorted(missing)}")
    print(f"[export] round-trip: {after['tris']} tris, size {after['size']} m")
    print(f"EXPORT-ROUNDTRIP: {'FAIL (' + '; '.join(problems) + ')' if problems else 'PASS'}")
    if problems:
        raise SystemExit(1)


main()
