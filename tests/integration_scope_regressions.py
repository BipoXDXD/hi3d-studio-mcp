"""Real Blender regressions for selected exports and alternate split modes."""
from pathlib import Path
import hashlib
import json
import struct
import tempfile
import unittest
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.registry import build_default_registry

class ScopeRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.registry, cls.blender = build_default_registry(ctx=WorkspaceContext(cls.root))

    @classmethod
    def tearDownClass(cls):
        cls.blender.stop()
        cls.tmp.cleanup()

    def call(self, name, **args):
        return self.registry.get(name).handler(args)

    def setUp(self):
        self.call("blender_run_script", code="""bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.mesh.primitive_cube_add(size=.04)
bpy.context.object.name='Target'
bpy.ops.mesh.primitive_cube_add(size=.01,location=(.3,0,0))
bpy.context.object.name='Neighbor'
result=True""")

    def test_selected_blend_preserves_live_scene_and_excludes_neighbor(self):
        path = self.root / "selected.blend"
        self.call("blender_export", path=str(path), format="blend", objects=["Target"])
        live = self.call("blender_inspect")
        self.assertEqual({o["name"] for o in live["objects"]}, {"Target", "Neighbor"})
        loaded = self.call("blender_load", path=str(path), clear=True, weld="never")
        self.assertEqual({o["name"] for o in loaded["objects"]}, {"Target"})

    def test_full_blend_still_contains_entire_scene(self):
        path = self.root / "full.blend"
        self.call("blender_export", path=str(path), format="blend")
        loaded = self.call("blender_load", path=str(path), clear=True, weld="never")
        self.assertEqual({o["name"] for o in loaded["objects"]}, {"Target", "Neighbor"})

    def _check_selected_gltf_excludes_other_scene(self, fmt):
        neighbor_file = self.root / ("neighbor-" + fmt + ".blend")
        self.call("blender_run_script", code=f"""neighbor=bpy.data.objects['Neighbor']
scene=bpy.data.scenes.new('NeighborScene')
scene.collection.objects.link(neighbor)
neighbor.select_set(True, view_layer=scene.view_layers[0])
bpy.ops.wm.save_as_mainfile(filepath={str(neighbor_file)!r}, copy=True)
result=True""")
        snapshot = """result={
'active_scene':bpy.context.scene.name,
'scenes':{s.name:sorted(o.name for o in s.objects) for s in bpy.data.scenes},
'meshes':{o.name:{'matrix':[list(row) for row in o.matrix_world],
 'vertices':[list(v.co) for v in o.data.vertices],
 'faces':[list(p.vertices) for p in o.data.polygons]}
 for o in bpy.data.objects if o.type=='MESH'}}"""
        before = self.call("blender_run_script", code=snapshot)["result"]
        digest = hashlib.sha256(neighbor_file.read_bytes()).digest()
        path = self.root / ("selected-other-scene." + fmt)
        self.call("blender_export", path=str(path), format=fmt, objects=["Target"])
        after = self.call("blender_run_script", code=snapshot)["result"]
        self.assertEqual(after, before)
        self.assertEqual(hashlib.sha256(neighbor_file.read_bytes()).digest(), digest)
        raw = path.read_bytes()
        if fmt == "glb":
            self.assertEqual(raw[:4], b"glTF")
            length, kind = struct.unpack_from("<I4s", raw, 12)
            self.assertEqual(kind, b"JSON")
            document = json.loads(raw[20:20 + length])
        else:
            document = json.loads(raw)
        self.assertEqual([node["name"] for node in document["nodes"]], ["Target"])
        self.assertEqual(len(document["meshes"]), 1)
        self.assertEqual([scene["name"] for scene in document["scenes"]], [before["active_scene"]])

    def test_selected_glb_excludes_other_scene(self):
        self._check_selected_gltf_excludes_other_scene("glb")

    def test_selected_gltf_excludes_other_scene(self):
        self._check_selected_gltf_excludes_other_scene("gltf")

    def test_failed_selected_export_cleans_temporary_scene(self):
        path = self.root / "directory.blend"
        path.mkdir()
        with self.assertRaises(Exception):
            self.call("blender_export", path=str(path), format="blend", objects=["Target"])
        state = self.call("blender_run_script", code="result={'scenes':len(bpy.data.scenes),'objects':sorted(o.name for o in bpy.context.scene.objects)}")
        self.assertEqual(state["result"]["scenes"], 1)
        self.assertEqual(state["result"]["objects"], ["Neighbor", "Target"])

    def test_loose_split_preserves_small_parts_and_exports_them(self):
        self.call("blender_run_script", code="""a=bpy.data.objects['Target']
bpy.ops.mesh.primitive_cube_add(size=.01,location=(.07,0,0))
b=bpy.context.object
bpy.ops.object.select_all(action='DESELECT')
a.select_set(True)
b.select_set(True)
bpy.context.view_layer.objects.active=a
bpy.ops.object.join()
result=True""")
        result=self.call("split_model", object="Target", mode="loose", export_dir=str(self.root/"loose"), format="glb")
        self.assertEqual(len(result["parts"]), 2)
        self.assertEqual(result["removed_small"], 0)
        self.assertEqual(len(result["exported"]), 2)
        self.assertNotIn("Neighbor", {p["name"] for p in result["parts"]})
        for exported in result["exported"]:
            self.assertTrue(Path(exported["path"]).is_file())

    def test_material_split_excludes_unrelated_mesh(self):
        self.call("blender_run_script", code="""o=bpy.data.objects['Target']
for name in ['A','B']:o.data.materials.append(bpy.data.materials.new(name))
for face in o.data.polygons:face.material_index=face.index%2
result=True""")
        result=self.call("split_model", object="Target", mode="material", export_dir=str(self.root/"materials"), format="glb")
        self.assertEqual(len(result["parts"]), 2)
        self.assertEqual(len(result["exported"]), 2)
        self.assertNotIn("Neighbor", {p["name"] for p in result["parts"]})
        self.assertFalse((self.root/"materials/Neighbor.glb").exists())
        live=self.call("blender_inspect")
        neighbor=next(o for o in live["objects"] if o["name"]=="Neighbor")
        self.assertEqual(neighbor["faces"], 6)


    def test_blend_append_preserves_existing_objects(self):
        path = self.root / "append.blend"
        self.call("blender_export", path=str(path), format="blend", objects=["Target"])
        loaded = self.call("blender_load", path=str(path), clear=False, weld="never")
        self.assertEqual({o["name"] for o in loaded["objects"]}, {"Target", "Neighbor", "Target.001"})

    def test_weld_never_preserves_split_vertices(self):
        self.call("blender_run_script", code="""o=bpy.data.objects['Target']
modifier=o.modifiers.new('SeparateFaces','EDGE_SPLIT')
modifier.use_edge_angle=True
modifier.split_angle=.01
bpy.context.view_layer.objects.active=o
bpy.ops.object.modifier_apply(modifier=modifier.name)
result=len(o.data.vertices)""")
        path = self.root / "split-vertices.glb"
        self.call("blender_export", path=str(path), format="glb", objects=["Target"])
        never=self.call("blender_load", path=str(path), clear=True, merge_vertices=False, weld="never")
        always=self.call("blender_load", path=str(path), clear=True, merge_vertices=False, weld="always")
        n=sum(o.get("vertices",0) for o in never["objects"])
        a=sum(o.get("vertices",0) for o in always["objects"])
        self.assertGreater(n,a)
        self.assertEqual(a,8)


    def test_repair_updates_bounds_and_closes_real_hole(self):
        self.call("blender_run_script", code="""import bmesh
o=bpy.data.objects['Target']
bm=bmesh.new();bm.from_mesh(o.data);bm.faces.ensure_lookup_table()
bmesh.ops.delete(bm,geom=[bm.faces[0]],context='FACES_ONLY')
bm.verts.new((.1,.1,.1));bm.to_mesh(o.data);bm.free()
o.data.update();bpy.context.view_layer.update()
result=True""")
        repaired=self.call("blender_repair", object="Target", fill_holes=True,
                           max_hole_sides=4, delete_loose=True, triangulate=True)
        self.assertEqual(repaired["before"]["non_manifold_edges"],4)
        self.assertEqual(repaired["after"]["non_manifold_edges"],0)
        self.assertAlmostEqual(repaired["after"]["dimensions_m"][1],.04)
        self.assertAlmostEqual(repaired["after"]["dimensions_m"][2],.04)
        state=self.call("blender_inspect")
        neighbor=next(o for o in state["objects"] if o["name"]=="Neighbor")
        self.assertEqual(neighbor["faces"],6)

if __name__ == "__main__":
    unittest.main()
