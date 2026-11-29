"""3D quote caps: offline handler tests; no submission escapes the test doubles."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolError, ToolInputError
from hi3d_studio_mcp.tools_cloud import build_cloud_tools


class GenerationBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        network = patch("socket.socket.connect", side_effect=AssertionError("Network forbidden"))
        network.start()
        self.addCleanup(network.stop)
        self.oauth, self.native = Mock(), Mock()
        with patch("hi3d_studio_mcp.tools_cloud.NativeImageWeb", return_value=self.native):
            self.tool = next(t for t in build_cloud_tools(Mock(), self.oauth, Mock(), WorkspaceContext(self.tmp.name))
                             if t.name == "text_to_3d")
        self.args = {"prompt": "fixture", "confirmed": True, "multi_view": False,
                     "generation_max_points": 5, "model_type": "fast", "generation_type": "model_only", "pbr": False}

    def quote_response(self, quote):
        self.oauth.call_tool.side_effect = [
            {"task_id": "existing-concept", "status": "success"}, quote, {"task_id": "model"}]

    def test_cap_schema_is_discoverable(self):
        self.assertEqual(self.tool.input_schema["properties"]["generation_max_points"]["exclusiveMinimum"], 0)

    def test_invalid_cap_rejected_before_paid_2d(self):
        for value in (0, -1, True, "5", float("inf"), float("nan")):
            with self.subTest(value=value), self.assertRaises(ToolInputError):
                self.tool.handler({**self.args, "generation_max_points": value})
        self.oauth.call_tool.assert_not_called()
        self.native.submit.assert_not_called()

    def test_excessive_or_unverifiable_quote_never_submits_3d(self):
        for value in (6, None, True, "5", -1, float("inf"), float("nan")):
            with self.subTest(value=value):
                self.oauth.reset_mock()
                self.quote_response({"quote_id": "quote", "estimated_points": value})
                with self.assertRaises(ToolError) as caught:
                    self.tool.handler(self.args)
                self.assertIn("stage=quote_3d", str(caught.exception))
                self.assertIn("existing-concept", str(caught.exception))
                self.assertIn("quote_id='quote'", str(caught.exception))
                self.assertEqual([c.args[0] for c in self.oauth.call_tool.call_args_list],
                                 ["create_image_generation", "quote_generation"])

    def test_boundary_cost_submits_exact_quoted_id_once(self):
        self.quote_response({"quote_id": "quote", "estimated_points": 5, "can_submit": True})
        result = self.tool.handler(self.args)
        self.assertEqual(result["generation_task_id"], "model")
        self.assertEqual(self.oauth.call_tool.call_args.args,
                         ("create_generation", {"quote_id": "quote", "confirmed": True}))
        self.assertEqual(self.oauth.call_tool.call_count, 3)

    def test_non_submittable_quote_is_rejected(self):
        for value in (False, None, 1, "true"):
            with self.subTest(value=value):
                self.oauth.reset_mock()
                self.quote_response({"quote_id": "quote", "estimated_points": 5, "can_submit": value})
                with self.assertRaisesRegex(ToolError, "can_submit=true"):
                    self.tool.handler(self.args)
                self.assertEqual(self.oauth.call_tool.call_count, 2)

    def test_missing_can_submit_is_rejected(self):
        self.quote_response({"quote_id": "quote", "estimated_points": 5})
        with self.assertRaisesRegex(ToolError, "can_submit=true"):
            self.tool.handler(self.args)
        self.assertEqual(self.oauth.call_tool.call_count, 2)

    def test_web_native_keeps_2d_cap_and_stops_overpriced_3d(self):
        self.native.quote.return_value = {"quote_id": "image-quote"}
        self.native.submit.return_value = {"task_id": "native-concept", "status": "success",
                                           "assets": [{"format": "PNG", "url": "https://example.invalid/fixture.png"}]}
        self.oauth.upload_local_image.return_value = "fixture-token"
        self.oauth.call_tool.return_value = {"quote_id": "quote", "estimated_points": 6}
        with patch("hi3d_studio_mcp.tools_cloud.download_https_file",
                   side_effect=lambda url, path: Path(path).write_bytes(b"fixture")), self.assertRaisesRegex(ToolError, "exceeds generation_max_points"):
            self.tool.handler({**self.args, "image_transport": "web_native", "image_max_points": 10})
        self.native.submit.assert_called_once()
        self.assertEqual(self.native.submit.call_args.args[0]["max_points"], 10)
        self.assertEqual(self.oauth.call_tool.call_count, 1)
        self.assertNotIn("create_generation", [c.args[0] for c in self.oauth.call_tool.call_args_list])
