"""Real Node/fetch and optional installed CLI against loopback HTTP only."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from hi3d_studio_mcp.protocol import ToolError
from hi3d_studio_mcp.web_bridge import Hi3DWebBridge, _find_cli_mjs, _find_node


class PaidCliGuardTests(unittest.TestCase):
    def setUp(self):
        try:
            self.node = _find_node()
        except ToolError:
            self.skipTest("Existing Node required; this test never installs it")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.calls = []
        self.reply = {"code": 200, "data": {"jobId": "local-fixture"}}
        self.status = 200
        case = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                case.calls.append((self.command, self.path, json.loads(body or b"{}")))
                self.send_response(case.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(case.reply).encode())

            def do_GET(self):
                case.calls.append((self.command, self.path, None))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"code":200}')

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("HI3D_", "NODE_")) and "proxy" not in k.lower()}
        self.env.update(HI3D_CONFIG_DIR=str(self.root), HI3D_NO_UPDATE_CHECK="1")
        profile = {"name": "fixture", "mode": "web", "cookie": "fixture=offline",
                   "webBase": self.base, "webId": "fixture"}
        (self.root / "config.json").write_text(json.dumps({"current": "fixture", "profiles": {"fixture": profile}}))
        import hi3d_studio_mcp.web_bridge as module
        self.guard = Path(module.__file__).with_name("paid_cli_guard.mjs")

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def node_probe(self, paid_path="/aigc/api/generate/model3d/submit", expected_posts=1):
        script = """
const errors = [];
for (let n = 0; n < 2; n++) {
  try { await fetch(process.argv[1] + process.argv[2],
    {method:'POST', body:JSON.stringify({test:n})}); }
  catch (e) { errors.push(e.message); }
}
// Read-only polling must still work repeatedly.
for (let n = 0; n < 2; n++) await fetch(process.argv[1] + '/aigc/api/generate/batch-result',
  {method:'POST', body:'{}'});
console.log(JSON.stringify(errors));
"""
        proc = subprocess.run([self.node, "--import", self.guard.as_uri(), "--input-type=module",
                               "-e", script, self.base, paid_path], env=self.env, cwd=self.root,
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(sum(p == paid_path for _, p, _ in self.calls), expected_posts)
        self.assertEqual(sum(p.endswith("/batch-result") for _, p, _ in self.calls), 2)
        return json.loads(proc.stdout)

    def test_repeated_paid_post_blocked_after_success_but_reads_allowed(self):
        errors = self.node_probe()
        self.assertEqual(len(errors), 1)
        self.assertIn("blocked before network", errors[0])

    def test_gateway_401_cannot_trigger_refresh_or_second_post(self):
        self.reply = {"code": 401}
        errors = self.node_probe()
        self.assertEqual(len(errors), 2)
        self.assertIn("do not resubmit", errors[0])

    def test_http_error_cannot_trigger_second_post(self):
        self.status = 503
        self.assertEqual(len(self.node_probe()), 2)

    def test_percent_encoded_paid_path_is_guarded(self):
        self.reply = {"code": 401}
        errors = self.node_probe("/proxy%2Faigc%2Fapi%2Fgenerate%2Fmodel3d%2Fsubmit")
        self.assertEqual(len(errors), 2)
        self.assertIn("do not resubmit", errors[0])

    def test_nested_encoding_fails_before_network(self):
        errors = self.node_probe("/proxy%252Faigc%252Fapi%252Fgenerate%252Fmodel3d%252Fsubmit", expected_posts=0)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all("nested URL path encoding" in error for error in errors))

    def test_invalid_encoding_fails_before_network(self):
        errors = self.node_probe("/proxy%ZZ/aigc/api/generate/model3d/submit", expected_posts=0)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all("invalid URL path encoding" in error for error in errors))

    def run_real_cli(self):
        cli = _find_cli_mjs()
        if not cli:
            self.skipTest("Optional installed official CLI unavailable; no installation attempted")
        before = hashlib.sha256(Path(cli).read_bytes()).hexdigest()
        bridge = Hi3DWebBridge(node_bin=self.node, cli_mjs=cli)
        try:
            with patch.dict(os.environ, self.env, clear=True):
                return bridge.image_to_3d(image=self.base + "/fixture.png", model="hi3dv3.0",
                                          resolution="1536fast", request_type="geometry", pbr=False)
        finally:
            self.assertEqual(hashlib.sha256(Path(cli).read_bytes()).hexdigest(), before)

    def test_real_installed_cli_401_one_post_no_renewal(self):
        self.reply = {"code": 401, "msg": "fixture expired session"}
        with self.assertRaisesRegex(ToolError, "Studio paid-call guard"):
            self.run_real_cli()
        self.assertEqual([(m, p) for m, p, _ in self.calls],
                         [("POST", "/aigc/api/generate/model3d/submit")])

    def assert_prefixed_cli_401(self, prefix):
        config_file = self.root / "config.json"
        config = json.loads(config_file.read_text())
        config["profiles"]["fixture"]["webBase"] = self.base + prefix
        config_file.write_text(json.dumps(config))
        self.reply = {"code": 401, "msg": "fixture expired session"}
        with self.assertRaisesRegex(ToolError, "Studio paid-call guard"):
            self.run_real_cli()
        self.assertEqual([(m, p) for m, p, _ in self.calls],
                         [("POST", prefix + "/aigc/api/generate/model3d/submit")])

    def test_real_installed_cli_prefixed_401_one_post_no_renewal(self):
        self.assert_prefixed_cli_401("/proxy")

    def test_real_installed_cli_encoded_prefix_401_one_post_no_renewal(self):
        self.assert_prefixed_cli_401("/proxy%2Ftenant")

    def test_real_installed_cli_success_preserves_fast_geometry_no_pbr(self):
        result = self.run_real_cli()
        self.assertEqual(result["task_id"], "local-fixture")
        self.assertEqual(len(self.calls), 1)
        payload = self.calls[0][2]
        self.assertEqual(payload["version"], "v3.0")
        self.assertEqual(payload["otherParam"]["modelType"], "fast")
        self.assertEqual(payload["otherParam"]["generationType"], "mesh")
        self.assertEqual(payload["otherParam"]["pbr"], 0)

    def test_missing_packaged_guard_fails_before_process(self):
        bridge = Hi3DWebBridge(node_bin=self.node, cli_mjs="fixture.mjs")
        with patch.object(Path, "is_file", return_value=False), patch("subprocess.run") as run:
            with self.assertRaisesRegex(ToolError, "guard is missing"):
                bridge._run_json(["image_to_3d", "fixture.png"])
            run.assert_not_called()

    def test_paid_process_discards_preloads_and_endpoint_overrides(self):
        bridge = Hi3DWebBridge(node_bin=self.node, cli_mjs="fixture.mjs")
        with patch.dict(os.environ, {"NODE_OPTIONS": "--import=unsafe", "HI3D_WEB_CONSTANTS_JSON": "{}"}), patch(
            "subprocess.run", return_value=subprocess.CompletedProcess([], 0, '{"ok":true,"body":{}}', '')
        ) as run:
            bridge._run_json(["image_to_3d", "fixture.png"])
        env = run.call_args.kwargs["env"]
        self.assertNotIn("NODE_OPTIONS", env)
        self.assertNotIn("HI3D_WEB_CONSTANTS_JSON", env)
        self.assertIn(self.guard.as_uri(), run.call_args.args[0])
