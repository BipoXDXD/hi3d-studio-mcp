"""All headless Blender 5.3 tools (full parity with hi3d-api + Metal GPU & 10 new studio tools)."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
from typing import Any

from hi3d_studio_mcp.blender_driver import BlenderDriver
from hi3d_studio_mcp.contact_sheet import build_contact_sheet
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import (
    ImageAttachment,
    MultimodalResult,
    ToolDefinition,
    ToolError,
    ToolInputError,
)
from hi3d_studio_mcp.security import safe_filename_stem


def build_blender_tools(
    blender: BlenderDriver,
    ctx: WorkspaceContext,
) -> list[ToolDefinition]:
    """Build all 28 headless Blender tools (0 credits)."""

    def handle_status(_: dict[str, Any]) -> dict[str, Any]:
        return blender.status()

    def handle_doctor(_: dict[str, Any]) -> dict[str, Any]:
        info = blender.call("info", {})
        # Render + export smoke check on a tiny cube without clobbering user session
        probe_dir = ctx.state_dir / "doctor"
        probe_dir.mkdir(parents=True, exist_ok=True)
        glb_path = probe_dir / "doctor_cube.glb"
        render_prefix = probe_dir / "doctor_preview"
        script = (
            "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
            "bpy.ops.mesh.primitive_cube_add(size=0.05)\n"
            "result = {'ok': True}\n"
        )
        # Save current session first if non-empty
        snap = ctx.checkpoints_dir / "_doctor_backup.blend"
        had_scene = False
        cur = blender.call("session", {"action": "info"})
        if (cur.get("totals") or {}).get("objects", 0) > 0:
            blender.call("session", {"action": "save", "path": str(snap)})
            had_scene = True
        try:
            blender.call("script", {"code": script})
            ren = blender.call(
                "render",
                {"out": str(render_prefix), "views": ["iso"], "resolution": 256, "samples": 8},
                timeout_s=120,
            )
            exp = blender.call("export", {"path": str(glb_path), "format": "glb"})
            tmf = blender.call("export", {"path": str(probe_dir / "doctor_cube.3mf"), "format": "3mf"})
        finally:
            if had_scene and snap.is_file():
                blender.call("session", {"action": "open", "path": str(snap)})
                snap.unlink(missing_ok=True)
            else:
                blender.call("session", {"action": "reset"})
        return {
            "ok": True,
            "info": info,
            "render_test": ren,
            "glb_export_bytes": exp.get("bytes"),
            "threemf_export_bytes": tmf.get("bytes"),
        }

    def handle_load(args: dict[str, Any]) -> dict[str, Any]:
        path = ctx.resolve_path(args.get("path", ""), must_exist=True)
        return blender.call(
            "load",
            {
                "path": str(path),
                "clear": bool(args.get("clear", True)),
                "name": args.get("name"),
                "merge_vertices": bool(args.get("merge_vertices", True)),
                "weld": args.get("weld", "auto"),
            },
        )

    def handle_inspect(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "inspect",
            {"detail": args.get("detail", "full"), "object": args.get("object")},
        )

    def handle_run_script(args: dict[str, Any]) -> dict[str, Any]:
        if not ctx.allow_scripts:
            raise ToolError("blender_run_script is disabled (--no-scripts).")
        code = args.get("code")
        file_path = args.get("file")
        if file_path:
            code = ctx.resolve_path(file_path, must_exist=True).read_text(encoding="utf-8")
        if not code:
            raise ToolInputError("Provide `code` or `file`")
        return blender.call("script", {"code": code}, timeout_s=int(args.get("timeout_s", 300)))

    def handle_render_preview(args: dict[str, Any]) -> Any:
        out_name = str(args.get("out") or "preview")
        if "/" not in out_name and "\\" not in out_name:
            out_prefix = str(ctx.renders_dir / safe_filename_stem(out_name, fallback="preview"))
        else:
            out_prefix = str(ctx.resolve_path(out_name))
        views = list(args.get("views") or ["iso", "front"])
        res = blender.call(
            "render",
            {
                "out": out_prefix,
                "views": views,
                "resolution": int(args.get("resolution", 512)),
                "samples": int(args.get("samples", 24)),
                "device": args.get("device", "auto"),
                "denoise": bool(args.get("denoise", True)),
                "shading": args.get("shading", "material"),
                "overhang_deg": float(args.get("overhang_deg", 45.0)),
                "transparent": bool(args.get("transparent", False)),
                "object": args.get("object"),
            },
            timeout_s=300,
        )
        attachments = [
            ImageAttachment.from_file(p)
            for p in res.get("images", [])
            if Path(p).is_file()
        ]
        return MultimodalResult(payload=res, images=attachments)

    def handle_render_contact_sheet(args: dict[str, Any]) -> Any:
        views = list(args.get("views") or ["iso", "front", "right", "back"])
        out_name = safe_filename_stem(str(args.get("name") or "contact_sheet"), fallback="contact_sheet")
        raw_prefix = str(ctx.renders_dir / f"_{out_name}_tile")
        res = blender.call(
            "render",
            {
                "out": raw_prefix,
                "views": views,
                "resolution": int(args.get("tile_resolution", 384)),
                "samples": int(args.get("samples", 20)),
                "device": args.get("device", "auto"),
                "denoise": bool(args.get("denoise", True)),
                "shading": args.get("shading", "material"),
                "overhang_deg": float(args.get("overhang_deg", 45.0)),
                "object": args.get("object"),
            },
            timeout_s=300,
        )
        if args.get("out"):
            out_arg = Path(args["out"])
            if out_arg.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                sheet_path = ctx.resolve_path(str(out_arg))
                sheet_path.parent.mkdir(parents=True, exist_ok=True)
            else:
                out_dir = ctx.resolve_optional_out_dir(str(out_arg))
                sheet_path = out_dir / f"{out_name}.png"
        else:
            sheet_path = ctx.renders_dir / f"{out_name}.png"
        built = build_contact_sheet(
            res.get("images", []),
            views,
            sheet_path,
            cols=int(args.get("cols", 2)),
        )
        payload = {
            "contact_sheet": built,
            "views": views,
            "shading": res.get("shading"),
            "device_used": res.get("device_used"),
            "seconds": res.get("seconds"),
        }
        return MultimodalResult(payload=payload, images=[ImageAttachment.from_file(built)])

    def handle_export(args: dict[str, Any]) -> dict[str, Any]:
        path = ctx.resolve_path(args.get("path", ""))
        return blender.call(
            "export",
            {
                "path": str(path),
                "format": args.get("format"),
                "apply_modifiers": bool(args.get("apply_modifiers", True)),
                "objects": args.get("objects"),
                "draco": bool(args.get("draco", False)),
                "all_influences": bool(args.get("all_influences", True)),
                "threemf_mode": args.get("threemf_mode", "single"),
                "white_model": bool(args.get("white_model", False)),
            },
        )

    def handle_export_3mf(args: dict[str, Any]) -> dict[str, Any]:
        path = ctx.resolve_path(args.get("path", "out/model.3mf"))
        return blender.call(
            "export",
            {
                "path": str(path),
                "format": "3mf",
                "apply_modifiers": bool(args.get("apply_modifiers", True)),
                "objects": args.get("objects"),
                "threemf_mode": args.get("threemf_mode", "by_material"),
                "white_model": bool(args.get("white_model", False)),
            },
        )

    def handle_render_turntable(args: dict[str, Any]) -> Any:
        name = safe_filename_stem(str(args.get("name") or "turntable"), fallback="turntable")
        out_dir = ctx.resolve_optional_out_dir(args.get("out"))
        frames_dir = ctx.renders_dir / f"_{name}_frames"
        frames = int(args.get("frames", 24))
        fps = int(args.get("fps", 12))
        fmt = str(args.get("format", "mp4")).lower()

        res = blender.call(
            "render_turntable",
            {
                "out_dir": str(frames_dir),
                "frames": frames,
                "resolution": int(args.get("resolution", 384)),
                "samples": int(args.get("samples", 16)),
                "elevation_deg": float(args.get("elevation_deg", 22.0)),
                "device": args.get("device", "auto"),
                "denoise": bool(args.get("denoise", True)),
                "shading": args.get("shading", "material"),
                "object": args.get("object"),
            },
            timeout_s=360,
        )
        ffmpeg = shutil.which("ffmpeg") or ("/opt/homebrew/bin/ffmpeg" if Path("/opt/homebrew/bin/ffmpeg").is_file() else None)
        out_media: str | None = None
        if ffmpeg and fmt in ("mp4", "gif"):
            target = out_dir / f"{name}.{fmt}"
            pattern = str(frames_dir / "frame_%04d.png")
            if fmt == "mp4":
                cmd = [
                    ffmpeg, "-y", "-framerate", str(fps), "-i", pattern,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(target),
                ]
            else:
                cmd = [
                    ffmpeg, "-y", "-framerate", str(fps), "-i", pattern,
                    "-vf", "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse", str(target),
                ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if proc.returncode != 0:
                raise ToolError(f"ffmpeg failed encoding turntable {fmt}: {proc.stderr.strip()[:400]}")
            out_media = str(target)

        payload = {
            "media_path": out_media,
            "format": fmt if out_media else "png_sequence",
            "frames_dir": res.get("frames_dir"),
            "frame_count": res.get("frame_count"),
            "fps": fps,
            "device_used": res.get("device_used"),
            "seconds": res.get("seconds"),
            "credits_spent": 0,
        }
        first_frame = (res.get("frames") or [None])[0]
        imgs = [ImageAttachment.from_file(first_frame)] if first_frame and Path(first_frame).is_file() else []
        return MultimodalResult(payload=payload, images=imgs)

    def handle_maker_preset(args: dict[str, Any]) -> dict[str, Any]:
        res = blender.call(
            "maker_preset",
            {
                "preset": args.get("preset", "display_figurine"),
                "size_mm": args.get("size_mm"),
                "magnet_diameter_mm": float(args.get("magnet_diameter_mm", 8.0)),
                "magnet_depth_mm": float(args.get("magnet_depth_mm", 2.5)),
                "clearance_mm": float(args.get("clearance_mm", 0.25)),
                "ring_outer_mm": float(args.get("ring_outer_mm", 10.0)),
                "ring_hole_mm": float(args.get("ring_hole_mm", 5.0)),
                "text": args.get("text"),
                "boolean_union": bool(args.get("boolean_union", True)),
                "object": args.get("object"),
            },
            timeout_s=240,
        )
        res["credits_spent"] = 0
        return res

    def handle_session(args: dict[str, Any]) -> dict[str, Any]:
        path = str(ctx.resolve_path(args["path"])) if args.get("path") else None
        return blender.call("session", {"action": args.get("action", "info"), "path": path})

    def handle_checkpoint(args: dict[str, Any]) -> dict[str, Any]:
        safe_name = safe_filename_stem(str(args["name"]), fallback="checkpoint") if args.get("name") else None
        return blender.call(
            "checkpoint",
            {
                "action": args.get("action", "list"),
                "name": safe_name,
                "checkpoints_dir": str(ctx.checkpoints_dir),
            },
        )

    def handle_scale(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("size_mm") is None and args.get("size_m") is None:
            raise ToolInputError("Provide size_mm or size_m")
        return blender.call(
            "scale_to_size",
            {
                "size_mm": args.get("size_mm"),
                "size_m": args.get("size_m"),
                "axis": args.get("axis", "max"),
                "object": args.get("object"),
                "apply": bool(args.get("apply", True)),
            },
        )

    def handle_center(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "center",
            {
                "center": bool(args.get("center", True)),
                "floor": bool(args.get("floor", True)),
                "origin": args.get("origin", "bottom"),
                "object": args.get("object"),
            },
        )

    def handle_transform(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "transform",
            {
                "object": args.get("object"),
                "translate": args.get("translate"),
                "rotate_deg": args.get("rotate_deg"),
                "scale": args.get("scale"),
                "apply": bool(args.get("apply", True)),
            },
        )

    def handle_decimate(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("target_faces") is None and args.get("ratio") is None:
            raise ToolInputError("Provide target_faces or ratio")
        return blender.call(
            "decimate",
            {
                "target_faces": args.get("target_faces"),
                "ratio": args.get("ratio"),
                "method": args.get("method", "collapse"),
                "symmetry": bool(args.get("symmetry", False)),
                "object": args.get("object"),
            },
            timeout_s=int(args.get("timeout_s", 600)),
        )

    def handle_repair(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "repair",
            {
                "merge_distance": args.get("merge_distance"),
                "fill_holes": bool(args.get("fill_holes", True)),
                "max_hole_sides": int(args.get("max_hole_sides", 0)),
                "recalc_normals": bool(args.get("recalc_normals", True)),
                "delete_loose": bool(args.get("delete_loose", True)),
                "dissolve_degenerate": bool(args.get("dissolve_degenerate", True)),
                "triangulate": bool(args.get("triangulate", False)),
                "object": args.get("object"),
            },
        )

    def handle_split_loose(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "split_loose",
            {
                "min_faces": int(args.get("min_faces", 50)),
                "keep": args.get("keep", "all"),
                "n": args.get("n"),
                "rename_prefix": args.get("rename_prefix"),
                "object": args.get("object"),
            },
        )

    def handle_join(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call("join", {"names": args.get("names"), "target_name": args.get("target_name")})

    def handle_delete_objects(args: dict[str, Any]) -> dict[str, Any]:
        names = args.get("names")
        if not names:
            raise ToolInputError("names array is required")
        return blender.call("delete_objects", {"names": names})

    def handle_apply_modifiers(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call("apply_modifiers", {"object": args.get("object")})

    def handle_hollow(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "hollow",
            {
                "wall_thickness_mm": float(args.get("wall_thickness_mm", 2.0)),
                "even_offset": bool(args.get("even_offset", False)),
                "drain_hole_mm": float(args.get("drain_hole_mm", 0.0)),
                "drain_hole_pos": args.get("drain_hole_pos"),
                "object": args.get("object"),
            },
        )

    def handle_print_audit(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "print_audit",
            {
                "overhang_deg": float(args.get("overhang_deg", 45.0)),
                "infill_percent": float(args.get("infill_percent", 15.0)),
                "object": args.get("object"),
            },
        )

    def handle_add_base(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "add_base",
            {
                "shape": args.get("shape", "circle"),
                "height_mm": float(args.get("height_mm", 8.0)),
                "margin_mm": float(args.get("margin_mm", 6.0)),
                "bevel_mm": float(args.get("bevel_mm", 1.2)),
                "text": args.get("text"),
                "text_depth_mm": float(args.get("text_depth_mm", 1.0)),
                "boolean_union": bool(args.get("boolean_union", False)),
                "object": args.get("object"),
            },
        )

    def handle_boolean(args: dict[str, Any]) -> dict[str, Any]:
        if not args.get("target") or not args.get("tool"):
            raise ToolInputError("target and tool object names are required")
        return blender.call(
            "boolean",
            {
                "target": args["target"],
                "tool": args["tool"],
                "operation": args.get("operation", "difference"),
                "delete_tool": bool(args.get("delete_tool", True)),
                "solver": args.get("solver", "EXACT"),
            },
        )

    def handle_sculpt_smooth(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "sculpt_smooth",
            {
                "mode": args.get("mode", "laplacian"),
                "iterations": int(args.get("iterations", 5)),
                "factor": float(args.get("factor", 0.5)),
                "object": args.get("object"),
            },
        )

    def handle_lay_flat(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "lay_flat",
            {
                "action": args.get("action", "lay_flat"),
                "axis": args.get("axis", "x"),
                "object": args.get("object"),
            },
        )

    def handle_uv_bake(args: dict[str, Any]) -> dict[str, Any]:
        out_dir = str(ctx.resolve_optional_out_dir(args.get("out"))) if args.get("out") else None
        return blender.call(
            "uv_bake",
            {
                "resolution": int(args.get("resolution", 1024)),
                "maps": list(args.get("maps") or ["DIFFUSE", "AO"]),
                "out_dir": out_dir,
                "object": args.get("object"),
            },
            timeout_s=360,
        )

    def handle_lod_chain(args: dict[str, Any]) -> dict[str, Any]:
        out_dir = str(ctx.resolve_optional_out_dir(args.get("out")))
        safe_name = safe_filename_stem(str(args.get("name") or "model"), fallback="model")
        safe_fmt = safe_filename_stem(str(args.get("format") or "glb"), fallback="glb").lower()
        return blender.call(
            "lod_chain",
            {
                "out_dir": out_dir,
                "name": safe_name,
                "ratios": list(args.get("ratios") or [1.0, 0.5, 0.25, 0.1]),
                "format": safe_fmt,
                "object": args.get("object"),
            },
            timeout_s=300,
        )

    def handle_auto_rig(args: dict[str, Any]) -> dict[str, Any]:
        export_path = str(ctx.resolve_path(args["export_path"])) if args.get("export_path") else None
        return blender.call(
            "auto_rig",
            {
                "rig_type": args.get("rig_type", "humanoid"),
                "auto_decimate": bool(args.get("auto_decimate", True)),
                "target_faces": int(args.get("target_faces", 45000)),
                "armature_name": args.get("armature_name"),
                "replace_existing": bool(args.get("replace_existing", True)),
                "object": args.get("object"),
                "export_path": export_path,
                "export_format": args.get("export_format"),
            },
            timeout_s=420,
        )

    def handle_pose_rig(args: dict[str, Any]) -> dict[str, Any]:
        return blender.call(
            "pose_rig",
            {
                "preset": args.get("preset"),
                "bone_rotations": args.get("bone_rotations"),
                "armature": args.get("armature"),
                "bake_pose": bool(args.get("bake_pose", False)),
                "keep_armature": bool(args.get("keep_armature", True)),
                "object": args.get("object"),
            },
            timeout_s=180,
        )

    return [
        ToolDefinition(
            name="blender_status",
            description="Check local headless Blender 5.3 backend detection, Metal GPU status, workspace, and session state.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handle_status,
        ),
        ToolDefinition(
            name="blender_doctor",
            description="Run an end-to-end health check on Blender 5.3 headless (Cycles Metal/CPU render + GLB + 3MF export) without disturbing your active scene.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handle_doctor,
        ),
        ToolDefinition(
            name="blender_load",
            description="Load a 3D file (glb, gltf, obj, stl, fbx, usdz, ply, 3mf, blend) into the persistent headless Blender session and return full topology stats.",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "clear": {"type": "boolean", "default": True},
                    "name": {"type": "string"},
                    "merge_vertices": {"type": "boolean", "default": True},
                    "weld": {"type": "string", "enum": ["auto", "always", "never"], "default": "auto"},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
            handler=handle_load,
        ),
        ToolDefinition(
            name="blender_inspect",
            description="Inspect mesh objects in the Blender session: vertices, faces, dimensions (m/mm), watertight status, non-manifold/boundary edges, volume cm³, surface area cm², UVs, materials, and textures.",
            input_schema={
                "type": "object",
                "properties": {
                    "detail": {"type": "string", "enum": ["full", "summary"], "default": "full"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_inspect,
        ),
        ToolDefinition(
            name="blender_run_script",
            description="Execute custom Python (`bpy`, `bmesh`, `mathutils`, `np`, `C`, `D`) inside the persistent headless Blender session; assign `result` to return JSON.",
            input_schema={
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "file": {"type": "string", "description": "Optional path to a .py script file."},
                    "timeout_s": {"type": "integer", "default": 300},
                },
                "additionalProperties": False,
            },
            handler=handle_run_script,
        ),
        ToolDefinition(
            name="blender_render_preview",
            description=(
                "Render PNG preview views using Cycles Metal GPU (fallback CPU) + OpenImageDenoise and return them directly as images. "
                "Supports shading modes: material, clay, wire, and overhangs (highlights printable overhangs in red)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "views": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["iso", "iso_back", "front", "back", "left", "right", "top", "bottom"]},
                        "default": ["iso", "front"],
                    },
                    "resolution": {"type": "integer", "default": 512, "minimum": 64, "maximum": 2048},
                    "samples": {"type": "integer", "default": 24, "minimum": 4, "maximum": 256},
                    "device": {"type": "string", "enum": ["auto", "gpu", "cpu"], "default": "auto"},
                    "denoise": {"type": "boolean", "default": True},
                    "shading": {"type": "string", "enum": ["material", "clay", "wire", "overhangs"], "default": "material"},
                    "overhang_deg": {"type": "number", "default": 45.0},
                    "transparent": {"type": "boolean", "default": False},
                    "out": {"type": "string"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_render_preview,
        ),
        ToolDefinition(
            name="blender_render_contact_sheet",
            description=(
                "Render multiple camera views (default iso/front/right/back) with Cycles Metal GPU and stitch them "
                "into ONE labeled PNG contact sheet to inspect the entire model in a single image."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "views": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["iso", "iso_front", "iso_back", "front", "back", "left", "right", "top", "bottom"]},
                        "default": ["iso", "front", "right", "back"],
                    },
                    "cols": {"type": "integer", "default": 2, "minimum": 1, "maximum": 4},
                    "tile_resolution": {"type": "integer", "default": 384, "minimum": 128, "maximum": 1024},
                    "samples": {"type": "integer", "default": 20, "minimum": 4, "maximum": 128},
                    "device": {"type": "string", "enum": ["auto", "gpu", "cpu"], "default": "auto"},
                    "denoise": {"type": "boolean", "default": True},
                    "shading": {"type": "string", "enum": ["material", "textured", "clay", "wire", "overhangs"], "default": "material"},
                    "overhang_deg": {"type": "number", "default": 45.0},
                    "out": {"type": "string", "description": "Optional output PNG path or directory."},
                    "name": {"type": "string", "default": "contact_sheet"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_render_contact_sheet,
        ),
        ToolDefinition(
            name="blender_export",
            description="Export the Blender scene to glb, gltf, obj, stl, fbx, usdz, ply, 3mf (native multicolor/AMS/white), or blend.",
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "format": {"type": "string", "enum": ["glb", "gltf", "obj", "stl", "fbx", "usdz", "ply", "3mf", "blend"]},
                    "apply_modifiers": {"type": "boolean", "default": True},
                    "objects": {"type": "array", "items": {"type": "string"}},
                    "draco": {"type": "boolean", "default": False},
                    "all_influences": {
                        "type": "boolean", "default": True,
                        "description": "GLB/glTF: preserve all skin weights. Set false only for consumers requiring four influences; truncation may change deformation.",
                    },
                    "threemf_mode": {"type": "string", "enum": ["single", "by_material"], "default": "single"},
                    "white_model": {"type": "boolean", "default": False},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
            handler=handle_export,
        ),
        ToolDefinition(
            name="blender_export_3mf",
            description=(
                "Export the scene as a native `.3mf` archive in millimetres for Bambu Studio / OrcaSlicer / PrusaSlicer. "
                "Supports `threemf_mode='by_material'` (1 object per filament for AMS slots), `'single'`, and `white_model=true`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "apply_modifiers": {"type": "boolean", "default": True},
                    "objects": {"type": "array", "items": {"type": "string"}},
                    "threemf_mode": {"type": "string", "enum": ["by_material", "single"], "default": "by_material"},
                    "white_model": {"type": "boolean", "default": False},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
            handler=handle_export_3mf,
        ),
        ToolDefinition(
            name="blender_render_turntable",
            description=(
                "Render a 360° turntable animation using Cycles Metal GPU and encode it to MP4 or GIF with ffmpeg "
                "(0 credits; also returns a preview frame)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "frames": {"type": "integer", "default": 24, "minimum": 6, "maximum": 72},
                    "fps": {"type": "integer", "default": 12, "minimum": 4, "maximum": 60},
                    "resolution": {"type": "integer", "default": 384, "minimum": 128, "maximum": 1024},
                    "samples": {"type": "integer", "default": 16, "minimum": 4, "maximum": 128},
                    "elevation_deg": {"type": "number", "default": 22.0, "minimum": -45, "maximum": 80},
                    "format": {"type": "string", "enum": ["mp4", "gif", "png_sequence"], "default": "mp4"},
                    "shading": {"type": "string", "enum": ["material", "clay", "wire", "overhangs"], "default": "material"},
                    "device": {"type": "string", "enum": ["auto", "gpu", "cpu"], "default": "auto"},
                    "denoise": {"type": "boolean", "default": True},
                    "out": {"type": "string"},
                    "name": {"type": "string", "default": "turntable"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_render_turntable,
        ),
        ToolDefinition(
            name="blender_maker_preset",
            description=(
                "Apply a one-step Maker Workshop-inspired 3D-printing preset to the active model (0 credits): "
                "`fridge_magnet` (recessed magnet pocket), `keychain` (boolean top ring), `tabletop_mini_32mm`, "
                "`tabletop_mini_75mm`, or `display_figurine` (pedestal + optional text + print_audit)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "preset": {
                        "type": "string",
                        "enum": ["fridge_magnet", "keychain", "tabletop_mini_32mm", "tabletop_mini_75mm", "display_figurine"],
                        "default": "display_figurine",
                    },
                    "size_mm": {"type": "number", "minimum": 10, "maximum": 500},
                    "magnet_diameter_mm": {"type": "number", "default": 8.0, "minimum": 2, "maximum": 30},
                    "magnet_depth_mm": {"type": "number", "default": 2.5, "minimum": 0.5, "maximum": 15},
                    "clearance_mm": {"type": "number", "default": 0.25, "minimum": 0.0, "maximum": 2.0},
                    "ring_outer_mm": {"type": "number", "default": 10.0, "minimum": 4, "maximum": 30},
                    "ring_hole_mm": {"type": "number", "default": 5.0, "minimum": 2, "maximum": 20},
                    "text": {"type": "string"},
                    "boolean_union": {"type": "boolean", "default": True},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_maker_preset,
        ),
        ToolDefinition(
            name="blender_session",
            description="Manage the persistent `.hi3d/session.blend` scene: info, save, open, or reset.",
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["info", "open", "save", "reset"], "default": "info"},
                    "path": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_session,
        ),
        ToolDefinition(
            name="blender_checkpoint",
            description="Save, restore, list, or delete named `.blend` checkpoints for instant undo/rollback between edits.",
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "save", "restore", "delete"], "default": "list"},
                    "name": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_checkpoint,
        ),
        ToolDefinition(
            name="blender_scale_to_size",
            description="Scale the model uniformly so its largest (or x/y/z) dimension equals `size_mm` or `size_m`.",
            input_schema={
                "type": "object",
                "properties": {
                    "size_mm": {"type": "number", "exclusiveMinimum": 0},
                    "size_m": {"type": "number", "exclusiveMinimum": 0},
                    "axis": {"type": "string", "enum": ["max", "x", "y", "z"], "default": "max"},
                    "object": {"type": "string"},
                    "apply": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            handler=handle_scale,
        ),
        ToolDefinition(
            name="blender_center",
            description="Center model on XY=0, rest it on the build plate (Z=0), and properly place its origin at bottom or center.",
            input_schema={
                "type": "object",
                "properties": {
                    "center": {"type": "boolean", "default": True},
                    "floor": {"type": "boolean", "default": True},
                    "origin": {"type": "string", "enum": ["bottom", "center", "keep"], "default": "bottom"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_center,
        ),
        ToolDefinition(
            name="blender_transform",
            description="Translate (metres), rotate (degrees XYZ, handles quaternion meshes), or scale mesh objects.",
            input_schema={
                "type": "object",
                "properties": {
                    "object": {"type": "string"},
                    "translate": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "rotate_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "scale": {"oneOf": [{"type": "number"}, {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}]},
                    "apply": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
            handler=handle_transform,
        ),
        ToolDefinition(
            name="blender_decimate",
            description="Reduce polygon count using collapse or planar dissolve decimation.",
            input_schema={
                "type": "object",
                "properties": {
                    "target_faces": {"type": "integer", "minimum": 100},
                    "ratio": {"type": "number", "minimum": 0.001, "maximum": 1.0},
                    "method": {"type": "string", "enum": ["collapse", "planar"], "default": "collapse"},
                    "symmetry": {"type": "boolean", "default": False},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_decimate,
        ),
        ToolDefinition(
            name="blender_repair",
            description="Safely repair mesh topology (merge doubles, dissolve degenerate, delete loose, fill holes, recalc normals); automatically rolls back any step that worsens non-manifold edges.",
            input_schema={
                "type": "object",
                "properties": {
                    "merge_distance": {"type": "number"},
                    "fill_holes": {"type": "boolean", "default": True},
                    "max_hole_sides": {"type": "integer", "default": 0, "minimum": 0},
                    "recalc_normals": {"type": "boolean", "default": True},
                    "delete_loose": {"type": "boolean", "default": True},
                    "dissolve_degenerate": {"type": "boolean", "default": True},
                    "triangulate": {"type": "boolean", "default": False},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_repair,
        ),
        ToolDefinition(
            name="blender_split_loose",
            description="Separate disconnected mesh islands into individual objects and filter tiny floaters.",
            input_schema={
                "type": "object",
                "properties": {
                    "min_faces": {"type": "integer", "default": 50},
                    "keep": {"type": "string", "enum": ["all", "largest", "top_n"], "default": "all"},
                    "n": {"type": "integer", "minimum": 1},
                    "rename_prefix": {"type": "string"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_split_loose,
        ),
        ToolDefinition(
            name="blender_join",
            description="Join multiple mesh objects into a single mesh object.",
            input_schema={
                "type": "object",
                "properties": {
                    "names": {"type": "array", "items": {"type": "string"}},
                    "target_name": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_join,
        ),
        ToolDefinition(
            name="blender_delete_objects",
            description="Delete named mesh objects from the Blender session.",
            input_schema={
                "type": "object",
                "properties": {"names": {"type": "array", "items": {"type": "string"}}},
                "required": ["names"],
                "additionalProperties": False,
            },
            handler=handle_delete_objects,
        ),
        ToolDefinition(
            name="blender_apply_modifiers",
            description="Apply all pending modifiers on scene mesh objects.",
            input_schema={
                "type": "object",
                "properties": {"object": {"type": "string"}},
                "additionalProperties": False,
            },
            handler=handle_apply_modifiers,
        ),
        ToolDefinition(
            name="blender_hollow",
            description="Hollow a solid mesh inward with bounding-box explosion guard and surface-snapped bottom resin drain hole (`drain_hole_mm`, optional `drain_hole_pos`).",
            input_schema={
                "type": "object",
                "properties": {
                    "wall_thickness_mm": {"type": "number", "default": 2.0, "minimum": 0.4, "maximum": 20.0},
                    "even_offset": {"type": "boolean", "default": False},
                    "drain_hole_mm": {"type": "number", "default": 0.0, "minimum": 0.0, "maximum": 30.0},
                    "drain_hole_pos": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                        "maxItems": 2,
                        "description": "Optional [x_m, y_m] coordinates for drain hole; auto-detects solid bottom surface if omitted.",
                    },
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_hollow,
        ),
        ToolDefinition(
            name="blender_print_audit",
            description=(
                "Comprehensive 3D-printing audit: printability score (0-100), watertight check, overhang percentage (>45°), "
                "volume cm³, estimated PLA/PETG/ABS/Resin weight in grams, bed fit check (Bambu A1/P1S/X1C, Prusa, Elegoo), "
                "and actionable fix recommendations."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "overhang_deg": {"type": "number", "default": 45.0, "minimum": 15, "maximum": 80},
                    "infill_percent": {"type": "number", "default": 15.0, "minimum": 0, "maximum": 100},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_print_audit,
        ),
        ToolDefinition(
            name="blender_add_base",
            description="Generate a printable pedestal base (circle, beveled_circle, square, hex) under the model with optional 3D front text and optional boolean union.",
            input_schema={
                "type": "object",
                "properties": {
                    "shape": {"type": "string", "enum": ["circle", "beveled_circle", "square", "hex"], "default": "circle"},
                    "height_mm": {"type": "number", "default": 8.0, "minimum": 1.0, "maximum": 100.0},
                    "margin_mm": {"type": "number", "default": 6.0, "minimum": 0.0, "maximum": 100.0},
                    "bevel_mm": {"type": "number", "default": 1.2, "minimum": 0.0, "maximum": 15.0},
                    "text": {"type": "string", "description": "Optional 3D label text placed on the front of the pedestal."},
                    "text_depth_mm": {"type": "number", "default": 1.0, "minimum": 0.2, "maximum": 10.0},
                    "boolean_union": {"type": "boolean", "default": False},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_add_base,
        ),
        ToolDefinition(
            name="blender_boolean",
            description="Perform boolean union, difference, or intersect between two named objects in the Blender session.",
            input_schema={
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "tool": {"type": "string"},
                    "operation": {"type": "string", "enum": ["union", "difference", "intersect"], "default": "difference"},
                    "delete_tool": {"type": "boolean", "default": True},
                    "solver": {"type": "string", "enum": ["EXACT", "MANIFOLD", "FLOAT"], "default": "EXACT"},
                },
                "required": ["target", "tool"],
                "additionalProperties": False,
            },
            handler=handle_boolean,
        ),
        ToolDefinition(
            name="blender_sculpt_smooth",
            description="Clean AI mesh noise or adjust surface volume locally via volume-preserving Laplacian smooth, regular smooth, sharpen, inflate, or deflate.",
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["laplacian", "smooth", "sharpen", "inflate", "deflate"], "default": "laplacian"},
                    "iterations": {"type": "integer", "default": 5, "minimum": 1, "maximum": 50},
                    "factor": {"type": "number", "default": 0.5, "minimum": 0.01, "maximum": 10.0},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_sculpt_smooth,
        ),
        ToolDefinition(
            name="blender_lay_flat",
            description="Auto-align largest flat face onto the Z=0 build plate (`lay_flat`), mirror along an axis (`mirror`), or convert Y-up ↔ Z-up.",
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["lay_flat", "mirror", "y_up_to_z_up", "z_up_to_y_up"], "default": "lay_flat"},
                    "axis": {"type": "string", "enum": ["x", "y", "z"], "default": "x"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_lay_flat,
        ),
        ToolDefinition(
            name="blender_uv_bake",
            description="Auto Smart UV Unwrap and bake Cycles PBR maps (DIFFUSE, NORMAL, AO, ROUGHNESS) to PNG textures for game/web optimization.",
            input_schema={
                "type": "object",
                "properties": {
                    "resolution": {"type": "integer", "default": 1024, "minimum": 256, "maximum": 4096},
                    "maps": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["DIFFUSE", "NORMAL", "AO", "ROUGHNESS"]},
                        "default": ["DIFFUSE", "AO"],
                    },
                    "out": {"type": "string"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_uv_bake,
        ),
        ToolDefinition(
            name="blender_lod_chain",
            description="Generate a full game-ready LOD chain (LOD0..LOD3) in one call and export all levels to disk.",
            input_schema={
                "type": "object",
                "properties": {
                    "out": {"type": "string"},
                    "name": {"type": "string", "default": "model"},
                    "ratios": {"type": "array", "items": {"type": "number"}, "default": [1.0, 0.5, 0.25, 0.1]},
                    "format": {"type": "string", "enum": ["glb", "gltf", "fbx", "obj", "usdz"], "default": "glb"},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_lod_chain,
        ),
        ToolDefinition(
            name="blender_auto_rig",
            description=(
                "Auto-rig a humanoid 3D character locally in Blender 5.3 (0 credits): analyzes real mesh anatomy via "
                "Z-slicing (auto A-pose/T-pose detection), builds a clean game-ready Humanoid skeleton OR full Blender "
                "Rigify IK/FK control rig, skins with Bone Heat + automatic Voxel-Proxy Heat Transfer fallback, and "
                "optionally exports rigged GLB/FBX."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "rig_type": {
                        "type": "string",
                        "enum": ["humanoid", "rigify"],
                        "default": "humanoid",
                        "description": "'humanoid' = clean 23-bone Unity/Godot/Unreal/Mixamo skeleton; 'rigify' = full Blender Rigify IK/FK rig.",
                    },
                    "auto_decimate": {
                        "type": "boolean",
                        "default": True,
                        "description": "Auto-decimate dense AI meshes (>target_faces) while preserving UVs before skinning.",
                    },
                    "target_faces": {"type": "integer", "default": 45000, "minimum": 2000, "maximum": 300000},
                    "armature_name": {"type": "string"},
                    "replace_existing": {"type": "boolean", "default": True},
                    "object": {"type": "string"},
                    "export_path": {"type": "string", "description": "Optional path to immediately export rigged .glb/.fbx/.usdz."},
                    "export_format": {"type": "string", "enum": ["glb", "gltf", "fbx", "usdz", "blend"]},
                },
                "additionalProperties": False,
            },
            handler=handle_auto_rig,
        ),
        ToolDefinition(
            name="blender_pose_rig",
            description=(
                "Pose a rigged character using built-in presets (rest, hero, wave, contrapposto, action, walk_step, "
                "t_pose, a_pose) or custom per-bone Euler degree rotations. Works with both Humanoid and Rigify rigs, "
                "and supports `bake_pose=true` to freeze the pose for 3D printing."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "preset": {
                        "type": "string",
                        "enum": ["rest", "hero", "wave", "contrapposto", "action", "walk_step", "t_pose", "a_pose"],
                    },
                    "bone_rotations": {
                        "type": "object",
                        "additionalProperties": {
                            "type": "array",
                            "items": {"type": "number"},
                            "minItems": 3,
                            "maxItems": 3,
                        },
                        "description": "Optional dict of {bone_name: [rot_x_deg, rot_y_deg, rot_z_deg]}.",
                    },
                    "armature": {"type": "string"},
                    "bake_pose": {
                        "type": "boolean",
                        "default": False,
                        "description": "Apply the posed Armature deformation permanently into the mesh (great for 3D printing).",
                    },
                    "keep_armature": {"type": "boolean", "default": True},
                    "object": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_pose_rig,
        ),
    ]
