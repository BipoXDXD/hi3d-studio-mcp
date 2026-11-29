"""Regression: OAuth-only accounts must not depend on CLI web cookies."""
import unittest
from unittest.mock import Mock
from hi3d_studio_mcp.tools_cloud import build_cloud_tools
from hi3d_studio_mcp.protocol import ToolError


class OAuthAccountRoutingTests(unittest.TestCase):
    def setUp(self):
        self.web, self.oauth, self.blender, self.ctx = [Mock() for _ in range(4)]
        self.oauth.status.return_value = {"authenticated": True}
        self.blender.status.return_value = {"ready": True, "backend": {}}
        self.tools = {t.name: t.handler for t in build_cloud_tools(
            self.web, self.oauth, self.blender, self.ctx)}

    def test_balance_uses_oauth_including_zero(self):
        for credits in (2616, 0):
            self.oauth.call_tool.return_value = {"available_points": credits}
            self.assertEqual(self.tools["balance"]({})["balance"]["credits"], credits)
        self.web.balance.assert_not_called()

    def test_missing_balance_is_an_error(self):
        self.oauth.call_tool.return_value = {"available_points": None}
        with self.assertRaises(ToolError):
            self.tools["balance"]({})

    def test_web_only_account_remains_supported(self):
        self.oauth.status.return_value = {"authenticated": False}
        self.web.balance.return_value = {"balance": {"credits": 3}}
        self.assertEqual(self.tools["balance"]({}), self.web.balance.return_value)
        self.oauth.call_tool.assert_not_called()

    def test_identity_works_without_web_profile(self):
        self.oauth.call_tool.return_value = {"nickname": "fixture", "available_points": 12}
        result = self.tools["who_am_i"]({})
        self.assertTrue(result["authenticated"])
        self.assertEqual(result["balance"]["credits"], 12)
        self.web.who_am_i.assert_not_called()
