"""Regression: selected-object splitting must never modify neighboring meshes."""
import ast
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

class SplitScopeTests(unittest.TestCase):
    def fixture(self):
        path=Path(__file__).resolve().parents[1]/'src/hi3d_studio_mcp/blender_executor.py'
        node=next(n for n in ast.parse(path.read_text()).body if isinstance(n,ast.FunctionDef) and n.name=='op_split_loose')
        node.decorator_list=[]
        class Obj:
            def __init__(self,name,faces):
                self.name=name;self.data=NS(polygons=list(range(faces)));self.dimensions=(.02,.02,.02)
            def as_pointer(self):return id(self)
        target=Obj('target',12);neighbor=Obj('neighbor',2);objects=[target,neighbor]
        def separate(**_):
            target.data.polygons=list(range(6));objects.append(Obj('part',6))
        bpy=NS(ops=NS(object=NS(mode_set=lambda **_:None),mesh=NS(select_all=lambda **_:None,separate=separate)),data=NS(objects=NS(remove=lambda o,**_:objects.remove(o))))
        def mesh_objects(name=None):return [o for o in objects if name is None or o.name==name]
        scope={'bpy_mod':lambda:bpy,'mesh_objects':mesh_objects,'select_only':lambda _:None}
        exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),'exec'),scope)
        return scope['op_split_loose'],objects,neighbor
    def test_rename_only_selected_parts(self):
        fn,objects,neighbor=self.fixture()
        r=fn(object='target',min_faces=1,rename_prefix='split')
        self.assertEqual([p['name'] for p in r['parts']],['split1','split2'])
        self.assertIn(neighbor,objects);self.assertEqual(neighbor.name,'neighbor')
    def test_min_faces_does_not_delete_unselected_small_neighbor(self):
        fn,objects,neighbor=self.fixture()
        r=fn(object='target',min_faces=7)
        self.assertEqual(objects,[neighbor]);self.assertEqual(r['removed_small'],2)
    def test_keep_largest_preserves_neighbor(self):
        fn,objects,neighbor=self.fixture()
        r=fn(object='target',min_faces=1,keep='largest')
        self.assertIn(neighbor,objects);self.assertEqual(len(objects),2);self.assertEqual(len(r['parts']),1)
    def test_keep_top_n_preserves_neighbor(self):
        fn,objects,neighbor=self.fixture()
        r=fn(object='target',min_faces=1,keep='top_n',n=1)
        self.assertIn(neighbor,objects);self.assertEqual(len(objects),2);self.assertEqual(len(r['parts']),1)
