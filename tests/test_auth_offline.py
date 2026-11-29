"""Authentication lifecycle exercised with fake bridges only."""
import unittest
from unittest.mock import Mock
from hi3d_studio_mcp.tools_cloud import build_cloud_tools

class AuthOfflineTests(unittest.TestCase):
    def test_lifecycle_is_delegated_without_real_accounts(self):
        web,oauth,blender,ctx=[Mock() for _ in range(4)]
        tools={t.name:t.handler for t in build_cloud_tools(web,oauth,blender,ctx)}
        web.login_web.return_value={'mock':True};oauth.login.return_value={'mock':True};oauth.logout.return_value={'mock':True}
        self.assertEqual(tools['auth_login_web']({'profile':'fixture','timeout_s':1}),{'mock':True})
        web.login_web.assert_called_once_with(profile_name='fixture',timeout_s=1)
        self.assertEqual(tools['oauth_login']({'open_browser':False,'timeout_s':1}),{'mock':True})
        oauth.login.assert_called_once_with(open_browser=False,timeout_s=1)
        self.assertEqual(tools['oauth_logout']({}),{'mock':True})
        oauth.logout.assert_called_once_with()
        oauth.call_tool.assert_not_called()
