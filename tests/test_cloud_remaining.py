"""Cover remaining cloud adapters without network, credentials, or paid calls."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from hi3d_studio_mcp.registry import build_default_registry
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolInputError

class RemainingCloudTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.oauth=Mock();self.web=Mock();self.blender=Mock()
        self.oauth.status.return_value={'authenticated':True}
        self.oauth.call_tool.return_value={'user_id':'c_fixture'}
        self.web.who_am_i.return_value={'profile':{'userId':'fixture'}}
        self.web.image_to_3d.return_value={'task_id':'web-fixture'}
        self.web.query_task.return_value={'task_id':'web-fixture','status':'success'}
        self.web.download_asset.return_value={'path':'fixture'}
        reg,_=build_default_registry(ctx=WorkspaceContext(self.tmp.name),oauth=self.oauth,web=self.web,blender=self.blender)
        self.tools={name:reg.get(name).handler for name in reg.names()}
    def test_quote_and_create_3d_contract(self):
        self.oauth.call_tool.return_value={'quote_id':'fixture'}
        self.tools['quote_generation']({'source_images':[{'task_id':'image','image_index':0}],'pbr':True,'version':'v3.0'})
        self.assertEqual(self.oauth.call_tool.call_args.args,('quote_generation',{'source_images':[{'task_id':'image','image_index':0}],'pbr':True,'version':'v3.0'}))
        with self.assertRaises(ToolInputError):self.tools['create_generation']({'quote_id':'fixture'})
        self.tools['create_generation']({'quote_id':'fixture','confirmed':True})
        self.assertEqual(self.oauth.call_tool.call_args.args,('create_generation',{'quote_id':'fixture','confirmed':True}))
    def test_image_generation_edit_and_quote_contracts(self):
        self.oauth.call_tool.return_value={'task_id':'fixture'}
        self.tools['quote_image_generation']({'prompt':'fixture','multi_view':True})
        self.assertEqual(self.oauth.call_tool.call_args.args,('quote_image_generation',{'prompt':'fixture','multi_view':True}))
        self.tools['generate_image']({'prompt':'fixture','multi_view':True})
        self.assertEqual(self.oauth.call_tool.call_args.args[0],'create_image_generation')
        self.assertTrue(self.oauth.call_tool.call_args.args[1]['multi_view'])
        self.tools['edit_image']({'prompt':'fixture','source_images':[{'task_id':'existing','image_index':0}]})
        self.assertEqual(self.oauth.call_tool.call_args.args[1]['operation'],'edit')
        self.assertEqual(self.oauth.call_tool.call_args.args[1]['source_images'][0]['task_id'],'existing')
    def test_text_to_3d_requires_confirmation_before_any_network(self):
        with self.assertRaises(ToolInputError):self.tools['text_to_3d']({'prompt':'fixture'})
        self.oauth.call_tool.assert_not_called()
    def test_text_to_3d_reuses_actual_concept_views(self):
        self.oauth.call_tool.side_effect=[{'task_id':'concept','status':'success','assets':[{'format':'PNG'}]}, {'quote_id':'quote'}, {'task_id':'model'}]
        self.tools['text_to_3d']({'prompt':'fixture','confirmed':True,'multi_view':True})
        calls=self.oauth.call_tool.call_args_list
        self.assertEqual([c.args[0] for c in calls],['create_image_generation','quote_generation','create_generation'])
        self.assertEqual(calls[1].args[1]['source_task_id'],'concept')
        self.assertNotIn('source_images',calls[1].args[1])
    def test_legacy_web_adapters_do_not_substitute_oauth_or_open_api(self):
        p=Path(self.tmp.name)/'fixture.png';p.write_bytes(b'fixture')
        self.tools['image_to_3d']({'image':str(p),'poll':False})
        self.assertEqual(self.web.image_to_3d.call_args.kwargs['image'],str(p.resolve()))
        self.tools['query_task']({'task_id':'existing','poll':False})
        self.assertEqual(self.web.query_task.call_args.args[0],'existing')
        self.tools['download_asset']({'task_id':'existing'})
        self.assertEqual(self.web.download_asset.call_args.kwargs['task_id'],'existing')
        self.assertEqual([c.args[0] for c in self.oauth.call_tool.call_args_list],['get_account_context']*3)

    def test_legacy_calls_reject_old_web_account_without_submitting(self):
        from hi3d_studio_mcp.protocol import ToolError
        self.web.who_am_i.return_value={'profile':{'userId':'old-account'}}
        for name,args in [('image_to_3d',{'image':'unused.png'}),('query_task',{'task_id':'old-task'}),('download_asset',{'task_id':'old-task'})]:
            with self.assertRaises(ToolError):self.tools[name](args)
        self.web.image_to_3d.assert_not_called()
        self.web.query_task.assert_not_called()
        self.web.download_asset.assert_not_called()

    def test_legacy_calls_require_oauth_and_verified_user_ids(self):
        from hi3d_studio_mcp.protocol import ToolError
        self.oauth.status.return_value={'authenticated':False}
        with self.assertRaises(ToolError):self.tools['image_to_3d']({'image':'unused.png'})
        self.oauth.call_tool.assert_not_called()
        self.oauth.status.return_value={'authenticated':True}
        self.oauth.call_tool.return_value={}
        with self.assertRaises(ToolError):self.tools['image_to_3d']({'image':'unused.png'})
        self.web.image_to_3d.assert_not_called()
