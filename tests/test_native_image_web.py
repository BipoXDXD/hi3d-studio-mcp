"""Offline only: no credentials, account requests, paid operations or real uploads."""
import copy
import gzip
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from PIL import Image
from hi3d_studio_mcp import native_image_web as nw
from hi3d_studio_mcp.native_image_web import NativeImageWeb
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolError, ToolInputError

TASK = 'fixture.jjewelry-aigc-api.opaque'
URL = 'https://example.test/result.png'
CONFIG = {
    'textToImage': {
        'models': [{'modelName': 'Nano-Banana 2', 'cost': 4, 'supportsMultiView': True, 'multiViewCost': 8}],
        'promptMaxLength': 1000, 'referenceImageMax': 4, 'aspectRatios': ['1:1', '16:9'],
        'styles': [{'key': v, 'label': k.replace('-', ' ').title().replace('Sci Fi', 'Sci-fi')}
                   for k, v in nw._STYLES.items()],
    },
    'imageEdit': {
        'models': [{'modelName': 'Nano-Banana 2', 'cost': 4, 'supportedPresets': ['To Grayscale', 'Upscale']}],
        'promptMaxLength': 1000, 'referenceImageMax': 4, 'multiViewCostAfterFree': 10,
    },
}
# Keep the actual public label punctuation.
CONFIG['textToImage']['styles'][1]['label'] = 'Sci-fi Armor'


class Response:
    def __init__(self, url, payload=None, raw=None, status=200):
        self.url, self.status = url, status
        self.data = raw if raw is not None else json.dumps(payload).encode()
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def geturl(self): return self.url
    def read(self, n=-1): return self.data[:n] if n >= 0 else self.data


class NativeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.ctx = WorkspaceContext(self.tmp.name, allow_any_path=False)
        self.oauth, self.web = Mock(), Mock()
        self.native = NativeImageWeb(self.oauth, self.web, self.ctx)
        self.identity = patch.object(self.native, '_identity', return_value=('owner', 100, 'selected')).start()
        self.addCleanup(patch.stopall)
        self.config = copy.deepcopy(CONFIG)
        self.free = 0
        self.result = {'taskId': TASK, 'state': 'success', 'resultImageUrls': [URL], 'style': '1', 'percentage': 100}
        self.posts = []
        self.native._request = Mock(side_effect=self.request)
        self.oauth.call_tool.return_value = {'assets': [{'format': 'PNG', 'url': URL}]}
        patch('socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]).start()
        patch('socket.create_connection', side_effect=AssertionError('Network forbidden in tests')).start()
        self.opener = patch.object(nw, 'build_opener', side_effect=AssertionError('Unexpected HTTP')).start()

    def request(self, method, path, owner, profile, *, body=None, query=None):
        if path == nw._CONFIG: return copy.deepcopy(self.config)
        if path == nw._QUOTA: return {'freeRemaining': self.free}
        if path == nw._SUBMIT:
            self.posts.append(copy.deepcopy(body)); return {'taskId': TASK}
        if path == nw._RESULT:
            self.assertEqual(query, {'taskId': TASK}); return copy.deepcopy(self.result)
        raise AssertionError((method, path))

    def quote(self, **args):
        return self.native.quote({'prompt': 'Robô neutral — preserve precisely', **args})

    def submit(self, quote, **args):
        return self.native.submit({'quote_id': quote['quote_id'], 'confirmed': True, **args})

    def image(self, name='reference.png'):
        path = self.ctx.workspace / name
        Image.new('RGB', (8, 8)).save(path)
        return path

    def test_five_native_styles_integer_payload_and_no_prompt_rewrite(self):
        for slug, number in nw._STYLES.items():
            q = self.quote(style=slug)
            self.assertEqual(q['style_native_id'], number)
            self.submit(q)
            self.assertIs(type(self.posts[-1]['style']), int)
            self.assertEqual(self.posts[-1]['style'], number)
            self.assertEqual(self.posts[-1]['prompt'], 'Robô neutral — preserve precisely')
            # New fixture task per submission to keep receipts unique.
            self.posts.clear()
            self.native._path('tasks', TASK).unlink()

    def test_frontend_text_body_and_four_views_price(self):
        q = self.quote(style='stone-sculpture', multi_view=True)
        self.assertEqual(q['estimated_points'], 8)
        self.submit(q)
        self.assertEqual(self.posts[0], {'editTaskType': 'TEXT_TO_IMAGE_MULTI_VIEW', 'modelName': 'Nano-Banana 2',
             'prompt': 'Robô neutral — preserve precisely', 'aspectRatio': '1:1', 'imageCount': 4,
             'multiView': True, 'baseImageUrl': '', 'referenceImageUrls': [], 'presets': [], 'style': 1})

    def test_unknown_query_makes_no_network_or_state_writes(self):
        self.assertIsNone(self.native.query('unknown.opaque'))
        self.identity.assert_not_called(); self.native._request.assert_not_called()
        self.oauth.call_tool.assert_not_called()
        self.assertFalse((self.ctx.workspace / '.hi3d').exists())

    def test_full_opaque_query_uses_web_not_oauth(self):
        q = self.quote(style='stone-sculpture'); self.submit(q)
        result = self.native.query(TASK)
        self.assertEqual(result['assets'], [{'format': 'PNG', 'url': URL}])
        self.assertEqual((result['task_id'], result['style_native_id']), (TASK, 1))
        self.oauth.call_tool.assert_not_called()

    def test_quote_is_private_deepcopy_expiring_and_not_submitted(self):
        args = {'prompt': 'original', 'source_images': [{'task_id': 'old'}]}
        q = self.native.quote(args); args['source_images'][0]['task_id'] = 'changed'
        q['parameters']['prompt'] = 'changed'
        path = self.native._path('quotes', q['quote_id']); saved = self.native._read(path)
        self.assertEqual(saved['parameters']['prompt'], 'original')
        self.assertEqual(saved['parameters']['source_images'], [{'task_id': 'old', 'image_index': 0}])
        self.assertEqual(saved['expires_at'] - saved['created_at'], 900)
        if os.name == 'posix': self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.posts, [])
        for word in ('cookie', 'sessionKey', 'accessKey', 'authorization'):
            self.assertNotIn(word, path.read_text())

    def test_expiry_or_balance_change_during_validation_prevents_post(self):
        q = self.quote()
        with patch.object(nw.time, 'time', side_effect=[q['expires_at'] - 1, q['expires_at']]):
            with self.assertRaisesRegex(ToolError, 'expired during'): self.submit(q)
        self.identity.side_effect = [('owner', 100, 'selected'), ('owner', 0, 'selected')]
        with self.assertRaisesRegex(ToolError, 'balance changed'): self.submit(q)
        self.assertFalse(self.posts)

    def test_invalid_cap_or_style_never_uploads(self):
        image = self.image()
        with patch.object(self.native, '_upload_local_image_url') as upload:
            for extra in ({'max_points': float('nan')}, {'max_points': True}, {'style': 1.0}):
                with self.subTest(extra=extra), self.assertRaises(ToolError):
                    self.quote(image_paths=[str(image)], **extra)
            upload.assert_not_called()
        self.identity.assert_not_called()

    def test_confirmation_and_uuid_required_before_network(self):
        for args in ({}, {'confirmed': False}, {'confirmed': True, 'quote_id': '../../escape'}):
            with self.subTest(args=args), self.assertRaises(ToolInputError): self.native.submit(args)
        self.identity.assert_not_called()

    def test_expired_quote_rejected_before_network(self):
        q = self.quote()
        self.identity.reset_mock()
        with patch.object(nw.time, 'time', return_value=q['expires_at']), self.assertRaisesRegex(ToolError, 'expired'):
            self.submit(q)
        self.identity.assert_not_called(); self.assertFalse(self.posts)

    def test_changed_arguments_rejected(self):
        q = self.quote(style='stone-sculpture')
        for change in ({'prompt': 'different'}, {'model_name': 'other'}, {'style': 'urban-art'}, {'multi_view': True},
                       {'presets': ['Upscale']}, {'source_images': [{'task_id': 'other'}]}, {'operation': 'edit'}):
            with self.subTest(change=change), self.assertRaises(ToolInputError): self.submit(q, **change)
        self.assertFalse(self.posts)

    def test_price_model_and_style_config_changes_prevent_post(self):
        for mutate in (lambda: self.config['textToImage']['models'][0].update(cost=5),
                       lambda: self.config['textToImage'].update(models=[]),
                       lambda: self.config['textToImage']['styles'][0].update(label='Different')):
            q = self.quote(style='stone-sculpture'); mutate()
            with self.assertRaises(ToolError): self.submit(q)
            self.config = copy.deepcopy(CONFIG)
        self.assertFalse(self.posts)

    def test_balance_and_cap_prevent_post(self):
        q = self.quote(max_points=3); self.assertFalse(q['can_submit'])
        with self.assertRaisesRegex(ToolError, 'max_points'): self.submit(q, max_points=3)
        self.identity.return_value = ('owner', 3, 'selected')
        with self.assertRaisesRegex(ToolError, 'balance'): self.submit(q)
        self.assertFalse(self.posts)

    def test_identity_failure_before_paid_post(self):
        q = self.quote(); self.identity.side_effect = ToolError('identity changed')
        with self.assertRaisesRegex(ToolError, 'identity'): self.submit(q)
        self.assertFalse(self.posts)

    def test_no_retry_after_1003_or_timeout_across_new_instances(self):
        for failure in (ToolError('code 1003'), TimeoutError('fixture')):
            q = self.quote()
            def fail(method, path, *args, **kwargs):
                if path == nw._SUBMIT:
                    self.posts.append(kwargs['body']); raise failure
                return self.request(method, path, *args, **kwargs)
            self.native._request.side_effect = fail
            with self.assertRaises((ToolError, TimeoutError)): self.submit(q)
            # Reload object, preserving durable state, not an in-memory flag.
            other = NativeImageWeb(self.oauth, self.web, self.ctx)
            other._identity = self.identity; other._request = self.native._request
            with self.assertRaisesRegex(ToolError, 'already attempted'):
                other.submit({'quote_id': q['quote_id'], 'confirmed': True})
            self.native._request.side_effect = self.request
        self.assertEqual(len(self.posts), 2)

    def test_concurrent_submit_performs_one_post(self):
        q = self.quote(); errors = []
        def submit():
            try: self.submit(q)
            except ToolError as e: errors.append(str(e))
        threads = [threading.Thread(target=submit) for _ in range(2)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(len(self.posts), 1); self.assertEqual(len(errors), 1)

    def test_receipt_failure_after_acceptance_returns_recoverable_ids(self):
        q = self.quote(); write = self.native._write_new
        def fail(path, value):
            if path.parent.name == 'tasks': raise OSError('disk full')
            return write(path, value)
        with patch.object(self.native, '_write_new', side_effect=fail):
            with self.assertRaises(ToolError) as caught: self.submit(q)
        self.assertIn(TASK, str(caught.exception)); self.assertIn(q['quote_id'], str(caught.exception))
        with self.assertRaisesRegex(ToolError, 'already attempted'): self.submit(q)
        self.assertEqual(len(self.posts), 1)

    def test_sources_default_index_and_out_of_range_before_generation(self):
        q = self.quote(source_images=[{'task_id': 'old'}])
        self.submit(q)
        self.assertEqual(self.posts[0]['referenceImageUrls'], [URL])
        with self.assertRaisesRegex(ToolInputError, 'index'): self.quote(source_task_id='old', source_image_index=1)
        with self.assertRaises(ToolInputError): self.quote(source_images=[{'task_id': 'old'}] * 5)
        self.assertEqual(len(self.posts), 1)

    def test_edit_frontend_contract_and_style_limitation(self):
        q = self.quote(operation='edit', source_task_id='old', presets=['To Grayscale'])
        self.submit(q)
        self.assertEqual(self.posts[0], {'editTaskType': 'EDIT', 'sceneType': 'GENERIC', 'modelName': 'Nano-Banana 2',
          'baseImageUrl': URL, 'prompt': 'Robô neutral — preserve precisely', 'presets': ['To Grayscale']})
        with self.assertRaisesRegex(ToolInputError, 'not exposed'): self.quote(operation='edit', source_task_id='old', style='urban-art')

    def test_image_four_views_quota_and_changed_price(self):
        self.free = 1
        q = self.quote(operation='edit', source_task_id='old', multi_view=True)
        self.assertEqual(q['estimated_points'], 0)
        self.free = 0
        with self.assertRaisesRegex(ToolError, 'Price'): self.submit(q)
        q = self.quote(operation='edit', source_task_id='old', multi_view=True)
        self.assertEqual(q['estimated_points'], 10)
        self.submit(q); self.assertEqual(self.posts[0]['editTaskType'], 'MULTI_VIEW')

    def test_empty_style_is_absent_and_prompt_utf16_limit(self):
        q = self.quote(style=''); self.submit(q); self.assertNotIn('style', self.posts[0])
        with self.assertRaisesRegex(ToolInputError, 'limit'): self.quote(prompt='😀' * 501)

    def test_all_local_paths_preflight_before_upload(self):
        image = self.image()
        with patch.object(self.native, '_upload_local_image_url') as upload:
            with self.assertRaises(ToolInputError): self.quote(image_paths=[str(image), '../escape.png'])
        upload.assert_not_called(); self.identity.assert_not_called()

    def test_native_state_symlink_confined_even_allow_any(self):
        with tempfile.TemporaryDirectory() as other:
            try: (self.ctx.workspace / '.hi3d').symlink_to(other, target_is_directory=True)
            except (OSError, NotImplementedError): self.skipTest('Symlinks not available')
            self.ctx.allow_any_path = True
            with self.assertRaises(ToolInputError): self.native.query('unknown')
            self.assertFalse(list(Path(other).iterdir()))

    def test_query_owner_and_result_task_mismatch(self):
        q = self.quote(); self.submit(q)
        with self.assertRaisesRegex(ToolError, 'different account'): self.native.query(TASK, expected_user_id='other')
        self.result['taskId'] = 'other'
        with self.assertRaisesRegex(ToolError, 'different image task'): self.native.query(TASK)
        self.result['taskId'] = TASK; self.result['userId'] = 'other'
        with self.assertRaisesRegex(ToolError, 'different account'): self.native.query(TASK)

    def test_query_rejects_non_https_or_private_assets(self):
        q = self.quote(); self.submit(q)
        for url in ['http://example.test/a.png', 'https://127.0.0.1/a.png', 'https://secret@example.test/a.png']:
            self.result['resultImageUrls'] = [url]
            with self.subTest(url=url), self.assertRaises(ToolError): self.native.query(TASK)

    def test_windows_style_state_io_skips_posix_mode_and_dir_fsync(self):
        with patch.object(nw, '_POSIX', False), patch.object(nw.os, 'fsync') as sync:
            q = self.quote(); self.assertEqual(sync.call_count, 1)
            self.assertEqual(self.native._read(self.native._path('quotes', q['quote_id']))['owner'], 'owner')

    def test_live_identity_requires_oauth_profile_and_cookie_match(self):
        self.oauth.call_tool.return_value = {'user_id': 'c_owner', 'available_points': 100}
        self.web.ensure_web_profile.return_value = {'name': 'selected', 'userId': 'owner'}
        self.native._request.return_value = {'userId': 'c_owner'}; self.native._request.side_effect = None
        self.assertEqual(NativeImageWeb._identity(self.native), ('owner', 100, 'selected'))
        self.native._request.return_value = {'userId': 'other'}
        with self.assertRaisesRegex(ToolError, 'Live web identity'): NativeImageWeb._identity(self.native)

    def test_transport_get_post_gzip_and_no_redirect_or_auth_retry(self):
        with patch.object(nw, '_web_profile', return_value={'cookie': 'PRIVATE_COOKIE', 'token': 'PRIVATE_TOKEN'}):
            opener = Mock(); self.opener.side_effect = None; self.opener.return_value = opener
            url = nw._BASE + nw._CONFIG
            opener.open.return_value = Response(url, raw=gzip.compress(json.dumps({'code': 200, 'data': CONFIG}).encode()))
            self.assertEqual(NativeImageWeb._request(self.native, 'GET', nw._CONFIG, 'owner', 'selected'), CONFIG)
            req = opener.open.call_args.args[0]; self.assertEqual(req.method, 'GET')
            opener.open.side_effect = HTTPError(url, 302, 'PRIVATE_TOKEN', None, None)
            with self.assertRaisesRegex(ToolError, 'HTTP 302') as caught:
                NativeImageWeb._request(self.native, 'POST', nw._SUBMIT, 'owner', 'selected', body={'style': 1})
            self.assertNotIn('PRIVATE', str(caught.exception)); self.assertEqual(opener.open.call_count, 2)
            self.assertIsNone(nw._NoRedirect().redirect_request(None, None, 302, '', {}, 'https://elsewhere.test'))

    def test_upload_uses_only_official_put_and_audit_no_generation(self):
        image = self.image(); path, data = self.native._local(str(image))
        token = {'accessKeyId': 'FAKE_ACCESS', 'secretAccessKey': 'FAKE_SECRET', 'sessionKey': 'FAKE_SESSION'}
        self.native._request.side_effect = lambda method, endpoint, *args, **kwargs: token if endpoint == nw._TOKEN else {}
        opener = Mock(); self.opener.side_effect = None; self.opener.return_value = opener
        opener.open.side_effect = lambda req, **kwargs: Response(req.full_url, payload={}, status=200)
        url = self.native._upload_local_image_url(path, data, 'owner', 'selected', 'edit')
        req = opener.open.call_args.args[0]
        self.assertEqual(req.method, 'PUT'); self.assertEqual(req.data, data)
        self.assertTrue(req.full_url.startswith('https://mm-sparc3d-prod.tos-accelerate.volces.com/FE/static/img/'))
        self.assertTrue(url.startswith(nw._CDN + '/FE/static/img/'))
        self.assertIn('TOS4-HMAC-SHA256 Credential=FAKE_ACCESS/', req.get_header('Authorization'))
        self.assertEqual(self.native._request.call_args.kwargs['body']['auditPoint'], 'IMAGE_EDIT_INPUT')
        self.assertEqual([c.args[1] for c in self.native._request.call_args_list], [nw._TOKEN, nw._AUDIT])
        self.assertFalse(list(self.ctx.workspace.glob('.hi3d/**/*')))

    def test_upload_refuses_target_override_and_does_not_retry_put(self):
        path, data = self.native._local(str(self.image()))
        token = {'accessKeyId': 'FAKE_ACCESS', 'secretAccessKey': 'FAKE_SECRET', 'sessionKey': 'FAKE_SESSION', 'endpoint': 'evil.test'}
        self.native._request.side_effect = None; self.native._request.return_value = token
        with self.assertRaisesRegex(ToolError, 'approved official target'):
            self.native._upload_local_image_url(path, data, 'owner', 'selected', 'text_to_image')
        self.opener.assert_not_called()
        del token['endpoint']
        self.opener.side_effect = None
        self.opener.return_value.open.side_effect = TimeoutError('secret')
        with self.assertRaisesRegex(ToolError, 'no retry'):
            self.native._upload_local_image_url(path, data, 'owner', 'selected', 'text_to_image')
        self.opener.return_value.open.assert_called_once()


if __name__ == '__main__':
    unittest.main()
