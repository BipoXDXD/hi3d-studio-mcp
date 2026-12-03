#!/usr/bin/env python3
"""Headless Blender 5.3+ Studio Executor for Hi3D Studio MCP.

Executed inside Blender (`blender -b --factory-startup --disable-autoexec -noaudio
--python blender_executor.py -- --channel stdio`) or managed `bpy` Python.

Key upgrades over @hi3d/hi3d-cli's stock executor:
  - Cycles Metal GPU acceleration on Apple Silicon (automatic CPU fallback) + OpenImageDenoise
  - Fixed `center(origin="bottom")` geometry pivot shift
  - `hollow` with optional boolean resin drain hole (`drain_hole_mm`)
  - Native multicolor `.3mf` import & export (Bambu Studio / OrcaSlicer ready)
  - Local 0-credit makers:
      * `image_to_relief` (heightmap -> watertight solid relief mesh, emboss/engrave, circle/square/rect)
      * `split_model` (planar / multi-part cuts with real boolean pin/dovetail/ball/magnet joints + clearance_mm)
      * `multicolor_model` (vectorized UV/color k-means quantization + face-graph smoothing + filament materials)
      * `retopology` (Quadriflow Quad Remesh or Voxel Remesh + optional automatic texture rebake)
  - Power-user 3D/print/game tools:
      * `print_audit`, `add_base`, `boolean`, `sculpt_smooth`, `lay_flat`, `uv_bake`, `lod_chain`,
        `render` (material/clay/wire/overhangs), `checkpoint` (save/restore/list/delete)
"""

from __future__ import annotations

import array
from contextlib import redirect_stdout
import io
import json
import math
import os
from pathlib import Path
import platform as _platform
import sys
import time
import traceback

# Ensure sibling package import works inside Blender's embedded Python
_THIS_DIR = Path(__file__).resolve().parent
_SRC_ROOT = _THIS_DIR.parent
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from hi3d_studio_mcp.threemf import ThreeMFMaterial, ThreeMFMeshObject, read_3mf, write_3mf  # noqa: E402

# ---------------------------------------------------------------------------
# Protocol channel (isolate stdout from Blender chatter)
# ---------------------------------------------------------------------------
PREFIX = "HI3D_STUDIO:"
_proto_fd = os.dup(1)
os.dup2(2, 1)
PROTO = os.fdopen(_proto_fd, "w", buffering=1, encoding="utf-8", newline="\n")
sys.stdout = sys.stderr


def send(obj: dict) -> None:
    PROTO.write("\n" + PREFIX + json.dumps(obj, ensure_ascii=False, default=_json_default) + "\n")
    PROTO.flush()


def log(msg: str) -> None:
    send({"event": "log", "msg": str(msg)[:2000]})


def _json_default(o):
    try:
        return list(o)
    except Exception:
        return str(o)


def argv_after_dashdash() -> list[str]:
    a = sys.argv
    if "--" in a:
        return a[a.index("--") + 1 :]
    return a[1:]


ARGS = argv_after_dashdash()
IN_BLENDER_APP = "--python" in sys.argv or os.path.basename(sys.argv[0]).lower().startswith("blender")

_bpy = None
_import_seconds = 0.0
_session_path: str | None = None
_metal_ready: bool | None = None


def bpy_mod():
    global _bpy, _import_seconds
    if _bpy is None:
        t = time.time()
        import bpy  # noqa: PLC0415

        _bpy = bpy
        _import_seconds = round(time.time() - t, 2)
        try:
            bpy.context.preferences.filepaths.use_scripts_auto_execute = False
        except Exception:
            pass
        bpy.ops.wm.read_factory_settings(use_empty=True)
    return _bpy


def _check_metal() -> bool:
    global _metal_ready
    if _metal_ready is not None:
        return _metal_ready
    bpy = bpy_mod()
    try:
        addon = bpy.context.preferences.addons.get("cycles")
        if addon is None:
            _metal_ready = False
            return False
        cprefs = addon.preferences
        cprefs.compute_device_type = "METAL"
        cprefs.get_devices()
        gpu_found = False
        for d in cprefs.devices:
            if d.type == "METAL":
                d.use = True
                gpu_found = True
            else:
                d.use = False
        _metal_ready = gpu_found
    except Exception:
        _metal_ready = False
    return _metal_ready


def selfcheck() -> dict:
    info = {
        "python": sys.version.split()[0],
        "platform": f"{sys.platform}-{_platform.machine()}",
        "backend": "app" if IN_BLENDER_APP else "pip",
    }
    try:
        bpy = bpy_mod()
        info.update(
            {
                "bpy": True,
                "blender": bpy.app.version_string,
                "import_seconds": _import_seconds,
                "metal_gpu": _check_metal(),
            }
        )
    except Exception as e:
        info.update({"bpy": False, "error": f"{type(e).__name__}: {e}"})
    return info


# ---------------------------------------------------------------------------
# Scene helpers
# ---------------------------------------------------------------------------
def _is_rig_widget(o) -> bool:
    if o.name.startswith("WGT-") or o.name.startswith("Icosphere"):
        # Check if an Icosphere is actually used as a glTF bone custom_shape (hide helper bone meshes)
        if o.name.startswith("WGT-"):
            return True
        bpy = bpy_mod()
        for arm in bpy.context.scene.objects:
            if arm.type == "ARMATURE" and arm.pose:
                for pb in arm.pose.bones:
                    if pb.custom_shape == o:
                        return True
    for col in getattr(o, "users_collection", ()):
        if col.name.startswith("WGTS_") or col.name == "glTF_not_exported":
            return True
    return False


def mesh_objects(name: str | None = None):
    bpy = bpy_mod()
    objs = [
        o
        for o in bpy.context.scene.objects
        if o.type == "MESH" and not o.name.startswith("_hi3d_") and not _is_rig_widget(o)
    ]
    if name:
        objs = [o for o in objs if o.name == name]
        if not objs:
            raise ValueError(f"no mesh object named {name!r}")
    return objs


def scene_bounds(objs=None):
    from mathutils import Vector

    objs = objs or mesh_objects()
    if not objs:
        return Vector((0, 0, 0)), 1.0, Vector((-1, -1, -1)), Vector((1, 1, 1))
    lo = Vector((1e30,) * 3)
    hi = Vector((-1e30,) * 3)
    for o in objs:
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            lo.x = min(lo.x, w.x)
            lo.y = min(lo.y, w.y)
            lo.z = min(lo.z, w.z)
            hi.x = max(hi.x, w.x)
            hi.y = max(hi.y, w.y)
            hi.z = max(hi.z, w.z)
    center = (lo + hi) / 2
    radius = max((hi - lo).length / 2, 1e-4)
    return center, radius, lo, hi


def select_only(objs) -> None:
    bpy = bpy_mod()
    bpy.context.view_layer.update()
    vl = bpy.context.view_layer.objects
    for o in vl:
        o.select_set(False)
    active = None
    for o in objs:
        if o.name in vl:
            o.select_set(True)
            if active is None:
                active = o
    bpy.context.view_layer.objects.active = active


def apply_transforms(objs, location: bool = False, rotation: bool = True, scale: bool = True) -> None:
    bpy = bpy_mod()
    if not objs:
        return
    select_only(objs)
    bpy.ops.object.transform_apply(location=location, rotation=rotation, scale=scale)


def _count_islands(bm) -> int:
    seen = set()
    islands = 0
    for v0 in bm.verts:
        if v0.index in seen:
            continue
        islands += 1
        stack = [v0]
        seen.add(v0.index)
        while stack:
            v = stack.pop()
            for e in v.link_edges:
                w = e.other_vert(v)
                if w.index not in seen:
                    seen.add(w.index)
                    stack.append(w)
    return islands


def totals(objs=None, *, check_manifold: bool | None = None) -> dict:
    import bmesh

    objs = objs or mesh_objects()
    v = f = t = 0
    for o in objs:
        me = o.data
        v += len(me.vertices)
        f += len(me.polygons)
        if len(me.polygons) <= 500_000:
            me.calc_loop_triangles()
            t += len(me.loop_triangles)
        else:
            # Avoid O(N) triangle buffer rebuild on multi-million-face meshes during quick stats
            t += len(me.polygons)

    run_manifold = (f <= 300_000) if check_manifold is None else bool(check_manifold)
    nm: int | None = 0 if run_manifold else None
    if run_manifold:
        for o in objs:
            bm = bmesh.new()
            bm.from_mesh(o.data)
            nm += sum(1 for e in bm.edges if not e.is_manifold)
            bm.free()

    _, _, lo, hi = scene_bounds(objs)
    return {
        "objects": len(objs),
        "vertices": v,
        "faces": f,
        "triangles": t,
        "non_manifold_edges": nm,
        "dimensions_m": [round(hi.x - lo.x, 4), round(hi.y - lo.y, 4), round(hi.z - lo.z, 4)],
        "dimensions_mm": [
            round((hi.x - lo.x) * 1000, 1),
            round((hi.y - lo.y) * 1000, 1),
            round((hi.z - lo.z) * 1000, 1),
        ],
    }


def _no_backups() -> None:
    try:
        bpy_mod().context.preferences.filepaths.save_version = 0
    except Exception:
        pass


def _autosave() -> None:
    if _session_path:
        try:
            _no_backups()
            os.makedirs(os.path.dirname(_session_path), exist_ok=True)
            total_faces = sum(len(o.data.polygons) for o in mesh_objects())
            # Uncompressed save is ~15x faster on multi-million-face AI meshes
            bpy_mod().ops.wm.save_as_mainfile(
                filepath=_session_path,
                copy=True,
                compress=(total_faces <= 300_000),
            )
        except Exception as e:
            log(f"autosave failed: {e}")


def mutating(fn):
    def wrapper(**kw):
        before = totals()
        res = fn(**kw)
        after = totals()
        _autosave()
        out = {"before": before, "after": after}
        if isinstance(res, dict):
            out.update(res)
        return out

    wrapper.__name__ = fn.__name__
    return wrapper


def _rgb_to_hex(rgb) -> str:
    r = max(0, min(255, int(round(float(rgb[0]) * 255))))
    g = max(0, min(255, int(round(float(rgb[1]) * 255))))
    b = max(0, min(255, int(round(float(rgb[2]) * 255))))
    return f"#{r:02X}{g:02X}{b:02X}"


def _hex_to_rgba(hex_str: str) -> tuple[float, float, float, float]:
    raw = hex_str.strip().lstrip("#")
    if len(raw) not in (6, 8):
        raise ValueError(f"Invalid hex color: {hex_str!r}")
    r = int(raw[0:2], 16) / 255.0
    g = int(raw[2:4], 16) / 255.0
    b = int(raw[4:6], 16) / 255.0
    a = int(raw[6:8], 16) / 255.0 if len(raw) == 8 else 1.0
    return (r, g, b, a)


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    c = max(0.0, min(1.0, float(c)))
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055


def _make_principled_material(name: str, srgb_rgb: tuple[float, float, float], roughness: float = 0.55):
    bpy = bpy_mod()
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    lin = (_srgb_to_linear(srgb_rgb[0]), _srgb_to_linear(srgb_rgb[1]), _srgb_to_linear(srgb_rgb[2]), 1.0)
    mat.diffuse_color = lin
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = lin
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = roughness
    return mat


def _material_srgb_hex(mat) -> str:
    if mat is None:
        return "#CCCCCC"
    if getattr(mat, "use_nodes", False) and mat.node_tree:
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf:
            val = bsdf.inputs["Base Color"].default_value
            return _rgb_to_hex((_linear_to_srgb(val[0]), _linear_to_srgb(val[1]), _linear_to_srgb(val[2])))
    dc = getattr(mat, "diffuse_color", (0.8, 0.8, 0.8, 1.0))
    return _rgb_to_hex((_linear_to_srgb(dc[0]), _linear_to_srgb(dc[1]), _linear_to_srgb(dc[2])))


# ---------------------------------------------------------------------------
# Core ops (100% parity with hi3d-api + upgrades)
# ---------------------------------------------------------------------------
def op_ping(**_):
    return {"pong": True, "pid": os.getpid(), "bpy_loaded": _bpy is not None, "metal_gpu": _check_metal()}


def op_info(**_):
    return selfcheck()


def _import_3mf_into_scene(path: str) -> list:
    bpy = bpy_mod()
    objects, materials, _ = read_3mf(path)
    bl_mats = []
    for m in materials:
        r, g, b, _ = _hex_to_rgba(m.hex_color)
        bl_mats.append(_make_principled_material(m.name, (r, g, b)))
    created = []
    for obj in objects:
        verts_m = [(x / 1000.0, y / 1000.0, z / 1000.0) for x, y, z in obj.vertices_mm]
        me = bpy.data.meshes.new(obj.name)
        me.from_pydata(verts_m, [], obj.triangles)
        for bm in bl_mats:
            me.materials.append(bm)
        if obj.triangle_material_indices and bl_mats:
            max_m = len(bl_mats) - 1
            for poly, mid in zip(me.polygons, obj.triangle_material_indices):
                poly.material_index = max(0, min(mid, max_m))
        me.update()
        bl_obj = bpy.data.objects.new(obj.name, me)
        bpy.context.scene.collection.objects.link(bl_obj)
        created.append(bl_obj)
    return created


def op_load(path, clear=True, name=None, merge_vertices=True, weld="auto", **_):
    bpy = bpy_mod()
    path = os.path.abspath(path)
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    ext = os.path.splitext(path)[1].lower()
    if clear:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    before = set(o.name for o in bpy.context.scene.objects)
    if ext in (".glb", ".gltf"):
        try:
            bpy.ops.import_scene.gltf(filepath=path, merge_vertices=bool(merge_vertices))
        except TypeError:
            bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif ext == ".stl":
        bpy.ops.wm.stl_import(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext in (".usd", ".usdz", ".usda", ".usdc"):
        bpy.ops.wm.usd_import(filepath=path)
    elif ext == ".ply":
        bpy.ops.wm.ply_import(filepath=path)
    elif ext == ".3mf":
        _import_3mf_into_scene(path)
    elif ext == ".blend":
        if clear:
            bpy.ops.wm.open_mainfile(filepath=path, load_ui=False)
        else:
            with bpy.data.libraries.load(path, link=False) as (source, target):
                target.objects = source.objects
            for obj in target.objects:
                if obj is not None and obj.name not in bpy.context.scene.objects:
                    bpy.context.scene.collection.objects.link(obj)
    else:
        raise ValueError(f"unsupported format {ext}")
    new = [o for o in bpy.context.scene.objects if o.name not in before and o.type == "MESH"]
    if name and len(new) == 1:
        new[0].name = name
    welded = 0
    if weld and weld != "never" and ext not in (".blend",):
        import bmesh

        for o in new:
            if weld == "auto" and len(o.data.polygons) > 1_000_000:
                continue
            bm = bmesh.new()
            bm.from_mesh(o.data)
            n0 = len(bm.verts)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
            welded += n0 - len(bm.verts)
            bm.to_mesh(o.data)
            bm.free()
            o.data.update()
    _autosave()
    total_f = sum(len(o.data.polygons) for o in mesh_objects())
    res = op_inspect(detail="summary" if total_f > 500_000 else "full")
    res["loaded_from"] = path
    res["welded_vertices"] = welded
    return res


def op_inspect(detail="full", object=None, **_):
    bpy = bpy_mod()
    import bmesh

    objs = []
    for o in mesh_objects(object):
        me = o.data
        n_faces = len(me.polygons)
        heavy = n_faces > 500_000 and detail != "deep"
        if not heavy:
            me.calc_loop_triangles()
            n_tris = len(me.loop_triangles)
            bm = bmesh.new()
            bm.from_mesh(me)
            non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
            boundary = sum(1 for e in bm.edges if e.is_boundary)
            loose_parts = _count_islands(bm) if detail == "full" else None
            watertight = non_manifold == 0 and boundary == 0 and len(bm.faces) > 0
            volume_cm3 = None
            surface_area_cm2 = None
            if detail == "full":
                try:
                    bm2 = bm.copy()
                    bm2.transform(o.matrix_world)
                    surface_area_cm2 = round(sum(f.calc_area() for f in bm2.faces) * 1e4, 2)
                    if watertight:
                        volume_cm3 = round(bm2.calc_volume(signed=False) * 1e6, 2)
                    bm2.free()
                except Exception:
                    pass
            bm.free()
        else:
            n_tris = n_faces
            non_manifold = None
            boundary = None
            loose_parts = None
            watertight = None
            volume_cm3 = None
            surface_area_cm2 = None
        dims = o.dimensions
        textures = []
        for m in me.materials:
            if not m or not m.use_nodes:
                continue
            for n in m.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image:
                    textures.append(
                        {
                            "material": m.name,
                            "image": n.image.name,
                            "size_px": list(n.image.size),
                            "packed": n.image.packed_file is not None,
                        }
                    )
        objs.append(
            {
                "name": o.name,
                "vertices": len(me.vertices),
                "faces": n_faces,
                "triangles": n_tris,
                "dimensions_m": [round(dims.x, 4), round(dims.y, 4), round(dims.z, 4)],
                "dimensions_mm": [round(dims.x * 1000, 1), round(dims.y * 1000, 1), round(dims.z * 1000, 1)],
                "location": [round(v, 4) for v in o.location],
                "scale": [round(v, 4) for v in o.scale],
                "materials": [m.name for m in me.materials if m],
                "textures": textures,
                "has_uv": bool(me.uv_layers),
                "has_vertex_colors": bool(getattr(me, "color_attributes", None)),
                "non_manifold_edges": non_manifold,
                "boundary_edges": boundary,
                "loose_parts": loose_parts,
                "is_watertight": watertight,
                "volume_cm3": volume_cm3,
                "surface_area_cm2": surface_area_cm2,
                "modifiers": [f"{m.name}:{m.type}" for m in o.modifiers],
            }
        )
    center, radius, lo, hi = scene_bounds()
    return {
        "objects": objs,
        "totals": totals(),
        "bounds": {
            "min": [round(v, 4) for v in lo],
            "max": [round(v, 4) for v in hi],
            "center": [round(v, 4) for v in center],
            "radius": round(radius, 4),
        },
        "other_objects": [
            f"{o.name}:{o.type}"
            for o in bpy.context.scene.objects
            if o.type != "MESH" and not o.name.startswith("_hi3d_")
        ],
        "blender": bpy.app.version_string,
        "metal_gpu": _check_metal(),
        "session": _session_path,
    }


def op_script(code, **_):
    bpy = bpy_mod()
    import bmesh
    import mathutils
    import numpy as np

    g = {
        "bpy": bpy,
        "bmesh": bmesh,
        "mathutils": mathutils,
        "np": np,
        "C": bpy.context,
        "D": bpy.data,
        "math": math,
        "os": os,
        "json": json,
        "__name__": "__hi3d_script__",
    }
    out = io.StringIO()
    t = time.time()
    with redirect_stdout(out):
        exec(compile(code, "<agent-script>", "exec"), g)
    result = g.get("result")
    try:
        json.dumps(result)
    except Exception:
        result = str(result)
    _autosave()
    return {
        "stdout": out.getvalue()[-20000:],
        "result": result,
        "seconds": round(time.time() - t, 2),
        "after": totals(),
    }


VIEW_DIRS = {
    "front": (0, -1, 0.15),
    "back": (0, 1, 0.15),
    "left": (-1, 0, 0.15),
    "right": (1, 0, 0.15),
    "top": (0, -0.01, 1),
    "bottom": (0, -0.01, -1),
    "iso": (1, -1, 0.8),
    "iso_back": (-1, 1, 0.8),
}


def _build_override_material(shading: str, overhang_deg: float = 45.0):
    bpy = bpy_mod()
    name = f"_hi3d_override_{shading}"
    old = bpy.data.materials.get(name)
    if old:
        bpy.data.materials.remove(old)
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    if shading == "clay":
        bsdf.inputs["Base Color"].default_value = (0.68, 0.66, 0.63, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.65
    elif shading == "wire":
        wf = nt.nodes.new("ShaderNodeWireframe")
        wf.use_pixel_size = True
        wf.inputs["Size"].default_value = 1.2
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.inputs[6].default_value = (0.76, 0.78, 0.82, 1.0)
        mix.inputs[7].default_value = (0.06, 0.10, 0.18, 1.0)
        nt.links.new(wf.outputs["Fac"], mix.inputs[0])
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.7
    elif shading == "overhangs":
        geom = nt.nodes.new("ShaderNodeNewGeometry")
        sep = nt.nodes.new("ShaderNodeSeparateXYZ")
        nt.links.new(geom.outputs["Normal"], sep.inputs["Vector"])
        # Overhang when normal.z < -sin(overhang_deg)
        thresh = -math.sin(math.radians(float(overhang_deg)))
        cmp_bad = nt.nodes.new("ShaderNodeMath")
        cmp_bad.operation = "LESS_THAN"
        cmp_bad.inputs[1].default_value = thresh
        nt.links.new(sep.outputs["Z"], cmp_bad.inputs[0])
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.inputs[6].default_value = (0.35, 0.58, 0.78, 1.0)  # safe blue
        mix.inputs[7].default_value = (0.92, 0.12, 0.12, 1.0)  # overhang red
        nt.links.new(cmp_bad.outputs["Value"], mix.inputs[0])
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.55
    return mat


def op_render(
    out="preview",
    views=("iso", "front"),
    resolution=512,
    samples=24,
    engine="auto",
    device="auto",
    denoise=True,
    shading="material",
    overhang_deg=45.0,
    transparent=False,
    object=None,
    **_,
):
    bpy = bpy_mod()
    from mathutils import Vector

    sc = bpy.context.scene
    objs = mesh_objects(object)
    if not objs:
        raise ValueError("Scene has no mesh objects to render. Load or create a model first.")
    center, radius, _, _ = scene_bounds(objs)
    if not any(o.name.startswith("_hi3d_sun") for o in sc.objects):
        for name, loc, energy in (
            ("_hi3d_sun_key", (4, -4, 6), 3.0),
            ("_hi3d_sun_fill", (-5, -2, 3), 1.3),
            ("_hi3d_sun_rim", (0, 5, 4), 1.6),
        ):
            bpy.ops.object.light_add(type="SUN", location=loc)
            L = bpy.context.active_object
            L.name = name
            L.data.energy = energy
            L.rotation_euler = (Vector(loc) * -1).to_track_quat("-Z", "Y").to_euler()
    if sc.world is None:
        sc.world = bpy.data.worlds.new("World")
    try:
        sc.world.use_nodes = True
    except Exception:
        pass
    bg = sc.world.node_tree.nodes.get("Background") if sc.world.node_tree else None
    if bg:
        bg.inputs[0].default_value = (0.28, 0.29, 0.33, 1)
        bg.inputs[1].default_value = 0.85

    cam_obj = sc.objects.get("_hi3d_cam")
    if cam_obj is None:
        cam = bpy.data.cameras.new("_hi3d_cam")
        cam_obj = bpy.data.objects.new("_hi3d_cam", cam)
        sc.collection.objects.link(cam_obj)
    cam_obj.data.lens = 50
    sc.camera = cam_obj

    engine_used = "CYCLES"
    sc.render.engine = "CYCLES"
    use_gpu = (device in ("auto", "gpu", "metal")) and _check_metal()
    sc.cycles.device = "GPU" if use_gpu else "CPU"
    sc.cycles.samples = max(4, int(samples))
    sc.cycles.use_adaptive_sampling = True
    try:
        sc.cycles.use_denoising = bool(denoise)
        if denoise:
            sc.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        sc.cycles.use_denoising = False

    sc.render.resolution_x = sc.render.resolution_y = int(min(max(resolution, 64), 2048))
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = bool(transparent)
    sc.render.image_settings.file_format = "PNG"

    fov = cam_obj.data.angle
    dist = radius / math.sin(fov / 2) * 1.05
    cam_obj.data.clip_start = max(1e-5, dist * 0.01)
    cam_obj.data.clip_end = max(100.0, dist * 100)

    override_mat = None
    prev_override = bpy.context.view_layer.material_override
    if shading in ("clay", "wire", "overhangs"):
        override_mat = _build_override_material(shading, overhang_deg=overhang_deg)
        bpy.context.view_layer.material_override = override_mat

    files = []
    t = time.time()
    try:
        for v in views:
            d = Vector(VIEW_DIRS.get(v, VIEW_DIRS["iso"])).normalized()
            cam_obj.location = center + d * dist
            cam_obj.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
            fp = os.path.abspath(f"{out}_{v}.png")
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            sc.render.filepath = fp
            bpy.ops.render.render(write_still=True)
            files.append(fp)
    finally:
        bpy.context.view_layer.material_override = prev_override
        if override_mat is not None:
            bpy.data.materials.remove(override_mat)

    return {
        "images": files,
        "seconds": round(time.time() - t, 2),
        "engine_used": engine_used,
        "device_used": "METAL" if use_gpu else "CPU",
        "shading": shading,
        "samples": sc.cycles.samples,
        "resolution": sc.render.resolution_x,
    }


def _export_3mf_from_scene(
    path: str,
    objs,
    apply_modifiers: bool = True,
    *,
    threemf_mode: str = "single",
    white_model: bool = False,
) -> dict:
    bpy = bpy_mod()
    depsgraph = bpy.context.evaluated_depsgraph_get()

    palette: list[ThreeMFMaterial] = []
    mat_to_idx: dict[str, int] = {}

    def _register_mat(mat) -> int:
        if white_model or mat is None:
            key = "__white__" if white_model else "__default__"
            if key not in mat_to_idx:
                mat_to_idx[key] = len(palette)
                palette.append(ThreeMFMaterial("White_PLA" if white_model else "Default", "#F5F5F5" if white_model else "#CCCCCC"))
            return mat_to_idx[key]
        key = mat.name
        if key not in mat_to_idx:
            mat_to_idx[key] = len(palette)
            palette.append(ThreeMFMaterial(mat.name, _material_srgb_hex(mat)))
        return mat_to_idx[key]

    tmf_objects: list[ThreeMFMeshObject] = []
    for o in objs:
        eval_obj = o.evaluated_get(depsgraph) if apply_modifiers else o
        me = eval_obj.to_mesh()
        try:
            me.calc_loop_triangles()
            mw = o.matrix_world
            verts_mm = []
            for v in me.vertices:
                w = mw @ v.co
                verts_mm.append((w.x * 1000.0, w.y * 1000.0, w.z * 1000.0))

            slot_map = [_register_mat(m) for m in me.materials] if (me.materials and not white_model) else [_register_mat(None)]

            if threemf_mode == "by_material" and not white_model and len(slot_map) > 1:
                # Split triangles into one 3MF <object> per filament material for direct AMS slot assignment
                by_mat: dict[int, list[tuple[int, int, int]]] = {}
                for lt in me.loop_triangles:
                    slot = lt.material_index
                    mid = slot_map[slot] if 0 <= slot < len(slot_map) else slot_map[0]
                    by_mat.setdefault(mid, []).append((lt.vertices[0], lt.vertices[1], lt.vertices[2]))
                for mid, mtris in by_mat.items():
                    # Compact vertex buffer per filament object
                    used_map: dict[int, int] = {}
                    sub_verts: list[tuple[float, float, float]] = []
                    sub_tris: list[tuple[int, int, int]] = []
                    for a, b, c in mtris:
                        tri = []
                        for vi in (a, b, c):
                            if vi not in used_map:
                                used_map[vi] = len(sub_verts)
                                sub_verts.append(verts_mm[vi])
                            tri.append(used_map[vi])
                        sub_tris.append((tri[0], tri[1], tri[2]))
                    mat_name = palette[mid].name
                    tmf_objects.append(
                        ThreeMFMeshObject(
                            name=f"{o.name}_{mat_name}",
                            vertices_mm=sub_verts,
                            triangles=sub_tris,
                            triangle_material_indices=[mid] * len(sub_tris),
                        )
                    )
            else:
                tris = []
                tri_mats = []
                for lt in me.loop_triangles:
                    tris.append((lt.vertices[0], lt.vertices[1], lt.vertices[2]))
                    slot = lt.material_index
                    tri_mats.append(slot_map[slot] if 0 <= slot < len(slot_map) else slot_map[0])
                tmf_objects.append(
                    ThreeMFMeshObject(
                        name=o.name,
                        vertices_mm=verts_mm,
                        triangles=tris,
                        triangle_material_indices=tri_mats,
                    )
                )
        finally:
            eval_obj.to_mesh_clear()

    res = write_3mf(path, tmf_objects, palette)
    res["threemf_mode"] = threemf_mode
    res["white_model"] = bool(white_model)
    return res


def op_export(
    path,
    format=None,
    apply_modifiers=True,
    objects=None,
    draco=False,
    threemf_mode="single",
    white_model=False,
    include_armatures=True,
    all_influences=True,
    **_,
):
    bpy = bpy_mod()
    path = os.path.abspath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fmt = (format or os.path.splitext(path)[1].lstrip(".")).lower()
    objs = [o for o in mesh_objects() if not objects or o.name in objects]
    if not objs:
        raise ValueError("No mesh objects to export")
    bpy.context.view_layer.update()
    vl = bpy.context.view_layer.objects
    for o in bpy.context.scene.objects:
        if o.name.startswith("_hi3d_") or _is_rig_widget(o):
            o.hide_render = True
            if o.name in vl:
                o.hide_set(True)

    # Detect linked armatures so rigged GLB/FBX/USD exports preserve skeleton & skinning
    armatures = []
    if include_armatures and fmt in ("glb", "gltf", "fbx", "usd", "usdz", "usdc", "usda", "blend"):
        seen_arm = set()
        for o in objs:
            if o.parent and o.parent.type == "ARMATURE" and o.parent.name not in seen_arm:
                seen_arm.add(o.parent.name)
                armatures.append(o.parent)
            for m in o.modifiers:
                if m.type == "ARMATURE" and m.object and m.object.name not in seen_arm:
                    seen_arm.add(m.object.name)
                    armatures.append(m.object)

    select_only(objs + armatures)

    if fmt == "3mf":
        res = _export_3mf_from_scene(
            path,
            objs,
            apply_modifiers=apply_modifiers,
            threemf_mode=threemf_mode,
            white_model=bool(white_model),
        )
        res["format"] = "3mf"
        res["object_names"] = [o.name for o in objs]
        return res
    if fmt in ("glb", "gltf"):
        # CRITICAL: glTF export_apply=True bakes & strips Armature skinning; disable it when exporting rigged meshes
        gltf_apply = False if armatures else bool(apply_modifiers)
        bpy.ops.export_scene.gltf(
            filepath=path,
            export_format="GLB" if fmt == "glb" else "GLTF_SEPARATE",
            use_selection=True,
            # Selection is per view layer; other scenes can retain selected objects.
            use_active_scene=True,
            export_apply=gltf_apply,
            export_skins=bool(armatures),
            export_def_bones=bool(armatures),
            # Blender otherwise truncates skinning to four weights per vertex,
            # changing deformation even when the skeleton survives the export.
            export_all_influences=bool(all_influences),
            export_draco_mesh_compression_enable=bool(draco),
        )
    elif fmt == "obj":
        select_only(objs)
        bpy.ops.wm.obj_export(
            filepath=path,
            export_selected_objects=True,
            export_materials=True,
            apply_modifiers=apply_modifiers,
        )
    elif fmt == "stl":
        select_only(objs)
        bpy.ops.wm.stl_export(
            filepath=path,
            export_selected_objects=True,
            apply_modifiers=apply_modifiers,
        )
    elif fmt == "fbx":
        bpy.ops.export_scene.fbx(
            filepath=path,
            use_selection=True,
            object_types={"ARMATURE", "MESH"} if armatures else {"MESH"},
            use_mesh_modifiers=apply_modifiers,
            add_leaf_bones=False,
            use_armature_deform_only=bool(armatures),
            path_mode="COPY",
            embed_textures=True,
        )
    elif fmt in ("usd", "usdz", "usdc", "usda"):
        bpy.ops.wm.usd_export(
            filepath=path,
            selected_objects_only=True,
            export_armatures=bool(armatures),
        )
    elif fmt == "ply":
        select_only(objs)
        bpy.ops.wm.ply_export(
            filepath=path,
            export_selected_objects=True,
            apply_modifiers=apply_modifiers,
        )
    elif fmt == "blend":
        _no_backups()
        if objects:
            # Write a separate scene, without unlinking or deleting live objects.
            export_scene = bpy.data.scenes.new("Hi3DExport")
            try:
                export_objects = set(objs + armatures)
                for obj in list(export_objects):
                    parent = obj.parent
                    while parent is not None:
                        export_objects.add(parent)
                        parent = parent.parent
                for obj in export_objects:
                    export_scene.collection.objects.link(obj)
                export_scene.world = bpy.context.scene.world
                export_scene.unit_settings.system = bpy.context.scene.unit_settings.system
                export_scene.unit_settings.scale_length = bpy.context.scene.unit_settings.scale_length
                bpy.data.libraries.write(
                    path, {export_scene}, path_remap="RELATIVE_ALL", compress=True,
                )
            finally:
                bpy.data.scenes.remove(export_scene)
        else:
            bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    else:
        raise ValueError(f"unsupported export format {fmt}")
    res = {"path": path, "bytes": os.path.getsize(path), "format": fmt, "objects": [o.name for o in objs]}
    if armatures and fmt in ("glb", "gltf"):
        res["all_influences"] = bool(all_influences)
        if not all_influences:
            res["warning"] = "Skin weights limited to four influences; inspect deformation after importing into the target application."
    if armatures:
        res["armatures"] = [a.name for a in armatures]
    return res


def op_session(action="info", path=None, **_):
    global _session_path
    bpy = bpy_mod()
    if action == "open":
        target = os.path.abspath(path) if path else _session_path
        if not target:
            raise ValueError("no session path")
        if _session_path is None:
            _session_path = target
            os.makedirs(os.path.dirname(_session_path), exist_ok=True)
        if os.path.exists(target):
            _no_backups()
            bpy.ops.wm.open_mainfile(filepath=target, load_ui=False)
            if target != _session_path:
                _autosave()
        return {"session": _session_path, "opened": target, "exists": os.path.exists(target), "totals": totals()}
    if action == "save":
        target = os.path.abspath(path) if path else _session_path
        if not target:
            raise ValueError("no session path")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _no_backups()
        bpy.ops.wm.save_as_mainfile(filepath=target, copy=True, compress=True)
        return {"session": _session_path, "saved": target, "bytes": os.path.getsize(target)}
    if action == "reset":
        bpy.ops.wm.read_factory_settings(use_empty=True)
        _autosave()
        return {"session": _session_path, "totals": totals()}
    return {"session": _session_path, "totals": totals(), "blender": bpy.app.version_string}


def op_checkpoint(action="list", name=None, checkpoints_dir=None, **_):
    bpy = bpy_mod()
    cdir = Path(checkpoints_dir) if checkpoints_dir else (Path(_session_path).parent / "checkpoints")
    cdir.mkdir(parents=True, exist_ok=True)
    if action == "list":
        items = [
            {"name": p.stem, "path": str(p), "bytes": p.stat().st_size}
            for p in sorted(cdir.glob("*.blend"))
        ]
        return {"checkpoints": items, "dir": str(cdir)}
    if not name:
        raise ValueError("checkpoint name is required for save/restore/delete")
    safe = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in str(name))
    target = cdir / f"{safe}.blend"
    if action == "save":
        _no_backups()
        bpy.ops.wm.save_as_mainfile(filepath=str(target), copy=True, compress=True)
        return {"saved": safe, "path": str(target), "bytes": target.stat().st_size, "totals": totals()}
    if action == "restore":
        if not target.is_file():
            raise FileNotFoundError(f"checkpoint not found: {safe}")
        _no_backups()
        bpy.ops.wm.open_mainfile(filepath=str(target), load_ui=False)
        _autosave()
        return {"restored": safe, "path": str(target), "totals": totals()}
    if action == "delete":
        if target.is_file():
            target.unlink()
            return {"deleted": safe}
        return {"deleted": None, "message": "not found"}
    raise ValueError(f"unknown checkpoint action: {action!r}")


# ---------------------------------------------------------------------------
# Standard recipes (hi3d-api compatible + bugfixes)
# ---------------------------------------------------------------------------
@mutating
def op_scale_to_size(size_mm=None, size_m=None, axis="max", object=None, apply=True, **_):
    objs = mesh_objects(object)
    _, _, lo, hi = scene_bounds(objs)
    dims = [hi.x - lo.x, hi.y - lo.y, hi.z - lo.z]
    cur = max(dims) if axis == "max" else dims["xyz".index(axis)]
    target = float(size_m) if size_m is not None else float(size_mm) / 1000.0
    if cur <= 0:
        raise ValueError("object has zero size")
    factor = target / cur
    for o in objs:
        o.scale = [s * factor for s in o.scale]
    if apply:
        apply_transforms(objs)
    return {"scale_factor": round(factor, 6), "target_m": target, "axis": axis}


@mutating
def op_center(center=True, floor=True, origin="bottom", object=None, **_):
    from mathutils import Matrix, Vector

    bpy = bpy_mod()
    objs = mesh_objects(object)
    c, _, lo, _ = scene_bounds(objs)
    shift = Vector((0, 0, 0))
    if center:
        shift.x, shift.y = -c.x, -c.y
        shift.z = -lo.z if floor else -c.z
    elif floor:
        shift.z = -lo.z
    for o in objs:
        o.location = o.location + shift
    apply_transforms(objs, location=True)

    # Fixed origin="bottom": shift mesh data so the object's local origin sits at XY center & Z min
    if origin in ("bottom", "center"):
        for o in objs:
            oc, _, olo, _ = scene_bounds([o])
            target_world = Vector((oc.x, oc.y, olo.z if origin == "bottom" else oc.z))
            delta = target_world - o.location
            if delta.length > 1e-7:
                inv = o.matrix_world.inverted()
                local_delta = (inv @ target_world) - (inv @ o.location)
                o.data.transform(Matrix.Translation(-local_delta))
                o.location = target_world
                o.data.update()
        bpy.context.view_layer.update()
    return {"shift_m": [round(shift.x, 4), round(shift.y, 4), round(shift.z, 4)], "origin": origin}


@mutating
def op_transform(object=None, translate=None, rotate_deg=None, scale=None, apply=True, **_):
    objs = mesh_objects(object)
    switched = []
    for o in objs:
        if translate:
            o.location = [a + b for a, b in zip(o.location, translate)]
        if rotate_deg:
            if o.rotation_mode != "XYZ":
                switched.append({"object": o.name, "from": o.rotation_mode})
                o.rotation_mode = "XYZ"
            o.rotation_euler = [a + math.radians(b) for a, b in zip(o.rotation_euler, rotate_deg)]
        if scale is not None:
            s = [scale] * 3 if isinstance(scale, (int, float)) else scale
            o.scale = [a * b for a, b in zip(o.scale, s)]
    bpy_mod().context.view_layer.update()
    if apply:
        apply_transforms(objs, location=True)
    return {"rotation_mode_switched": switched} if switched else {}


@mutating
def op_decimate(target_faces=None, ratio=None, method="collapse", symmetry=False, object=None, **_):
    bpy = bpy_mod()
    objs = mesh_objects(object)
    # Blender's COLLAPSE decimate ratio is relative to triangulated face count (not n-gon polygon count)
    total_polys = sum(len(o.data.polygons) for o in objs) or 1
    if method == "collapse":
        total_tris = 0
        for o in objs:
            if len(o.data.polygons) <= 500_000:
                o.data.calc_loop_triangles()
                total_tris += len(o.data.loop_triangles)
            else:
                total_tris += len(o.data.polygons)
        base_count = total_tris or total_polys
    else:
        base_count = total_polys
    if ratio is None:
        if not target_faces:
            raise ValueError("target_faces or ratio required")
        ratio = min(1.0, max(0.001, float(target_faces) / base_count))
    for o in objs:
        bpy.context.view_layer.objects.active = o
        mod = o.modifiers.new("hi3d_decimate", "DECIMATE")
        if method == "planar":
            mod.decimate_type = "DISSOLVE"
            mod.angle_limit = math.radians(5)
        else:
            mod.decimate_type = "COLLAPSE"
            mod.ratio = float(ratio)
            mod.use_collapse_triangulate = True
            mod.use_symmetry = bool(symmetry)
            try:
                mod.use_dissolve_boundaries = False
            except Exception:
                pass
        bpy.ops.object.modifier_apply(modifier=mod.name)
    after = sum(len(o.data.polygons) for o in objs)
    return {"ratio": round(float(ratio), 4), "achieved_ratio": round(after / base_count, 4)}


@mutating
def op_repair(
    merge_distance=None,
    fill_holes=True,
    max_hole_sides=0,
    recalc_normals=True,
    delete_loose=True,
    dissolve_degenerate=True,
    triangulate=False,
    object=None,
    **_,
):
    import bmesh
    import bpy

    fixes, skipped, steps = [], [], []

    def nm(bm):
        return sum(1 for e in bm.edges if not e.is_manifold)

    for o in mesh_objects(object):
        me = o.data
        bm = bmesh.new()
        bm.from_mesh(me)
        size = max(o.dimensions) or 1.0
        dist = float(merge_distance) if merge_distance is not None else size * 1e-5
        plan = []
        if dist > 0:
            plan.append(("remove_doubles", lambda b: bmesh.ops.remove_doubles(b, verts=b.verts, dist=dist)))
        if dissolve_degenerate:
            plan.append(
                (
                    "dissolve_degenerate",
                    lambda b: bmesh.ops.dissolve_degenerate(
                        b, dist=min(dist, 1e-6) if dist > 0 else 1e-6, edges=b.edges
                    ),
                )
            )
        if delete_loose:

            def _loose(b):
                lv = [v for v in b.verts if not v.link_edges]
                le = [e for e in b.edges if not e.link_faces]
                if lv:
                    bmesh.ops.delete(b, geom=lv, context="VERTS")
                if le:
                    bmesh.ops.delete(b, geom=le, context="EDGES")

            plan.append(("delete_loose", _loose))
        if fill_holes:

            def _fill(b):
                boundary = [e for e in b.edges if e.is_boundary]
                if boundary:
                    bmesh.ops.holes_fill(b, edges=boundary, sides=int(max_hole_sides or 0))

            plan.append(("fill_holes", _fill))
        if recalc_normals:
            plan.append(("recalc_normals", lambda b: bmesh.ops.recalc_face_normals(b, faces=b.faces)))
        if triangulate:
            plan.append(("triangulate", lambda b: bmesh.ops.triangulate(b, faces=b.faces)))

        before = nm(bm)
        for name, fn in plan:
            trial = bm.copy()
            try:
                fn(trial)
                after = nm(trial)
            except Exception as e:
                trial.free()
                skipped.append(name)
                steps.append({"object": o.name, "step": name, "error": str(e)[:200]})
                continue
            if after > before:
                trial.free()
                skipped.append(name)
                steps.append(
                    {
                        "object": o.name,
                        "step": name,
                        "non_manifold_before": before,
                        "non_manifold_after": after,
                        "applied": False,
                    }
                )
            else:
                bm.free()
                bm = trial
                fixes.append(name)
                steps.append(
                    {
                        "object": o.name,
                        "step": name,
                        "non_manifold_before": before,
                        "non_manifold_after": after,
                        "applied": True,
                    }
                )
                before = after
        bm.to_mesh(me)
        bm.free()
        me.update()
    bpy.context.view_layer.update()
    return {
        "fixes": sorted(set(fixes)),
        "skipped": sorted(set(skipped)),
        "merge_distance_m": None if merge_distance is None else float(merge_distance),
        "steps": steps,
    }


@mutating
def op_split_loose(min_faces=50, keep="all", n=None, rename_prefix=None, object=None, **_):
    bpy = bpy_mod()
    objs = mesh_objects(object)
    untouched = {o.as_pointer() for o in mesh_objects() if o not in objs}
    select_only(objs)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.separate(type="LOOSE")
    bpy.ops.object.mode_set(mode="OBJECT")
    parts = sorted((o for o in mesh_objects() if o.as_pointer() not in untouched), key=lambda o: -len(o.data.polygons))
    removed = 0
    for o in list(parts):
        if len(o.data.polygons) < int(min_faces):
            bpy.data.objects.remove(o, do_unlink=True)
            removed += 1
    parts = sorted((o for o in mesh_objects() if o.as_pointer() not in untouched), key=lambda o: -len(o.data.polygons))
    if keep == "largest":
        for o in parts[1:]:
            bpy.data.objects.remove(o, do_unlink=True)
    elif keep == "top_n" and n:
        for o in parts[int(n) :]:
            bpy.data.objects.remove(o, do_unlink=True)
    parts = sorted((o for o in mesh_objects() if o.as_pointer() not in untouched), key=lambda o: -len(o.data.polygons))
    if rename_prefix:
        for i, o in enumerate(parts):
            o.name = f"{rename_prefix}{i + 1}"
    return {
        "parts": [
            {
                "name": o.name,
                "faces": len(o.data.polygons),
                "dimensions_mm": [round(d * 1000, 1) for d in o.dimensions],
            }
            for o in parts
        ],
        "removed_small": removed,
    }


@mutating
def op_join(names=None, target_name=None, **_):
    bpy = bpy_mod()
    objs = [o for o in mesh_objects() if not names or o.name in names]
    if len(objs) < 2:
        return {"joined": [o.name for o in objs]}
    select_only(objs)
    bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    if target_name:
        o.name = target_name
    return {"joined": o.name}


@mutating
def op_delete_objects(names, **_):
    bpy = bpy_mod()
    gone = []
    for o in [o for o in mesh_objects() if o.name in names]:
        gone.append(o.name)
        bpy.data.objects.remove(o, do_unlink=True)
    return {"deleted": gone}


@mutating
def op_apply_modifiers(object=None, **_):
    bpy = bpy_mod()
    applied = []
    for o in mesh_objects(object):
        bpy.context.view_layer.objects.active = o
        for m in list(o.modifiers):
            bpy.ops.object.modifier_apply(modifier=m.name)
            applied.append(f"{o.name}:{m.name}")
    return {"applied": applied}


def _apply_boolean(target_obj, cutter_obj, operation: str = "DIFFERENCE", solver: str = "EXACT") -> None:
    bpy = bpy_mod()
    bpy.context.view_layer.objects.active = target_obj
    mod = target_obj.modifiers.new("hi3d_bool", "BOOLEAN")
    mod.operation = operation
    mod.object = cutter_obj
    for cand in (solver, "MANIFOLD", "EXACT", "FLOAT", "FAST"):
        try:
            mod.solver = cand
            break
        except Exception:
            continue
    bpy.ops.object.modifier_apply(modifier=mod.name)


def _find_lowest_surface_xy(obj):
    """Find a solid bottom surface XY coordinate (avoids placing drain holes in empty gaps between feet)."""
    from mathutils import Vector

    mw = obj.matrix_world
    me = obj.data
    if not me.polygons:
        c, _, lo, _ = scene_bounds([obj])
        return c.x, c.y, lo.z
    # Rank downward-facing polygons near the lowest Z
    candidates = []
    min_z = 1e30
    for p in me.polygons:
        w = mw @ p.center
        if w.z < min_z:
            min_z = w.z
        candidates.append((w, p.area))
    band = min_z + max(0.003, obj.dimensions.z * 0.04)
    near_bottom = [(w, a) for w, a in candidates if w.z <= band]
    if not near_bottom:
        c, _, lo, _ = scene_bounds([obj])
        return c.x, c.y, lo.z
    # Pick the largest/most central face near the bottom so the hole lands squarely on solid geometry
    best_w, _ = max(near_bottom, key=lambda item: item[1])
    return best_w.x, best_w.y, min_z


@mutating
def op_hollow(wall_thickness_mm=2.0, even_offset=False, drain_hole_mm=0.0, drain_hole_pos=None, object=None, **_):
    bpy = bpy_mod()
    warn = []
    rolled_back = []
    drain_holes = []

    def mesh_dims(ob):
        n = len(ob.data.vertices)
        if not n:
            return [0.0, 0.0, 0.0]
        buf = array.array("f", [0.0]) * (n * 3)
        ob.data.vertices.foreach_get("co", buf)
        xs, ys, zs = buf[0::3], buf[1::3], buf[2::3]
        return [
            (max(xs) - min(xs)) * abs(ob.scale[0]),
            (max(ys) - min(ys)) * abs(ob.scale[1]),
            (max(zs) - min(zs)) * abs(ob.scale[2]),
        ]

    for o in mesh_objects(object):
        dims_before = mesh_dims(o)
        backup = o.data.copy()
        bpy.context.view_layer.objects.active = o
        mod = o.modifiers.new("hi3d_solidify", "SOLIDIFY")
        mod.thickness = -float(wall_thickness_mm) / 1000.0
        mod.offset = 1.0
        mod.use_even_offset = bool(even_offset)
        mod.use_rim = False
        bpy.ops.object.modifier_apply(modifier=mod.name)

        wall_m = float(wall_thickness_mm) / 1000.0
        dims_after = mesh_dims(o)
        growth = [(d1 - d0) for d0, d1 in zip(dims_before, dims_after)]
        limit = [max(0.02 * d0, 2.0 * wall_m) for d0 in dims_before]
        if any(g > lim for g, lim in zip(growth, limit)):
            grew = max((g / d0) if d0 else 0.0 for g, d0 in zip(growth, dims_before))
            bad = o.data
            o.data = backup
            bpy.data.meshes.remove(bad)
            bpy.context.view_layer.update()
            rolled_back.append({"object": o.name, "growth": round(grew, 3)})
            warn.append(f"{o.name}: solidify enlarged bounding box by {grew * 100:.0f}%; rolled back.")
        else:
            bpy.data.meshes.remove(backup)
            bpy.context.view_layer.update()
            if float(drain_hole_mm or 0.0) > 0:
                if drain_hole_pos and len(drain_hole_pos) >= 2:
                    _, _, lo, _ = scene_bounds([o])
                    hx, hy, hz = float(drain_hole_pos[0]), float(drain_hole_pos[1]), lo.z
                else:
                    hx, hy, hz = _find_lowest_surface_xy(o)
                r_m = (float(drain_hole_mm) / 2.0) / 1000.0
                depth_m = max(wall_m * 4.0, 0.008)
                bpy.ops.mesh.primitive_cylinder_add(
                    vertices=32,
                    radius=r_m,
                    depth=depth_m,
                    location=(hx, hy, hz + depth_m * 0.25),
                )
                cutter = bpy.context.active_object
                cutter.name = "_hi3d_drain_cutter"
                try:
                    _apply_boolean(o, cutter, "DIFFERENCE")
                    drain_holes.append(
                        {
                            "object": o.name,
                            "diameter_mm": float(drain_hole_mm),
                            "position_mm": [round(hx * 1000, 1), round(hy * 1000, 1), round(hz * 1000, 1)],
                        }
                    )
                finally:
                    bpy.data.objects.remove(cutter, do_unlink=True)
    return {
        "wall_thickness_mm": wall_thickness_mm,
        "even_offset": bool(even_offset),
        "drain_holes": drain_holes,
        "rolled_back": rolled_back,
        "warnings": warn,
    }


# ---------------------------------------------------------------------------
# Advanced 3D Print, Maker & Game-Dev Ops (0 credits!)
# ---------------------------------------------------------------------------
PRINTER_BEDS_MM = {
    "bambu_a1_mini": (180, 180, 180),
    "bambu_a1": (256, 256, 256),
    "bambu_p1s": (256, 256, 256),
    "bambu_x1c": (256, 256, 256),
    "prusa_mk4s": (250, 210, 220),
    "elegoo_mars5": (153, 77, 165),
    "elegoo_saturn4": (218, 122, 220),
}

MATERIAL_DENSITY_G_CM3 = {
    "pla": 1.24,
    "petg": 1.27,
    "abs": 1.04,
    "resin": 1.15,
}


def op_print_audit(overhang_deg=45.0, infill_percent=15.0, object=None, **_):
    import bmesh

    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects in scene")

    thresh_z = -math.sin(math.radians(float(overhang_deg)))
    total_area_m2 = 0.0
    overhang_area_m2 = 0.0
    overhang_faces = 0
    total_faces = 0
    total_nm = 0
    total_boundary = 0
    total_vol_cm3 = 0.0
    all_watertight = True

    _, _, lo, hi = scene_bounds(objs)
    bed_band_z = lo.z + 0.0006
    bed_contact_area_m2 = 0.0

    for o in objs:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bm.transform(o.matrix_world)
        bm.normal_update()
        nm = sum(1 for e in bm.edges if not e.is_manifold)
        bd = sum(1 for e in bm.edges if e.is_boundary)
        wt = nm == 0 and bd == 0 and len(bm.faces) > 0
        all_watertight = all_watertight and wt
        total_nm += nm
        total_boundary += bd
        if wt:
            total_vol_cm3 += bm.calc_volume(signed=False) * 1e6
        for f in bm.faces:
            total_faces += 1
            area = f.calc_area()
            total_area_m2 += area
            if f.normal.z < thresh_z:
                # Faces resting directly on the build plate (Z == lo.z) provide bed adhesion, not overhang!
                if f.normal.z < -0.95 and f.calc_center_median().z <= bed_band_z:
                    bed_contact_area_m2 += area
                else:
                    overhang_faces += 1
                    overhang_area_m2 += area
        bm.free()

    dims_mm = [round((hi.x - lo.x) * 1000, 1), round((hi.y - lo.y) * 1000, 1), round((hi.z - lo.z) * 1000, 1)]
    overhang_pct = round((overhang_area_m2 / total_area_m2) * 100.0, 2) if total_area_m2 > 0 else 0.0
    effective_fill = min(1.0, max(0.15, 0.25 + 0.75 * (float(infill_percent) / 100.0)))

    weights_g = {
        mat: round(total_vol_cm3 * dens * (1.0 if mat == "resin" else effective_fill), 1)
        for mat, dens in MATERIAL_DENSITY_G_CM3.items()
    }
    printer_fit = {
        p: all(d <= bed for d, bed in zip(dims_mm, dims_bed))
        for p, dims_bed in PRINTER_BEDS_MM.items()
    }

    issues = []
    score = 100
    if not all_watertight:
        issues.append(f"Mesh not watertight (non_manifold={total_nm}, boundary={total_boundary}); run blender_repair or retopology(mode='voxel').")
        score -= 35
    if overhang_pct > 15.0:
        issues.append(f"{overhang_pct}% surface exceeds {overhang_deg}° overhang; enable tree supports, rotate via blender_lay_flat, or split_model.")
        score -= 20
    elif overhang_pct > 5.0:
        issues.append(f"{overhang_pct}% moderate overhangs (>{overhang_deg}°); light supports recommended.")
        score -= 8
    if max(dims_mm) < 10.0:
        issues.append(f"Very small dimensions ({dims_mm} mm) — check scale with blender_scale_to_size.")
        score -= 15
    if max(dims_mm) > 256.0:
        issues.append(f"Exceeds 256 mm standard bed ({dims_mm} mm); scale down or use split_model.")
        score -= 15
    if abs(lo.z) > 0.0005:
        issues.append(f"Bottom sits at Z={round(lo.z * 1000, 2)} mm (not on bed Z=0); run blender_center(floor=True).")
        score -= 5

    return {
        "printable_score": max(0, score),
        "is_watertight": all_watertight,
        "non_manifold_edges": total_nm,
        "boundary_edges": total_boundary,
        "dimensions_mm": dims_mm,
        "volume_cm3": round(total_vol_cm3, 2),
        "surface_area_cm2": round(total_area_m2 * 1e4, 2),
        "overhang_deg": float(overhang_deg),
        "overhang_faces": overhang_faces,
        "overhang_area_percent": overhang_pct,
        "estimated_weight_g": weights_g,
        "printer_fit": printer_fit,
        "issues": issues,
    }


def _gaussian_blur_2d(arr, radius: int):
    import numpy as np

    r = int(radius)
    if r <= 0:
        return arr
    sigma = max(0.5, r / 2.0)
    xs = np.arange(-r, r + 1, dtype=np.float32)
    kernel = np.exp(-0.5 * (xs / sigma) ** 2)
    kernel /= kernel.sum()

    def _convolve_axis(a, axis: int):
        pad_width = [(0, 0), (0, 0)]
        pad_width[axis] = (r, r)
        padded = np.pad(a, pad_width, mode="edge")
        out = np.zeros_like(a, dtype=np.float32)
        for i, w in enumerate(kernel):
            if axis == 0:
                out += w * padded[i : i + a.shape[0], :]
            else:
                out += w * padded[:, i : i + a.shape[1]]
        return out

    return _convolve_axis(_convolve_axis(arr.astype(np.float32), 0), 1)


@mutating
def op_image_to_relief(
    image_path,
    depth_map_path=None,
    width_mm=100.0,
    thickness_base_mm=3.0,
    height_relief_mm=5.0,
    sculpmode="emboss",
    shape_base="rect",
    rmbg=True,
    bg_tolerance=0.12,
    invert=False,
    smooth_radius=1,
    resolution=256,
    clear_scene=True,
    name="Relief",
    export_path=None,
    export_format=None,
    **_,
):
    """Build a 100% watertight solid 3D relief mesh from an image or neural depth map (0 credits)."""
    bpy = bpy_mod()
    import numpy as np

    img_path = os.path.abspath(image_path)
    if not os.path.isfile(img_path):
        raise FileNotFoundError(img_path)

    img = bpy.data.images.load(img_path, check_existing=False)
    try:
        src_w, src_h = img.size[0], img.size[1]
        if src_w <= 0 or src_h <= 0:
            raise ValueError(f"Failed to decode image pixels: {img_path}")
        max_dim = max(32, min(int(resolution), 1024))
        if shape_base in ("square", "circle"):
            gw = gh = max_dim
        else:
            if src_w >= src_h:
                gw = max_dim
                gh = max(32, int(round(max_dim * (src_h / src_w))))
            else:
                gh = max_dim
                gw = max(32, int(round(max_dim * (src_w / src_h))))

        img.scale(gw, gh)
        pix = np.empty(gw * gh * 4, dtype=np.float32)
        img.pixels.foreach_get(pix)
        rgba = pix.reshape((gh, gw, 4))
    finally:
        bpy.data.images.remove(img)

    rgb = rgba[:, :, :3]
    alpha = rgba[:, :, 3]

    if depth_map_path and os.path.isfile(os.path.abspath(depth_map_path)):
        d_img = bpy.data.images.load(os.path.abspath(depth_map_path), check_existing=False)
        try:
            d_img.scale(gw, gh)
            dpix = np.empty(gw * gh * 4, dtype=np.float32)
            d_img.pixels.foreach_get(dpix)
            drgba = dpix.reshape((gh, gw, 4))
            lum = drgba[:, :, 0]
        finally:
            bpy.data.images.remove(d_img)
    else:
        # Perceptual luminance
        lum = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]

    def _border_flood_fg_mask(rgb_arr, tol: float):
        """Build foreground mask via gradient-aware border flood-fill.

        Handles studio gradient backdrops (dark top -> light floor) by following smooth
        neighbor-to-neighbor transitions from border seeds while stopping cleanly at subject edges.
        """
        from collections import deque

        h, w, _ = rgb_arr.shape
        # Per-row left/right border reference handles vertical studio gradients cleanly
        row_bg = 0.5 * (rgb_arr[:, 0, :] + rgb_arr[:, w - 1, :])
        global_border = np.concatenate([rgb_arr[0, :], rgb_arr[-1, :], rgb_arr[:, 0], rgb_arr[:, -1]], axis=0)
        global_bg = np.median(global_border, axis=0)

        tol_f = float(tol)
        step_tol = min(0.06, tol_f * 0.5)
        max_row_tol = max(tol_f * 1.6, 0.22)

        bg_visited = np.zeros((h, w), dtype=bool)
        q = deque()

        def _seed(y: int, x: int) -> None:
            if not bg_visited[y, x]:
                bg_visited[y, x] = True
                q.append((y, x))

        # Seed all outer border pixels that resemble either their row's edge or global border
        for x in range(w):
            if np.linalg.norm(rgb_arr[0, x] - row_bg[0]) <= max_row_tol or np.linalg.norm(rgb_arr[0, x] - global_bg) <= max_row_tol:
                _seed(0, x)
            if np.linalg.norm(rgb_arr[h - 1, x] - row_bg[h - 1]) <= max_row_tol or np.linalg.norm(rgb_arr[h - 1, x] - global_bg) <= max_row_tol:
                _seed(h - 1, x)
        for y in range(1, h - 1):
            _seed(y, 0)
            _seed(y, w - 1)

        while q:
            cy, cx = q.popleft()
            cur = rgb_arr[cy, cx]
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < h and 0 <= nx < w and not bg_visited[ny, nx]:
                    nxt = rgb_arr[ny, nx]
                    # Accept pixel if close to its row's backdrop OR smoothly continuing a gradient from parent
                    d_row = float(np.linalg.norm(nxt - row_bg[ny]))
                    d_step = float(np.linalg.norm(nxt - cur))
                    if d_row <= tol_f or (d_step <= step_tol and d_row <= max_row_tol):
                        bg_visited[ny, nx] = True
                        q.append((ny, nx))

        fg_bool = ~bg_visited
        # Despeckle: drop tiny isolated foreground islands (e.g. bokeh spots or studio dust)
        seen = np.zeros((h, w), dtype=bool)
        islands = []
        for sy in range(h):
            for sx in range(w):
                if fg_bool[sy, sx] and not seen[sy, sx]:
                    comp = []
                    dq = deque([(sy, sx)])
                    seen[sy, sx] = True
                    while dq:
                        cy, cx = dq.popleft()
                        comp.append((cy, cx))
                        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                            if 0 <= ny < h and 0 <= nx < w and fg_bool[ny, nx] and not seen[ny, nx]:
                                seen[ny, nx] = True
                                dq.append((ny, nx))
                    islands.append(comp)
        if islands:
            largest = max(len(c) for c in islands)
            min_keep = max(16, int(0.004 * h * w), int(0.03 * largest))
            cleaned = np.zeros((h, w), dtype=bool)
            for comp in islands:
                if len(comp) >= min_keep:
                    ys, xs = zip(*comp)
                    cleaned[ys, xs] = True
            fg_bool = cleaned
        return fg_bool

    # Optional background suppression (alpha or border-connected flood-fill)
    if rmbg:
        if float(alpha.min()) < 0.95:
            fg_mask = alpha > 0.2
        else:
            fg_mask = _border_flood_fg_mask(rgb, float(bg_tolerance))
        # Normalize foreground height to [0.15, 1.0], background to 0.0, with soft silhouette feather
        if np.any(fg_mask):
            fg_vals = lum[fg_mask]
            lo_v, hi_v = float(fg_vals.min()), float(fg_vals.max())
            span = max(hi_v - lo_v, 1e-5)
            norm = np.clip((lum - lo_v) / span, 0.0, 1.0)
            soft_mask = _gaussian_blur_2d(fg_mask.astype(np.float32), 2)
            height_norm = soft_mask * (0.15 + 0.85 * norm)
        else:
            height_norm = lum
    else:
        lo_v, hi_v = float(lum.min()), float(lum.max())
        height_norm = (lum - lo_v) / max(hi_v - lo_v, 1e-5)

    if invert:
        height_norm = 1.0 - height_norm
    if int(smooth_radius) > 0:
        height_norm = _gaussian_blur_2d(height_norm, int(smooth_radius))
    height_norm = np.clip(height_norm, 0.0, 1.0)

    w_m = float(width_mm) / 1000.0
    if shape_base == "oval":
        # Preserve non-square aspect ratio; for square inputs use a classic 1 : 1.25 portrait oval
        aspect = (gh / gw) if abs((gh / gw) - 1.0) > 0.05 else 1.25
        h_m = w_m * aspect
    elif shape_base == "rect":
        h_m = w_m * (gh / gw)
    else:
        h_m = w_m
    base_m = max(0.2, float(thickness_base_mm)) / 1000.0
    rel_m = max(0.1, float(height_relief_mm)) / 1000.0

    if sculpmode == "engrave":
        # Full block thickness = base + relief; brighter regions carved down
        z_top = base_m + rel_m * (1.0 - height_norm)
    else:
        z_top = base_m + rel_m * height_norm

    if clear_scene:
        bpy.ops.wm.read_factory_settings(use_empty=True)

    # Build watertight closed grid mesh (top grid + bottom grid + 4 side walls)
    xs = np.linspace(-w_m / 2.0, w_m / 2.0, gw, dtype=np.float32)
    ys = np.linspace(-h_m / 2.0, h_m / 2.0, gh, dtype=np.float32)
    gx, gy = np.meshgrid(xs, ys)

    if shape_base in ("circle", "oval"):
        # Warp square grid cleanly onto a disc or ellipse using elliptical grid mapping (watertight & quad-pure!)
        u = np.linspace(-1.0, 1.0, gw, dtype=np.float32)
        v = np.linspace(-1.0, 1.0, gh, dtype=np.float32)
        uu, vv = np.meshgrid(u, v)
        rx_m = w_m / 2.0
        ry_m = (h_m / 2.0) if shape_base == "oval" else rx_m
        gx = rx_m * uu * np.sqrt(np.clip(1.0 - 0.5 * vv * vv, 0.0, 1.0))
        gy = ry_m * vv * np.sqrt(np.clip(1.0 - 0.5 * uu * uu, 0.0, 1.0))

    n_grid = gw * gh
    top_verts = np.stack([gx.ravel(), gy.ravel(), z_top.ravel()], axis=1)
    bot_verts = np.stack([gx.ravel(), gy.ravel(), np.zeros(n_grid, dtype=np.float32)], axis=1)
    all_verts = np.vstack([top_verts, bot_verts])

    faces = []
    # Top faces (CCW facing +Z)
    for j in range(gh - 1):
        row = j * gw
        nxt = (j + 1) * gw
        for i in range(gw - 1):
            faces.append((row + i, row + i + 1, nxt + i + 1, nxt + i))
    # Bottom faces (CW from top -> facing -Z)
    for j in range(gh - 1):
        row = n_grid + j * gw
        nxt = n_grid + (j + 1) * gw
        for i in range(gw - 1):
            faces.append((row + i, nxt + i, nxt + i + 1, row + i + 1))
    # 4 perimeter walls stitching top to bottom
    for i in range(gw - 1):
        # Bottom edge (j=0)
        faces.append((i, n_grid + i, n_grid + i + 1, i + 1))
        # Top edge (j=gh-1)
        t0 = (gh - 1) * gw + i
        faces.append((t0 + 1, n_grid + t0 + 1, n_grid + t0, t0))
    for j in range(gh - 1):
        # Left edge (i=0)
        l0 = j * gw
        l1 = (j + 1) * gw
        faces.append((l1, n_grid + l1, n_grid + l0, l0))
        # Right edge (i=gw-1)
        r0 = j * gw + (gw - 1)
        r1 = (j + 1) * gw + (gw - 1)
        faces.append((r0, n_grid + r0, n_grid + r1, r1))

    me = bpy.data.meshes.new(name)
    me.from_pydata(all_verts.tolist(), [], faces)
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    mat = _make_principled_material(f"{name}_Mat", (0.85, 0.82, 0.78), roughness=0.45)
    me.materials.append(mat)

    exported = None
    if export_path:
        fmt = (export_format or os.path.splitext(export_path)[1].lstrip(".") or "stl").lower()
        if fmt in ("png", "exr"):
            # Save heightmap directly
            hm = bpy.data.images.new("_hi3d_heightmap", width=gw, height=gh, alpha=False, float_buffer=(fmt == "exr"))
            rgba_out = np.ones((gh, gw, 4), dtype=np.float32)
            rgba_out[:, :, 0] = height_norm
            rgba_out[:, :, 1] = height_norm
            rgba_out[:, :, 2] = height_norm
            hm.pixels.foreach_set(rgba_out.ravel())
            out_abs = os.path.abspath(export_path)
            os.makedirs(os.path.dirname(out_abs), exist_ok=True)
            hm.filepath_raw = out_abs
            hm.file_format = "OPEN_EXR" if fmt == "exr" else "PNG"
            hm.save()
            bpy.data.images.remove(hm)
            exported = {"path": out_abs, "bytes": os.path.getsize(out_abs), "format": fmt}
        else:
            exported = op_export(export_path, format=fmt, objects=[obj.name])

    return {
        "object": obj.name,
        "grid": [gw, gh],
        "sculpmode": sculpmode,
        "shape_base": shape_base,
        "width_mm": float(width_mm),
        "thickness_base_mm": float(thickness_base_mm),
        "height_relief_mm": float(height_relief_mm),
        "exported": exported,
    }


def _create_joint_solid(joint_type: str, axis: str, center, radius_m: float, length_m: float, clearance_m: float = 0.0):
    """Create a positive (clearance=0) or negative (clearance>0) connector solid aligned to `axis`."""
    bpy = bpy_mod()
    from mathutils import Euler

    r = max(0.001, radius_m + clearance_m)
    L = max(0.002, length_m + clearance_m * 2.0)

    rot_map = {
        "z": Euler((0, 0, 0), "XYZ"),
        "x": Euler((0, math.pi / 2.0, 0), "XYZ"),
        "y": Euler((math.pi / 2.0, 0, 0), "XYZ"),
    }
    rot = rot_map[axis]

    if joint_type == "pin":
        bpy.ops.mesh.primitive_cylinder_add(vertices=28, radius=r, depth=L, location=center, rotation=rot)
        return bpy.context.active_object
    if joint_type == "magnet":
        # Cylindrical pocket for a standard disc magnet
        bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=r, depth=L, location=center, rotation=rot)
        return bpy.context.active_object
    if joint_type == "ball":
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=r, location=center)
        sphere = bpy.context.active_object
        # Add stem neck into the cut plane
        bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=r * 0.65, depth=L, location=center, rotation=rot)
        stem = bpy.context.active_object
        select_only([sphere, stem])
        bpy.ops.object.join()
        return bpy.context.view_layer.objects.active
    if joint_type == "dovetail":
        # Trapezoidal prism along the cut axis
        import bmesh

        bm = bmesh.new()
        w1 = r * 0.7
        w2 = r * 1.25
        d = r * 0.85
        h = L / 2.0
        v_bot = [
            bm.verts.new((-w1, -d, -h)),
            bm.verts.new((w1, -d, -h)),
            bm.verts.new((w1, d, -h)),
            bm.verts.new((-w1, d, -h)),
        ]
        v_top = [
            bm.verts.new((-w2, -d, h)),
            bm.verts.new((w2, -d, h)),
            bm.verts.new((w2, d, h)),
            bm.verts.new((-w2, d, h)),
        ]
        bm.faces.new(v_bot[::-1])
        bm.faces.new(v_top)
        for i in range(4):
            j = (i + 1) % 4
            bm.faces.new((v_bot[i], v_bot[j], v_top[j], v_top[i]))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        me = bpy.data.meshes.new("_hi3d_dovetail")
        bm.to_mesh(me)
        bm.free()
        obj = bpy.data.objects.new("_hi3d_dovetail", me)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = center
        obj.rotation_euler = rot
        return obj
    raise ValueError(f"Unknown joint type: {joint_type!r}")


def _cross_section_islands(obj, plane_co, plane_no):
    """Intersect mesh with cut plane and return [(centroid_world, approx_radius_m), ...] of solid cross-sections."""
    import bmesh
    from mathutils import Vector

    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.transform(obj.matrix_world)
    res = bmesh.ops.bisect_plane(
        bm,
        geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
        plane_co=plane_co,
        plane_no=plane_no,
        use_snap_center=False,
        clear_inner=False,
        clear_outer=False,
    )
    cut_verts = {g for g in res.get("geom_cut", []) if isinstance(g, bmesh.types.BMVert)}
    cut_edges = {g for g in res.get("geom_cut", []) if isinstance(g, bmesh.types.BMEdge)}

    # Group cut_verts into connected cross-section loops/islands
    adj: dict = {v: [] for v in cut_verts}
    for e in cut_edges:
        v1, v2 = e.verts[0], e.verts[1]
        if v1 in adj and v2 in adj:
            adj[v1].append(v2)
            adj[v2].append(v1)

    seen = set()
    islands = []
    for v0 in cut_verts:
        if v0 in seen:
            continue
        comp = []
        stack = [v0]
        seen.add(v0)
        while stack:
            v = stack.pop()
            comp.append(v.co.copy())
            for nb in adj.get(v, ()):
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        if len(comp) < 3:
            continue
        centroid = sum(comp, Vector((0, 0, 0))) / len(comp)
        dists = [(p - centroid).length for p in comp]
        # Use conservative inner radius (min/median distance) so joints never poke through thin walls
        dists.sort()
        inner_r = dists[max(0, len(dists) // 4)]
        islands.append((centroid, inner_r, len(comp)))

    bm.free()
    islands.sort(key=lambda item: (-item[1], -item[2]))
    return [(c, r) for c, r, _ in islands]


def _make_oriented_halfspace_box(plane_co, plane_no, keep_positive: bool, size_m: float):
    """Create a large half-space cutting box aligned to an arbitrary cut plane normal."""
    bpy = bpy_mod()
    from mathutils import Vector

    n = Vector(plane_no).normalized()
    q = Vector((0, 0, 1)).rotation_difference(n)
    half = max(0.05, size_m * 2.5)
    offset = n * (half / 2.0 if keep_positive else -half / 2.0)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=Vector(plane_co) + offset)
    box = bpy.context.active_object
    box.rotation_mode = "QUATERNION"
    box.rotation_quaternion = q
    box.scale = (half * 2.0, half * 2.0, half)
    apply_transforms([box], rotation=True, scale=True)
    return box


def _create_oriented_joint_solid(joint_type: str, plane_no, center, radius_m: float, length_m: float, clearance_m: float = 0.0):
    from mathutils import Vector

    obj = _create_joint_solid(joint_type, "z", center, radius_m, length_m, clearance_m=clearance_m)
    n = Vector(plane_no).normalized()
    q = Vector((0, 0, 1)).rotation_difference(n)
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = q
    bpy_mod().context.view_layer.update()
    return obj


def _preview_cut_planes(objs, cut_specs, out_prefix: str, resolution: int = 384):
    """Render translucent red preview planes showing exact cut locations without modifying geometry."""
    bpy = bpy_mod()
    from mathutils import Vector

    _, radius, _, _ = scene_bounds(objs)
    mat = bpy.data.materials.new("_hi3d_cut_preview_mat")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.95, 0.12, 0.12, 1.0)
        if "Alpha" in bsdf.inputs:
            bsdf.inputs["Alpha"].default_value = 0.45
        if "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = (0.95, 0.15, 0.15, 1.0)
            bsdf.inputs["Emission Strength"].default_value = 0.5

    planes = []
    try:
        for idx, (p_co, p_no) in enumerate(cut_specs):
            n = Vector(p_no).normalized()
            q = Vector((0, 0, 1)).rotation_difference(n)
            bpy.ops.mesh.primitive_plane_add(size=radius * 2.4, location=p_co)
            pl = bpy.context.active_object
            pl.name = f"_hi3d_cut_plane_{idx}"
            pl.rotation_mode = "QUATERNION"
            pl.rotation_quaternion = q
            pl.data.materials.append(mat)
            planes.append(pl)
        return op_render(out=out_prefix, views=("iso", "front", "right"), resolution=resolution, samples=16)
    finally:
        for pl in planes:
            bpy.data.objects.remove(pl, do_unlink=True)
        bpy.data.materials.remove(mat)


def op_split_model(
    mode="planar",
    axis="auto",
    parts=2,
    ratio=None,
    plane_rotate_deg=None,
    joint="pin",
    clearance_mm=0.25,
    joint_diameter_mm=None,
    joint_depth_mm=None,
    max_joints_per_cut=2,
    preview_only=False,
    preview_out=None,
    object=None,
    export_dir=None,
    export_format="glb",
    **_,
):
    """Split a model locally into printable parts with real cross-section-aligned 3D boolean connectors (0 credits)."""
    bpy = bpy_mod()
    from mathutils import Euler, Vector

    if mode == "loose":
        res = op_split_loose(object=object, keep="all", min_faces=0)
        res["mode"] = "loose"
        res["exported"] = []
        if export_dir:
            os.makedirs(export_dir, exist_ok=True)
            for part in res["parts"]:
                fp = os.path.join(export_dir, f"{part['name']}.{export_format}")
                res["exported"].append(op_export(fp, format=export_format, objects=[part["name"]]))
        return res
    if mode == "material":
        before = totals()
        objs = mesh_objects(object)
        if not objs:
            raise ValueError("No mesh objects to split")
        target_ptrs = {o.as_pointer() for o in objs}
        untouched = {o.as_pointer() for o in mesh_objects() if o.as_pointer() not in target_ptrs}
        select_only(objs)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.mesh.separate(type="MATERIAL")
        bpy.ops.object.mode_set(mode="OBJECT")
        created = [o for o in mesh_objects() if o.as_pointer() not in untouched]
        exported = []
        if export_dir:
            os.makedirs(export_dir, exist_ok=True)
            for p in created:
                fp = os.path.join(export_dir, f"{p.name}.{export_format}")
                exported.append(op_export(fp, format=export_format, objects=[p.name]))
        _autosave()
        return {
            "before": before,
            "after": totals(),
            "mode": "material",
            "parts": [{"name": p.name, "faces": len(p.data.polygons)} for p in created],
            "exported": exported,
        }

    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects to split")

    before = totals()
    if len(objs) > 1 and not preview_only:
        select_only(objs)
        bpy.ops.object.join()
        target = bpy.context.view_layer.objects.active
    else:
        target = objs[0]

    if not preview_only:
        apply_transforms([target], location=True, rotation=True, scale=True)

    center, radius, lo, hi = scene_bounds([target])
    dims = {"x": hi.x - lo.x, "y": hi.y - lo.y, "z": hi.z - lo.z}
    ax = max(dims, key=lambda k: dims[k]) if axis == "auto" else axis.lower()
    if ax not in ("x", "y", "z"):
        raise ValueError(f"axis must be auto/x/y/z, got {axis!r}")

    base_normal = {"x": Vector((1, 0, 0)), "y": Vector((0, 1, 0)), "z": Vector((0, 0, 1))}[ax]
    if plane_rotate_deg and len(plane_rotate_deg) == 3:
        rot_e = Euler([math.radians(float(a)) for a in plane_rotate_deg], "XYZ")
        plane_no = (rot_e.to_matrix() @ base_normal).normalized()
    else:
        plane_no = base_normal

    n_parts = max(2, min(int(parts), 6))
    lo_a = getattr(lo, ax)
    hi_a = getattr(hi, ax)
    span = hi_a - lo_a
    if ratio is not None and n_parts == 2:
        cut_coords = [lo_a + span * max(0.1, min(0.9, float(ratio)))]
    else:
        cut_coords = [lo_a + span * (i / n_parts) for i in range(1, n_parts)]

    cut_specs = []
    for cut_c in cut_coords:
        p_co = Vector(center)
        setattr(p_co, ax, cut_c)
        cut_specs.append((p_co, plane_no))

    if preview_only:
        out_p = preview_out or os.path.join(os.path.dirname(_session_path or "/tmp/s"), "renders", "split_preview")
        ren = _preview_cut_planes([target], cut_specs, out_p)
        islands_info = []
        for idx, (p_co, p_no) in enumerate(cut_specs):
            isl = _cross_section_islands(target, p_co, p_no)
            islands_info.append(
                {
                    "cut_index": idx + 1,
                    "solid_islands": len(isl),
                    "centroids_mm": [[round(v * 1000, 1) for v in c] for c, _ in isl[: int(max_joints_per_cut)]],
                }
            )
        return {
            "preview_only": True,
            "axis": ax,
            "plane_normal": [round(v, 3) for v in plane_no],
            "cut_coords_mm": [round(c * 1000.0, 2) for c in cut_coords],
            "cross_sections": islands_info,
            "render": ren,
        }

    other_axes = [k for k in ("x", "y", "z") if k != ax]
    min_cross = min(dims[other_axes[0]], dims[other_axes[1]])
    default_rad_m = (float(joint_diameter_mm) / 2000.0) if joint_diameter_mm else max(0.002, min(min_cross * 0.14, 0.008))
    j_len_m = (float(joint_depth_mm) / 1000.0) if joint_depth_mm else max(0.004, min(span / n_parts * 0.28, default_rad_m * 3.0))
    clr_m = max(0.0, float(clearance_mm)) / 1000.0

    base_name = target.name
    remaining = target
    pieces = []
    joints_placed = []

    for idx, (p_co, p_no) in enumerate(cut_specs):
        # Compute real solid cross-section centroids BEFORE slicing!
        islands = _cross_section_islands(remaining, p_co, p_no)
        upper = remaining.copy()
        upper.data = remaining.data.copy()
        bpy.context.scene.collection.objects.link(upper)

        box_hi = _make_oriented_halfspace_box(p_co, p_no, keep_positive=True, size_m=radius * 2.0)
        box_lo = _make_oriented_halfspace_box(p_co, p_no, keep_positive=False, size_m=radius * 2.0)
        try:
            _apply_boolean(remaining, box_hi, "DIFFERENCE")
            _apply_boolean(upper, box_lo, "DIFFERENCE")
        finally:
            bpy.data.objects.remove(box_hi, do_unlink=True)
            bpy.data.objects.remove(box_lo, do_unlink=True)

        remaining.name = f"{base_name}_part_{idx + 1}"
        upper.name = f"{base_name}_part_{idx + 2}"

        if joint != "none":
            chosen = islands[: max(1, int(max_joints_per_cut))] if islands else [(p_co, default_rad_m * 3.0)]
            for j_center, island_r in chosen:
                # Clamp joint radius safely inside this solid cross-section island
                safe_rad = default_rad_m if joint_diameter_mm else max(0.0015, min(default_rad_m, island_r * 0.42))
                if safe_rad < 0.0012:
                    continue
                if joint == "magnet":
                    pocket_a = _create_oriented_joint_solid("magnet", p_no, j_center, safe_rad, j_len_m, clearance_m=clr_m)
                    pocket_b = _create_oriented_joint_solid("magnet", p_no, j_center, safe_rad, j_len_m, clearance_m=clr_m)
                    try:
                        _apply_boolean(remaining, pocket_a, "DIFFERENCE")
                        _apply_boolean(upper, pocket_b, "DIFFERENCE")
                    finally:
                        bpy.data.objects.remove(pocket_a, do_unlink=True)
                        bpy.data.objects.remove(pocket_b, do_unlink=True)
                else:
                    peg = _create_oriented_joint_solid(joint, p_no, j_center, safe_rad, j_len_m, clearance_m=0.0)
                    socket = _create_oriented_joint_solid(joint, p_no, j_center, safe_rad, j_len_m, clearance_m=clr_m)
                    try:
                        _apply_boolean(remaining, peg, "UNION")
                        _apply_boolean(upper, socket, "DIFFERENCE")
                    finally:
                        bpy.data.objects.remove(peg, do_unlink=True)
                        bpy.data.objects.remove(socket, do_unlink=True)
                joints_placed.append(
                    {
                        "cut_index": idx + 1,
                        "type": joint,
                        "center_mm": [round(v * 1000, 1) for v in j_center],
                        "diameter_mm": round(safe_rad * 2000, 2),
                    }
                )

        pieces.append(remaining)
        remaining = upper

    pieces.append(remaining)
    _autosave()

    exported = []
    if export_dir:
        os.makedirs(export_dir, exist_ok=True)
        for p in pieces:
            fp = os.path.join(export_dir, f"{p.name}.{export_format}")
            exported.append(op_export(fp, format=export_format, objects=[p.name]))

    return {
        "before": before,
        "after": totals(),
        "mode": "planar",
        "axis": ax,
        "plane_normal": [round(v, 3) for v in plane_no],
        "joint": joint,
        "clearance_mm": float(clearance_mm),
        "joints_placed": joints_placed,
        "cut_coords_mm": [round(c * 1000.0, 2) for c in cut_coords],
        "parts": [
            {
                "name": p.name,
                "faces": len(p.data.polygons),
                "dimensions_mm": [round(d * 1000, 1) for d in p.dimensions],
            }
            for p in pieces
        ],
        "exported": exported,
    }


def _sample_face_colors_srgb(obj):
    """Return (N_faces, 3) float32 sRGB colors in [0, 1] from texture UV, vertex colors, or material."""
    import numpy as np

    me = obj.data
    n_faces = len(me.polygons)
    if n_faces == 0:
        return np.zeros((0, 3), dtype=np.float32)

    # 1. Try sampling the primary texture image via UV layer (fast vectorized numpy)
    tex_img = None
    for m in me.materials:
        if m and m.use_nodes and m.node_tree:
            for n in m.node_tree.nodes:
                if n.type == "TEX_IMAGE" and n.image and n.image.size[0] > 0:
                    tex_img = n.image
                    break
        if tex_img:
            break

    if tex_img is not None and me.uv_layers:
        w, h = tex_img.size[0], tex_img.size[1]
        pix = np.empty(w * h * 4, dtype=np.float32)
        tex_img.pixels.foreach_get(pix)
        rgb_img = pix.reshape((h, w, 4))[:, :, :3]

        uv_data = me.uv_layers.active.data
        n_loops = len(me.loops)
        uvs = np.empty(n_loops * 2, dtype=np.float32)
        uv_data.foreach_get("uv", uvs)
        uvs = uvs.reshape((n_loops, 2))

        loop_starts = np.empty(n_faces, dtype=np.int32)
        loop_totals = np.empty(n_faces, dtype=np.int32)
        me.polygons.foreach_get("loop_start", loop_starts)
        me.polygons.foreach_get("loop_total", loop_totals)

        # Sample UV at first loop (fast) and average with mid loop for accuracy
        u0 = np.mod(uvs[loop_starts, 0], 1.0)
        v0 = np.mod(uvs[loop_starts, 1], 1.0)
        mid_idx = loop_starts + np.maximum(0, loop_totals // 2)
        u1 = np.mod(uvs[mid_idx, 0], 1.0)
        v1 = np.mod(uvs[mid_idx, 1], 1.0)
        u = 0.5 * (u0 + u1)
        v = 0.5 * (v0 + v1)

        px = np.clip((u * (w - 1)).astype(np.int32), 0, w - 1)
        py = np.clip((v * (h - 1)).astype(np.int32), 0, h - 1)
        return rgb_img[py, px]

    # 2. Try color attributes (vertex/corner colors)
    color_attrs = getattr(me, "color_attributes", None)
    if color_attrs and len(color_attrs) > 0:
        attr = color_attrs.active_color or color_attrs[0]
        if attr.domain == "CORNER":
            buf = np.empty(len(me.loops) * 4, dtype=np.float32)
            attr.data.foreach_get("color", buf)
            buf = buf.reshape((len(me.loops), 4))[:, :3]
            starts = np.empty(n_faces, dtype=np.int32)
            me.polygons.foreach_get("loop_start", starts)
            return buf[starts]
        if attr.domain == "POINT":
            buf = np.empty(len(me.vertices) * 4, dtype=np.float32)
            attr.data.foreach_get("color", buf)
            buf = buf.reshape((len(me.vertices), 4))[:, :3]
            out = np.zeros((n_faces, 3), dtype=np.float32)
            for idx, p in enumerate(me.polygons):
                out[idx] = buf[p.vertices[0]]
            return out

    # 3. Fallback: existing material base colors (or spatial gradient if single untextured material)
    if len(me.materials) > 1:
        mat_cols = []
        for m in me.materials:
            r, g, b, _ = _hex_to_rgba(_material_srgb_hex(m))
            mat_cols.append((r, g, b))
        mat_arr = np.array(mat_cols, dtype=np.float32)
        mids = np.empty(n_faces, dtype=np.int32)
        me.polygons.foreach_get("material_index", mids)
        mids = np.clip(mids, 0, len(mat_cols) - 1)
        return mat_arr[mids]

    # Single color fallback: encode height band so tool still produces distinct printable zones
    zs = np.array([p.center.z for p in me.polygons], dtype=np.float32)
    zmin, zmax = float(zs.min()), float(zs.max())
    t = (zs - zmin) / max(zmax - zmin, 1e-5)
    return np.stack([t, 0.5 * (1.0 - np.abs(2 * t - 1)), 1.0 - t], axis=1).astype(np.float32)


def _kmeans_colors(colors, k: int, iters: int = 18):
    import numpy as np

    n = len(colors)
    k = max(1, min(int(k), n))
    rng = np.random.default_rng(42)

    # Subsample for fast centroid convergence on huge meshes
    sample = colors[rng.choice(n, size=min(n, 40_000), replace=False)] if n > 40_000 else colors

    # k-means++ init with perceptual RGB weights (0.30, 0.59, 0.11)
    weights = np.array([0.30, 0.59, 0.11], dtype=np.float32)
    centroids = np.empty((k, 3), dtype=np.float32)
    centroids[0] = sample[int(rng.integers(0, len(sample)))]
    for i in range(1, k):
        diff = sample[:, None, :] - centroids[None, :i, :]
        d2 = np.sum((diff * diff) * weights, axis=2).min(axis=1)
        probs = d2 / max(float(d2.sum()), 1e-9)
        centroids[i] = sample[int(rng.choice(len(sample), p=probs))]

    for _ in range(iters):
        diff = sample[:, None, :] - centroids[None, :, :]
        d2 = np.sum((diff * diff) * weights, axis=2)
        labels = np.argmin(d2, axis=1)
        new_c = centroids.copy()
        for ci in range(k):
            mask = labels == ci
            if np.any(mask):
                new_c[ci] = sample[mask].mean(axis=0)
        if np.allclose(new_c, centroids, atol=1e-4):
            centroids = new_c
            break
        centroids = new_c

    # Assign all faces in chunks to keep RAM low
    full_labels = np.empty(n, dtype=np.int32)
    chunk = 100_000
    for start in range(0, n, chunk):
        end = min(n, start + chunk)
        diff = colors[start:end, None, :] - centroids[None, :, :]
        d2 = np.sum((diff * diff) * weights, axis=2)
        full_labels[start:end] = np.argmin(d2, axis=1)
    return centroids, full_labels


@mutating
def op_multicolor_model(
    number_color=4,
    palette_hex=None,
    smooth_passes=2,
    threemf_mode="by_material",
    object=None,
    export_path=None,
    export_format="3mf",
    **_,
):
    """Quantize a textured mesh into N filament colors and optionally export multicolor 3MF (0 credits)."""
    import bmesh
    import numpy as np

    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects in scene")

    report = []
    for o in objs:
        me = o.data
        colors = _sample_face_colors_srgb(o)
        if len(colors) == 0:
            continue

        if palette_hex:
            centroids = np.array([_hex_to_rgba(h)[:3] for h in palette_hex], dtype=np.float32)
            weights = np.array([0.30, 0.59, 0.11], dtype=np.float32)
            diff = colors[:, None, :] - centroids[None, :, :]
            labels = np.argmin(np.sum((diff * diff) * weights, axis=2), axis=1).astype(np.int32)
        else:
            k = 8 if int(number_color) == 0 else max(1, min(int(number_color), 8))
            centroids, labels = _kmeans_colors(colors, k)

        # Majority-vote smoothing on face adjacency graph to remove tiny print speckles
        if int(smooth_passes) > 0 and len(me.polygons) <= 300_000:
            bm = bmesh.new()
            bm.from_mesh(me)
            bm.faces.ensure_lookup_table()
            n_k = len(centroids)
            for _ in range(int(smooth_passes)):
                nxt = labels.copy()
                for f in bm.faces:
                    neigh = []
                    for e in f.edges:
                        for lf in e.link_faces:
                            if lf.index != f.index:
                                neigh.append(labels[lf.index])
                    if len(neigh) >= 2:
                        counts = [0] * n_k
                        for c in neigh:
                            counts[c] += 1
                        best = max(range(n_k), key=lambda ci: counts[ci])
                        if counts[best] >= (len(neigh) // 2 + 1):
                            nxt[f.index] = best
                labels = nxt
            bm.free()

        me.materials.clear()
        palette_info = []
        for idx, c in enumerate(centroids):
            hx = _rgb_to_hex(c)
            mat = _make_principled_material(f"Filament_{idx + 1}_{hx}", (float(c[0]), float(c[1]), float(c[2])))
            me.materials.append(mat)
            face_count = int(np.sum(labels == idx))
            palette_info.append({"index": idx, "name": mat.name, "hex": hx, "faces": face_count})

        me.polygons.foreach_set("material_index", labels.tolist())
        me.update()
        report.append({"object": o.name, "colors": palette_info})

    exported = None
    if export_path:
        fmt = (export_format or os.path.splitext(export_path)[1].lstrip(".") or "3mf").lower()
        exported = op_export(export_path, format=fmt, threemf_mode=threemf_mode, objects=[o.name for o in objs])

    return {"multicolor": report, "exported": exported}


@mutating
def op_retopology(
    mode="quad",
    target_faces=50000,
    voxel_size_mm=None,
    preserve_sharp=True,
    symmetry=False,
    auto_prepare=True,
    rebake_textures=False,
    bake_resolution=1024,
    object=None,
    **_,
):
    """Local Quad (Quadriflow) or Voxel Retopology with auto manifold prep and optional texture rebake (0 credits)."""
    bpy = bpy_mod()
    import bmesh

    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects in scene")

    results = []
    for o in objs:
        source_copy = None
        if rebake_textures and o.data.materials:
            source_copy = o.copy()
            source_copy.data = o.data.copy()
            source_copy.name = f"_hi3d_bake_src_{o.name}"
            bpy.context.scene.collection.objects.link(source_copy)

        select_only([o])
        apply_transforms([o], rotation=True, scale=True)
        faces_before = len(o.data.polygons)
        prepped = []

        if mode == "voxel":
            if voxel_size_mm:
                vs = float(voxel_size_mm) / 1000.0
            else:
                bm = bmesh.new()
                bm.from_mesh(o.data)
                area = max(sum(f.calc_area() for f in bm.faces), 1e-6)
                bm.free()
                vs = max(0.0002, math.sqrt(area / max(int(target_faces), 500)))
            mod = o.modifiers.new("hi3d_voxel_remesh", "REMESH")
            mod.mode = "VOXEL"
            mod.voxel_size = vs
            mod.use_smooth_shade = True
            bpy.ops.object.modifier_apply(modifier=mod.name)
            used_detail = {"voxel_size_mm": round(vs * 1000, 3)}
        else:
            if auto_prepare:
                bm = bmesh.new()
                bm.from_mesh(o.data)
                nm = sum(1 for e in bm.edges if not e.is_manifold)
                bd = sum(1 for e in bm.edges if e.is_boundary)
                bm.free()
                if nm > 0 or bd > 0:
                    op_repair(object=o.name)
                    prepped.append("repair")
                    bm2 = bmesh.new()
                    bm2.from_mesh(o.data)
                    nm2 = sum(1 for e in bm2.edges if not e.is_manifold)
                    area2 = max(sum(f.calc_area() for f in bm2.faces), 1e-6)
                    bm2.free()
                    if nm2 > 0:
                        # Clean watertight voxel shell so Quadriflow never aborts on non-manifold AI meshes
                        vs = max(0.0003, math.sqrt(area2 / max(int(target_faces) * 2, 10000)))
                        mod = o.modifiers.new("hi3d_pre_voxel", "REMESH")
                        mod.mode = "VOXEL"
                        mod.voxel_size = vs
                        bpy.ops.object.modifier_apply(modifier=mod.name)
                        prepped.append(f"pre_voxel({round(vs * 1000, 2)}mm)")
            q_target = max(100, int(target_faces))
            ret = bpy.ops.object.quadriflow_remesh(
                use_mesh_symmetry=bool(symmetry),
                use_preserve_sharp=bool(preserve_sharp),
                use_preserve_boundary=True,
                smooth_normals=True,
                mode="FACES",
                target_faces=q_target,
            )
            q_status = list(ret)
            # Retry once with relaxed flags (+ clean pre-voxel if needed) if Quadriflow returned CANCELLED
            if "FINISHED" not in ret or (faces_before > q_target * 1.5 and len(o.data.polygons) == faces_before):
                if auto_prepare and not any(p.startswith("pre_voxel") for p in prepped):
                    bm_v = bmesh.new()
                    bm_v.from_mesh(o.data)
                    area_v = max(sum(f.calc_area() for f in bm_v.faces), 1e-6)
                    bm_v.free()
                    vs = max(0.0004, math.sqrt(area_v / max(q_target * 2, 12000)))
                    mod_v = o.modifiers.new("hi3d_pre_voxel_retry", "REMESH")
                    mod_v.mode = "VOXEL"
                    mod_v.voxel_size = vs
                    bpy.ops.object.modifier_apply(modifier=mod_v.name)
                    prepped.append(f"pre_voxel_retry({round(vs * 1000, 2)}mm)")
                ret2 = bpy.ops.object.quadriflow_remesh(
                    use_mesh_symmetry=False,
                    use_preserve_sharp=False,
                    use_preserve_boundary=False,
                    smooth_normals=True,
                    mode="FACES",
                    target_faces=q_target,
                )
                q_status = list(ret2)
                if "FINISHED" not in ret2 or (faces_before > q_target * 1.5 and len(o.data.polygons) == faces_before):
                    # Explicit decimate fallback so callers never silently receive an unmodified mesh
                    ratio = min(1.0, max(0.01, float(q_target) / max(len(o.data.polygons), 1)))
                    mod = o.modifiers.new("hi3d_quad_fallback_dec", "DECIMATE")
                    mod.decimate_type = "COLLAPSE"
                    mod.ratio = ratio
                    bpy.ops.object.modifier_apply(modifier=mod.name)
                    prepped.append("quadriflow_cancelled_fallback_decimate")
            used_detail = {"target_faces": q_target, "auto_prepared": prepped, "quadriflow_status": q_status}

        baked_path = None
        if source_copy is not None:
            try:
                baked = _bake_selected_to_active(source_copy, o, resolution=int(bake_resolution))
                baked_path = baked
            finally:
                bpy.data.objects.remove(source_copy, do_unlink=True)

        results.append(
            {
                "object": o.name,
                "mode": mode,
                "faces_before": faces_before,
                "faces_after": len(o.data.polygons),
                "rebaked_texture": baked_path,
                **used_detail,
            }
        )
    return {"retopology": results}


def _bake_selected_to_active(high_obj, low_obj, *, resolution: int = 1024, maps=("DIFFUSE",), out_dir=None) -> dict:
    bpy = bpy_mod()
    # Smart UV project on low_obj
    select_only([low_obj])
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02)
    bpy.ops.object.mode_set(mode="OBJECT")

    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"  # CPU bake avoids rare Metal bake crashes across Blender minor builds
    sc.cycles.samples = 16
    sc.render.bake.use_selected_to_active = True
    sc.render.bake.cage_extrusion = max(max(low_obj.dimensions) * 0.02, 0.002)
    sc.render.bake.margin = 8

    mat = bpy.data.materials.new(name=f"{low_obj.name}_BakedMat")
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    low_obj.data.materials.clear()
    low_obj.data.materials.append(mat)

    saved = {}
    base_dir = Path(out_dir) if out_dir else (Path(_session_path).parent / "bakes" if _session_path else Path("/tmp/hi3d_bakes"))
    base_dir.mkdir(parents=True, exist_ok=True)

    for mtype in maps:
        img = bpy.data.images.new(f"{low_obj.name}_{mtype.lower()}", width=resolution, height=resolution, alpha=False)
        tex_node = nt.nodes.new("ShaderNodeTexImage")
        tex_node.image = img
        nt.nodes.active = tex_node

        for o in bpy.context.scene.objects:
            o.select_set(False)
        high_obj.select_set(True)
        low_obj.select_set(True)
        bpy.context.view_layer.objects.active = low_obj

        if mtype == "DIFFUSE":
            # Temporarily zero Metallic on high_obj materials so metallic surfaces bake true Base Color instead of black!
            saved_metallic = []
            for hm in high_obj.data.materials:
                if not hm or not hm.use_nodes or not hm.node_tree:
                    continue
                h_nt = hm.node_tree
                for node in h_nt.nodes:
                    if node.type == "BSDF_PRINCIPLED" and "Metallic" in node.inputs:
                        inp = node.inputs["Metallic"]
                        old_val = inp.default_value
                        old_links = [(lk.from_socket, lk.to_socket) for lk in list(inp.links)]
                        for lk in list(inp.links):
                            h_nt.links.remove(lk)
                        inp.default_value = 0.0
                        saved_metallic.append((h_nt, inp, old_val, old_links))
            try:
                sc.render.bake.use_pass_direct = False
                sc.render.bake.use_pass_indirect = False
                sc.render.bake.use_pass_color = True
                bpy.ops.object.bake(type="DIFFUSE")
            finally:
                for h_nt, inp, old_val, old_links in saved_metallic:
                    inp.default_value = old_val
                    for src_s, dst_s in old_links:
                        h_nt.links.new(src_s, dst_s)
            if bsdf:
                nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
        elif mtype == "NORMAL":
            img.colorspace_settings.name = "Non-Color"
            bpy.ops.object.bake(type="NORMAL")
            if bsdf:
                nmap = nt.nodes.new("ShaderNodeNormalMap")
                nt.links.new(tex_node.outputs["Color"], nmap.inputs["Color"])
                nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        elif mtype == "AO":
            bpy.ops.object.bake(type="AO")
        elif mtype == "ROUGHNESS":
            img.colorspace_settings.name = "Non-Color"
            bpy.ops.object.bake(type="ROUGHNESS")
            if bsdf:
                nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Roughness"])

        fp = base_dir / f"{low_obj.name}_{mtype.lower()}.png"
        img.filepath_raw = str(fp)
        img.file_format = "PNG"
        img.save()
        img.pack()
        saved[mtype.lower()] = str(fp)
    return saved


@mutating
def op_add_base(
    shape="circle",
    height_mm=8.0,
    margin_mm=6.0,
    bevel_mm=1.2,
    text=None,
    text_depth_mm=1.0,
    boolean_union=False,
    object=None,
    **_,
):
    bpy = bpy_mod()
    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects to place on a base")

    c, _, lo, hi = scene_bounds(objs)
    wx = hi.x - lo.x
    wy = hi.y - lo.y
    margin_m = float(margin_mm) / 1000.0
    h_m = max(1.0, float(height_mm)) / 1000.0
    r_m = (max(wx, wy) / 2.0) + margin_m

    # Lift model so it rests embedded cleanly into the top of the pedestal
    overlap_m = min(0.0006, h_m * 0.15)
    lift_z = h_m - lo.z - overlap_m
    for o in objs:
        o.location.z += lift_z
    apply_transforms(objs, location=True)

    loc = (c.x, c.y, h_m / 2.0)
    if shape in ("circle", "beveled_circle"):
        bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=r_m, depth=h_m, location=loc)
    elif shape == "hex":
        bpy.ops.mesh.primitive_cylinder_add(vertices=6, radius=r_m, depth=h_m, location=loc)
    else:
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=loc)
        b = bpy.context.active_object
        b.scale = (wx + 2 * margin_m, wy + 2 * margin_m, h_m)
        apply_transforms([b], scale=True)

    base = bpy.context.active_object
    base.name = "Pedestal_Base"
    if float(bevel_mm) > 0:
        mod = base.modifiers.new("hi3d_bevel", "BEVEL")
        mod.width = min(float(bevel_mm) / 1000.0, h_m * 0.35)
        mod.segments = 3
        bpy.ops.object.modifier_apply(modifier=mod.name)

    mat = _make_principled_material("Pedestal_Mat", (0.18, 0.19, 0.22), roughness=0.4)
    base.data.materials.append(mat)

    text_obj_name = None
    if text:
        bpy.ops.object.text_add(location=(c.x, c.y - r_m - 0.0002, h_m * 0.5))
        t_obj = bpy.context.active_object
        t_obj.data.body = str(text)
        t_obj.data.align_x = "CENTER"
        t_obj.data.align_y = "CENTER"
        t_obj.data.size = min(h_m * 0.65, r_m * 0.45)
        t_obj.data.extrude = max(0.0003, float(text_depth_mm) / 2000.0)
        t_obj.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
        select_only([t_obj])
        bpy.ops.object.convert(target="MESH")
        t_obj = bpy.context.active_object
        t_obj.name = "Pedestal_Text"
        # Weld disconnected cap/side vertices produced by Blender's text-to-mesh converter so text is 100% watertight
        import bmesh

        bm_t = bmesh.new()
        bm_t.from_mesh(t_obj.data)
        bmesh.ops.remove_doubles(bm_t, verts=bm_t.verts, dist=1e-5)
        bmesh.ops.recalc_face_normals(bm_t, faces=bm_t.faces)
        bm_t.to_mesh(t_obj.data)
        bm_t.free()
        t_obj.data.update()
        t_obj.data.materials.append(mat)
        text_obj_name = t_obj.name

    merged = False
    if boolean_union:
        target = objs[0]
        # Register Pedestal_Mat on target before boolean so Blender preserves pedestal shading
        # instead of mapping the base faces onto slot 0 (character skin/clothing texture!)
        if mat.name not in [m.name for m in target.data.materials if m]:
            target.data.materials.append(mat)
        _apply_boolean(target, base, "UNION", solver="EXACT")
        _, _, lo_post, _ = scene_bounds([target])
        if lo_post.z > h_m * 0.45:
            # EXACT boolean skipped merging on a complex AI mesh -> fallback to FLOAT, then join
            try:
                _apply_boolean(target, base, "UNION", solver="FLOAT")
                _, _, lo_post, _ = scene_bounds([target])
            except Exception:
                pass
        if lo_post.z > h_m * 0.45:
            select_only([target, base])
            bpy.context.view_layer.objects.active = target
            bpy.ops.object.join()
        else:
            bpy.data.objects.remove(base, do_unlink=True)
        merged = True

    return {
        "base": None if merged else base.name,
        "merged_into": objs[0].name if merged else None,
        "shape": shape,
        "height_mm": float(height_mm),
        "radius_mm": round(r_m * 1000.0, 1),
        "text_object": text_obj_name,
    }


@mutating
def op_boolean(target, tool, operation="difference", delete_tool=True, solver="EXACT", **_):
    bpy = bpy_mod()
    t_obj = mesh_objects(target)[0]
    c_obj = mesh_objects(tool)[0]
    op_map = {"union": "UNION", "difference": "DIFFERENCE", "intersect": "INTERSECT"}
    op_code = op_map.get(operation.lower())
    if not op_code:
        raise ValueError(f"operation must be union/difference/intersect, got {operation!r}")
    _apply_boolean(t_obj, c_obj, op_code, solver=solver)
    if delete_tool:
        bpy.data.objects.remove(c_obj, do_unlink=True)
    return {"target": t_obj.name, "operation": operation, "deleted_tool": bool(delete_tool)}


@mutating
def op_sculpt_smooth(mode="laplacian", iterations=5, factor=0.5, object=None, **_):
    bpy = bpy_mod()
    objs = mesh_objects(object)
    for o in objs:
        bpy.context.view_layer.objects.active = o
        if mode == "laplacian":
            mod = o.modifiers.new("hi3d_lap_smooth", "LAPLACIANSMOOTH")
            mod.iterations = max(1, int(iterations))
            mod.lambda_factor = float(factor)
            mod.use_volume_preserve = True
            bpy.ops.object.modifier_apply(modifier=mod.name)
        elif mode == "smooth":
            mod = o.modifiers.new("hi3d_smooth", "SMOOTH")
            mod.iterations = max(1, int(iterations))
            mod.factor = float(factor)
            bpy.ops.object.modifier_apply(modifier=mod.name)
        elif mode in ("inflate", "deflate"):
            mod = o.modifiers.new("hi3d_displace", "DISPLACE")
            sign = 1.0 if mode == "inflate" else -1.0
            mod.strength = sign * float(factor) / 1000.0
            mod.mid_level = 0.0
            bpy.ops.object.modifier_apply(modifier=mod.name)
        elif mode == "sharpen":
            mod = o.modifiers.new("hi3d_sharpen", "SMOOTH")
            mod.iterations = max(1, int(iterations))
            mod.factor = -abs(float(factor)) * 0.4
            bpy.ops.object.modifier_apply(modifier=mod.name)
        else:
            raise ValueError(f"Unknown sculpt_smooth mode: {mode!r}")
    return {"mode": mode, "iterations": int(iterations), "factor": float(factor)}


@mutating
def op_lay_flat(action="lay_flat", axis="x", object=None, **_):
    from mathutils import Matrix, Vector
    import bmesh

    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects")

    if action == "mirror":
        idx = "xyz".index(axis.lower())
        for o in objs:
            o.scale[idx] *= -1.0
        apply_transforms(objs, scale=True)
        for o in objs:
            bm = bmesh.new()
            bm.from_mesh(o.data)
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            bm.to_mesh(o.data)
            bm.free()
            o.data.update()
        return {"action": "mirror", "axis": axis}

    if action == "y_up_to_z_up":
        return op_transform(object=object, rotate_deg=[90, 0, 0], apply=True)
    if action == "z_up_to_y_up":
        return op_transform(object=object, rotate_deg=[-90, 0, 0], apply=True)

    # action == "lay_flat": find largest face normal pointing downward (or overall largest) and align to -Z
    o = objs[0]
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bm.transform(o.matrix_world)
    bm.normal_update()
    best_face = max(bm.faces, key=lambda f: f.calc_area())
    n = best_face.normal.normalized()
    bm.free()

    target_dir = Vector((0.0, 0.0, -1.0))
    rot_q = n.rotation_difference(target_dir)
    o.matrix_world = rot_q.to_matrix().to_4x4() @ o.matrix_world
    apply_transforms([o], location=True, rotation=True, scale=True)
    # Floor onto Z=0
    _, _, lo, _ = scene_bounds([o])
    o.location.z -= lo.z
    apply_transforms([o], location=True)
    return {"action": "lay_flat", "aligned_normal": [round(v, 3) for v in n]}


@mutating
def op_uv_bake(resolution=1024, maps=("DIFFUSE", "AO"), out_dir=None, object=None, **_):
    bpy = bpy_mod()
    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects in scene")
    o = objs[0]
    src = o.copy()
    src.data = o.data.copy()
    src.name = f"_hi3d_uv_src_{o.name}"
    bpy.context.scene.collection.objects.link(src)
    try:
        saved = _bake_selected_to_active(
            src,
            o,
            resolution=int(resolution),
            maps=tuple(m.upper() for m in maps),
            out_dir=out_dir,
        )
    finally:
        bpy.data.objects.remove(src, do_unlink=True)
    return {"object": o.name, "resolution": int(resolution), "baked_maps": saved}


def _safe_filename_stem(raw, fallback="model"):
    if not isinstance(raw, str):
        return fallback
    cleaned = raw.replace("\x00", "").replace("/", "_").replace("\\", "_").strip()
    cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in cleaned)
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "_")
    cleaned = cleaned.strip("._- ")
    if len(cleaned) > 120:
        cleaned = cleaned[:120].rstrip("._- ")
    return cleaned or fallback


def op_lod_chain(out_dir, name="model", ratios=(1.0, 0.5, 0.25, 0.1), format="glb", object=None, **_):
    bpy = bpy_mod()
    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects in scene")
    os.makedirs(out_dir, exist_ok=True)
    safe_name = _safe_filename_stem(str(name or "model"), fallback="model")
    safe_fmt = _safe_filename_stem(str(format or "glb"), fallback="glb").lower()
    src = objs[0]
    lods = []

    for i, r in enumerate(ratios):
        r = max(0.01, min(1.0, float(r)))
        dup = src.copy()
        dup.data = src.data.copy()
        dup.name = f"{safe_name}_LOD{i}"
        bpy.context.scene.collection.objects.link(dup)
        try:
            if r < 0.999:
                bpy.context.view_layer.objects.active = dup
                mod = dup.modifiers.new("hi3d_lod", "DECIMATE")
                mod.decimate_type = "COLLAPSE"
                mod.ratio = r
                mod.use_collapse_triangulate = True
                bpy.ops.object.modifier_apply(modifier=mod.name)
            fp = os.path.join(out_dir, f"{safe_name}_LOD{i}.{safe_fmt}")
            exp = op_export(fp, format=safe_fmt, objects=[dup.name])
            lods.append(
                {
                    "lod": f"LOD{i}",
                    "ratio": r,
                    "faces": len(dup.data.polygons),
                    "path": exp["path"],
                    "bytes": exp["bytes"],
                }
            )
        finally:
            bpy.data.objects.remove(dup, do_unlink=True)
    return {"lods": lods}


def op_render_turntable(
    out_dir,
    frames=24,
    resolution=512,
    samples=16,
    elevation_deg=22.0,
    device="auto",
    denoise=True,
    shading="material",
    object=None,
    **_,
):
    """Render 360° turntable frames around Z using Cycles Metal GPU (fallback CPU)."""
    bpy = bpy_mod()
    from mathutils import Vector

    sc = bpy.context.scene
    objs = mesh_objects(object)
    if not objs:
        raise ValueError("Scene has no mesh objects to render")
    center, radius, _, _ = scene_bounds(objs)
    if not any(o.name.startswith("_hi3d_sun") for o in sc.objects):
        for name, loc, energy in (
            ("_hi3d_sun_key", (4, -4, 6), 3.0),
            ("_hi3d_sun_fill", (-5, -2, 3), 1.3),
            ("_hi3d_sun_rim", (0, 5, 4), 1.6),
        ):
            bpy.ops.object.light_add(type="SUN", location=loc)
            L = bpy.context.active_object
            L.name = name
            L.data.energy = energy
            L.rotation_euler = (Vector(loc) * -1).to_track_quat("-Z", "Y").to_euler()
    if sc.world is None:
        sc.world = bpy.data.worlds.new("World")
    try:
        sc.world.use_nodes = True
    except Exception:
        pass
    bg = sc.world.node_tree.nodes.get("Background") if sc.world.node_tree else None
    if bg:
        bg.inputs[0].default_value = (0.28, 0.29, 0.33, 1)
        bg.inputs[1].default_value = 0.85

    cam_obj = sc.objects.get("_hi3d_cam")
    if cam_obj is None:
        cam = bpy.data.cameras.new("_hi3d_cam")
        cam_obj = bpy.data.objects.new("_hi3d_cam", cam)
        sc.collection.objects.link(cam_obj)
    cam_obj.data.lens = 50
    sc.camera = cam_obj

    sc.render.engine = "CYCLES"
    use_gpu = (device in ("auto", "gpu", "metal")) and _check_metal()
    sc.cycles.device = "GPU" if use_gpu else "CPU"
    sc.cycles.samples = max(4, int(samples))
    sc.cycles.use_adaptive_sampling = True
    try:
        sc.cycles.use_denoising = bool(denoise)
        if denoise:
            sc.cycles.denoiser = "OPENIMAGEDENOISE"
    except Exception:
        sc.cycles.use_denoising = False

    sc.render.resolution_x = sc.render.resolution_y = int(min(max(resolution, 128), 1024))
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = False
    sc.render.image_settings.file_format = "PNG"

    fov = cam_obj.data.angle
    dist = radius / math.sin(fov / 2) * 1.12
    cam_obj.data.clip_start = max(1e-5, dist * 0.01)
    cam_obj.data.clip_end = max(100.0, dist * 100)

    n_frames = max(6, min(int(frames), 72))
    elev = math.radians(float(elevation_deg))
    os.makedirs(out_dir, exist_ok=True)
    override_mat = None
    prev_override = bpy.context.view_layer.material_override
    if shading in ("clay", "wire", "overhangs"):
        override_mat = _build_override_material(shading)
        bpy.context.view_layer.material_override = override_mat

    frame_paths = []
    t = time.time()
    try:
        for i in range(n_frames):
            az = (2.0 * math.pi * i) / n_frames
            d = Vector((math.cos(elev) * math.sin(az), -math.cos(elev) * math.cos(az), math.sin(elev))).normalized()
            cam_obj.location = center + d * dist
            cam_obj.rotation_euler = d.to_track_quat("Z", "Y").to_euler()
            fp = os.path.abspath(os.path.join(out_dir, f"frame_{i:04d}.png"))
            sc.render.filepath = fp
            bpy.ops.render.render(write_still=True)
            frame_paths.append(fp)
    finally:
        bpy.context.view_layer.material_override = prev_override
        if override_mat is not None:
            bpy.data.materials.remove(override_mat)

    return {
        "frames_dir": os.path.abspath(out_dir),
        "frame_count": len(frame_paths),
        "frames": frame_paths,
        "seconds": round(time.time() - t, 2),
        "device_used": "METAL" if use_gpu else "CPU",
        "resolution": sc.render.resolution_x,
    }


@mutating
def op_maker_preset(
    preset="display_figurine",
    size_mm=None,
    magnet_diameter_mm=8.0,
    magnet_depth_mm=2.5,
    clearance_mm=0.25,
    ring_outer_mm=10.0,
    ring_hole_mm=5.0,
    text=None,
    boolean_union=True,
    object=None,
    **_,
):
    """Apply a Maker Workshop-inspired 3D-printing preset in one step (0 credits)."""
    bpy = bpy_mod()
    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects in scene")
    if len(objs) > 1:
        select_only(objs)
        bpy.ops.object.join()
        target = bpy.context.view_layer.objects.active
    else:
        target = objs[0]

    details: dict = {"preset": preset}
    if preset == "fridge_magnet":
        target_mm = float(size_mm or 65.0)
        op_scale_to_size(size_mm=target_mm, axis="max", object=target.name)
        op_center(center=True, floor=True, origin="bottom", object=target.name)
        c, _, lo, _ = scene_bounds([target])
        r_m = (float(magnet_diameter_mm) / 2.0 + float(clearance_mm)) / 1000.0
        d_m = (float(magnet_depth_mm) + float(clearance_mm)) / 1000.0
        # Carve recessed pocket from the bottom/back face (Z=0)
        bpy.ops.mesh.primitive_cylinder_add(vertices=36, radius=r_m, depth=d_m * 2.0, location=(c.x, c.y, lo.z))
        pocket = bpy.context.active_object
        pocket.name = "_hi3d_magnet_pocket"
        try:
            _apply_boolean(target, pocket, "DIFFERENCE")
        finally:
            bpy.data.objects.remove(pocket, do_unlink=True)
        details.update({"size_mm": target_mm, "magnet_pocket_mm": [float(magnet_diameter_mm), float(magnet_depth_mm)]})

    elif preset == "keychain":
        target_mm = float(size_mm or 50.0)
        op_scale_to_size(size_mm=target_mm, axis="max", object=target.name)
        op_center(center=True, floor=True, origin="bottom", object=target.name)
        c, _, lo, hi = scene_bounds([target])
        # Anchor ring above the actual highest surface vertices and size proportionally if default
        mw = target.matrix_world
        top_verts = [mw @ v.co for v in target.data.vertices if (mw @ v.co).z >= hi.z - 0.002]
        top_x = sum(v.x for v in top_verts) / len(top_verts) if top_verts else c.x
        top_y = sum(v.y for v in top_verts) / len(top_verts) if top_verts else c.y
        min_xy_mm = min((hi.x - lo.x) * 1000.0, (hi.y - lo.y) * 1000.0)
        auto_outer_mm = max(5.5, min(8.5, min_xy_mm * 0.45)) if ring_outer_mm == 10.0 else float(ring_outer_mm)
        auto_hole_mm = min(auto_outer_mm * 0.58, float(ring_hole_mm))
        outer_r = auto_outer_mm / 2000.0
        inner_r = auto_hole_mm / 2000.0
        minor_r = max(0.0008, (outer_r - inner_r) / 2.0)
        major_r = inner_r + minor_r
        bpy.ops.mesh.primitive_torus_add(
            major_segments=36,
            minor_segments=16,
            major_radius=major_r,
            minor_radius=minor_r,
            location=(top_x, top_y, hi.z + major_r * 0.65),
            rotation=(math.pi / 2.0, 0.0, 0.0),
        )
        ring = bpy.context.active_object
        ring.name = "Keychain_Ring"
        if boolean_union:
            _apply_boolean(target, ring, "UNION")
            bpy.data.objects.remove(ring, do_unlink=True)
        details.update({"size_mm": target_mm, "ring_outer_mm": round(auto_outer_mm, 1), "ring_hole_mm": round(auto_hole_mm, 1)})

    elif preset in ("tabletop_mini_32mm", "tabletop_mini_75mm", "display_figurine"):
        defaults = {
            "tabletop_mini_32mm": (32.0, 3.0, 3.0),
            "tabletop_mini_75mm": (75.0, 5.0, 5.0),
            "display_figurine": (150.0, 8.0, 6.0),
        }
        def_h, base_h, margin = defaults[preset]
        target_h = float(size_mm or def_h)
        op_scale_to_size(size_mm=target_h, axis="z", object=target.name)
        op_center(center=True, floor=True, origin="bottom", object=target.name)
        base_res = op_add_base(
            shape="beveled_circle",
            height_mm=base_h,
            margin_mm=margin,
            bevel_mm=min(1.2, base_h * 0.3),
            text=text,
            boolean_union=bool(boolean_union),
            object=target.name,
        )
        details.update({"height_mm": target_h, "base": base_res})
    else:
        raise ValueError(
            f"Unknown preset {preset!r}; choose fridge_magnet, keychain, tabletop_mini_32mm, tabletop_mini_75mm, or display_figurine"
        )

    details["print_audit"] = op_print_audit(object=target.name)
    details["print_audit_scope"] = target.name
    return details


# ---------------------------------------------------------------------------
# Auto-Rigging & Posing (0-credit local Humanoid & Rigify)
# ---------------------------------------------------------------------------
def _slice_stats(verts, z_lo: float, z_hi: float, x_min: float | None = None, x_max: float | None = None):
    import numpy as np

    mask = (verts[:, 2] >= z_lo) & (verts[:, 2] <= z_hi)
    if x_min is not None:
        mask &= verts[:, 0] >= x_min
    if x_max is not None:
        mask &= verts[:, 0] <= x_max
    sub = verts[mask]
    return sub


def _analyze_humanoid_landmarks(obj) -> dict:
    """Estimate real anatomical landmarks from mesh world vertices via horizontal Z-slicing."""
    import numpy as np

    me = obj.data
    n = len(me.vertices)
    if n < 20:
        raise ValueError(f"Mesh {obj.name!r} has too few vertices ({n}) for humanoid auto-rigging")

    coords = np.empty(n * 3, dtype=np.float64)
    me.vertices.foreach_get("co", coords)
    coords = coords.reshape((n, 3))
    mat = np.array(obj.matrix_world, dtype=np.float64)
    verts = coords @ mat[:3, :3].T + mat[:3, 3]

    z_min = float(verts[:, 2].min())
    z_max = float(verts[:, 2].max())
    h = max(z_max - z_min, 1e-4)
    cx = float(np.median(verts[:, 0]))
    cy = float(np.median(verts[:, 1]))

    def z_at(frac: float) -> float:
        return z_min + frac * h

    # 1. Neck height: narrowest X width between 0.72H and 0.90H
    best_neck_z = z_at(0.82)
    best_neck_w = 1e30
    for i in range(18):
        f = 0.73 + i * (0.16 / 17.0)
        sub = _slice_stats(verts, z_at(f - 0.012), z_at(f + 0.012))
        if len(sub) >= 10:
            w = float(np.percentile(sub[:, 0], 95) - np.percentile(sub[:, 0], 5))
            if w < best_neck_w:
                best_neck_w = w
                best_neck_z = z_at(f)
    neck_z = max(z_at(0.75), min(z_at(0.87), best_neck_z))
    neck_sub = _slice_stats(verts, neck_z - 0.015 * h, neck_z + 0.015 * h)
    neck_x = float(np.median(neck_sub[:, 0])) if len(neck_sub) else cx
    neck_y = float(np.median(neck_sub[:, 1])) if len(neck_sub) else cy

    head_sub = _slice_stats(verts, neck_z + 0.03 * h, z_max)
    head_x = float(np.median(head_sub[:, 0])) if len(head_sub) else neck_x
    head_y = float(np.median(head_sub[:, 1])) if len(head_sub) else neck_y

    # 2. Crotch / leg-split height: scan upwards from 0.22H to 0.56H for center X occupancy
    crotch_z = z_at(0.46)
    center_band = 0.018 * h
    found_gap = False
    for i in range(28):
        f = 0.22 + i * (0.34 / 27.0)
        sub = _slice_stats(verts, z_at(f - 0.010), z_at(f + 0.010))
        if len(sub) < 12:
            continue
        in_center = int(np.sum(np.abs(sub[:, 0] - cx) < center_band))
        ratio = in_center / max(len(sub), 1)
        if ratio < 0.03:
            found_gap = True
        elif found_gap and ratio >= 0.05:
            crotch_z = z_at(f)
            break
    crotch_z = max(z_at(0.36), min(z_at(0.53), crotch_z))

    # 3. Torso spine centers (hips, waist, chest)
    hips_z = crotch_z + 0.035 * h
    shoulder_z = max(hips_z + 0.16 * h, neck_z - 0.048 * h)
    waist_z = hips_z + (shoulder_z - hips_z) * 0.36
    chest_z = hips_z + (shoulder_z - hips_z) * 0.72

    def _center_xy(z_val: float, half_band: float = 0.02, max_dx: float = 0.12) -> tuple[float, float]:
        sub = _slice_stats(
            verts,
            z_val - half_band * h,
            z_val + half_band * h,
            x_min=cx - max_dx * h,
            x_max=cx + max_dx * h,
        )
        if len(sub) >= 6:
            return float(np.median(sub[:, 0])), float(np.median(sub[:, 1]))
        return cx, cy

    hips_x, hips_y = _center_xy(hips_z, max_dx=0.14)
    waist_x, waist_y = _center_xy(waist_z, max_dx=0.10)
    chest_x, chest_y = _center_xy(chest_z, max_dx=0.11)

    # 4. Legs (L = +X, R = -X in Blender front = -Y)
    legs = {}
    leg_h = max(crotch_z - z_min, 0.25 * h)
    knee_z = z_min + leg_h * 0.53
    ankle_z = z_min + max(leg_h * 0.14, 0.055 * h)
    for side, s in (("L", 1.0), ("R", -1.0)):
        x_lo = cx + 0.005 * h if s > 0 else None
        x_hi = None if s > 0 else cx - 0.005 * h

        thigh_sub = _slice_stats(verts, crotch_z - 0.08 * h, crotch_z - 0.01 * h, x_min=x_lo, x_max=x_hi)
        if len(thigh_sub) >= 8:
            # Pull hip socket slightly inward from outer silhouette (handles wide/stylized hips cleanly)
            tx = cx + s * max(0.032 * h, min(0.085 * h, abs(float(np.median(thigh_sub[:, 0])) - cx) * 0.78))
            ty = float(np.median(thigh_sub[:, 1]))
        else:
            tx, ty = cx + s * 0.055 * h, hips_y

        knee_sub = _slice_stats(verts, knee_z - 0.03 * h, knee_z + 0.03 * h, x_min=x_lo, x_max=x_hi)
        if len(knee_sub) >= 6:
            kx = float(np.median(knee_sub[:, 0]))
            ky = float(np.median(knee_sub[:, 1])) - 0.012 * h  # slight forward knee pole bias (-Y)
        else:
            kx, ky = tx, ty - 0.012 * h

        ankle_sub = _slice_stats(verts, ankle_z - 0.025 * h, ankle_z + 0.025 * h, x_min=x_lo, x_max=x_hi)
        if len(ankle_sub) >= 6:
            ax = float(np.median(ankle_sub[:, 0]))
            ay = float(np.median(ankle_sub[:, 1]))
        else:
            ax, ay = kx, ty + 0.005 * h

        foot_sub = _slice_stats(verts, z_min, ankle_z + 0.01 * h, x_min=x_lo, x_max=x_hi)
        if len(foot_sub) >= 6:
            toe_tip_y = float(np.percentile(foot_sub[:, 1], 3))
            heel_y = float(np.percentile(foot_sub[:, 1], 97))
            fx = float(np.median(foot_sub[:, 0]))
        else:
            toe_tip_y = ay - 0.09 * h
            heel_y = ay + 0.03 * h
            fx = ax
        # Ensure toe is always forward of ankle (-Y)
        if toe_tip_y > ay - 0.03 * h:
            toe_tip_y = ay - 0.075 * h
        toe_base_y = ay + (toe_tip_y - ay) * 0.65

        legs[side] = {
            "hip": [tx, ty, hips_z],
            "knee": [kx, ky, knee_z],
            "ankle": [ax, ay, ankle_z],
            "toe_base": [fx, toe_base_y, z_min + 0.015 * h],
            "toe_tip": [fx, toe_tip_y, z_min + 0.012 * h],
            "heel": [fx, max(heel_y, ay + 0.02 * h), z_min],
        }

    # 5. Arms & pose detection (T-pose vs A-pose / relaxed)
    arms = {}
    pose_detected = "a_pose"
    for side, s in (("L", 1.0), ("R", -1.0)):
        x_lo = cx + 0.01 * h if s > 0 else None
        x_hi = None if s > 0 else cx - 0.01 * h

        sh_sub = _slice_stats(verts, shoulder_z - 0.03 * h, shoulder_z + 0.025 * h, x_min=x_lo, x_max=x_hi)
        if len(sh_sub) >= 8:
            outer_sh_dx = float(np.percentile(s * (sh_sub[:, 0] - cx), 94))
            sh_y = float(np.median(sh_sub[:, 1]))
        else:
            outer_sh_dx = 0.12 * h
            sh_y = chest_y
        # Clamp shoulder joint inside deltoid volume
        sh_dx = max(0.065 * h, min(0.145 * h, outer_sh_dx * 0.78))
        clavicle_head = [cx + s * 0.02 * h, chest_y - 0.015 * h, shoulder_z + 0.01 * h]
        shoulder_pt = [cx + s * sh_dx, sh_y, shoulder_z]

        # Find hand/arm extremity on this side in arm vertical zone
        arm_zone = _slice_stats(verts, crotch_z - 0.06 * h, shoulder_z + 0.03 * h, x_min=x_lo, x_max=x_hi)
        if len(arm_zone) >= 16:
            lat = s * (arm_zone[:, 0] - cx)
            # Check T-pose first: far lateral reach near shoulder height
            high_arm = arm_zone[arm_zone[:, 2] >= shoulder_z - 0.09 * h]
            high_lat = float(np.percentile(s * (high_arm[:, 0] - cx), 99)) if len(high_arm) >= 6 else 0.0
            if high_lat > 0.28 * h:
                pose_detected = "t_pose"
                tip_mask = (s * (high_arm[:, 0] - cx)) >= high_lat * 0.92
                tip_pts = high_arm[tip_mask]
                hand_tip = [float(np.median(tip_pts[:, 0])), float(np.median(tip_pts[:, 1])), float(np.median(tip_pts[:, 2]))]
            else:
                pose_detected = "a_pose"
                # In A-pose, hands hang down outside the torso/hips; inspect extreme lateral band
                lat_p98 = float(np.percentile(lat, 98.5))
                outer_band = arm_zone[lat >= lat_p98 * 0.88]
                # Lowest part of outer lateral band is the hand/fingertips
                z_low = float(np.percentile(outer_band[:, 2], 12))
                hand_pts = outer_band[outer_band[:, 2] <= z_low + 0.04 * h]
                if len(hand_pts) >= 3:
                    hand_tip = [
                        float(np.median(hand_pts[:, 0])),
                        float(np.median(hand_pts[:, 1])),
                        float(np.median(hand_pts[:, 2])),
                    ]
                else:
                    hand_tip = [cx + s * (sh_dx + 0.11 * h), sh_y, crotch_z + 0.01 * h]
        else:
            hand_tip = [cx + s * (sh_dx + 0.11 * h), sh_y, crotch_z + 0.02 * h]

        # Wrist sits ~14% back from fingertip towards shoulder
        wrist_pt = [
            shoulder_pt[0] + (hand_tip[0] - shoulder_pt[0]) * 0.86,
            shoulder_pt[1] + (hand_tip[1] - shoulder_pt[1]) * 0.86,
            shoulder_pt[2] + (hand_tip[2] - shoulder_pt[2]) * 0.86,
        ]
        # Elbow sits at midpoint of upper arm + slight backward (+Y) bend for clean IK/pole
        elbow_pt = [
            (shoulder_pt[0] + wrist_pt[0]) * 0.5,
            (shoulder_pt[1] + wrist_pt[1]) * 0.5 + 0.015 * h,
            (shoulder_pt[2] + wrist_pt[2]) * 0.5,
        ]
        # Refine elbow X/Y against actual outer arm slice if enough vertices exist
        el_sub = _slice_stats(verts, elbow_pt[2] - 0.02 * h, elbow_pt[2] + 0.02 * h, x_min=x_lo, x_max=x_hi)
        if len(el_sub) >= 10:
            el_lat = s * (el_sub[:, 0] - cx)
            el_outer = el_sub[el_lat >= float(np.percentile(el_lat, 80))]
            if len(el_outer) >= 4:
                elbow_pt[0] = float(np.median(el_outer[:, 0]))
                elbow_pt[1] = float(np.median(el_outer[:, 1])) + 0.012 * h

        arms[side] = {
            "clavicle": clavicle_head,
            "shoulder": shoulder_pt,
            "elbow": elbow_pt,
            "wrist": wrist_pt,
            "hand_tip": hand_tip,
        }

    return {
        "height_m": round(h, 4),
        "z_min": z_min,
        "z_max": z_max,
        "pose_detected": pose_detected,
        "hips": [hips_x, hips_y, hips_z],
        "waist": [waist_x, waist_y, waist_z],
        "chest": [chest_x, chest_y, chest_z],
        "neck": [neck_x, neck_y, neck_z],
        "head_base": [head_x, head_y, neck_z + 0.045 * h],
        "head_top": [head_x, head_y, z_max - 0.01 * h],
        "legs": legs,
        "arms": arms,
    }


def _build_humanoid_armature(lm: dict, name: str = "HumanoidRig"):
    """Create a clean 23-bone game-ready humanoid armature (Unity/Godot/Unreal/Mixamo friendly)."""
    bpy = bpy_mod()
    from mathutils import Vector

    arm_data = bpy.data.armatures.new(f"{name}_Data")
    arm_data.display_type = "OCTAHEDRAL"
    arm_obj = bpy.data.objects.new(name, arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    arm_obj.show_in_front = True
    select_only([arm_obj])
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def add_bone(bname: str, head, tail, parent=None, connect: bool = False):
        b = eb.new(bname)
        hv = Vector(head)
        tv = Vector(tail)
        if (tv - hv).length < 1e-4:
            tv = hv + Vector((0, 0, 0.02))
        b.head = hv
        b.tail = tv
        b.use_deform = True
        if parent is not None:
            b.parent = parent
            b.use_connect = connect
        return b

    hips = add_bone("Hips", lm["hips"], lm["waist"])
    spine = add_bone("Spine", lm["waist"], lm["chest"], hips, connect=True)
    chest = add_bone("Chest", lm["chest"], lm["neck"], spine, connect=True)
    neck = add_bone("Neck", lm["neck"], lm["head_base"], chest, connect=True)
    add_bone("Head", lm["head_base"], lm["head_top"], neck, connect=True)

    for side in ("L", "R"):
        arm = lm["arms"][side]
        sh = add_bone(f"Shoulder.{side}", arm["clavicle"], arm["shoulder"], chest, connect=False)
        ua = add_bone(f"UpperArm.{side}", arm["shoulder"], arm["elbow"], sh, connect=True)
        la = add_bone(f"LowerArm.{side}", arm["elbow"], arm["wrist"], ua, connect=True)
        add_bone(f"Hand.{side}", arm["wrist"], arm["hand_tip"], la, connect=True)

        leg = lm["legs"][side]
        ul = add_bone(f"UpperLeg.{side}", leg["hip"], leg["knee"], hips, connect=False)
        ll = add_bone(f"LowerLeg.{side}", leg["knee"], leg["ankle"], ul, connect=True)
        ft = add_bone(f"Foot.{side}", leg["ankle"], leg["toe_base"], ll, connect=True)
        add_bone(f"Toe.{side}", leg["toe_base"], leg["toe_tip"], ft, connect=True)

    bpy.ops.armature.select_all(action="SELECT")
    bpy.ops.armature.calculate_roll(type="GLOBAL_NEG_Y")
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


def _build_rigify_armature(lm: dict, name: str = "RigifyRig"):
    """Build a full Blender Rigify control rig (IK/FK/stretch + deform bones) fitted to real mesh landmarks."""
    bpy = bpy_mod()
    from mathutils import Vector

    bpy.ops.preferences.addon_enable(module="rigify")
    bpy.ops.object.armature_basic_human_metarig_add()
    meta = bpy.context.active_object
    meta.name = f"_hi3d_metarig_{name}"

    select_only([meta])
    bpy.ops.object.mode_set(mode="EDIT")
    eb = meta.data.edit_bones

    def set_b(bname: str, head=None, tail=None):
        b = eb.get(bname)
        if b is None:
            return
        if head is not None:
            b.head = Vector(head)
        if tail is not None:
            b.tail = Vector(tail)

    h = lm["height_m"]
    hips = Vector(lm["hips"])
    waist = Vector(lm["waist"])
    chest = Vector(lm["chest"])
    neck = Vector(lm["neck"])
    head_base = Vector(lm["head_base"])
    head_top = Vector(lm["head_top"])

    # Spine chain: spine -> spine.001 -> spine.002 -> spine.003 -> spine.004 (neck) -> spine.005 -> spine.006 (head)
    p0 = hips - Vector((0, 0, 0.02 * h))
    p1 = hips.lerp(waist, 0.5)
    p2 = waist
    p3 = waist.lerp(chest, 0.65)
    p4 = neck
    p5 = neck.lerp(head_base, 0.55)
    p6 = head_base
    set_b("spine", p0, p1)
    set_b("spine.001", p1, p2)
    set_b("spine.002", p2, p3)
    set_b("spine.003", p3, p4)
    set_b("spine.004", p4, p5)
    set_b("spine.005", p5, p6)
    set_b("spine.006", p6, head_top)

    for side, s in (("L", 1.0), ("R", -1.0)):
        arm = lm["arms"][side]
        set_b(f"shoulder.{side}", arm["clavicle"], arm["shoulder"])
        set_b(f"upper_arm.{side}", arm["shoulder"], arm["elbow"])
        set_b(f"forearm.{side}", arm["elbow"], arm["wrist"])
        set_b(f"hand.{side}", arm["wrist"], arm["hand_tip"])

        leg = lm["legs"][side]
        set_b(f"thigh.{side}", leg["hip"], leg["knee"])
        set_b(f"shin.{side}", leg["knee"], leg["ankle"])
        set_b(f"foot.{side}", leg["ankle"], leg["toe_base"])
        set_b(f"toe.{side}", leg["toe_base"], leg["toe_tip"])
        # Pelvis & breast helper bones
        set_b(f"pelvis.{side}", hips, Vector(leg["hip"]) + Vector((s * 0.02 * h, -0.02 * h, 0.01 * h)))
        if eb.get(f"breast.{side}"):
            b_head = Vector((hips.x + s * 0.055 * h, chest.y - 0.02 * h, chest.z + 0.02 * h))
            set_b(f"breast.{side}", b_head, b_head + Vector((0, -0.07 * h, -0.01 * h)))
        # Heel roll bone spans across foot width at Z = z_min
        if eb.get(f"heel.02.{side}"):
            heel = Vector(leg["heel"])
            half_w = 0.022 * h
            set_b(f"heel.02.{side}", heel + Vector((-half_w, 0, 0)), heel + Vector((half_w, 0, 0)))

    bpy.ops.object.mode_set(mode="OBJECT")
    select_only([meta])
    bpy.ops.pose.rigify_generate()
    rig_obj = bpy.context.active_object
    rig_obj.name = name
    rig_obj.show_in_front = True

    # Hide metarig & widget collection from renders
    bpy.data.objects.remove(meta, do_unlink=True)
    for col in bpy.data.collections:
        if col.name.startswith("WGTS_"):
            col.hide_render = True
            col.hide_viewport = True
    return rig_obj


def _vertex_weight_coverage(mesh_obj) -> tuple[int, int, float]:
    n = len(mesh_obj.data.vertices)
    if n == 0:
        return 0, 0, 0.0
    weighted = 0
    for v in mesh_obj.data.vertices:
        if any(g.weight > 1e-4 for g in v.groups):
            weighted += 1
    return weighted, n, (weighted / n) * 100.0


def _assign_unweighted_nearest_bone(mesh_obj, arm_obj) -> int:
    """Guarantee 100% vertex weighting by assigning any unweighted vertices to nearest deform bone segments."""
    import numpy as np

    deform_bones = [b for b in arm_obj.data.bones if b.use_deform]
    if not deform_bones:
        deform_bones = list(arm_obj.data.bones)
    if not deform_bones:
        return 0

    unweighted_indices = [
        v.index for v in mesh_obj.data.vertices if not any(g.weight > 1e-4 for g in v.groups)
    ]
    if not unweighted_indices:
        return 0

    arm_mat = np.array(arm_obj.matrix_world, dtype=np.float64)
    mesh_mat = np.array(mesh_obj.matrix_world, dtype=np.float64)

    # Precompute bone segments in world space
    heads = np.array([(arm_mat[:3, :3] @ np.array(b.head_local) + arm_mat[:3, 3]) for b in deform_bones])
    tails = np.array([(arm_mat[:3, :3] @ np.array(b.tail_local) + arm_mat[:3, 3]) for b in deform_bones])
    ab = tails - heads
    ab_len2 = np.maximum(np.sum(ab * ab, axis=1), 1e-10)

    # Ensure vertex groups exist
    vg_map = {}
    for b in deform_bones:
        vg = mesh_obj.vertex_groups.get(b.name)
        if vg is None:
            vg = mesh_obj.vertex_groups.new(name=b.name)
        vg_map[b.name] = vg

    pts_local = np.array([mesh_obj.data.vertices[i].co[:] for i in unweighted_indices], dtype=np.float64)
    pts_world = pts_local @ mesh_mat[:3, :3].T + mesh_mat[:3, 3]

    # Point-to-segment distance matrix: (M, B)
    # Chunk to keep RAM modest on 16GB machine
    chunk = 4096
    for start in range(0, len(unweighted_indices), chunk):
        end = min(start + chunk, len(unweighted_indices))
        p = pts_world[start:end]  # (C, 3)
        ap = p[:, None, :] - heads[None, :, :]  # (C, B, 3)
        t = np.clip(np.sum(ap * ab[None, :, :], axis=2) / ab_len2[None, :], 0.0, 1.0)
        closest = heads[None, :, :] + t[:, :, None] * ab[None, :, :]
        d2 = np.sum((p[:, None, :] - closest) ** 2, axis=2)  # (C, B)
        nearest = np.argmin(d2, axis=1)
        for local_i, b_idx in enumerate(nearest):
            v_idx = unweighted_indices[start + local_i]
            vg_map[deform_bones[int(b_idx)].name].add([v_idx], 1.0, "REPLACE")

    return len(unweighted_indices)


def _cleanup_cross_side_weights(mesh_obj, arm_obj=None) -> None:
    """Strip cross-side bone weight bleed (.L <-> .R) AND arm-to-skirt/hip bleed on A-pose figures."""
    import numpy as np

    me = mesh_obj.data
    n = len(me.vertices)
    if n == 0 or not mesh_obj.vertex_groups:
        return

    coords = np.empty(n * 3, dtype=np.float64)
    me.vertices.foreach_get("co", coords)
    coords = coords.reshape((n, 3))
    mat = np.array(mesh_obj.matrix_world, dtype=np.float64)
    verts = coords @ mat[:3, :3].T + mat[:3, 3]
    cx = float(np.median(verts[:, 0]))
    h = max(float(verts[:, 2].max() - verts[:, 2].min()), 1e-4)
    margin = 0.008 * h

    left_vgs = [
        vg for vg in mesh_obj.vertex_groups
        if vg.name.endswith(".L") and any(k in vg.name.lower() for k in ("leg", "thigh", "shin", "foot", "toe", "arm", "forearm", "hand"))
    ]
    right_vgs = [
        vg for vg in mesh_obj.vertex_groups
        if vg.name.endswith(".R") and any(k in vg.name.lower() for k in ("leg", "thigh", "shin", "foot", "toe", "arm", "forearm", "hand"))
    ]
    right_side_verts = np.where(verts[:, 0] < cx - margin)[0].tolist()
    left_side_verts = np.where(verts[:, 0] > cx + margin)[0].tolist()
    for vg in left_vgs:
        if right_side_verts:
            vg.remove(right_side_verts)
    for vg in right_vgs:
        if left_side_verts:
            vg.remove(left_side_verts)

    # Prevent A-pose forearm/hand/upper-arm bones from grabbing nearby skirt, hip, or thigh geometry
    if arm_obj is not None:
        arm_mat = np.array(arm_obj.matrix_world, dtype=np.float64)
        for vg in mesh_obj.vertex_groups:
            low = vg.name.lower()
            is_lower_arm = any(k in low for k in ("lowerarm", "forearm", "hand"))
            is_upper_arm = any(k in low for k in ("upperarm", "upper_arm"))
            if not (is_lower_arm or is_upper_arm):
                continue
            bone = arm_obj.data.bones.get(vg.name)
            if bone is None:
                continue
            b_head = arm_mat[:3, :3] @ np.array(bone.head_local) + arm_mat[:3, 3]
            b_tail = arm_mat[:3, :3] @ np.array(bone.tail_local) + arm_mat[:3, 3]
            ab = b_tail - b_head
            ab_len2 = max(float(np.dot(ab, ab)), 1e-10)
            ap = verts - b_head
            t = np.clip((ap @ ab) / ab_len2, 0.0, 1.0)
            closest = b_head + t[:, None] * ab[None, :]
            dist = np.linalg.norm(verts - closest, axis=1)
            max_r = (0.036 * h) if is_lower_arm else (0.052 * h)
            # Reject vertices clearly below the fingertip (thigh/skirt zone) or deep inward inside torso/hips
            z_floor = min(float(b_head[2]), float(b_tail[2])) - 0.032 * h
            bone_lat = np.abs(closest[:, 0] - cx)
            vert_lat = np.abs(verts[:, 0] - cx)
            inward_margin = (0.026 * h) if is_lower_arm else (0.036 * h)
            too_inward = (bone_lat > 0.095 * h) & (vert_lat < bone_lat - inward_margin)
            too_far = (dist > max_r) | (verts[:, 2] < z_floor) | too_inward
            far_idx = np.where(too_far)[0].tolist()
            if far_idx:
                vg.remove(far_idx)


def _skin_mesh_to_armature(mesh_obj, arm_obj) -> dict:
    """Bind mesh to armature via Bone Heat, with automatic Voxel-Proxy Heat Transfer & nearest-bone cleanup."""
    bpy = bpy_mod()

    # Clear existing armature modifiers/parent
    for m in list(mesh_obj.modifiers):
        if m.type == "ARMATURE":
            mesh_obj.modifiers.remove(m)
    mesh_obj.parent = None
    mesh_obj.vertex_groups.clear()

    method = "bone_heat"
    select_only([mesh_obj, arm_obj])
    bpy.context.view_layer.objects.active = arm_obj
    try:
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    except Exception:
        pass

    weighted, total_v, pct = _vertex_weight_coverage(mesh_obj)

    if pct < 90.0:
        # Bone Heat struggled (common on multi-island/non-manifold AI meshes) -> Voxel Proxy Heat Transfer!
        method = "voxel_proxy_heat_transfer"
        mesh_obj.vertex_groups.clear()
        proxy = mesh_obj.copy()
        proxy.data = mesh_obj.data.copy()
        proxy.name = f"_hi3d_rig_proxy_{mesh_obj.name}"
        proxy.parent = None
        for m in list(proxy.modifiers):
            proxy.modifiers.remove(m)
        bpy.context.scene.collection.objects.link(proxy)
        try:
            dims = proxy.dimensions
            h = max(dims.x, dims.y, dims.z, 0.05)
            proxy_pct = 0.0
            # Try clean watertight voxel proxy at ~105 slices, then coarser ~65 slices if needed
            for div in (105.0, 65.0):
                # Reset proxy mesh from original before each attempt
                old_me = proxy.data
                proxy.data = mesh_obj.data.copy()
                bpy.data.meshes.remove(old_me)
                proxy.vertex_groups.clear()
                for m in list(proxy.modifiers):
                    proxy.modifiers.remove(m)
                proxy.parent = None

                select_only([proxy])
                rm = proxy.modifiers.new("hi3d_proxy_voxel", "REMESH")
                rm.mode = "VOXEL"
                rm.voxel_size = max(0.001, h / div)
                bpy.ops.object.modifier_apply(modifier=rm.name)

                select_only([proxy, arm_obj])
                bpy.context.view_layer.objects.active = arm_obj
                try:
                    bpy.ops.object.parent_set(type="ARMATURE_AUTO")
                except Exception:
                    pass
                _, _, proxy_pct = _vertex_weight_coverage(proxy)
                if proxy_pct >= 80.0:
                    break

            if proxy_pct >= 80.0:
                # Bind mesh_obj with empty groups, then transfer smooth heat weights from proxy
                select_only([mesh_obj, arm_obj])
                bpy.context.view_layer.objects.active = arm_obj
                bpy.ops.object.parent_set(type="ARMATURE_NAME")

                select_only([mesh_obj])
                dt = mesh_obj.modifiers.new("hi3d_weight_transfer", "DATA_TRANSFER")
                dt.object = proxy
                dt.use_vert_data = True
                dt.data_types_verts = {"VGROUP_WEIGHTS"}
                dt.vert_mapping = "POLYINTERP_NEAREST"
                bpy.ops.object.datalayout_transfer(modifier=dt.name)
                bpy.ops.object.modifier_apply(modifier=dt.name)
            else:
                method = "envelope_and_nearest"
                select_only([mesh_obj, arm_obj])
                bpy.context.view_layer.objects.active = arm_obj
                bpy.ops.object.parent_set(type="ARMATURE_ENVELOPE")
        finally:
            bpy.data.objects.remove(proxy, do_unlink=True)

    # Prevent cross-side & A-pose arm-to-skirt/hip weight bleed BEFORE nearest-bone fallback
    _cleanup_cross_side_weights(mesh_obj, arm_obj)

    filled_fallback = _assign_unweighted_nearest_bone(mesh_obj, arm_obj)

    # Ensure Armature modifier exists & normalize weights
    has_arm_mod = any(m.type == "ARMATURE" and m.object == arm_obj for m in mesh_obj.modifiers)
    if not has_arm_mod:
        mod = mesh_obj.modifiers.new("Armature", "ARMATURE")
        mod.object = arm_obj
    select_only([mesh_obj])
    try:
        bpy.ops.object.vertex_group_normalize_all(lock_active=False)
    except Exception:
        pass

    weighted, total_v, pct = _vertex_weight_coverage(mesh_obj)
    return {
        "skinning_method": method,
        "weighted_vertices": weighted,
        "total_vertices": total_v,
        "weighted_pct": round(pct, 2),
        "fallback_nearest_assigned": filled_fallback,
        "vertex_groups": len(mesh_obj.vertex_groups),
    }


@mutating
def op_auto_rig(
    rig_type="humanoid",
    auto_decimate=True,
    target_faces=45000,
    armature_name=None,
    replace_existing=True,
    object=None,
    export_path=None,
    export_format=None,
    **_,
):
    """Auto-rig a humanoid character locally in Blender (0 credits): clean Humanoid or full Rigify IK/FK."""
    bpy = bpy_mod()

    objs = mesh_objects(object)
    if not objs:
        raise ValueError("No mesh objects in scene")
    if len(objs) > 1 and object is None:
        # Pick largest mesh or join? Pick largest mesh and report
        objs = [max(objs, key=lambda o: len(o.data.polygons))]
    target = objs[0]

    # Clean old rigs if requested
    if replace_existing:
        for o in list(bpy.context.scene.objects):
            if o.type == "ARMATURE":
                bpy.data.objects.remove(o, do_unlink=True)
        for col in list(bpy.data.collections):
            if col.name.startswith("WGTS_"):
                for wo in list(col.objects):
                    bpy.data.objects.remove(wo, do_unlink=True)
                bpy.data.collections.remove(col)

    select_only([target])
    apply_transforms([target], rotation=True, scale=True)

    faces_before = len(target.data.polygons)
    decimated = False
    if auto_decimate and faces_before > int(target_faces):
        op_decimate(target_faces=int(target_faces), method="collapse", object=target.name)
        decimated = True
    faces_after = len(target.data.polygons)

    lm = _analyze_humanoid_landmarks(target)

    rt = (rig_type or "humanoid").lower()
    if rt == "humanoid":
        arm_obj = _build_humanoid_armature(lm, name=armature_name or "HumanoidRig")
    elif rt == "rigify":
        arm_obj = _build_rigify_armature(lm, name=armature_name or "RigifyRig")
    else:
        raise ValueError(f"Unknown rig_type {rig_type!r}; choose 'humanoid' or 'rigify'")

    skin_info = _skin_mesh_to_armature(target, arm_obj)
    bpy.context.view_layer.update()

    exported = None
    if export_path:
        fmt = (export_format or os.path.splitext(export_path)[1].lstrip(".") or "glb").lower()
        exported = op_export(export_path, format=fmt, objects=[target.name], include_armatures=True)

    return {
        "object": target.name,
        "armature": arm_obj.name,
        "rig_type": rt,
        "bones_total": len(arm_obj.data.bones),
        "deform_bones": sum(1 for b in arm_obj.data.bones if b.use_deform),
        "pose_detected": lm["pose_detected"],
        "faces_before": faces_before,
        "faces_after": faces_after,
        "auto_decimated": decimated,
        "landmarks": {
            "height_m": lm["height_m"],
            "hips_z": round(lm["hips"][2], 4),
            "neck_z": round(lm["neck"][2], 4),
            "head_top_z": round(lm["head_top"][2], 4),
        },
        **skin_info,
        "exported": exported,
    }


# Named pose presets (Euler XYZ degrees, calibrated for GLOBAL_POS_Y bone roll:
# Spine/Head: +X pitch fwd, +Y yaw left, +Z tilt right
# Downward limbs (Arms/Legs): -X swing fwd / +X bend back, +Z abducts .L / -Z abducts .R)
_HUMANOID_POSE_PRESETS = {
    "rest": {},
    "hero": {
        "Hips": [0, -10, 0],
        "Spine": [-4, 6, 0],
        "Chest": [-6, 10, 0],
        "Head": [3, -16, 0],
        "UpperArm.L": [8, 0, 32],
        "LowerArm.L": [-14, 0, -56],
        "UpperArm.R": [8, 0, -32],
        "LowerArm.R": [-14, 0, 56],
        "UpperLeg.L": [-12, 0, 8],
        "LowerLeg.L": [14, 0, 0],
        "UpperLeg.R": [8, 0, -8],
        "LowerLeg.R": [8, 0, 0],
    },
    "wave": {
        "Spine": [0, -6, -4],
        "Chest": [-4, -8, -4],
        "Head": [-4, 16, 6],
        "Shoulder.R": [0, 0, -18],
        "UpperArm.R": [0, 0, -138],
        "LowerArm.R": [0, 0, 26],
        "Hand.R": [0, 0, 10],
        "UpperArm.L": [6, 0, 22],
        "LowerArm.L": [-16, 0, -34],
        "UpperLeg.L": [-8, 0, 5],
        "LowerLeg.L": [10, 0, 0],
        "UpperLeg.R": [6, 0, -5],
        "LowerLeg.R": [6, 0, 0],
    },
    "contrapposto": {
        "Hips": [0, 12, -5],
        "Spine": [0, -6, 4],
        "Chest": [-4, -10, 4],
        "Head": [4, 18, -5],
        "UpperArm.L": [8, 0, 26],
        "LowerArm.L": [-16, 0, -44],
        "UpperArm.R": [-6, 0, -14],
        "LowerArm.R": [-12, 0, 10],
        "UpperLeg.L": [-14, 0, 5],
        "LowerLeg.L": [22, 0, 0],
        "UpperLeg.R": [4, 0, -4],
        "LowerLeg.R": [4, 0, 0],
    },
    "action": {
        "Hips": [6, -16, 0],
        "Spine": [6, 10, 0],
        "Chest": [4, 14, 0],
        "Head": [-8, -18, 0],
        "UpperArm.L": [-20, 0, 55],
        "LowerArm.L": [-36, 0, 14],
        "UpperArm.R": [14, 0, -48],
        "LowerArm.R": [-32, 0, -14],
        "UpperLeg.L": [-22, 0, 12],
        "LowerLeg.L": [26, 0, 0],
        "UpperLeg.R": [16, 0, -12],
        "LowerLeg.R": [20, 0, 0],
    },
    "walk_step": {
        "Hips": [0, 8, 0],
        "Chest": [0, -12, 0],
        "UpperArm.L": [-18, 0, 8],
        "LowerArm.L": [-20, 0, 0],
        "UpperArm.R": [20, 0, -8],
        "LowerArm.R": [-26, 0, 0],
        "UpperLeg.L": [18, 0, 0],
        "LowerLeg.L": [20, 0, 0],
        "UpperLeg.R": [-22, 0, 0],
        "LowerLeg.R": [14, 0, 0],
    },
    "t_pose": {
        "UpperArm.L": [0, 0, 68],
        "UpperArm.R": [0, 0, -68],
    },
    "a_pose": {
        "UpperArm.L": [0, 0, 18],
        "UpperArm.R": [0, 0, -18],
    },
}

_RIGIFY_BONE_MAP = {
    "Hips": "torso",
    "Spine": "spine_fk.001",
    "Chest": "chest",
    "Neck": "neck",
    "Head": "head",
    "Shoulder.L": "shoulder.L",
    "Shoulder.R": "shoulder.R",
    "UpperArm.L": "upper_arm_fk.L",
    "LowerArm.L": "forearm_fk.L",
    "Hand.L": "hand_fk.L",
    "UpperArm.R": "upper_arm_fk.R",
    "LowerArm.R": "forearm_fk.R",
    "Hand.R": "hand_fk.R",
    "UpperLeg.L": "thigh_fk.L",
    "LowerLeg.L": "shin_fk.L",
    "Foot.L": "foot_fk.L",
    "UpperLeg.R": "thigh_fk.R",
    "LowerLeg.R": "shin_fk.R",
    "Foot.R": "foot_fk.R",
}


@mutating
def op_pose_rig(
    preset=None,
    bone_rotations=None,
    armature=None,
    bake_pose=False,
    keep_armature=True,
    object=None,
    **_,
):
    """Apply a named pose preset or custom per-bone Euler rotations (degrees) to a rigged model, with optional pose bake."""
    bpy = bpy_mod()

    arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    if armature:
        arms = [a for a in arms if a.name == armature]
    if not arms:
        raise ValueError("No armature in scene. Run `blender_auto_rig` first.")
    arm_obj = arms[0]
    arm_name = arm_obj.name
    is_rigify = "torso" in arm_obj.pose.bones and "upper_arm_fk.L" in arm_obj.pose.bones

    # Reset all pose transforms first
    for pb in arm_obj.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)

    # Switch Rigify limbs to FK mode so FK control rotations deform the character cleanly
    if is_rigify:
        for parent_ctrl in ("upper_arm_parent.L", "upper_arm_parent.R", "thigh_parent.L", "thigh_parent.R"):
            pb = arm_obj.pose.bones.get(parent_ctrl)
            if pb is not None and "IK_FK" in pb:
                pb["IK_FK"] = 1.0

    rotations: dict[str, list[float]] = {}
    if preset:
        pkey = preset.lower()
        if pkey not in _HUMANOID_POSE_PRESETS:
            raise ValueError(f"Unknown pose preset {preset!r}; choose from {sorted(_HUMANOID_POSE_PRESETS)}")
        rotations.update(_HUMANOID_POSE_PRESETS[pkey])
    if bone_rotations:
        for k, v in bone_rotations.items():
            rotations[str(k)] = [float(v[0]), float(v[1]), float(v[2])]

    applied = {}
    skipped = []
    for bname, degs in rotations.items():
        target_name = bname
        if target_name not in arm_obj.pose.bones and is_rigify and bname in _RIGIFY_BONE_MAP:
            target_name = _RIGIFY_BONE_MAP[bname]
        pb = arm_obj.pose.bones.get(target_name)
        if pb is None:
            skipped.append(bname)
            continue
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = (math.radians(degs[0]), math.radians(degs[1]), math.radians(degs[2]))
        applied[target_name] = [round(float(d), 2) for d in degs]

    bpy.context.view_layer.update()

    baked_objects = []
    if bake_pose:
        targets = mesh_objects(object)
        for o in targets:
            arm_mods = [m for m in o.modifiers if m.type == "ARMATURE" and m.object == arm_obj]
            if not arm_mods:
                continue
            select_only([o])
            for m in arm_mods:
                bpy.ops.object.modifier_apply(modifier=m.name)
            o.parent = None
            baked_objects.append(o.name)
        if not keep_armature:
            bpy.data.objects.remove(arm_obj, do_unlink=True)
        else:
            # Re-reset armature to rest if kept after bake
            for pb in arm_obj.pose.bones:
                pb.rotation_euler = (0.0, 0.0, 0.0)
        bpy.context.view_layer.update()

    return {
        "armature": arm_name if arm_name in bpy.data.objects else None,
        "rig_style": "rigify" if is_rigify else "humanoid",
        "preset": preset,
        "applied_bones": applied,
        "skipped_bones": skipped,
        "baked_objects": baked_objects,
    }


OPS = {
    "ping": op_ping,
    "info": op_info,
    "load": op_load,
    "inspect": op_inspect,
    "script": op_script,
    "render": op_render,
    "render_turntable": op_render_turntable,
    "export": op_export,
    "session": op_session,
    "checkpoint": op_checkpoint,
    "scale_to_size": op_scale_to_size,
    "center": op_center,
    "transform": op_transform,
    "decimate": op_decimate,
    "repair": op_repair,
    "split_loose": op_split_loose,
    "join": op_join,
    "delete_objects": op_delete_objects,
    "apply_modifiers": op_apply_modifiers,
    "hollow": op_hollow,
    "print_audit": op_print_audit,
    "image_to_relief": op_image_to_relief,
    "split_model": op_split_model,
    "multicolor_model": op_multicolor_model,
    "retopology": op_retopology,
    "add_base": op_add_base,
    "boolean": op_boolean,
    "sculpt_smooth": op_sculpt_smooth,
    "lay_flat": op_lay_flat,
    "uv_bake": op_uv_bake,
    "lod_chain": op_lod_chain,
    "maker_preset": op_maker_preset,
    "auto_rig": op_auto_rig,
    "pose_rig": op_pose_rig,
}


def main() -> None:
    if "--selfcheck" in ARGS:
        send(selfcheck())
        return
    sc = selfcheck()
    send(
        {
            "event": "ready",
            "backend": sc.get("backend"),
            "blender": sc.get("blender"),
            "python": sc.get("python"),
            "platform": sc.get("platform"),
            "metal_gpu": sc.get("metal_gpu"),
            "pid": os.getpid(),
            "ops": sorted(OPS),
        }
    )
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        rid = None
        req = None
        try:
            req = json.loads(line)
            rid = req.get("id")
            op = req.get("op")
            if op == "quit":
                send({"id": rid, "ok": True, "result": {"bye": True}})
                break
            args = req.get("args") or {}
            if op not in OPS:
                raise ValueError(f"unknown op {op!r}; known: {sorted(OPS)}")
            send({"id": rid, "ok": True, "result": OPS[op](**args)})
        except Exception as e:
            send(
                {
                    "id": rid,
                    "ok": False,
                    "error": {
                        "type": type(e).__name__,
                        "message": str(e)[:2000],
                        "trace": traceback.format_exc()[-4000:],
                    },
                }
            )


if __name__ == "__main__" or IN_BLENDER_APP:
    main()
