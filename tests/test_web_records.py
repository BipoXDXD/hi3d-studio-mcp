import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from hi3d_studio_mcp.protocol import ToolError
from hi3d_studio_mcp.web_bridge import CLICommandError, Hi3DWebBridge
from hi3d_studio_mcp.web_records import (
    RecordIdentityError, _NoRedirect, _web_profile, normalize_record, read_completed_record,
)

RECORD = {
    'generateId': 'task', 'itemId': 'task_0', 'uniqueUserId': 'c_owner',
    'target': 'model3d', 'model3DGlbUrl': 'https://example.test/model.glb',
    'imageResize512Url': 'https://example.test/cover.webp',
    'numFaces': 5000000, 'numVertices': 2541127,
}


class RecordTests(unittest.TestCase):
    def test_normalized_live_result(self):
        r = normalize_record(RECORD, 'task', 'owner')
        self.assertEqual((r['state'], r['progress'], r['faces']), ('success', 100, 5000000))
        self.assertEqual(r['query_source'], 'studio_live_record')
        self.assertFalse(r['cache_used'])

    def test_task_mismatch(self):
        with self.assertRaises(RecordIdentityError):
            normalize_record(RECORD, 'other', 'owner')

    def test_owner_required_and_must_match(self):
        for owner in [None, '', 'other']:
            with self.subTest(owner=owner), self.assertRaises(RecordIdentityError):
                normalize_record({**RECORD, 'uniqueUserId': owner}, 'task', 'owner')

    def test_glb_required_preview_insufficient(self):
        for url in [None, '', 'http://example.test/a.glb', 'https:///a.glb']:
            with self.subTest(url=url), self.assertRaises(ToolError):
                normalize_record({**RECORD, 'model3DGlbUrl': url}, 'task', 'owner')

    def test_no_redirect_forwarding(self):
        self.assertIsNone(_NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.test'))

    def test_profile_read_is_selected_web_only_and_no_write(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ', {'HI3D_CONFIG_DIR': tmp}):
            path = Path(tmp) / 'config.json'
            data = {'profiles': {'selected': {'mode': 'web', 'userId': 'owner', 'cookie': 'fixture'}}}
            path.write_text(json.dumps(data)); before = path.read_bytes()
            self.assertEqual(_web_profile('selected', 'c_owner')['cookie'], 'fixture')
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(RecordIdentityError):
                _web_profile('selected', 'other')
            data['profiles']['selected']['mode'] = 'ak'; path.write_text(json.dumps(data))
            with self.assertRaises(ToolError):
                _web_profile('selected', 'owner')

    @patch('hi3d_studio_mcp.web_records._web_profile', return_value={'cookie': 'fixture'})
    @patch('hi3d_studio_mcp.web_records.build_opener')
    def test_http_read_is_get_only_and_encoded(self, opener, profile):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.read.return_value = json.dumps({'code': 200, 'data': RECORD}).encode()
        self.assertEqual(read_completed_record('task', profile_name='selected', expected_user_id='owner')['state'], 'success')
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(req.method, 'GET'); self.assertIsNone(req.data)
        self.assertEqual(req.full_url, 'https://www.hi3d.ai/aigc/api/generate/user/record-pre-sign-flat?recordId=task')
        opener.return_value.open.assert_called_once()

    @patch('hi3d_studio_mcp.web_records._web_profile', return_value={'cookie': 'fixture'})
    @patch('hi3d_studio_mcp.web_records.build_opener')
    def test_http_failure_does_not_refresh_or_leak_url(self, opener, profile):
        opener.return_value.open.side_effect = HTTPError('https://example.test?secret=fixture', 401, 'private', None, None)
        with self.assertRaisesRegex(ToolError, '^Hi3D record read returned HTTP 401$'):
            read_completed_record('task', profile_name='selected', expected_user_id='owner')
        opener.return_value.open.assert_called_once()


class BridgeFallbackTests(unittest.TestCase):
    def setUp(self):
        self.web = Hi3DWebBridge()
        self.web.ensure_web_profile = Mock(return_value={'name': 'selected', 'userId': 'owner'})
        self.web._run_json = Mock(side_effect=CLICommandError(500, 'interval error', 200))
        self.reader_patch = patch('hi3d_studio_mcp.web_bridge.read_completed_record', return_value=normalize_record(RECORD, 'task', 'owner'))
        self.reader = self.reader_patch.start(); self.addCleanup(self.reader_patch.stop)

    def test_server_failure_uses_studio_reader(self):
        self.assertEqual(self.web.query_task('task')['query_source'], 'studio_live_record')
        self.reader.assert_called_once_with('task', profile_name='selected', expected_user_id='owner')

    def test_regular_success_does_not_use_fallback(self):
        self.web._run_json.side_effect = None
        self.web._run_json.return_value = {'state': 'success'}
        self.assertEqual(self.web.query_task('task')['state'], 'success')
        self.reader.assert_not_called()

    def test_auth_missing_and_rate_errors_not_masked(self):
        for code in [401, 403, 404, 429, 'CLI_ERROR']:
            self.web._run_json.side_effect = CLICommandError(code, 'fixture', 200)
            with self.subTest(code=code), self.assertRaises(CLICommandError):
                self.web.query_task('task')
        self.reader.assert_not_called()

    def test_read_failure_preserves_primary(self):
        self.reader.side_effect = ToolError('read unavailable')
        with self.assertRaisesRegex(CLICommandError, 'interval error'):
            self.web.query_task('task')

    def test_identity_mismatch_is_explicit(self):
        self.reader.side_effect = RecordIdentityError('different owner')
        with self.assertRaisesRegex(RecordIdentityError, 'different owner'):
            self.web.query_task('task')

    @patch('hi3d_studio_mcp.web_bridge.download_https_file')
    def test_download_fallback_uses_guarded_studio_downloader(self, download):
        r = self.web.query_task('task', download=True, name='fixture', out_dir='/fixture')
        self.assertEqual(Path(r['files']['model']), Path('/fixture') / 'fixture.glb')
        self.assertEqual(download.call_count, 2)
        self.assertEqual(download.call_args_list[0].args, (RECORD['model3DGlbUrl'], Path('/fixture/fixture.glb')))
        self.web._run_json.assert_called_once()

    def test_download_asset_by_task_uses_fallback(self):
        self.web.query_task = Mock(return_value={'state': 'success', 'files': {'model': '/fixture/model.glb'}})
        r = self.web.download_asset(task_id='task')
        self.assertEqual(r['state'], 'success')
        self.web.query_task.assert_called_once_with('task', download=True, out_dir=None, name=None, cwd=None)

    def test_cli_error_structured_code(self):
        self.assertTrue(CLICommandError('500', 'fixture', 200).is_server_error)
        self.assertTrue(CLICommandError('HTTP_ERROR', 'fixture', 502).is_server_error)
        self.assertFalse(CLICommandError('TIMEOUT', 'fixture', None).is_server_error)


if __name__ == '__main__':
    unittest.main()
