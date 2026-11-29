"""Real isolated Blender calls for handlers not directly covered by other suites."""
import tempfile
from pathlib import Path
import unittest
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.registry import build_default_registry

class RemainingHandlers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.registry, cls.driver = build_default_registry(ctx=WorkspaceContext(cls.root))
    @classmethod
    def tearDownClass(cls):
        cls.driver.stop()
        cls.tmp.cleanup()
    def call(self, name, **args):
        return self.registry.get(name).handler(args)
    def setUp(self):
        self.call('blender_run_script', code="bpy.ops.wm.read_factory_settings(use_empty=True)\nbpy.context.preferences.filepaths.save_version=0\nbpy.ops.mesh.primitive_uv_sphere_add(segments=24,ring_count=12,radius=.03)\nbpy.context.object.name='Target'\nbpy.ops.mesh.primitive_cube_add(size=.02,location=(.1,0,0))\nbpy.context.object.name='Neighbor'\nresult=True")
    def names(self):
        return {o['name'] for o in self.call('blender_inspect')['objects']}
    def test_render_preview(self):
        result = self.call('blender_render_preview', views=['front'], resolution=64, samples=4, device='cpu')
        self.assertTrue(result.images)
        self.assertTrue(result.images[0].data_base64)
    def test_session_save_and_open(self):
        path = self.root/'isolated.blend'
        self.call('blender_session', action='save', path=str(path))
        self.assertTrue(path.is_file())
        self.call('blender_session', action='open', path=str(path))
        self.assertEqual(self.names(), {'Target','Neighbor'})
    def test_decimate(self):
        before=self.call('blender_inspect')['objects']
        self.call('blender_decimate', object='Target', ratio=.5)
        after=self.call('blender_inspect')['objects']
        count=lambda items:next(o['faces'] for o in items if o['name']=='Target')
        self.assertLess(count(after),count(before))
        self.assertIn('Neighbor',self.names())
    def test_join(self):
        self.call('blender_join', names=['Target','Neighbor'], target_name='Joined')
        self.assertEqual(self.names(), {'Joined'})
    def test_split_loose(self):
        self.call('blender_join', names=['Target','Neighbor'], target_name='Joined')
        self.call('blender_split_loose', object='Joined', min_faces=0, keep='all')
        self.assertEqual(len(self.names()),2)
    def test_delete_objects(self):
        self.call('blender_delete_objects', names=['Neighbor'])
        self.assertEqual(self.names(), {'Target'})
    def test_uv_bake(self):
        out=self.root/'baked'
        self.call('blender_uv_bake', object='Target',resolution=256,maps=['DIFFUSE'],out=str(out))
        files=list(out.rglob('*.png'))
        self.assertTrue(files)
        self.assertTrue(all(p.stat().st_size>0 for p in files))
