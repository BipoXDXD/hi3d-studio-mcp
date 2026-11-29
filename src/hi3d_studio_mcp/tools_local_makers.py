"""Local 0-credit maker tools replacing paid Open API & web-only Hi3D Studio features.

Every tool here executes 100% locally (Blender 5.3 + NumPy + Pillow + Depth Anything V2 ONNX + native 3MF/DST):
  - `image_to_relief`     (watertight 3D relief/lithophane/coin, luminance OR neural Depth Anything V2)
  - `depth_setup`         (install/verify isolated Depth Anything V2 Small ONNX venv via `uv`)
  - `split_model`         (planar/angled/material/loose split with cross-section-aligned boolean joints + preview_only)
  - `multicolor_model`    (perceptual k-means filament quantization + face smoothing + native AMS-ready 3MF)
  - `retopology`          (Quadriflow Quad Remesh with auto manifold prep / Voxel Remesh + optional texture rebake)
  - `image_to_embroidery` (Tajima .dst embroidery file + PNG stitch preview)
  - `convert_mesh`        (one-shot conversion across glb/gltf/obj/stl/fbx/usdz/ply/3mf/blend)
  - `send_to_slicer`      (auto-export 3MF/STL and open directly in Bambu Studio, OrcaSlicer, PrusaSlicer, etc.)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hi3d_studio_mcp.blender_driver import BlenderDriver
from hi3d_studio_mcp.depth_neural import NeuralDepthEngine
from hi3d_studio_mcp.embroidery import generate_embroidery_dst
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import (
    ImageAttachment,
    MultimodalResult,
    ToolDefinition,
    ToolInputError,
)
from hi3d_studio_mcp.security import safe_filename_stem
from hi3d_studio_mcp.slicers import detect_installed_slicers, open_in_slicer


def build_local_maker_tools(
    blender: BlenderDriver,
    ctx: WorkspaceContext,
    depth_engine: NeuralDepthEngine | None = None,
) -> list[ToolDefinition]:
    """Build all 8 zero-credit local maker tools."""
    depth = depth_engine or NeuralDepthEngine()

    def handle_depth_setup(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("status_only"):
            return depth.status()
        res = depth.setup(download_model=bool(args.get("download_model", True)))
        res["credits_spent"] = 0
        return res

    def handle_image_to_relief(args: dict[str, Any]) -> Any:
        image = args.get("image")
        if not image:
            raise ToolInputError("image path is required")
        img_path = ctx.resolve_path(image, must_exist=True)
        depth_mode = str(args.get("depth_mode", "luminance")).lower()

        depth_map_path: str | None = None
        depth_info: dict[str, Any] | None = None
        safe_img_stem = safe_filename_stem(img_path.stem, fallback="image")
        if depth_mode == "neural":
            dm_file = ctx.state_dir / "depth" / f"{safe_img_stem}_depth.png"
            depth_info = depth.estimate_depth(img_path, dm_file, auto_setup=True)
            depth_map_path = str(dm_file)

        safe_stem = safe_filename_stem(str(args.get("name") or f"{safe_img_stem}_relief"), fallback="relief")
        export_path = None
        if args.get("out") or args.get("export_path"):
            if args.get("export_path"):
                export_path = str(ctx.resolve_path(args["export_path"]))
            else:
                out_dir = ctx.resolve_optional_out_dir(args.get("out"))
                fmt = safe_filename_stem(str(args.get("format", "stl")), fallback="stl").lower()
                export_path = str(out_dir / f"{safe_stem}.{fmt}")
        elif args.get("format"):
            fmt = safe_filename_stem(str(args["format"]), fallback="stl").lower()
            export_path = str(ctx.out_dir / f"{safe_stem}.{fmt}")

        res = blender.call(
            "image_to_relief",
            {
                "image_path": str(img_path),
                "depth_map_path": depth_map_path,
                "width_mm": float(args.get("width_mm", args.get("width", 100.0))),
                "thickness_base_mm": float(args.get("thickness_base_mm", args.get("thickness_base", 3.0))),
                "height_relief_mm": float(args.get("height_relief_mm", args.get("height_relief", 4.0))),
                "sculpmode": args.get("sculpmode", "emboss"),
                "shape_base": args.get("shape_base", "rect"),
                "rmbg": bool(args.get("rmbg", True)),
                "bg_tolerance": float(args.get("bg_tolerance", 0.12)),
                "invert": bool(args.get("invert", False)),
                "smooth_radius": int(args.get("smooth_radius", 1)),
                "resolution": int(args.get("resolution", 256)),
                "clear_scene": bool(args.get("clear_scene", True)),
                "name": args.get("name") or f"{img_path.stem}_Relief",
                "export_path": export_path,
                "export_format": args.get("format"),
            },
            timeout_s=240,
        )
        res["credits_spent"] = 0
        res["depth_mode"] = depth_mode
        res["engine"] = "local_depth_anything_v2_blender" if depth_mode == "neural" else "local_blender_numpy"
        if depth_info:
            res["neural_depth"] = depth_info
            if depth_map_path and Path(depth_map_path).is_file():
                return MultimodalResult(payload=res, images=[ImageAttachment.from_file(depth_map_path)])
        return res

    def handle_split_model(args: dict[str, Any]) -> Any:
        if args.get("mesh"):
            mesh_path = ctx.resolve_path(args["mesh"], must_exist=True)
            blender.call("load", {"path": str(mesh_path), "clear": True})
        export_dir = None
        if args.get("out") or args.get("export_dir"):
            export_dir = str(ctx.resolve_optional_out_dir(args.get("export_dir") or args.get("out")))
        preview_only = bool(args.get("preview_only", False))
        preview_out = str(ctx.renders_dir / "split_preview") if preview_only else None
        res = blender.call(
            "split_model",
            {
                "mode": args.get("mode", "planar"),
                "axis": args.get("axis", "auto"),
                "parts": int(args.get("parts", 2)),
                "ratio": args.get("ratio"),
                "plane_rotate_deg": args.get("plane_rotate_deg"),
                "joint": args.get("joint", "pin"),
                "clearance_mm": float(args.get("clearance_mm", 0.25)),
                "joint_diameter_mm": args.get("joint_diameter_mm"),
                "joint_depth_mm": args.get("joint_depth_mm"),
                "max_joints_per_cut": int(args.get("max_joints_per_cut", 2)),
                "preview_only": preview_only,
                "preview_out": preview_out,
                "object": args.get("object"),
                "export_dir": export_dir,
                "export_format": args.get("format", "glb"),
            },
            timeout_s=300,
        )
        res["credits_spent"] = 0
        res["engine"] = "local_blender_boolean"
        if preview_only:
            imgs = [
                ImageAttachment.from_file(p)
                for p in (res.get("render") or {}).get("images", [])
                if Path(p).is_file()
            ]
            if imgs:
                return MultimodalResult(payload=res, images=imgs)
        return res

    def handle_multicolor_model(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("mesh"):
            mesh_path = ctx.resolve_path(args["mesh"], must_exist=True)
            blender.call("load", {"path": str(mesh_path), "clear": True})
        export_path = None
        fmt = safe_filename_stem(str(args.get("format", "3mf")), fallback="3mf").lower()
        if args.get("export_path"):
            export_path = str(ctx.resolve_path(args["export_path"]))
        elif args.get("out") or args.get("mesh"):
            out_dir = ctx.resolve_optional_out_dir(args.get("out"))
            raw_stem = args.get("name") or (Path(args["mesh"]).stem + "_multicolor" if args.get("mesh") else "model_multicolor")
            stem = safe_filename_stem(str(raw_stem), fallback="model_multicolor")
            export_path = str(out_dir / f"{stem}.{fmt}")

        res = blender.call(
            "multicolor_model",
            {
                "number_color": int(args.get("number_color", 4)),
                "palette_hex": args.get("palette_hex"),
                "smooth_passes": int(args.get("smooth_passes", 2)),
                "threemf_mode": args.get("threemf_mode", "by_material"),
                "object": args.get("object"),
                "export_path": export_path,
                "export_format": fmt,
            },
            timeout_s=300,
        )
        res["credits_spent"] = 0
        res["engine"] = "local_blender_kmeans_3mf"
        return res

    def handle_retopology(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("mesh"):
            mesh_path = ctx.resolve_path(args["mesh"], must_exist=True)
            blender.call("load", {"path": str(mesh_path), "clear": True})
        res = blender.call(
            "retopology",
            {
                "mode": args.get("mode", "quad"),
                "target_faces": int(args.get("target_faces", 50000)),
                "voxel_size_mm": args.get("voxel_size_mm"),
                "preserve_sharp": bool(args.get("preserve_sharp", True)),
                "symmetry": bool(args.get("symmetry", False)),
                "auto_prepare": bool(args.get("auto_prepare", True)),
                "rebake_textures": bool(args.get("rebake_textures", False)),
                "bake_resolution": int(args.get("bake_resolution", 1024)),
                "object": args.get("object"),
            },
            timeout_s=360,
        )
        res["credits_spent"] = 0
        res["engine"] = "local_blender_remesh"
        return res

    def handle_image_to_embroidery(args: dict[str, Any]) -> Any:
        image = args.get("image")
        if not image:
            raise ToolInputError("image path is required")
        img_path = ctx.resolve_path(image, must_exist=True)
        out_dir = ctx.resolve_optional_out_dir(args.get("out"))
        stem = safe_filename_stem(str(args.get("name") or f"{img_path.stem}_embroidery"), fallback="embroidery")
        dst_path = out_dir / f"{stem}.dst"
        preview_path = out_dir / f"{stem}_preview.png"
        res = generate_embroidery_dst(
            img_path,
            dst_path,
            preview_path=preview_path,
            width_mm=float(args.get("width_mm", 80.0)),
            color_count=int(args.get("color_count", 4)),
            density=args.get("density", "medium"),
            remove_background=bool(args.get("rmbg", True)),
        )
        res["credits_spent"] = 0
        res["engine"] = "local_tajima_dst"
        attachments = [ImageAttachment.from_file(preview_path)] if preview_path.is_file() else []
        return MultimodalResult(payload=res, images=attachments)

    def handle_convert_mesh(args: dict[str, Any]) -> dict[str, Any]:
        src = args.get("input_path")
        dst = args.get("output_path")
        if not src or not dst:
            raise ToolInputError("input_path and output_path are required")
        src_path = ctx.resolve_path(src, must_exist=True)
        dst_path = ctx.resolve_path(dst)
        blender.call("load", {"path": str(src_path), "clear": True})
        if args.get("repair"):
            blender.call("repair", {})
        if args.get("scale_to_mm"):
            blender.call("scale_to_size", {"size_mm": float(args["scale_to_mm"])})
        if args.get("center_floor"):
            blender.call("center", {"center": True, "floor": True})
        exp = blender.call(
            "export",
            {
                "path": str(dst_path),
                "format": args.get("format"),
                "draco": bool(args.get("draco", False)),
                "threemf_mode": args.get("threemf_mode", "single"),
                "white_model": bool(args.get("white_model", False)),
            },
        )
        exp["credits_spent"] = 0
        exp["source"] = str(src_path)
        return exp

    def handle_send_to_slicer(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("list_only"):
            return {"installed_slicers": detect_installed_slicers()}
        file_arg = args.get("file")
        if file_arg:
            target_path = ctx.resolve_path(file_arg, must_exist=True)
        else:
            fmt = safe_filename_stem(str(args.get("format", "3mf")), fallback="3mf").lower()
            name = safe_filename_stem(str(args.get("name") or "slicer_export"), fallback="slicer_export")
            target_path = ctx.out_dir / f"{name}.{fmt}"
            blender.call(
                "export",
                {
                    "path": str(target_path),
                    "format": fmt,
                    "threemf_mode": args.get("threemf_mode", "by_material"),
                    "white_model": bool(args.get("white_model", False)),
                },
            )
        res = open_in_slicer(target_path, slicer=str(args.get("slicer", "auto")))
        res["credits_spent"] = 0
        return res

    return [
        ToolDefinition(
            name="depth_setup",
            description=(
                "Install or verify the isolated local Depth Anything V2 Small ONNX environment (~99 MB model, 0 credits) "
                "used by `image_to_relief(depth_mode='neural')`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "status_only": {"type": "boolean", "default": False},
                    "download_model": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            handler=handle_depth_setup,
        ),
        ToolDefinition(
            name="image_to_relief",
            description=(
                "LOCAL 0-CREDIT 3D Relief generator (replaces paid API image_to_relief). "
                "Supports `depth_mode='luminance'` (crisp for logos/coins) AND `depth_mode='neural'` "
                "(local Depth Anything V2 ONNX AI depth estimation for photos/portraits!). "
                "Builds a 100% watertight solid relief mesh and exports stl/glb/3mf/obj/png/exr."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "image": {"type": "string", "description": "Local image path (png/jpg/webp)."},
                    "depth_mode": {"type": "string", "enum": ["luminance", "neural"], "default": "luminance"},
                    "width_mm": {"type": "number", "default": 100.0, "minimum": 10, "maximum": 600},
                    "thickness_base_mm": {"type": "number", "default": 3.0, "minimum": 0.4, "maximum": 50},
                    "height_relief_mm": {"type": "number", "default": 4.0, "minimum": 0.2, "maximum": 50},
                    "sculpmode": {"type": "string", "enum": ["emboss", "engrave"], "default": "emboss"},
                    "shape_base": {"type": "string", "enum": ["rect", "square", "circle", "oval"], "default": "rect"},
                    "rmbg": {"type": "boolean", "default": True},
                    "bg_tolerance": {"type": "number", "default": 0.12, "minimum": 0.01, "maximum": 0.6},
                    "invert": {"type": "boolean", "default": False},
                    "smooth_radius": {"type": "integer", "default": 1, "minimum": 0, "maximum": 8},
                    "resolution": {"type": "integer", "default": 256, "minimum": 32, "maximum": 1024},
                    "format": {"type": "string", "enum": ["stl", "glb", "3mf", "obj", "ply", "png", "exr"]},
                    "out": {"type": "string"},
                    "export_path": {"type": "string"},
                    "name": {"type": "string"},
                    "clear_scene": {"type": "boolean", "default": True},
                },
                "required": ["image"],
                "additionalProperties": False,
            },
            handler=handle_image_to_relief,
        ),
        ToolDefinition(
            name="split_model",
            description=(
                "LOCAL 0-CREDIT 3D model splitter with cross-section-aligned REAL boolean joints "
                "(pin, dovetail, ball, magnet + clearance_mm), arbitrary angled cut planes (`plane_rotate_deg`), "
                "and `preview_only=true` visual cut-plane preview before slicing. Also supports mode='loose' and 'material'."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mesh": {"type": "string", "description": "Optional mesh path; omit to split the current Blender scene."},
                    "mode": {"type": "string", "enum": ["planar", "loose", "material"], "default": "planar"},
                    "axis": {"type": "string", "enum": ["auto", "x", "y", "z"], "default": "auto"},
                    "parts": {"type": "integer", "default": 2, "minimum": 2, "maximum": 6},
                    "ratio": {"type": "number", "minimum": 0.1, "maximum": 0.9},
                    "plane_rotate_deg": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "Optional [rx, ry, rz] rotation in degrees for an angled cut plane.",
                    },
                    "joint": {"type": "string", "enum": ["none", "pin", "dovetail", "ball", "magnet"], "default": "pin"},
                    "clearance_mm": {"type": "number", "default": 0.25, "minimum": 0.0, "maximum": 2.0},
                    "joint_diameter_mm": {"type": "number", "minimum": 1.0, "maximum": 40.0},
                    "joint_depth_mm": {"type": "number", "minimum": 1.0, "maximum": 40.0},
                    "max_joints_per_cut": {"type": "integer", "default": 2, "minimum": 1, "maximum": 4},
                    "preview_only": {"type": "boolean", "default": False, "description": "Render translucent cut plane preview without modifying geometry."},
                    "object": {"type": "string"},
                    "export_dir": {"type": "string"},
                    "out": {"type": "string"},
                    "format": {"type": "string", "enum": ["glb", "stl", "3mf", "obj", "fbx"], "default": "glb"},
                },
                "additionalProperties": False,
            },
            handler=handle_split_model,
        ),
        ToolDefinition(
            name="multicolor_model",
            description=(
                "LOCAL 0-CREDIT multi-color filament quantizer & native AMS-ready 3MF exporter. "
                "Supports `threemf_mode='by_material'` (1 object per filament for Bambu AMS slots) or `'single'`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mesh": {"type": "string"},
                    "number_color": {"type": "integer", "default": 4, "minimum": 0, "maximum": 8},
                    "palette_hex": {"type": "array", "items": {"type": "string"}},
                    "smooth_passes": {"type": "integer", "default": 2, "minimum": 0, "maximum": 6},
                    "threemf_mode": {"type": "string", "enum": ["by_material", "single"], "default": "by_material"},
                    "object": {"type": "string"},
                    "format": {"type": "string", "enum": ["3mf", "glb", "obj", "fbx"], "default": "3mf"},
                    "export_path": {"type": "string"},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_multicolor_model,
        ),
        ToolDefinition(
            name="retopology",
            description=(
                "LOCAL 0-CREDIT Quad (Quadriflow with automatic manifold repair prep) or Voxel Retopology "
                "(matches Hi3D Studio Retopology range 20k–200k, default 50k) with optional automatic texture rebake."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mesh": {"type": "string"},
                    "mode": {"type": "string", "enum": ["quad", "voxel"], "default": "quad"},
                    "target_faces": {"type": "integer", "default": 50000, "minimum": 200, "maximum": 500000},
                    "voxel_size_mm": {"type": "number", "minimum": 0.1, "maximum": 20.0},
                    "preserve_sharp": {"type": "boolean", "default": True},
                    "symmetry": {"type": "boolean", "default": False},
                    "auto_prepare": {"type": "boolean", "default": True, "description": "Auto-repair non-manifold edges before Quadriflow."},
                    "rebake_textures": {"type": "boolean", "default": False},
                    "bake_resolution": {"type": "integer", "default": 1024, "minimum": 256, "maximum": 4096},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_retopology,
        ),
        ToolDefinition(
            name="image_to_embroidery",
            description="LOCAL 0-CREDIT embroidery digitizer: converts an image into a real Tajima `.dst` stitch file + PNG stitch preview.",
            input_schema={
                "type": "object",
                "properties": {
                    "image": {"type": "string"},
                    "width_mm": {"type": "number", "default": 80.0, "minimum": 10, "maximum": 300},
                    "color_count": {"type": "integer", "default": 4, "minimum": 1, "maximum": 16},
                    "density": {"type": "string", "enum": ["low", "medium", "high"], "default": "medium"},
                    "rmbg": {"type": "boolean", "default": True},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "required": ["image"],
                "additionalProperties": False,
            },
            handler=handle_image_to_embroidery,
        ),
        ToolDefinition(
            name="convert_mesh",
            description="LOCAL 0-CREDIT one-shot 3D mesh converter across glb/gltf/obj/stl/fbx/usdz/ply/3mf/blend with optional repair, scale, and 3MF mode.",
            input_schema={
                "type": "object",
                "properties": {
                    "input_path": {"type": "string"},
                    "output_path": {"type": "string"},
                    "format": {"type": "string", "enum": ["glb", "gltf", "obj", "stl", "fbx", "usdz", "ply", "3mf", "blend"]},
                    "repair": {"type": "boolean", "default": False},
                    "scale_to_mm": {"type": "number", "minimum": 1.0, "maximum": 10000.0},
                    "center_floor": {"type": "boolean", "default": False},
                    "draco": {"type": "boolean", "default": False},
                    "threemf_mode": {"type": "string", "enum": ["single", "by_material"], "default": "single"},
                    "white_model": {"type": "boolean", "default": False},
                },
                "required": ["input_path", "output_path"],
                "additionalProperties": False,
            },
            handler=handle_convert_mesh,
        ),
        ToolDefinition(
            name="send_to_slicer",
            description=(
                "Export the active Blender scene (or open an existing 3MF/STL) directly in a local 3D slicer "
                "(Bambu Studio, OrcaSlicer, PrusaSlicer, Creality Print, ElegooSlicer, Snapmaker, Cura). "
                "Set `list_only=true` to check installed slicers."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "file": {"type": "string", "description": "Optional existing 3MF/STL path; omit to export current Blender scene."},
                    "slicer": {
                        "type": "string",
                        "enum": ["auto", "bambu_studio", "orca_slicer", "prusa_slicer", "creality_print", "elegoo_slicer", "snapmaker", "cura"],
                        "default": "auto",
                    },
                    "format": {"type": "string", "enum": ["3mf", "stl"], "default": "3mf"},
                    "threemf_mode": {"type": "string", "enum": ["by_material", "single"], "default": "by_material"},
                    "white_model": {"type": "boolean", "default": False},
                    "name": {"type": "string"},
                    "list_only": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            handler=handle_send_to_slicer,
        ),
    ]
