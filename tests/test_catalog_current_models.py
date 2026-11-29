"""Offline regression checks for model choices reported by OAuth capabilities."""
import tempfile
import unittest
from unittest.mock import Mock

from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.registry import build_default_registry


class CurrentCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.oauth, self.web, self.blender = Mock(), Mock(), Mock()
        self.registry, _ = build_default_registry(
            ctx=WorkspaceContext(self.tmp.name), oauth=self.oauth,
            web=self.web, blender=self.blender,
        )

    def test_current_image_models_are_exposed_and_forwarded(self):
        for name in ('quote_image_generation', 'generate_image', 'edit_image'):
            tool = self.registry.get(name)
            choices = tool.input_schema['properties']['model_name']['enum']
            self.assertNotIn('Seedream v4.5', choices)
            for model in ('Seedream v5.5', 'GPT Image 2.5'):
                with self.subTest(tool=name, model=model):
                    self.assertIn(model, choices)
                    self.oauth.call_tool.reset_mock()
                    self.oauth.call_tool.return_value = {'task_id': 'fixture'}
                    tool.handler({'prompt': 'fixture', 'model_name': model})
                    self.assertEqual(self.oauth.call_tool.call_args.args[1]['model_name'], model)

    def test_current_multiview_model_is_exposed(self):
        tool = self.registry.get('text_to_3d')
        self.assertIn('GPT Image 2.5', tool.input_schema['properties']['image_model']['enum'])

    def test_auth_adapters_with_mock_bridges_only(self):
        self.web.login_web.return_value = {'mock_login': True}
        self.oauth.login.return_value = {'mock_login': True}
        self.oauth.logout.return_value = {'mock_logout': True}
        self.registry.get('auth_login_web').handler({'profile': 'fixture', 'timeout_s': 5})
        self.web.login_web.assert_called_once_with(profile_name='fixture', timeout_s=5)
        self.registry.get('oauth_login').handler({'open_browser': False, 'timeout_s': 5})
        self.oauth.login.assert_called_once_with(open_browser=False, timeout_s=5)
        self.registry.get('oauth_logout').handler({})
        self.oauth.logout.assert_called_once_with()
        self.oauth.call_tool.assert_not_called()
