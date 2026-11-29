"""Offline billing, route, persistence, parameter and failure regressions."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from hi3d_studio_mcp.retexture_oauth import OAuthRetexture
from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolError, ToolInputError
from hi3d_studio_mcp.registry import build_default_registry

class RetextureTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.ctx=WorkspaceContext(self.tmp.name);self.root=Path(self.tmp.name)
        self.oauth=Mock();self.blender=Mock();self.web=Mock()
        self.seq=0
        def rpc(name,args,**kwargs):
            if name=='upload_model':return {'file_token':'model-uploaded'}
            if name=='quote_texture':
                self.seq+=1;return {'quote_id':f'quote-{self.seq}','estimated_points':15}
            if name=='create_texture':return {'task_id':'task-existing'}
            raise AssertionError(name)
        self.oauth.call_tool.side_effect=rpc
        self.oauth.upload_local_image.return_value='image-uploaded'
        self.tool=OAuthRetexture(self.oauth,self.blender,self.ctx)
    def quote(self,**kwargs):
        return self.tool({'model_task_id':'existing-model','source_images':[{'task_id':'existing-image','image_index':0}],**kwargs})
    def test_default_only_quotes_and_uses_oauth(self):
        q=self.quote();self.assertFalse(q['submitted'])
        self.assertEqual([c.args[0] for c in self.oauth.call_tool.call_args_list],['quote_texture'])
    def test_submit_requires_explicit_action_and_confirmation(self):
        q=self.quote()
        for a in ({'action':'submit','quote_id':q['quote_id']},{'confirmed':True},{'quote_id':q['quote_id']}):
            with self.assertRaises(ToolInputError):self.tool(a)
        self.assertEqual(self.oauth.call_tool.call_count,1)
    def test_unknown_quote_rejected(self):
        with self.assertRaises(ToolInputError):self.tool({'action':'submit','quote_id':'unknown','confirmed':True})
        self.oauth.call_tool.assert_not_called()
    def test_submit_same_quote_once_across_instances(self):
        q=self.quote();a={'action':'submit','quote_id':q['quote_id'],'confirmed':True}
        self.assertTrue(self.tool(a)['submitted'])
        with self.assertRaises(ToolError):OAuthRetexture(self.oauth,self.blender,self.ctx)(a)
        self.assertEqual([c.args[0] for c in self.oauth.call_tool.call_args_list].count('create_texture'),1)
    def test_ambiguous_submit_failure_is_not_replayed(self):
        q=self.quote();a={'action':'submit','quote_id':q['quote_id'],'confirmed':True}
        self.oauth.call_tool.side_effect=TimeoutError('response lost')
        with self.assertRaises(TimeoutError):self.tool(a)
        with self.assertRaises(ToolError):self.tool(a)
        self.assertEqual(self.oauth.call_tool.call_count,2)
    def test_parameter_changes_not_allowed_on_submit(self):
        q=self.quote()
        with self.assertRaises(ToolInputError):self.tool({'action':'submit','quote_id':q['quote_id'],'confirmed':True,'pbr':False})
        self.assertEqual(self.oauth.call_tool.call_count,1)
    def test_invalid_combinations_rejected_before_upload(self):
        for extra in ({'mesh':'x'}, {'file_tokens':['x']}, {'shading':0.55}, {'shading':float('nan')}, {'format':'fbx'}, {'resolution':'2048master'}):
            with self.assertRaises(ToolInputError):self.quote(**extra)
        self.oauth.call_tool.assert_not_called();self.oauth.upload_local_image.assert_not_called()
    def test_local_upload_and_exact_fields(self):
        model=self.root/'test.glb';model.write_bytes(b'glTF fixture')
        image=self.root/'test.png';image.write_bytes(b'image fixture')
        q=self.tool({'mesh':str(model),'image':str(image),'pbr':False,'shading':0.7})
        self.assertFalse(q['submitted'])
        calls=self.oauth.call_tool.call_args_list
        self.assertEqual([c.args[0] for c in calls],['upload_model','quote_texture'])
        self.assertEqual(base64.b64decode(calls[0].args[1]['model_base64']),model.read_bytes())
        self.assertEqual(calls[1].args[1],{'version':'v3.0','pbr':False,'license':'private','shading':0.7,'model_file_token':'model-uploaded','file_tokens':['image-uploaded']})
    def test_scene_export_uses_temporary_file(self):
        def export(op,args):Path(args['path']).write_bytes(b'glTF fixture')
        self.blender.call.side_effect=export
        self.tool({'file_tokens':['image-uploaded']})
        self.assertEqual(self.blender.call.call_args.args[0],'export')
        self.assertFalse(Path(self.blender.call.call_args.args[1]['path']).exists())
    def test_missing_upload_token_stops_before_quote(self):
        model=self.root/'test.glb';model.write_bytes(b'glTF fixture')
        self.oauth.call_tool.side_effect=lambda *a,**kw:{}
        with self.assertRaises(ToolError):self.tool({'mesh':str(model),'file_tokens':['image-uploaded']})
        self.assertEqual(self.oauth.call_tool.call_count,1)
    def test_schema_and_registered_handler_preserve_catalog(self):
        reg,drv=build_default_registry(ctx=self.ctx,oauth=self.oauth,web=self.web,blender=self.blender)
        self.assertEqual(len(reg.list_tools()),60)
        tool=reg.get('retexture_model')
        self.assertFalse(tool.handler({'model_task_id':'existing-model','file_tokens':['image']})['submitted'])
        self.web.retexture_model.assert_not_called()
    def test_follow_up_failure_preserves_task_id(self):
        reg,drv=build_default_registry(ctx=self.ctx,oauth=self.oauth,web=self.web,blender=self.blender)
        h=reg.get('retexture_model').handler
        q=h({'model_task_id':'existing-model','file_tokens':['image']})
        result=h({'action':'submit','quote_id':q['quote_id'],'confirmed':True,'poll':True})
        self.assertEqual(result['task_id'],'task-existing');self.assertIn('follow_up_error',result)
    def test_paid_http_failures_never_retry(self):
        bridge=Hi3DOAuthBridge(store=Mock());bridge._session_id='session'
        with patch.object(bridge,'_get_access_token',return_value='test-fixture'),patch('hi3d_studio_mcp.oauth_bridge.time.sleep') as sleep:
            for status in (400,401,404,429,503):
                with patch('hi3d_studio_mcp.oauth_bridge._http_json',return_value=(status,{},b'failure')) as http:
                    with self.assertRaises(ToolError):bridge._rpc('tools/call',{'name':'create_texture','arguments':{'quote_id':'q','confirmed':True}})
                    self.assertEqual(http.call_count,1)
            sleep.assert_not_called()
    def test_free_read_still_retries_rate_limit(self):
        bridge=Hi3DOAuthBridge(store=Mock());bridge._session_id='session'
        with patch.object(bridge,'_get_access_token',return_value='test-fixture'),patch('hi3d_studio_mcp.oauth_bridge.time.sleep'),patch('hi3d_studio_mcp.oauth_bridge._http_json',side_effect=[(429,{},b'wait'),(200,{'content-type':'application/json'},b'{"result":{"ok":true}}')]) as http:
            self.assertTrue(bridge._rpc('tools/call',{'name':'get_balance','arguments':{}})['ok']);self.assertEqual(http.call_count,2)
