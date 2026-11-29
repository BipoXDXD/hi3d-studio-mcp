"""Real Blender regression: exporting a rig must not silently discard weights."""
import json
from pathlib import Path
import struct
import tempfile
import unittest

from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.registry import build_default_registry


class SkinExportTests(unittest.TestCase):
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

    def make_rig(self):
        self.call('blender_run_script', code="""bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.preferences.filepaths.save_version=0
bpy.ops.mesh.primitive_cube_add(size=.1)
mesh=bpy.context.object
mesh.name='Skin'
data=bpy.data.armatures.new('Rig')
rig=bpy.data.objects.new('Rig',data)
bpy.context.collection.objects.link(rig)
bpy.context.view_layer.objects.active=rig
rig.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
for i in range(6):
    bone=data.edit_bones.new('Joint'+str(i))
    bone.head=(i*.01,0,0)
    bone.tail=(i*.01,0,.1)
bpy.ops.object.mode_set(mode='OBJECT')
mesh.parent=rig
modifier=mesh.modifiers.new('Rig','ARMATURE')
modifier.object=rig
for i,w in enumerate([.10,.15,.20,.25,.20,.10]):
    mesh.vertex_groups.new(name='Joint'+str(i)).add(list(range(8)),w,'REPLACE')
result=True""")

    def posed_center(self):
        return self.call('blender_run_script', code="""rig=next(o for o in bpy.context.scene.objects if o.type=='ARMATURE')
mesh=next(o for o in bpy.context.scene.objects if o.type=='MESH')
rig.pose.bones['Joint0'].location.x=.5
bpy.context.view_layer.update()
evaluated=mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
coords=[mesh.matrix_world@v.co for v in evaluated.data.vertices]
result=[(min(c[i] for c in coords)+max(c[i] for c in coords))/2 for i in range(3)]
rig.pose.bones['Joint0'].location.x=0
bpy.context.view_layer.update()""")['result']

    def check_export(self, fmt, all_influences=None):
        self.make_rig()
        before = self.posed_center()
        self.assertAlmostEqual(before[0], .05, places=5)
        path = self.root / ('skin.' + fmt)
        args = {} if all_influences is None else {'all_influences': all_influences}
        exported = self.call('blender_export', path=str(path), format=fmt, **args)
        self.assertEqual(exported['all_influences'], all_influences is not False)
        self.assertEqual('warning' in exported, all_influences is False)
        raw = path.read_bytes()
        if fmt == 'glb':
            length, kind = struct.unpack_from('<I4s', raw, 12)
            self.assertEqual(kind, b'JSON')
            doc = json.loads(raw[20:20+length])
        else:
            doc = json.loads(raw)
        attrs = doc['meshes'][0]['primitives'][0]['attributes']
        self.assertEqual('JOINTS_1' in attrs, all_influences is not False)
        self.assertEqual('WEIGHTS_1' in attrs, all_influences is not False)
        self.call('blender_load', path=str(path), clear=True, weld='never')
        after = self.posed_center()
        if all_influences is not False:
            for a, b in zip(before, after):
                self.assertAlmostEqual(a, b, places=5)
        else:
            self.assertGreater(abs(before[0]-after[0]), .04)

    def test_glb_default_preserves_deformation(self):
        self.check_export('glb')

    def test_gltf_default_preserves_deformation(self):
        self.check_export('gltf')

    def test_four_influence_compatibility_is_explicit(self):
        self.check_export('glb', all_influences=False)


if __name__ == '__main__':
    unittest.main()
