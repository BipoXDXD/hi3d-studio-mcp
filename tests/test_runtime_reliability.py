"""Offline regressions for filesystem confinement and transport failures."""
import io
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from hi3d_studio_mcp.blender_driver import BlenderDriver
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import (
    McpServer, MultimodalResult, ToolDefinition, ToolError, ToolInputError, ToolRegistry,
)


class ConfinementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.ctx = WorkspaceContext(self.root / "workspace", allow_any_path=False)

    def symlink(self, path, target, directory=True):
        try:
            path.symlink_to(target, target_is_directory=directory)
        except OSError as exc:
            self.skipTest(f"Symlinks unavailable: {exc}")

    def test_environment_output_is_checked_before_mkdir(self):
        outside = self.root / "outside"
        with patch.dict(os.environ, {"HI3D_OUT_DIR": str(outside)}):
            with self.assertRaises(ToolInputError):
                self.ctx.resolve_optional_out_dir(None)
        self.assertFalse(outside.exists())

    def test_relative_environment_output_uses_workspace(self):
        with patch.dict(os.environ, {"HI3D_OUT_DIR": "generated"}):
            self.assertEqual(self.ctx.out_dir, self.ctx.workspace / "generated")

    def test_state_symlink_outside_workspace_is_rejected(self):
        outside = self.root / "external-state"
        outside.mkdir()
        self.symlink(self.ctx.workspace / ".hi3d", outside)
        for prop in ("state_dir", "renders_dir", "checkpoints_dir", "session_file"):
            with self.subTest(prop=prop), self.assertRaises(ToolInputError):
                getattr(self.ctx, prop)
        self.assertEqual(list(outside.iterdir()), [])

    def test_session_file_symlink_is_rejected(self):
        outside = self.root / "original.blend"
        outside.write_bytes(b"original-scene")
        self.symlink(self.ctx.state_dir / "session.blend", outside, directory=False)
        with self.assertRaises(ToolInputError):
            _ = self.ctx.session_file
        self.assertEqual(outside.read_bytes(), b"original-scene")

    def test_default_output_symlink_is_rejected(self):
        outside = self.root / "external-output"
        outside.mkdir()
        self.symlink(self.ctx.workspace / "hi3d-out", outside)
        with patch.dict(os.environ, {"HI3D_OUT_DIR": ""}):
            with self.assertRaises(ToolInputError):
                _ = self.ctx.out_dir

    def test_unconfined_explicit_output_still_works(self):
        ctx = WorkspaceContext(self.ctx.workspace, allow_any_path=True)
        outside = self.root / "allowed"
        with patch.dict(os.environ, {"HI3D_OUT_DIR": str(outside)}):
            self.assertEqual(ctx.out_dir, outside)


class ProtocolResilienceTests(unittest.TestCase):
    def test_invalid_json_and_deep_input_keep_server_usable(self):
        server = self.server(None)
        invalid = '{"jsonrpc":"2.0","id":NaN,"method":"ping"}'
        self.assertEqual(json.loads(server.handle_line(invalid))["error"]["code"], -32700)
        # Decoder depth limits vary by Python version; arrays are invalid RPC requests
        # even if parsing succeeds. In either case the next request must be served.
        deep = '[' * 2000 + '0' + ']' * 2000
        self.assertIn(json.loads(server.handle_line(deep))["error"]["code"], (-32700, -32600))
        reply = server.handle_line('{"jsonrpc":"2.0","id":1,"method":"ping"}')
        self.assertEqual(json.loads(reply)["result"], {})

    def test_unpaired_surrogate_does_not_break_utf8_stdout(self):
        server = self.server(None)
        reply = server.handle_line('{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"bad\\ud800"}}')
        self.assertIsNotNone(reply)
        reply.encode("utf-8", errors="strict")
        self.assertIn("error", json.loads(reply))
        self.assertIn("result", json.loads(server.handle_line('{"jsonrpc":"2.0","id":3,"method":"ping"}')))

    def server(self, outcome):
        registry = ToolRegistry()
        registry.register(ToolDefinition("demo", "", {}, lambda _: outcome))
        return McpServer(registry)

    def test_serialization_failure_does_not_terminate_stdio(self):
        for outcome in ({"file": Path("model.glb")}, MultimodalResult({"bad": {1, 2}}), {"bad": float("nan")}):
            with self.subTest(outcome=type(outcome).__name__):
                source = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "demo"}}) + '\n{"jsonrpc":"2.0","id":2,"method":"ping"}\n')
                target = io.StringIO()
                self.server(outcome).run_stdio(source, target)
                first, second = map(json.loads, target.getvalue().splitlines())
                self.assertTrue(first["result"]["isError"])
                self.assertEqual(second["result"], {})

    def test_falsey_invalid_params_are_not_silently_replaced(self):
        for params in ([], "", 0, False, None):
            with self.subTest(params=params):
                result = self.server(None).handle_message({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": params})
                self.assertEqual(result["error"]["code"], -32602)

    def test_invalid_ids_are_not_echoed(self):
        for value in ({"secret": "private"}, [1], True, float("nan"), float("inf")):
            with self.subTest(kind=type(value).__name__):
                result = self.server(None).handle_message({"jsonrpc": "2.0", "id": value, "method": "ping"})
                self.assertIsNone(result["id"])
                self.assertEqual(result["error"]["code"], -32600)

    def test_unexpected_exception_does_not_expose_its_payload(self):
        registry = ToolRegistry()
        def fail(_):
            raise ValueError("private-auth-value")
        registry.register(ToolDefinition("demo", "", {}, fail))
        result = McpServer(registry).handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "demo"}})
        self.assertTrue(result["result"]["isError"])
        self.assertNotIn("private-auth-value", json.dumps(result))


class WorkerTimeoutTests(unittest.TestCase):
    def test_silent_process_honors_read_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = BlenderDriver(WorkspaceContext(tmp))
            proc = subprocess.Popen([sys.executable, "-u", "-c", "import time; time.sleep(10)"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                driver._proc = proc
                driver._stdout_packets = queue.Queue()
                reader = threading.Thread(target=driver._drain_stdout, args=(proc.stdout, driver._stdout_packets), daemon=True)
                reader.start()
                started = time.monotonic()
                with self.assertRaisesRegex(ToolError, "Timed out"):
                    driver._read_packet_locked(timeout_s=0.1)
                self.assertLess(time.monotonic() - started, 2)
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                reader.join(timeout=5)
                driver.stop()

    def test_stdout_queue_filters_logs_and_invalid_packets(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = BlenderDriver(WorkspaceContext(tmp))
            self.addCleanup(driver.stop)
            from unittest.mock import Mock
            driver._proc = Mock(stdout=True, returncode=0)
            driver._proc.poll.return_value = 0
            driver._drain_stdout(io.StringIO('log\nHI3D_STUDIO:invalid\nHI3D_STUDIO:[]\nHI3D_STUDIO:{"id":1,"ok":true}\n'), driver._stdout_packets)
            self.assertEqual(driver._read_packet_locked(1)["id"], 1)
            with self.assertRaisesRegex(ToolError, "exited"):
                driver._read_packet_locked(1)

    def test_handshake_failure_stops_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            driver = BlenderDriver(WorkspaceContext(tmp))
            with patch.object(driver, "_start_locked", side_effect=ToolError("handshake")), patch.object(driver, "stop_locked") as stop:
                with self.assertRaises(ToolError):
                    driver.call("inspect")
                stop.assert_called_once()
