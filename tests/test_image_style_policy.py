"""Offline reproductions of the quote/native-style submission mismatch."""
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from hi3d_studio_mcp.oauth_bridge import OAuthToolError
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolInputError
from hi3d_studio_mcp.tools_cloud import build_cloud_tools

STYLES = ('stone-sculpture','sci-fi-armor','steampunk','filigree-ivory','urban-art')

class ImageStylePolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.oauth=Mock()
        self.tools={t.name:t for t in build_cloud_tools(Mock(),self.oauth,Mock(),WorkspaceContext(self.tmp.name))}
        self.oauth.call_tool.return_value={'task_id':'fixture','status':'success'}
    def test_recorded_1003_is_prevented_before_native_submission(self):
        error=OAuthToolError('create_image_generation',{'code':'GATEWAY_REJECTED','message':'upstream result http=200, code=1003','retryable':False},'historical fixture')
        self.oauth.call_tool.side_effect=error
        for name in ('generate_image','edit_image','text_to_3d'):
            for style in STYLES:
                with self.subTest(tool=name,style=style):
                    with self.assertRaisesRegex(ToolInputError,'NATIVE_IMAGE_STYLE_UNVERIFIED'):
                        self.tools[name].handler({'prompt':'fixture','style':style,'confirmed':True,'image_paths':['missing.png']})
        self.oauth.call_tool.assert_not_called()
        self.oauth.upload_local_image.assert_not_called()
    def test_quote_is_not_presented_as_native_submission_approval(self):
        self.oauth.call_tool.return_value={'can_submit':True,'estimated_points':4,'quote_id':'fixture'}
        result=self.tools['quote_image_generation'].handler({'prompt':'fixture','style':'stone-sculpture'})
        self.assertFalse(result['can_submit'])
        self.assertTrue(result['upstream_can_submit'])
        self.assertEqual(result['estimated_points'],4)
        self.assertEqual(result['submission_blocked_by'],'studio_native_style_guard')
        self.assertEqual(self.oauth.call_tool.call_args.args[1]['style'],'stone-sculpture')
    def test_prompt_mode_is_explicit_consistent_and_not_native_equivalence(self):
        for style in STYLES:
            with self.subTest(style=style):
                args={'prompt':'A blue robot.','style':style,'style_mode':'prompt','model_name':'Nano-Banana 2','multi_view':False,'aspect_ratio':'1:1','operation':'text_to_image'}
                before=copy.deepcopy(args)
                quote=self.tools['quote_image_generation'].handler(args)
                quote_payload=self.oauth.call_tool.call_args.args[1]
                generated=self.tools['generate_image'].handler(args)
                payload=self.oauth.call_tool.call_args.args[1]
                self.assertEqual(quote_payload,payload)
                self.assertNotIn('style',payload)
                self.assertNotIn('style_mode',payload)
                self.assertTrue(payload['prompt'].startswith('A blue robot.'))
                self.assertIn('Visual style:',payload['prompt'])
                self.assertFalse(generated['style_handling']['equivalent_to_native_preset'])
                self.assertEqual(quote['style_handling'],generated['style_handling'])
                self.assertEqual(args,before)
    def test_edit_keeps_reference_and_operation_in_prompt_mode(self):
        self.tools['edit_image'].handler({'prompt':'fixture','style':'urban-art','style_mode':'prompt','source_task_id':'existing','source_image_index':2})
        payload=self.oauth.call_tool.call_args.args[1]
        self.assertEqual(payload['operation'],'edit')
        self.assertEqual(payload['source_task_id'],'existing')
        self.assertEqual(payload['source_image_index'],2)
        self.assertNotIn('style',payload)
    def test_text_pipeline_applies_prompt_mode_before_first_paid_call(self):
        self.oauth.call_tool.side_effect=[{'task_id':'image','status':'success','assets':[{'format':'PNG'}]},{'quote_id':'quote'},{'task_id':'model'}]
        result=self.tools['text_to_3d'].handler({'prompt':'fixture','confirmed':True,'style':'steampunk','style_mode':'prompt','multi_view':False})
        calls=self.oauth.call_tool.call_args_list
        self.assertEqual([c.args[0] for c in calls],['create_image_generation','quote_generation','create_generation'])
        self.assertNotIn('style',calls[0].args[1])
        self.assertIn('Visual style:',calls[0].args[1]['prompt'])
        self.assertEqual(result['style_handling']['mode'],'prompt')
    def test_invalid_style_policy_is_rejected_without_upload_or_network(self):
        for args in ({'style':1},{'style':'1'},{'style':'other'},{'style':'steampunk','style_mode':'guess'},{'style_mode':'prompt'},{'prompt':'x'*1000,'style':'urban-art','style_mode':'prompt'}):
            with self.subTest(args=list(args)):
                with self.assertRaises(ToolInputError):
                    self.tools['quote_image_generation'].handler({'prompt':'fixture',**args,'image_paths':['missing.png']})
        self.oauth.call_tool.assert_not_called()
        self.oauth.upload_local_image.assert_not_called()
    def test_no_style_retains_original_payload_and_result(self):
        expected={'task_id':'fixture','status':'success'}
        self.oauth.call_tool.return_value=expected
        result=self.tools['generate_image'].handler({'prompt':'fixture'})
        self.assertNotIn('style_handling',result)
        self.assertEqual(self.oauth.call_tool.call_args.args[1],{'prompt':'fixture','operation':'text_to_image','model_name':'Nano-Banana 2','aspect_ratio':'1:1','multi_view':False})
    def test_all_image_entrypoints_advertise_explicit_policy(self):
        for name in ('quote_image_generation','generate_image','edit_image','text_to_3d'):
            props=self.tools[name].input_schema['properties']
            self.assertEqual(props['style_mode']['enum'],['native','prompt'])
            self.assertEqual(props['style_mode']['default'],'native')
            self.assertIn('style',props)
    def test_prompt_mode_does_not_retry_or_fallback_on_provider_error(self):
        error=OAuthToolError('create_image_generation',{'code':'GATEWAY_REJECTED','message':'http=200, code=1003','retryable':False},'fixture')
        self.oauth.call_tool.side_effect=error
        with self.assertRaises(OAuthToolError):
            self.tools['generate_image'].handler({'prompt':'fixture','style':'urban-art','style_mode':'prompt'})
        self.assertEqual(self.oauth.call_tool.call_count,1)
