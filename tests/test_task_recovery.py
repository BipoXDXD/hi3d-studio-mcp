"""Task read recovery never spends, crosses accounts, or invents live results."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge, OAuthToolError
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import McpServer, ToolError, ToolInputError
from hi3d_studio_mcp.registry import build_default_registry
from hi3d_studio_mcp.task_recovery import TaskRecovery


def triangle(path):
    binary = struct.pack('<9f3H', 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 1, 2) + b'\0\0'
    doc = {'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}],
           'nodes': [{'mesh': 0}], 'meshes': [{'primitives': [{'attributes': {'POSITION': 0}, 'indices': 1}]}],
           'buffers': [{'byteLength': len(binary)}],
           'bufferViews': [{'buffer': 0, 'byteOffset': 0, 'byteLength': 36}, {'buffer': 0, 'byteOffset': 36, 'byteLength': 6}],
           'accessors': [{'bufferView': 0, 'componentType': 5126, 'count': 3, 'type': 'VEC3', 'min': [0,0,0], 'max': [1,1,0]},
                         {'bufferView': 1, 'componentType': 5123, 'count': 3, 'type': 'SCALAR'}]}
    data = json.dumps(doc).encode(); data += b' ' * (-len(data) % 4)
    path.write_bytes(struct.pack('<5I', 0x46546c67, 2, 28 + len(data) + len(binary), len(data), 0x4e4f534a)
                     + data + struct.pack('<2I', len(binary), 0x004e4942) + binary)


def rejected(name='get_task', code='GATEWAY_REJECTED', message='http=502, code=502'):
    details = {'code': code, 'message': message, 'retryable': False, 'request_id': 'req_fixture'}
    return OAuthToolError(name, details, json.dumps(details))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.ctx = WorkspaceContext(self.tmp.name)
        self.path = Path(self.tmp.name).resolve() / 'triangle.glb'; triangle(self.path)
        self.task_id = 'a' * 32
        self.user_id = 'c_one'
        self.task = {'task_id': self.task_id, 'status': 'succeeded', 'status_source': 'cached',
                     'status_refreshed_at': '2026-11-06T00:00:00Z'}
        self.error = rejected()
        self.oauth = Mock(); self.oauth.call_tool.side_effect = self.remote
        self.blender = Mock(); self.web = Mock()
        self.recovery = TaskRecovery(self.oauth, self.ctx)
        self.registry, _ = build_default_registry(ctx=self.ctx, oauth=self.oauth, blender=self.blender, web=self.web)

    def remote(self, name, args, **kw):
        if name == 'get_account_context': return {'user_id': self.user_id}
        if name == 'list_tasks': return {'tasks': [self.task] if self.task else []}
        if name in ('get_task', 'get_task_outputs'): raise self.error
        raise AssertionError('Unexpected network operation: ' + name)

    def call(self, tool_name, **args):
        return self.registry.get(tool_name).handler({'task_id': self.task_id, **args})

    def register(self):
        return self.recovery.remember_model(self.task_id, self.path)

    def test_history_state_is_explicitly_cached_without_inventing_outputs(self):
        result = self.call('oauth_get_task')
        self.assertTrue(result['degraded']); self.assertFalse(result['live_refresh_succeeded'])
        self.assertEqual(result['status_source'], 'cached')
        self.assertEqual(result['status_refreshed_at'], self.task['status_refreshed_at'])
        self.assertEqual(result['assets'], [])
        self.assertEqual(result['status_refresh_error']['request_id'], 'req_fixture')
        self.web.assert_not_called()

    def test_outputs_register_and_recover_through_mcp_protocol(self):
        result = McpServer(self.registry).handle_message({'jsonrpc':'2.0','id':1,'method':'tools/call',
            'params':{'name':'get_task_outputs','arguments':{'task_id':self.task_id,'recovered_model_path':str(self.path)}}})['result']
        self.assertFalse(result['isError'])
        payload = json.loads(result['content'][0]['text'])
        self.assertEqual(payload['model_file'], str(self.path))
        self.assertEqual(payload['recovery_source'], 'verified_local_cache')
        self.assertEqual(len(payload['assets'][0]['sha256']), 64)
        self.assertNotIn('url', payload['assets'][0])

    def test_not_found_auth_and_other_errors_do_not_fall_back(self):
        self.register()
        for code, message in [('NOT_FOUND','missing'), ('UNAUTHORIZED','http=401'), ('GATEWAY_REJECTED','http=403'), ('GATEWAY_REJECTED','http=500')]:
            self.oauth.reset_mock(); self.error = rejected(code=code, message=message)
            with self.assertRaises(OAuthToolError): self.call('get_task_outputs')
            self.assertEqual([c.args[0] for c in self.oauth.call_tool.call_args_list], ['get_task_outputs'])

    def test_live_only_and_live_success_skip_recovery(self):
        self.register(); self.oauth.reset_mock()
        with self.assertRaises(OAuthToolError): self.call('get_task_outputs', allow_cached=False)
        self.assertEqual(self.oauth.call_tool.call_count, 1)
        live = {'task_id':self.task_id, 'status':'running', 'status_source':'live'}
        self.oauth.call_tool.side_effect = None; self.oauth.call_tool.return_value = live
        self.assertEqual(self.call('oauth_get_task'), live)

    def test_different_account_cannot_reuse_existing_cache(self):
        self.register(); self.user_id = 'c_two'; self.task = None
        with self.assertRaises(ToolError): self.call('get_task_outputs')
        self.blender.call.assert_not_called()

    def test_file_tampering_and_deletion_are_not_served(self):
        self.register(); original = self.path.read_bytes()
        self.path.write_bytes(original[:-1] + b'x')
        with self.assertRaises(ToolError): self.call('get_task_outputs')
        self.path.unlink()
        with self.assertRaises(ToolError): self.call('get_task_outputs')

    def test_corrupt_manifest_is_not_served(self):
        self.register(); self.recovery._path(self.user_id, self.task_id).write_text('{broken')
        with self.assertRaises(ToolError): self.call('get_task_outputs')

    def test_registration_requires_owned_succeeded_task_and_valid_glb(self):
        self.task = None
        with self.assertRaises(ToolInputError): self.register()
        self.task = {'task_id':self.task_id,'status':'running'}
        with self.assertRaises(ToolInputError): self.register()
        self.task['status'] = 'succeeded'; self.path.write_bytes(b'not a glb')
        with self.assertRaises(ToolInputError): self.register()
        self.assertFalse(self.recovery._path(self.user_id,self.task_id).exists())

    def test_outputs_cannot_succeed_with_history_only(self):
        with self.assertRaisesRegex(ToolError,'No verified local outputs'): self.call('get_task_outputs')

    def test_download_copies_locally_auto_load_works_and_conflict_preserves_file(self):
        self.register(); out = Path(self.tmp.name).resolve()/'out'
        result = self.call('get_task_outputs', download=True, out=str(out), name='model', auto_load=True)
        target = out/'model.glb'
        self.assertEqual(target.read_bytes(), self.path.read_bytes())
        self.blender.call.assert_called_once_with('load', {'path':str(target)})
        self.assertTrue(result['degraded'])
        target.write_bytes(b'existing user content')
        with self.assertRaises(ToolInputError): self.call('get_task_outputs',download=True,out=str(out),name='model')
        self.assertEqual(target.read_bytes(), b'existing user content')

    def test_auto_load_without_download_uses_verified_file(self):
        self.register(); self.call('get_task_outputs', auto_load=True)
        self.blender.call.assert_called_once_with('load', {'path':str(self.path)})

    def test_polling_stops_instead_of_looping_on_cached_pending_state(self):
        self.task['status'] = 'running'
        with patch('hi3d_studio_mcp.tools_cloud.time.sleep') as sleep:
            result = self.call('oauth_get_task',poll=True)
        self.assertTrue(result['polling_stopped']); self.assertTrue(result['degraded'])
        sleep.assert_not_called()

    def test_cache_omits_credentials_and_signed_links(self):
        self.task.update({'token':'secret-fixture','assets':[{'url':'https://example.com/?signature=secret'}],
                          'model_page_url':'https://www.hi3d.ai/3d-model/id?token=secret'})
        self.register(); text=self.recovery._path(self.user_id,self.task_id).read_text()
        self.assertNotIn('secret',text); self.assertNotIn('signature',text)

    def test_paid_tools_are_never_accepted_by_recovery(self):
        with self.assertRaises(ToolInputError): self.recovery.query('create_generation',self.task_id,timeout_s=5)
        self.oauth.call_tool.assert_not_called()

    def test_existing_paid_pipeline_does_not_use_cached_state_to_continue(self):
        def responses(name,args,**kw):
            if name == 'create_image_generation': return {'task_id':self.task_id,'status':'running'}
            return self.remote(name,args,**kw)
        self.oauth.call_tool.side_effect=responses
        with self.assertRaises(ToolError):
            self.registry.get('text_to_3d').handler({'prompt':'fixture','confirmed':True})
        self.assertEqual([c.args[0] for c in self.oauth.call_tool.call_args_list], ['create_image_generation','get_task'])

    def test_confined_workspace_rejects_external_cached_path(self):
        self.register()
        confined=WorkspaceContext(Path(self.tmp.name)/'sub',allow_any_path=False)
        with self.assertRaises(ToolInputError): TaskRecovery(self.oauth,confined).remember_model(self.task_id,self.path)

    def test_live_registration_requires_original_account(self):
        with self.assertRaises(ToolInputError):
            self.recovery.remember_model(self.task_id, self.path, self.task)
        self.user_id = 'c_two'
        with self.assertRaises(ToolError):
            self.recovery.remember_model(self.task_id, self.path, self.task, expected_user_id='c_one')
        self.assertFalse(self.recovery._path('c_two', self.task_id).exists())

    def test_live_registration_rejects_explicit_different_owner(self):
        with self.assertRaises(ToolError):
            self.recovery.remember_model(self.task_id, self.path, {**self.task, 'user_id': 'c_two'},
                                         expected_user_id=self.user_id)
        self.assertFalse(self.recovery._path(self.user_id, self.task_id).exists())

    def test_switch_during_history_cannot_register_or_recover(self):
        def responses(name, args, **kw):
            if name == 'list_tasks':
                self.user_id = 'c_two'
                return {'tasks': [self.task]}
            return self.remote(name, args, **kw)
        self.oauth.call_tool.side_effect = responses
        with self.assertRaisesRegex(ToolError, 'account changed'):
            self.register()
        self.user_id = 'c_one'
        with self.assertRaisesRegex(ToolError, 'account changed'):
            self.call('oauth_get_task')
        self.assertFalse(self.recovery._path('c_one', self.task_id).exists())
        self.assertFalse(self.recovery._path('c_two', self.task_id).exists())

    def test_switch_during_live_query_stops_before_download(self):
        def responses(name, args, **kw):
            if name == 'get_task_outputs':
                self.user_id = 'c_two'
                return {'task_id': self.task_id, 'model_url': 'https://example.test/model.glb'}
            return self.remote(name, args, **kw)
        self.oauth.call_tool.side_effect = responses
        with patch('hi3d_studio_mcp.tools_cloud.download_https_file') as download:
            with self.assertRaisesRegex(ToolError, 'account changed'):
                self.call('get_task_outputs', download=True)
            download.assert_not_called()

    def test_download_registers_original_account_without_history_lookup(self):
        def responses(name, args, **kw):
            if name == 'get_task_outputs':
                return {'task_id': self.task_id, 'model_url': 'https://example.test/model.glb'}
            if name == 'list_tasks':
                raise AssertionError('Live download must not query history')
            return self.remote(name, args, **kw)
        self.oauth.call_tool.side_effect = responses
        def download(url, dest):
            triangle(dest)
        with patch('hi3d_studio_mcp.tools_cloud.download_https_file', side_effect=download):
            result = self.call('get_task_outputs', download=True)
        self.assertNotIn('cache_warning', result)
        self.assertIsNotNone(self.recovery._local('c_one', self.task_id))

    def test_switch_during_download_does_not_poison_new_account_cache(self):
        def responses(name, args, **kw):
            if name == 'get_task_outputs':
                return {'task_id': self.task_id, 'model_url': 'https://example.test/model.glb'}
            return self.remote(name, args, **kw)
        self.oauth.call_tool.side_effect = responses
        def download(url, dest):
            triangle(dest)
            self.user_id = 'c_two'
        with patch('hi3d_studio_mcp.tools_cloud.download_https_file', side_effect=download):
            result = self.call('get_task_outputs', download=True)
        self.assertIn('account changed', result['cache_warning'])
        self.assertFalse(self.recovery._path('c_one', self.task_id).exists())
        self.assertFalse(self.recovery._path('c_two', self.task_id).exists())

    def test_confined_output_symlink_is_rejected_before_hash_or_load(self):
        self.ctx.allow_any_path = False
        self.register()
        result = self.recovery.query('get_task_outputs', self.task_id, timeout_s=1)
        out = self.ctx.workspace / 'out'; out.mkdir()
        with tempfile.TemporaryDirectory() as external:
            outside = Path(external) / 'copy.glb'; triangle(outside)
            before = outside.read_bytes()
            (out / 'copy.glb').symlink_to(outside)
            with patch('hi3d_studio_mcp.task_recovery._digest') as digest:
                with self.assertRaises(ToolInputError):
                    self.recovery.materialize(result, {'download': True, 'auto_load': True,
                                                       'out': str(out), 'name': 'copy'}, self.blender)
                digest.assert_not_called()
            self.assertEqual(outside.read_bytes(), before)
            self.blender.call.assert_not_called()

    def test_confined_cache_symlinks_are_not_read_or_written(self):
        self.ctx.allow_any_path = False
        self.register()
        manifest = self.recovery._path(self.user_id, self.task_id)
        original = manifest.read_bytes(); manifest.unlink()
        with tempfile.TemporaryDirectory() as external:
            outside = Path(external) / 'manifest.json'; outside.write_bytes(original)
            manifest.symlink_to(outside)
            self.assertIsNone(self.recovery._local(self.user_id, self.task_id))
            with self.assertRaises(ToolInputError): self.register()
            self.assertEqual(outside.read_bytes(), original)
            manifest.unlink()
            manifest.parent.rmdir()
            manifest.parent.symlink_to(Path(external), target_is_directory=True)
            self.assertIsNone(self.recovery._local(self.user_id, self.task_id))
            with self.assertRaises(ToolInputError): self.register()
            self.assertEqual(list(Path(external).iterdir()), [outside])


class StructuredErrorTests(unittest.TestCase):
    def test_error_details_survive_structured_and_text_wire_forms(self):
        data={'code':'GATEWAY_REJECTED','message':'http=502, code=502'}
        for result in [{'isError':True,'structuredContent':data,'content':[]},
                       {'isError':True,'content':[{'type':'text','text':json.dumps(data)}]}]:
            bridge=Hi3DOAuthBridge(store=Mock())
            with patch.object(bridge,'_ensure_session'), patch.object(bridge,'_rpc',return_value=result):
                with self.assertRaises(OAuthToolError) as caught: bridge.call_tool('get_task',{'task_id':'fixture'})
            self.assertEqual(caught.exception.details,data)


if __name__=='__main__': unittest.main()
