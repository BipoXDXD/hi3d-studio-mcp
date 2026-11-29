"""Offline handler regressions for explicit native subscription image routing."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import SERVER_INSTRUCTIONS, ToolError, ToolInputError
from hi3d_studio_mcp.tools_cloud import build_cloud_tools


class NativeImageRoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ctx = WorkspaceContext(self.temp.name)
        self.oauth, self.web, self.blender = Mock(), Mock(), Mock()
        self.native = Mock()
        self.native.query.return_value = None
        factory = patch('hi3d_studio_mcp.tools_cloud.NativeImageWeb', return_value=self.native)
        factory.start()
        self.addCleanup(factory.stop)
        network = patch('socket.socket.connect', side_effect=AssertionError('Offline test attempted network'))
        network.start()
        self.addCleanup(network.stop)
        self.tools = {t.name: t for t in build_cloud_tools(self.web, self.oauth, self.blender, self.ctx)}
        self.args = {'prompt': 'A blue toy robot.', 'style': 'stone-sculpture', 'image_transport': 'web_native'}
        self.image = {'task_id': 'image.native.opaque', 'status': 'succeeded', 'task_type': 'image2d',
                      'assets': [{'format': 'PNG', 'url': 'https://example.invalid/fixture.png'}]}

    def call(self, name, args):
        return self.tools[name].handler(args)

    def downloader(self):
        return patch('hi3d_studio_mcp.tools_cloud.download_https_file',
                     side_effect=lambda url, path: Path(path).write_bytes(b'offline-image'))

    def test_quote_routes_before_upload_or_oauth_call(self):
        self.native.quote.return_value = {'quote_id': 'native-quote', 'estimated_points': 4}
        args = {**self.args, 'image_paths': ['fixture.png']}
        self.assertEqual(self.call('quote_image_generation', args)['quote_id'], 'native-quote')
        self.native.quote.assert_called_once_with(args)
        self.oauth.call_tool.assert_not_called()
        self.oauth.upload_local_image.assert_not_called()

    def test_native_submission_failure_never_falls_back_to_oauth(self):
        self.native.submit.side_effect = ToolError('Submission uncertain; do not retry')
        with self.assertRaisesRegex(ToolError, 'uncertain'):
            self.call('generate_image', {**self.args, 'quote_id': 'q', 'confirmed': True})
        self.native.submit.assert_called_once()
        self.oauth.call_tool.assert_not_called()

    def test_edit_preserves_operation_and_reference(self):
        self.native.submit.return_value = {'task_id': 'opaque', 'status': 'queued'}
        self.call('edit_image', {**self.args, 'source_task_id': 'prior', 'quote_id': 'q', 'confirmed': True})
        args = self.native.submit.call_args.args[0]
        self.assertEqual(args['operation'], 'edit')
        self.assertEqual(args['source_task_id'], 'prior')
        self.assertEqual(args['prompt'], self.args['prompt'])
        self.oauth.call_tool.assert_not_called()

    def test_unknown_transport_is_rejected_without_submission(self):
        with self.assertRaises(ToolInputError):
            self.call('generate_image', {**self.args, 'image_transport': 'automatic-fallback'})
        self.native.submit.assert_not_called()
        self.oauth.call_tool.assert_not_called()

    def test_native_task_query_is_live_and_independent_of_gateway_history(self):
        self.native.query.return_value = self.image
        for name in ('oauth_get_task', 'get_task_outputs'):
            result = self.call(name, {'task_id': self.image['task_id'], 'allow_cached': False})
            self.assertEqual(result, self.image)
        self.oauth.call_tool.assert_not_called()

    def test_quote_3d_converts_owned_native_reference_to_file_token(self):
        self.native.query.return_value = self.image
        self.oauth.upload_local_image.return_value = 'uploaded'
        with self.downloader():
            self.call('quote_generation', {'source_task_id': self.image['task_id'], 'source_image_number': 1})
        self.oauth.call_tool.assert_called_once_with('quote_generation', {'file_tokens': ['uploaded']})
        upload = self.oauth.upload_local_image.call_args.args[0]
        self.assertFalse(upload.exists(), 'Temporary input must be cleaned up')

    def test_invalid_native_reference_index_does_not_upload(self):
        self.native.query.return_value = self.image
        with self.assertRaises(ToolInputError):
            self.call('quote_generation', {'source_task_id': self.image['task_id'], 'source_image_number': 2})
        self.oauth.upload_local_image.assert_not_called()
        self.oauth.call_tool.assert_not_called()

    def test_mixed_native_and_oauth_views_keep_order(self):
        self.native.query.side_effect = [self.image, None]
        self.oauth.call_tool.side_effect = [self.image, {'quote_id': 'three-d'}]
        self.oauth.upload_local_image.side_effect = ['native-file', 'oauth-file']
        with self.downloader():
            self.call('quote_generation', {'source_images': [{'task_id': 'native'}, {'task_id': 'oauth'}]})
        self.assertEqual(self.oauth.call_tool.call_args.args, ('quote_generation', {'file_tokens': ['native-file', 'oauth-file']}))

    def test_combined_native_references_cannot_exceed_four(self):
        self.native.query.return_value = self.image
        for source in ({'source_task_id': 'native'}, {'source_images': [{'task_id': 'native'}]}):
            with self.subTest(source=source), self.assertRaises(ToolInputError):
                self.call('quote_generation', {**source, 'file_tokens': ['one', 'two', 'three', 'four']})
        self.oauth.upload_local_image.assert_not_called()
        self.oauth.call_tool.assert_not_called()

    def test_native_pipeline_quotes_3d_from_uploaded_outputs_not_unknown_task(self):
        self.native.quote.return_value = {'quote_id': 'native-quote'}
        self.native.submit.return_value = {'task_id': self.image['task_id'], 'status': 'queued'}
        self.native.query.return_value = self.image
        self.oauth.upload_local_image.return_value = 'native-output-file'
        self.oauth.call_tool.side_effect = [{'quote_id': 'three-d'}, {'task_id': 'model-3d'}]
        with self.downloader():
            self.call('text_to_3d', {**self.args, 'confirmed': True, 'multi_view': False, 'image_max_points': 4})
        self.native.submit.assert_called_once()
        self.assertEqual(self.native.submit.call_args.args[0]['max_points'], 4)
        calls = self.oauth.call_tool.call_args_list
        self.assertEqual([c.args[0] for c in calls], ['quote_generation', 'create_generation'])
        self.assertEqual(calls[0].args[1]['file_tokens'], ['native-output-file'])
        self.assertNotIn('source_task_id', calls[0].args[1])

    def test_pipeline_failure_reports_image_id_without_replaying(self):
        self.native.quote.return_value = {'quote_id': 'native-quote'}
        self.native.submit.return_value = self.image
        self.oauth.upload_local_image.side_effect = ToolError('Upload unavailable')
        with self.downloader(), self.assertRaisesRegex(ToolError, 'image.native.opaque'):
            self.call('text_to_3d', {**self.args, 'confirmed': True, 'multi_view': False})
        self.native.submit.assert_called_once()
        self.oauth.call_tool.assert_not_called()

    def test_transport_and_confirmation_are_discoverable(self):
        self.assertIn("image_transport='web_native'", SERVER_INSTRUCTIONS)
        self.assertIn('upstream OAuth 1003 is not fixed', SERVER_INSTRUCTIONS)
        for name in ('quote_image_generation', 'generate_image', 'edit_image', 'text_to_3d'):
            fields = self.tools[name].input_schema['properties']
            self.assertEqual(fields['image_transport']['enum'], ['oauth', 'web_native'])
            self.assertEqual(fields['image_transport']['default'], 'oauth')
        for name in ('generate_image', 'edit_image'):
            self.assertIn('quote_id', self.tools[name].input_schema['properties'])
            self.assertIn('confirmed', self.tools[name].input_schema['properties'])


if __name__ == '__main__':
    unittest.main()
