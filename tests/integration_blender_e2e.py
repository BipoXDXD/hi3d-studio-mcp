"""End-to-end integration tests exercising real headless Blender 5.3 + all local 3D makers."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw

from hi3d_studio_mcp.blender_driver import BlenderDriver
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import MultimodalResult
from hi3d_studio_mcp.registry import build_default_registry


class BlenderStudioE2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.ws = Path(cls._tmp.name)
        cls.ctx = WorkspaceContext(cls.ws)
        cls.registry, cls.blender = build_default_registry(ctx=cls.ctx)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.blender.stop()
        cls._tmp.cleanup()

    def call_tool(self, name: str, args: dict | None = None):
        tool = self.registry.get(name)
        assert tool is not None, f"missing tool {name}"
        return tool.handler(args or {})

    def test_01_status_and_doctor(self) -> None:
        st = self.call_tool("blender_status")
        self.assertTrue(st["ready"])
        doc = self.call_tool("blender_doctor")
        self.assertTrue(doc["ok"])
        self.assertGreater(doc["glb_export_bytes"], 500)
        self.assertGreater(doc["threemf_export_bytes"], 300)

    def test_02_image_to_relief_watertight_circle_and_export(self) -> None:
        img_p = self.ws / "emblem.png"
        im = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.ellipse((16, 16, 112, 112), fill=(180, 180, 180, 255))
        d.ellipse((40, 40, 88, 88), fill=(255, 255, 255, 255))
        im.save(img_p)

        out_stl = self.ws / "out" / "emblem.stl"
        res = self.call_tool(
            "image_to_relief",
            {
                "image": str(img_p),
                "width_mm": 60,
                "thickness_base_mm": 3.0,
                "height_relief_mm": 4.0,
                "shape_base": "circle",
                "sculpmode": "emboss",
                "resolution": 48,
                "export_path": str(out_stl),
                "format": "stl",
            },
        )
        self.assertEqual(res["credits_spent"], 0)
        self.assertTrue(out_stl.is_file())

        insp = self.call_tool("blender_inspect")
        obj = insp["objects"][0]
        self.assertTrue(obj["is_watertight"])
        self.assertEqual(obj["non_manifold_edges"], 0)

        audit = self.call_tool("blender_print_audit")
        self.assertTrue(audit["is_watertight"])
        self.assertGreater(audit["volume_cm3"], 0.0)
        self.assertTrue(audit["printer_fit"]["bambu_a1_mini"])

    def test_03_center_origin_bottom_checkpoint_and_base(self) -> None:
        # Create a 40mm cube elevated above Z=0
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_cube_add(size=0.04, location=(0.05, -0.03, 0.12))\n"
                    "result = 'cube_ready'\n"
                )
            },
        )
        self.call_tool("blender_center", {"center": True, "floor": True, "origin": "bottom"})
        insp = self.call_tool("blender_inspect")
        self.assertAlmostEqual(insp["bounds"]["min"][2], 0.0, places=3)
        self.assertAlmostEqual(insp["objects"][0]["location"][2], 0.0, places=3)

        # Save checkpoint, mutate, and restore
        self.call_tool("blender_checkpoint", {"action": "save", "name": "before_scale"})
        self.call_tool("blender_scale_to_size", {"size_mm": 120})
        insp2 = self.call_tool("blender_inspect")
        self.assertAlmostEqual(insp2["objects"][0]["dimensions_mm"][0], 120.0, delta=0.5)

        self.call_tool("blender_checkpoint", {"action": "restore", "name": "before_scale"})
        insp3 = self.call_tool("blender_inspect")
        self.assertAlmostEqual(insp3["objects"][0]["dimensions_mm"][0], 40.0, delta=0.5)

        # Add pedestal base
        base_res = self.call_tool("blender_add_base", {"shape": "beveled_circle", "height_mm": 6, "margin_mm": 5})
        self.assertEqual(base_res["base"], "Pedestal_Base")

    def test_04_split_model_with_real_boolean_pin_joint(self) -> None:
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=0.03, location=(0, 0, 0.03))\n"
                )
            },
        )
        out_dir = self.ws / "split_parts"
        res = self.call_tool(
            "split_model",
            {
                "mode": "planar",
                "axis": "z",
                "parts": 2,
                "joint": "pin",
                "clearance_mm": 0.25,
                "export_dir": str(out_dir),
                "format": "stl",
            },
        )
        self.assertEqual(res["credits_spent"], 0)
        self.assertEqual(len(res["parts"]), 2)
        self.assertEqual(len(res["exported"]), 2)
        for item in res["exported"]:
            self.assertTrue(Path(item["path"]).is_file())
            self.assertGreater(item["bytes"], 200)

    def test_05_multicolor_3mf_roundtrip_and_retopology_and_lods(self) -> None:
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=0.035, location=(0, 0, 0.035))\n"
                )
            },
        )
        out_3mf = self.ws / "out" / "colored.3mf"
        mc = self.call_tool(
            "multicolor_model",
            {
                "palette_hex": ["#FFFFFF", "#111111", "#D93829", "#2D6CDF"],
                "smooth_passes": 1,
                "threemf_mode": "single",
                "export_path": str(out_3mf),
                "format": "3mf",
            },
        )
        self.assertEqual(mc["credits_spent"], 0)
        self.assertTrue(out_3mf.is_file())

        # Reload 3MF natively into Blender and verify materials survived
        loaded = self.call_tool("blender_load", {"path": str(out_3mf)})
        self.assertGreaterEqual(len(loaded["objects"][0]["materials"]), 2)

        # Voxel retopology
        rt = self.call_tool("retopology", {"mode": "voxel", "voxel_size_mm": 2.5})
        self.assertEqual(rt["credits_spent"], 0)
        self.assertGreater(rt["retopology"][0]["faces_after"], 100)

        # Hollow with drain hole
        hol = self.call_tool("blender_hollow", {"wall_thickness_mm": 2.0, "drain_hole_mm": 5.0})
        self.assertEqual(len(hol["drain_holes"]), 1)

        # Render contact sheet & overhangs preview (multimodal PNG!)
        cs = self.call_tool(
            "blender_render_contact_sheet",
            {"views": ["iso", "front", "right", "back"], "tile_resolution": 160, "samples": 8, "shading": "overhangs"},
        )
        self.assertIsInstance(cs, MultimodalResult)
        self.assertEqual(len(cs.images), 1)
        self.assertTrue(Path(cs.payload["contact_sheet"]).is_file())

        # LOD chain
        lods = self.call_tool("blender_lod_chain", {"out": str(self.ws / "lods"), "name": "orb", "ratios": [1.0, 0.5, 0.25]})
        self.assertEqual(len(lods["lods"]), 3)
        for l in lods["lods"]:
            self.assertTrue(Path(l["path"]).is_file())

    def test_06_dovetail_split_quad_retopo_smooth_lay_flat_and_convert(self) -> None:
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_monkey_add(size=0.06, location=(0, 0, 0.04))\n"
                )
            },
        )
        self.call_tool("blender_sculpt_smooth", {"mode": "laplacian", "iterations": 3, "factor": 0.4})
        self.call_tool("blender_lay_flat", {"action": "lay_flat"})
        glb_src = self.ws / "out" / "monkey.glb"
        self.call_tool("blender_export", {"path": str(glb_src), "format": "glb"})
        self.assertTrue(glb_src.is_file())

        # Convert GLB -> STL with scale & repair
        stl_dst = self.ws / "out" / "monkey_80mm.stl"
        conv = self.call_tool(
            "convert_mesh",
            {"input_path": str(glb_src), "output_path": str(stl_dst), "scale_to_mm": 80, "center_floor": True, "repair": True},
        )
        self.assertEqual(conv["credits_spent"], 0)
        self.assertTrue(stl_dst.is_file())

        # Split with dovetail connector on a closed box
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_cube_add(size=0.05, location=(0, 0, 0.025))\n"
                )
            },
        )
        sp = self.call_tool("split_model", {"mode": "planar", "axis": "x", "parts": 2, "joint": "dovetail", "clearance_mm": 0.2})
        self.assertEqual(len(sp["parts"]), 2)

        # Quad retopology on icosphere
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=0.03)\n"
                )
            },
        )
        qt = self.call_tool("retopology", {"mode": "quad", "target_faces": 400})
        self.assertEqual(qt["retopology"][0]["mode"], "quad")
        self.assertGreater(qt["retopology"][0]["faces_after"], 100)

    def test_07_stdio_mcp_subprocess_handshake(self) -> None:
        import json
        import os
        import subprocess
        import sys

        env = os.environ.copy()
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        reqs = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "blender_status", "arguments": {}}}),
            ]
        ) + "\n"
        proc = subprocess.run(
            [sys.executable, "-m", "hi3d_studio_mcp", "--workspace", str(self.ws)],
            input=reqs,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=True,
        )
        lines = [json.loads(ln) for ln in proc.stdout.strip().splitlines() if ln.strip()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "hi3d-studio-mcp")
        self.assertEqual(len(lines[1]["result"]["tools"]), 60)
        body = json.loads(lines[2]["result"]["content"][0]["text"])
        self.assertTrue(body["ready"])

    def test_08_p1_features_preview_split_by_material_3mf_turntable_presets_slicer(self) -> None:
        # 1. Two-pillar arch test: verifies cross-section-aligned multi-joints land in solid pillars, NOT empty middle!
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_cylinder_add(radius=0.012, depth=0.06, location=(-0.025, 0, 0.03))\n"
                    "a = bpy.context.active_object\n"
                    "bpy.ops.mesh.primitive_cylinder_add(radius=0.012, depth=0.06, location=(0.025, 0, 0.03))\n"
                    "b = bpy.context.active_object\n"
                    "a.select_set(True); b.select_set(True); bpy.context.view_layer.objects.active = a\n"
                    "bpy.ops.object.join()\n"
                )
            },
        )
        prev = self.call_tool("split_model", {"axis": "z", "parts": 2, "preview_only": True})
        self.assertIsInstance(prev, MultimodalResult)
        self.assertEqual(prev.payload["cross_sections"][0]["solid_islands"], 2)

        sp = self.call_tool("split_model", {"axis": "z", "parts": 2, "joint": "pin", "max_joints_per_cut": 2})
        self.assertEqual(len(sp["joints_placed"]), 2)
        xs = sorted(abs(j["center_mm"][0]) for j in sp["joints_placed"])
        self.assertGreater(xs[0], 15.0)  # both pins landed inside the +/-25mm pillars, not at x=0 empty air!

        # 2. 3MF by_material & white_model export
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.025, location=(0, 0, 0.025))\n"
                )
            },
        )
        ams_3mf = self.ws / "out" / "ams_by_mat.3mf"
        self.call_tool(
            "multicolor_model",
            {"palette_hex": ["#FFFFFF", "#D93829", "#2D6CDF"], "threemf_mode": "by_material", "export_path": str(ams_3mf)},
        )
        self.assertTrue(ams_3mf.is_file())
        white_3mf = self.ws / "out" / "white_model.3mf"
        wres = self.call_tool("blender_export_3mf", {"path": str(white_3mf), "white_model": True})
        self.assertTrue(white_3mf.is_file())
        self.assertTrue(wres["white_model"])

        # 3. Maker presets (keychain + fridge_magnet + tabletop_mini_32mm)
        kc = self.call_tool("blender_maker_preset", {"preset": "keychain", "size_mm": 45})
        self.assertEqual(kc["credits_spent"], 0)
        self.assertIn("print_audit", kc)
        fm = self.call_tool("blender_maker_preset", {"preset": "fridge_magnet", "size_mm": 60})
        self.assertEqual(fm["preset"], "fridge_magnet")

        # 4. Turntable MP4 via Metal GPU + ffmpeg (6 fast frames)
        tt = self.call_tool(
            "blender_render_turntable",
            {"frames": 6, "fps": 6, "resolution": 160, "samples": 6, "format": "mp4", "out": str(self.ws / "out"), "name": "spin"},
        )
        self.assertIsInstance(tt, MultimodalResult)
        self.assertTrue(Path(tt.payload["media_path"]).is_file())
        self.assertGreater(Path(tt.payload["media_path"]).stat().st_size, 1000)

        # 5. Slicer list check (non-launching)
        sl = self.call_tool("send_to_slicer", {"list_only": True})
        self.assertIn("installed_slicers", sl)

    def test_09_neural_depth_anything_v2_relief_e2e(self) -> None:
        st = self.call_tool("depth_setup", {"status_only": True})
        if not st.get("ready"):
            self.skipTest("Neural depth venv not installed yet")
        img_p = self.ws / "portrait_synth.png"
        im = Image.new("RGB", (256, 256), (30, 40, 60))
        d = ImageDraw.Draw(im)
        d.ellipse((64, 40, 192, 180), fill=(210, 170, 145))
        d.ellipse((95, 90, 115, 110), fill=(35, 30, 28))
        d.ellipse((140, 90, 160, 110), fill=(35, 30, 28))
        d.polygon([(128, 105), (118, 135), (138, 135)], fill=(195, 150, 125))
        im.save(img_p)

        out_stl = self.ws / "out" / "neural_relief.stl"
        res = self.call_tool(
            "image_to_relief",
            {
                "image": str(img_p),
                "depth_mode": "neural",
                "width_mm": 70,
                "thickness_base_mm": 3.0,
                "height_relief_mm": 6.0,
                "resolution": 48,
                "export_path": str(out_stl),
                "format": "stl",
            },
        )
        self.assertIsInstance(res, MultimodalResult)
        self.assertEqual(res.payload["depth_mode"], "neural")
        self.assertEqual(res.payload["credits_spent"], 0)
        self.assertTrue(out_stl.is_file())
        insp = self.call_tool("blender_inspect")
        self.assertTrue(insp["objects"][0]["is_watertight"])

    def test_10_auto_rig_pose_and_remaining_blender_ops(self) -> None:
        # 1. Build a synthetic humanoid figure and test auto-rig (humanoid) + pose + GLB rig roundtrip
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "parts = [\n"
                    "  ('torso', (0, 0, 0.11), (0.022, 0.015, 0.045)),\n"
                    "  ('head', (0, 0, 0.165), (0.016, 0.016, 0.018)),\n"
                    "  ('armL', (0.042, 0, 0.115), (0.01, 0.01, 0.038)),\n"
                    "  ('armR', (-0.042, 0, 0.115), (0.01, 0.01, 0.038)),\n"
                    "  ('legL', (0.014, 0, 0.04), (0.011, 0.011, 0.04)),\n"
                    "  ('legR', (-0.014, 0, 0.04), (0.011, 0.011, 0.04)),\n"
                    "]\n"
                    "created = []\n"
                    "for nm, loc, sc in parts:\n"
                    "    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=1.0, location=loc)\n"
                    "    o = bpy.context.active_object; o.scale = sc; bpy.ops.object.transform_apply(scale=True)\n"
                    "    created.append(o)\n"
                    "for o in bpy.context.scene.objects: o.select_set(False)\n"
                    "for o in created: o.select_set(True)\n"
                    "bpy.context.view_layer.objects.active = created[0]\n"
                    "bpy.ops.object.join()\n"
                    "created[0].name = 'SynthHero'\n"
                )
            },
        )
        rig_glb = self.ws / "out" / "hero_rigged.glb"
        rig = self.call_tool(
            "blender_auto_rig",
            {"rig_type": "humanoid", "auto_decimate": False, "export_path": str(rig_glb)},
        )
        self.assertEqual(rig["bones_total"], 21)
        self.assertEqual(rig["weighted_pct"], 100.0)
        self.assertTrue(rig_glb.is_file())
        self.assertIn("HumanoidRig", rig["exported"]["armatures"])

        posed = self.call_tool("blender_pose_rig", {"preset": "wave", "bake_pose": True, "keep_armature": False})
        self.assertEqual(posed["baked_objects"], ["SynthHero"])
        self.assertIsNone(posed["armature"])

        # 2. Repair genuinely damaged mesh (open hole + loose verts + flipped normals)
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=0.04, location=(0, 0, 0.04))\n"
                    "o = bpy.context.active_object; o.name = 'Broken'\n"
                    "bm = bmesh.new(); bm.from_mesh(o.data); bm.faces.ensure_lookup_table()\n"
                    "bm.faces.remove(bm.faces[0])\n"
                    "bm.verts.new((0.2, 0.2, 0.2))\n"
                    "bm.to_mesh(o.data); bm.free(); o.data.update()\n"
                )
            },
        )
        self.call_tool("blender_repair", {"object": "Broken", "fill_holes": True, "delete_loose": True})
        insp_rep = self.call_tool("blender_inspect", {"object": "Broken"})
        self.assertTrue(insp_rep["objects"][0]["is_watertight"])
        self.assertEqual(insp_rep["objects"][0]["boundary_edges"], 0)

        # 3. Boolean union/intersect, QUATERNION transform, apply_modifiers, split_loose top_n
        self.call_tool(
            "blender_run_script",
            {
                "code": (
                    "bpy.ops.wm.read_factory_settings(use_empty=True)\n"
                    "bpy.ops.mesh.primitive_cube_add(size=0.06, location=(0, 0, 0.03))\n"
                    "c = bpy.context.active_object; c.name = 'CubeA'; c.rotation_mode = 'QUATERNION'\n"
                    "bpy.ops.mesh.primitive_uv_sphere_add(radius=0.04, location=(0.02, 0, 0.03))\n"
                    "s = bpy.context.active_object; s.name = 'SphereB'\n"
                )
            },
        )
        tr = self.call_tool("blender_transform", {"object": "CubeA", "rotate_deg": [0, 0, 30], "scale": [1.1, 1.0, 0.9]})
        self.assertTrue(tr.get("rotation_mode_switched"))
        self.call_tool("blender_boolean", {"target": "CubeA", "tool": "SphereB", "operation": "union", "delete_tool": True})
        self.call_tool(
            "blender_run_script",
            {"code": "D.objects['CubeA'].modifiers.new('Bev', 'BEVEL').width = 0.002"},
        )
        self.call_tool("blender_apply_modifiers", {"object": "CubeA"})
        insp_mod = self.call_tool("blender_inspect", {"object": "CubeA"})
        self.assertEqual(insp_mod["objects"][0]["modifiers"], [])


if __name__ == "__main__":
    unittest.main()
