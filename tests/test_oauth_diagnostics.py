"""Offline tests of the complete OAuth error -> MCP response boundary."""

import json
import unittest
from unittest.mock import Mock, patch

from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge, OAuthToolError
from hi3d_studio_mcp.protocol import McpServer, ToolDefinition, ToolRegistry


class OAuthDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        # No real socket, token storage, initialization, refresh or sleeping.
        for target in ("socket.socket", "socket.create_connection"):
            guard = patch(target, side_effect=AssertionError("Network forbidden"))
            guard.start()
            self.addCleanup(guard.stop)
        self.bridge = Hi3DOAuthBridge(store=Mock())
        self.bridge._session_id = "PRIVATE_SESSION"
        for target, value in (("_get_access_token", "PRIVATE_ACCESS_TOKEN"),
                              ("_ensure_session", None)):
            guard = patch.object(self.bridge, target, return_value=value)
            guard.start()
            self.addCleanup(guard.stop)
        for target in ("_refresh", "_notify"):
            guard = patch.object(self.bridge, target, side_effect=AssertionError(target))
            guard.start()
            self.addCleanup(guard.stop)
        registry = ToolRegistry()
        registry.register(ToolDefinition(
            "diagnostic_fixture", "offline fixture", {"type": "object"},
            lambda args: self.bridge.call_tool("quote_image_generation", args),
        ))
        self.server = McpServer(registry)

    def invoke(self, envelope, *, status=200, headers=None, raw=None):
        response_headers = {"content-type": "application/json", **(headers or {})}
        with patch("hi3d_studio_mcp.oauth_bridge._http_json", return_value=(
            status, response_headers,
            raw if raw is not None else json.dumps(envelope).encode(),
        )) as http:
            wire = self.server.handle_line(json.dumps({
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": "diagnostic_fixture", "arguments": {
                    "style": "urban-art", "operation": "text_to_image",
                }},
            }))
        http.assert_called_once()
        self.assertEqual(http.call_args.kwargs["body_json"]["params"], {
            "name": "quote_image_generation", "arguments": {
                "style": "urban-art", "operation": "text_to_image",
            },
        })
        return json.loads(wire)

    def diagnostics(self, response):
        self.assertTrue(response["result"]["isError"])
        text = response["result"]["content"][0]["text"]
        return json.loads(text.split("\nDiagnostics: ", 1)[1])

    def test_rpc_data_and_http_ids_reach_mcp_error(self):
        response = self.invoke({"error": {"code": -32603, "message": "private",
            "data": {"trace_id": "fixture-inner-trace", "upstream_code": 1003}}},
            headers={"x-request-id": "fixture-http-trace"})
        self.assertEqual(self.diagnostics(response), {
            "http_status": 200, "headers": {"x-request-id": "fixture-http-trace"},
            "rpc": {"code": -32603, "data": {
                "trace_id": "fixture-inner-trace", "upstream_code": 1003}},
        })

    def test_tool_error_structured_and_text_forms_reach_mcp(self):
        details = {"code": "GATEWAY_REJECTED", "request_id": "request-123",
                   "upstream": {"code": 1003}, "message": "PRIVATE_BODY"}
        for result in (
            {"isError": True, "structuredContent": details, "content": []},
            {"isError": True, "content": [{"type": "text", "text": json.dumps(details)}]},
        ):
            with self.subTest(result=result):
                response = self.invoke({"result": result}, headers={"x-trace-id": "trace-123"})
                self.assertEqual(self.diagnostics(response), {
                    "http_status": 200, "headers": {"x-trace-id": "trace-123"},
                    "tool": {"code": "GATEWAY_REJECTED", "request_id": "request-123",
                             "upstream": {"code": 1003}},
                })
                self.assertNotIn("PRIVATE_BODY", json.dumps(self.diagnostics(response)))
                original = " ".join(c["text"] for c in result["content"]).strip()
                self.assertEqual(response["result"]["content"][0]["text"].split("\nDiagnostics: ", 1)[0],
                                 "Hi3D OAuth tool 'quote_image_generation' failed: " + original)

    def test_new_secrets_and_arbitrary_fields_never_reach_mcp(self):
        private = {key: "PRIVATE_" + key for key in (
            "access_token", "refresh_token", "authorization", "cookie", "session_id",
            "url", "body", "message", "details", "_meta",
        )}
        response = self.invoke({"error": {"code": -32603, **private, "message": "Original reason",
            "data": {**private, "trace_id": "trace-safe"}}}, headers={
                "x-request-id": "request-safe", "set-cookie": "PRIVATE_COOKIE",
                "mcp-session-id": "PRIVATE_SESSION", "authorization": "Bearer PRIVATE_TOKEN",
                "location": "https://private.invalid/?token=PRIVATE_TOKEN",
            })
        self.assertNotIn("PRIVATE", json.dumps(response))
        self.assertEqual(self.diagnostics(response)["rpc"]["data"], {"trace_id": "trace-safe"})

    def test_rejects_url_jwt_cookie_bearer_unicode_and_oversized_ids(self):
        for value in ("https://example.invalid/token", "Bearer secret", "cookie=secret",
                      "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature", "trace-\u00e9",
                      "x\nsecret", "x" * 129, "", [], {}, True, 42):
            with self.subTest(value=value):
                response = self.invoke({"error": {"data": {"trace_id": value}}},
                                       headers={"x-request-id": value})
                self.assertEqual(self.diagnostics(response), {"http_status": 200})

    def test_numeric_bounds_and_no_string_codes_except_known_enum(self):
        for value in (True, False, 2**40, -(2**40), 1.5, "PRIVATE_SECRET", {}, []):
            with self.subTest(value=value):
                response = self.invoke({"error": {"code": value, "data": {
                    "upstream_code": value, "http_status": value}}})
                self.assertEqual(self.diagnostics(response), {"http_status": 200})

    def test_nested_diagnostics_are_depth_and_size_bounded(self):
        nested = {"trace_id": "too-deep"}
        for _ in range(50):
            nested = {"data": nested, "upstream": {"code": 1003}, "unknown": "PRIVATE"}
        response = self.invoke({"error": {"code": -32603, "data": nested}})
        diagnostic = self.diagnostics(response)
        self.assertNotIn("too-deep", json.dumps(response))
        self.assertLess(len(json.dumps(diagnostic)), 1000)
        self.assertEqual(diagnostic["rpc"]["data"]["upstream"], {"code": 1003})

    def test_cyclic_internal_details_do_not_recurse_forever(self):
        details = {"trace_id": "trace-cycle"}
        details["data"] = details
        failure = OAuthToolError("quote_image_generation", details, "PRIVATE_BODY")
        self.assertIs(failure.details, details)
        self.assertLess(len(str(failure)), 1000)
        self.assertIn("trace-cycle", str(failure))
        self.assertTrue(str(failure).startswith(
            "Hi3D OAuth tool 'quote_image_generation' failed: PRIVATE_BODY\nDiagnostics: "))
        self.assertNotIn("PRIVATE_BODY", str(failure).split("\nDiagnostics: ", 1)[1])

    def test_http_failure_keeps_historical_text_and_adds_correlation(self):
        response = self.invoke({}, status=422, headers={"x-request-id": "http-failure"},
                               raw=b'PRIVATE_COOKIE https://private.invalid/')
        self.assertEqual(self.diagnostics(response), {
            "http_status": 422, "headers": {"x-request-id": "http-failure"},
        })
        self.assertTrue(response["result"]["content"][0]["text"].startswith(
            "agent.hi3d.ai/mcp returned HTTP 422: PRIVATE_COOKIE https://private.invalid/\nDiagnostics: "))
        self.assertNotIn("PRIVATE", json.dumps(self.diagnostics(response)))

    def test_invalid_json_keeps_historical_text_and_adds_correlation(self):
        response = self.invoke({}, headers={"x-request-id": "invalid-json"}, raw=b'PRIVATE_BODY')
        self.assertEqual(self.diagnostics(response), {
            "http_status": 200, "headers": {"x-request-id": "invalid-json"},
        })
        self.assertTrue(response["result"]["content"][0]["text"].startswith(
            "Invalid JSON from agent.hi3d.ai/mcp: PRIVATE_BODY\nDiagnostics: "))
        self.assertNotIn("PRIVATE_BODY", json.dumps(self.diagnostics(response)))

    def test_success_response_and_arguments_remain_unchanged(self):
        for result, expected in (
            ({"structuredContent": {"quote_id": "q-1", "credits": 10}, "content": []},
             {"quote_id": "q-1", "credits": 10}),
            ({"content": [{"type": "text", "text": '{"credits": 10}'}]}, {"credits": 10}),
        ):
            with self.subTest(result=result):
                response = self.invoke({"result": result}, headers={"x-request-id": "success-id"})
                expected = {**expected, "billing_source": "main_site_personal_points"}
                self.assertEqual(response, {"jsonrpc": "2.0", "id": 7, "result": {
                    "content": [{"type": "text", "text": json.dumps(expected, indent=2)}],
                    "isError": False,
                }})

    def test_structured_details_for_existing_recovery_remain_intact(self):
        details = {"code": "GATEWAY_REJECTED", "message": "http=502, code=502",
                   "retryable": False, "request_id": "request-123"}
        with patch.object(self.bridge, "_rpc", return_value={
            "isError": True, "structuredContent": details, "content": [],
        }):
            with self.assertRaises(OAuthToolError) as caught:
                self.bridge.call_tool("quote_image_generation", {})
        self.assertIs(caught.exception.details, details)
        self.assertEqual(caught.exception.tool_name, "quote_image_generation")

    def test_sse_error_correlation_reaches_mcp(self):
        raw = b'data: {"error":{"code":-32603,"data":{"trace_id":"sse-trace"}}}\n\n'
        response = self.invoke({}, headers={"content-type": "text/event-stream"}, raw=raw)
        self.assertEqual(self.diagnostics(response)["rpc"]["data"], {"trace_id": "sse-trace"})

    def test_traceparent_and_cf_ray_require_their_specific_formats(self):
        traceparent = "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01"
        response = self.invoke({"error": {"code": -32603}}, headers={
            "traceparent": traceparent, "cf-ray": "0123456789abcdef-GRU",
        })
        self.assertEqual(self.diagnostics(response)["headers"], {
            "traceparent": traceparent, "cf-ray": "0123456789abcdef-GRU",
        })
        response = self.invoke({"error": {}}, headers={
            "traceparent": "PRIVATE_SESSION", "cf-ray": "PRIVATE_TOKEN",
        })
        self.assertEqual(self.diagnostics(response), {"http_status": 200})

    def test_untrusted_transport_field_cannot_override_actual_headers(self):
        response = self.invoke({"result": {
            "isError": True, "content": [],
            "_studio_error_transport": {"http_status": 599, "headers": {
                "x-request-id": "forged", "set-cookie": "PRIVATE_COOKIE",
            }},
        }}, headers={"x-request-id": "actual-header"})
        self.assertEqual(self.diagnostics(response), {
            "http_status": 200, "headers": {"x-request-id": "actual-header"},
        })

    def test_historical_rpc_message_preserved_without_new_data_message(self):
        message = "upstream http=200 code=1003"
        response = self.invoke({"error": {"code": -32603, "message": message,
            "data": {"trace_id": "rpc-trace", "message": "PRIVATE_NEW_MESSAGE"}}})
        text = response["result"]["content"][0]["text"]
        self.assertEqual(text.split("\nDiagnostics: ", 1)[0],
                         "agent.hi3d.ai/mcp error -32603: " + message)
        self.assertNotIn("PRIVATE_NEW_MESSAGE", json.dumps(response))
        self.assertEqual(self.diagnostics(response)["rpc"]["data"], {"trace_id": "rpc-trace"})

    def test_historical_gateway_and_input_rejection_text_preserved(self):
        for code, message in (
            ("GATEWAY_REJECTED", "upstream http=200 code=1003"),
            ("INPUT_REJECTED", "image dimensions must be at least 256x256"),
        ):
            with self.subTest(code=code):
                original = json.dumps({"code": code, "message": message})
                response = self.invoke({"result": {
                    "isError": True, "content": [{"type": "text", "text": original}],
                }}, headers={"x-request-id": "request-123"})
                text = response["result"]["content"][0]["text"]
                self.assertEqual(text.split("\nDiagnostics: ", 1)[0],
                                 "Hi3D OAuth tool 'quote_image_generation' failed: " + original)
                self.assertEqual(self.diagnostics(response)["headers"], {"x-request-id": "request-123"})

    def test_wide_input_cannot_expand_diagnostics(self):
        fields = {"unknown_" + str(i): "PRIVATE" for i in range(10000)}
        fields.update({"trace_id": "wide-trace", "data": ["PRIVATE"]})
        response = self.invoke({"error": fields})
        self.assertEqual(self.diagnostics(response), {
            "http_status": 200, "rpc": {"trace_id": "wide-trace"},
        })

    def test_body_fields_in_headers_cannot_be_promoted_to_diagnostics(self):
        response = self.invoke({"error": {}}, headers={
            "code": 1003, "http_status": 599, "data": {"trace_id": "forged"},
            "x-request-id": "actual-header",
        })
        self.assertEqual(self.diagnostics(response), {
            "http_status": 200, "headers": {"x-request-id": "actual-header"},
        })


if __name__ == "__main__":
    unittest.main()
