"""Native selectors stay native. All creation calls below use offline transports."""

import json
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge, OAuthToolError
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.tools_cloud import build_cloud_tools

STYLES = ("stone-sculpture", "sci-fi-armor", "steampunk", "filigree-ivory", "urban-art")


class NativeImageStyleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ctx = WorkspaceContext(self.tmp.name)
        self.oauth = Mock()
        self.oauth.call_tool.return_value = {"task_id": "fixture", "status": "success"}
        self.tools = self.make_tools(self.oauth)
        self.network = patch("socket.socket.connect", side_effect=AssertionError("Offline test attempted network"))
        self.network.start()
        self.addCleanup(self.network.stop)

    def make_tools(self, oauth):
        return {tool.name: tool for tool in build_cloud_tools(Mock(), oauth, Mock(), self.ctx)}

    def test_generate_preserves_each_native_selector_and_original_prompt(self):
        for style in STYLES:
            with self.subTest(style=style):
                self.oauth.call_tool.reset_mock()
                args = {"prompt": "Uma coruja lunar.", "style": style}
                result = self.tools["generate_image"].handler(args)
                self.oauth.call_tool.assert_called_once()
                payload = self.oauth.call_tool.call_args.args[1]
                self.assertEqual(payload["style"], style)
                self.assertEqual(payload["prompt"], args["prompt"])
                self.assertNotIn("style_mode", payload)
                self.assertNotIn("style_handling", result)

    def test_quote_does_not_override_provider_approval(self):
        response = {"can_submit": True, "estimated_points": 4, "quote_id": "fixture"}
        self.oauth.call_tool.return_value = response
        for style in STYLES:
            args = {"prompt": "fixture", "style": style}
            self.assertEqual(self.tools["quote_image_generation"].handler(args), response)
            self.assertEqual(self.oauth.call_tool.call_args.args, ("quote_image_generation", args))

    def test_edit_preserves_native_style_and_existing_image_reference(self):
        args = {"prompt": "fixture", "style": "urban-art", "source_task_id": "existing", "source_image_index": 2}
        self.tools["edit_image"].handler(args)
        payload = self.oauth.call_tool.call_args.args[1]
        self.assertEqual(payload["operation"], "edit")
        for key, value in args.items():
            self.assertEqual(payload[key], value)

    def test_text_pipeline_preserves_native_style_on_first_submission(self):
        self.oauth.call_tool.side_effect = [
            {"task_id": "image", "status": "success", "assets": [{"format": "PNG"}]},
            {"quote_id": "quote"}, {"task_id": "model"},
        ]
        self.tools["text_to_3d"].handler({"prompt": "fixture", "style": "steampunk", "confirmed": True, "multi_view": False})
        calls = self.oauth.call_tool.call_args_list
        self.assertEqual([c.args[0] for c in calls], ["create_image_generation", "quote_generation", "create_generation"])
        self.assertEqual(calls[0].args[1]["prompt"], "fixture")
        self.assertEqual(calls[0].args[1]["style"], "steampunk")

    def test_serialized_http_body_preserves_style_unicode_and_protocol(self):
        bridge = Hi3DOAuthBridge(store=Mock())
        bridge._session_id = "offline-session"
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.headers = {"content-type": "application/json"}
        response.read.return_value = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
            "content": [{"type": "text", "text": '{"task_id":"fixture","status":"success"}'}], "isError": False,
        }}).encode()
        opener = Mock()
        opener.open.return_value = response
        with patch.object(bridge, "_get_access_token", return_value="offline-token"), \
             patch("hi3d_studio_mcp.oauth_bridge.validate_https_url", side_effect=lambda u: u), \
             patch("hi3d_studio_mcp.oauth_bridge.urllib.request.build_opener", return_value=opener):
            for style in STYLES:
                self.make_tools(bridge)["generate_image"].handler({"prompt": "Coruja ç 石 🦉", "style": style})
                request = opener.open.call_args.args[0]
                wire = json.loads(request.data.decode("utf-8"))
                self.assertEqual(request.full_url, "https://agent.hi3d.ai/mcp")
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.get_header("Content-type"), "application/json")
                self.assertEqual(request.get_header("Mcp-protocol-version"), "2025-03-26")
                self.assertEqual(wire["method"], "tools/call")
                self.assertEqual(wire["params"]["name"], "create_image_generation")
                self.assertEqual(wire["params"]["arguments"]["style"], style)
                self.assertEqual(wire["params"]["arguments"]["prompt"], "Coruja ç 石 🦉")
        self.assertEqual(opener.open.call_count, len(STYLES))

    def test_provider_rejection_is_preserved_without_retry_or_prompt_fallback(self):
        error = OAuthToolError("create_image_generation", {"code": "GATEWAY_REJECTED", "retryable": False}, "upstream http=200, code=1003")
        self.oauth.call_tool.side_effect = error
        with self.assertRaises(OAuthToolError) as caught:
            self.tools["generate_image"].handler({"prompt": "fixture", "style": "urban-art"})
        self.assertIs(caught.exception, error)
        self.oauth.call_tool.assert_called_once()
        self.assertEqual(self.oauth.call_tool.call_args.args[1]["style"], "urban-art")

    def test_four_entrypoints_expose_native_style_without_prompt_mode(self):
        for name in ("quote_image_generation", "generate_image", "edit_image", "text_to_3d"):
            props = self.tools[name].input_schema["properties"]
            self.assertEqual(props["style"]["enum"], ["", *STYLES])
            self.assertNotIn("style_mode", props)

    def test_no_style_behavior_is_unchanged(self):
        self.tools["generate_image"].handler({"prompt": "fixture"})
        self.assertEqual(self.oauth.call_tool.call_args.args[1], {
            "prompt": "fixture", "operation": "text_to_image", "model_name": "Nano-Banana 2", "aspect_ratio": "1:1", "multi_view": False,
        })

    def test_edit_presets_remain_distinct_from_native_style(self):
        args = {"prompt": "fixture", "style": "filigree-ivory", "presets": ["Upscale"], "file_tokens": ["offline-reference"]}
        self.tools["generate_image"].handler(args)
        payload = self.oauth.call_tool.call_args.args[1]
        for key, value in args.items():
            self.assertEqual(payload[key], value)


if __name__ == "__main__":
    unittest.main()
