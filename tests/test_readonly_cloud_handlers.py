"""Read-only adapter contracts; live service probes are recorded separately."""
import tempfile
import unittest
from unittest.mock import Mock
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.tools_cloud import build_cloud_tools

class ReadOnlyHandlers(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.oauth=Mock()
        self.tools={t.name:t for t in build_cloud_tools(Mock(),self.oauth,Mock(),WorkspaceContext(self.tmp.name))}
    def test_oauth_status(self):
        self.oauth.status.return_value={'authenticated':True}
        self.assertTrue(self.tools['oauth_status'].handler({})['authenticated'])
        self.oauth.call_tool.assert_not_called()
    def test_capabilities(self):
        self.oauth.call_tool.return_value={'versions':{'v3.0':['flash']}}
        self.assertIn('versions',self.tools['get_capabilities'].handler({}))
        self.assertEqual(self.oauth.call_tool.call_args.args[0],'get_capabilities')
    def test_list_tasks(self):
        self.oauth.call_tool.return_value={'tasks':[]}
        self.assertEqual(self.tools['list_tasks'].handler({'limit':5})['tasks'],[])
        self.assertEqual(self.oauth.call_tool.call_args.args[0],'list_tasks')
