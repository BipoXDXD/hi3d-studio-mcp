"""Offline regressions for paid-call safety and recoverable pipeline failures."""
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolError
from hi3d_studio_mcp.tools_cloud import build_cloud_tools


class CloudReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.network = patch("socket.socket.connect", side_effect=AssertionError("Network forbidden"))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.oauth, self.web, self.blender = Mock(), Mock(), Mock()
        self.handler = next(t.handler for t in build_cloud_tools(
            self.web, self.oauth, self.blender, WorkspaceContext(self.tmp.name)
        ) if t.name == "text_to_3d")

    def assert_pipeline_error(self, responses, *, stage, image_id=True, model_id=False, **args):
        self.oauth.call_tool.side_effect = responses
        with self.assertRaises(ToolError) as caught:
            self.handler({"prompt": "fixture", "confirmed": True, "multi_view": False, **args})
        message = str(caught.exception)
        self.assertIn(f"stage={stage}", message)
        self.assertIn("Do not resubmit", message)
        self.assertIn("oauth_get_task/get_task_outputs", message)
        if image_id:
            self.assertIn("image_task_id='image-123'", message)
        if model_id:
            self.assertIn("generation_task_id='model-456'", message)
            self.assertIn("quote_id='quote-789'", message)
        names = [c.args[0] for c in self.oauth.call_tool.call_args_list]
        self.assertEqual(names.count("create_image_generation"), 1)
        self.assertLessEqual(names.count("create_generation"), 1)
        self.assertIsNotNone(caught.exception.__cause__)
        return message

    def test_paid_expired_session_is_invalidated_without_replay(self):
        for status in (400, 404):
            for name in ("create_generation", "create_image_generation", "create_texture"):
                with self.subTest(status=status, name=name):
                    bridge = Hi3DOAuthBridge(store=Mock())
                    bridge._session_id = "expired"
                    with patch.object(bridge, "_get_access_token", return_value="fixture"), patch(
                        "hi3d_studio_mcp.oauth_bridge._http_json", return_value=(status, {}, b"expired")
                    ) as http, patch("hi3d_studio_mcp.oauth_bridge.time.sleep") as sleep:
                        with self.assertRaises(ToolError):
                            bridge.call_tool(name, {})
                        self.assertEqual(http.call_count, 1)
                        self.assertIsNone(bridge._session_id)
                        sleep.assert_not_called()

                    def fresh_http(url, **kwargs):
                        method = kwargs["body_json"]["method"]
                        if method == "initialize":
                            return 200, {"mcp-session-id": "fresh"}, b'{"result":{}}'
                        if method == "notifications/initialized":
                            return 202, {}, b""
                        self.assertEqual(kwargs["headers"]["Mcp-Session-Id"], "fresh")
                        return 200, {}, json.dumps({"result": {"structuredContent": {"ok": True}}}).encode()

                    with patch.object(bridge, "_get_access_token", return_value="fixture"), patch(
                        "hi3d_studio_mcp.oauth_bridge._http_json", side_effect=fresh_http
                    ) as http:
                        self.assertTrue(bridge.call_tool("get_balance", {})["ok"])
                        self.assertEqual([c.kwargs["body_json"]["method"] for c in http.call_args_list],
                                         ["initialize", "notifications/initialized", "tools/call"])

    def test_ambiguous_initial_submission_does_not_retry(self):
        self.assert_pipeline_error([ToolError("HTTP 503")], stage="submit_2d", image_id=False)

    def test_2d_timeout_preserves_image_id(self):
        with patch("hi3d_studio_mcp.tools_cloud.time.monotonic", side_effect=[0, 301]):
            message = self.assert_pipeline_error([
                {"task": {"task_id": "image-123", "status": "pending"}},
                {"status": "running"},
            ], stage="poll_2d")
        self.assertIn("Timed out", message)

    def test_quote_failure_preserves_paid_concept(self):
        message = self.assert_pipeline_error([
            {"task_id": "image-123", "status": "success"}, ToolError("HTTP 503")
        ], stage="quote_3d")
        self.assertIn("HTTP 503", message)

    def test_3d_submission_failure_preserves_quote_and_image(self):
        message = self.assert_pipeline_error([
            {"task_id": "image-123", "status": "success"},
            {"quote_id": "quote-789"}, ToolError("HTTP 504"),
        ], stage="submit_3d")
        self.assertIn("quote_id='quote-789'", message)
        self.assertIn("list_tasks", message)

    def test_missing_3d_task_id_is_not_success(self):
        self.assert_pipeline_error([
            {"task_id": "image-123", "status": "success"}, {"quote_id": "quote-789"}, {}
        ], stage="submit_3d")

    def test_3d_timeout_preserves_both_ids(self):
        with patch("hi3d_studio_mcp.tools_cloud.time.monotonic", side_effect=[0, 1201]):
            message = self.assert_pipeline_error([
                {"task_id": "image-123", "status": "success"}, {"quote_id": "quote-789"},
                {"task": {"task_id": "model-456"}}, {"status": "running"},
            ], stage="poll_3d", model_id=True, poll=True)
        self.assertIn("Timed out", message)

    def test_download_failure_preserves_both_ids(self):
        with patch("hi3d_studio_mcp.tools_cloud.TaskRecovery.account_id", return_value="fixture"), patch(
            "hi3d_studio_mcp.tools_cloud.TaskRecovery.query", return_value={
            "model_url": "https://example.com/model.glb"
        }), patch("hi3d_studio_mcp.tools_cloud.download_https_file", side_effect=OSError("disk full")):
            message = self.assert_pipeline_error([
                {"task_id": "image-123", "status": "success"}, {"quote_id": "quote-789"},
                {"task_id": "model-456"}, {"status": "success"},
            ], stage="download_or_load_3d", model_id=True, download=True)
        self.assertIn("disk full", message)

    def test_blender_load_failure_preserves_both_ids(self):
        self.blender.call.side_effect = ToolError("Blender unavailable")
        with patch("hi3d_studio_mcp.tools_cloud.TaskRecovery.account_id", return_value="fixture"), patch(
            "hi3d_studio_mcp.tools_cloud.TaskRecovery.query", return_value={
            "model_url": "https://example.com/model.glb"
        }), patch("hi3d_studio_mcp.tools_cloud.download_https_file"), patch(
            "hi3d_studio_mcp.tools_cloud.TaskRecovery.remember_model"
        ):
            message = self.assert_pipeline_error([
                {"task_id": "image-123", "status": "success"}, {"quote_id": "quote-789"},
                {"task_id": "model-456"}, {"status": "success"},
            ], stage="download_or_load_3d", model_id=True, auto_load=True)
        self.assertIn("Blender unavailable", message)

    def test_success_keeps_both_ids_and_submits_once(self):
        self.oauth.call_tool.side_effect = [
            {"task_id": "image-123", "status": "success"}, {"quote_id": "quote-789"},
            {"task_id": "model-456"},
        ]
        result = self.handler({"prompt": "fixture", "confirmed": True, "multi_view": False})
        self.assertEqual(result["image_task_id"], "image-123")
        self.assertEqual(result["generation_task_id"], "model-456")
        self.assertEqual([c.args[0] for c in self.oauth.call_tool.call_args_list],
                         ["create_image_generation", "quote_generation", "create_generation"])
