"""Unit tests for MCP protocol, billing guards, 3MF, Tajima DST embroidery, and contact sheet."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image, ImageDraw

from hi3d_studio_mcp.contact_sheet import build_contact_sheet
from hi3d_studio_mcp.embroidery import generate_embroidery_dst
from hi3d_studio_mcp.oauth_bridge import _parse_mcp_http_payload
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import (
    ImageAttachment,
    McpServer,
    MultimodalResult,
    ToolDefinition,
    ToolError,
    ToolRegistry,
)
from hi3d_studio_mcp.registry import build_default_registry
from hi3d_studio_mcp.threemf import ThreeMFMaterial, ThreeMFMeshObject, read_3mf, write_3mf
from hi3d_studio_mcp.web_bridge import Hi3DWebBridge


class ProtocolAndRegistryTests(unittest.TestCase):
    def test_default_registry_has_60_unique_tools_and_valid_schemas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg, drv = build_default_registry(ctx=WorkspaceContext(tmp))
            try:
                tools = reg.list_tools()
                self.assertEqual(len(tools), 60)
                names = {t["name"] for t in tools}
                for expected in (
                    "who_am_i",
                    "balance",
                    "oauth_get_task",
                    "image_to_3d",
                    "retexture_model",
                    "generate_image",
                    "text_to_3d",
                    "depth_setup",
                    "image_to_relief",
                    "split_model",
                    "multicolor_model",
                    "retopology",
                    "image_to_embroidery",
                    "convert_mesh",
                    "send_to_slicer",
                    "blender_print_audit",
                    "blender_add_base",
                    "blender_render_contact_sheet",
                    "blender_render_turntable",
                    "blender_maker_preset",
                    "blender_export_3mf",
                    "blender_checkpoint",
                    "blender_lod_chain",
                    "blender_auto_rig",
                    "blender_pose_rig",
                ):
                    self.assertIn(expected, names)
                for t in tools:
                    self.assertIn("inputSchema", t)
                    self.assertEqual(t["inputSchema"]["type"], "object")
            finally:
                drv.stop()

    def test_multimodal_tool_call_and_initialize_instructions(self) -> None:
        reg = ToolRegistry()
        reg.register(
            ToolDefinition(
                name="preview_demo",
                description="demo",
                input_schema={"type": "object", "properties": {}},
                handler=lambda _: MultimodalResult(
                    payload={"ok": True},
                    images=[ImageAttachment(data_base64="iVBORw0KGgo=", mime_type="image/png")],
                ),
            )
        )
        reg.register(
            ToolDefinition(
                name="fail_demo",
                description="fail",
                input_schema={"type": "object", "properties": {}},
                handler=lambda _: (_ for _ in ()).throw(ToolError("blocked")),
            )
        )
        srv = McpServer(reg)

        init_resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
        )
        assert init_resp is not None
        self.assertIn("instructions", init_resp["result"])
        self.assertIn("subscription", init_resp["result"]["instructions"].lower())

        ok_resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "preview_demo", "arguments": {}}}
        )
        assert ok_resp is not None
        content = ok_resp["result"]["content"]
        self.assertEqual(len(content), 2)
        self.assertEqual(content[0]["type"], "text")
        self.assertEqual(content[1]["type"], "image")
        self.assertEqual(content[1]["mimeType"], "image/png")

        err_resp = srv.handle_message(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "fail_demo", "arguments": {}}}
        )
        assert err_resp is not None
        self.assertTrue(err_resp["result"]["isError"])


class BillingGuardTests(unittest.TestCase):
    def test_clean_env_strips_all_open_api_credentials(self) -> None:
        bridge = Hi3DWebBridge()
        with patch.dict(
            os.environ,
            {
                "HI3D_CLIENT_ID": "ak_secret",
                "HI3D_CLIENT_SECRET": "sk_secret",
                "HI3D_BASE_URL": "https://api.hitem3d.ai",
                "HI3D_AK": "ak2",
                "HI3D_SK": "sk2",
            },
        ):
            env = bridge._clean_env()
            for forbidden in ("HI3D_CLIENT_ID", "HI3D_CLIENT_SECRET", "HI3D_BASE_URL", "HI3D_AK", "HI3D_SK"):
                self.assertNotIn(forbidden, env)

    def test_ensure_web_profile_blocks_ak_mode(self) -> None:
        bridge = Hi3DWebBridge(profile="paid-api")
        fake_cfg = {
            "current": "paid-api",
            "profiles": [{"name": "paid-api", "mode": "ak", "hasCookie": False}],
        }
        with patch.object(bridge, "list_profiles", return_value=fake_cfg):
            with self.assertRaises(ToolError) as ctx:
                bridge.ensure_web_profile()
            self.assertIn("Blocked for billing safety", str(ctx.exception))

    def test_live_web_profile_who_am_i_is_web_session_only(self) -> None:
        bridge = Hi3DWebBridge()
        fake_profile = {"name": "default-web", "mode": "web", "hasCookie": True}
        fake_body = {
            "authMode": "web_session",
            "balance": 1250,
            "baseUrl": "https://www.hi3d.ai",
            "client": {"version": "2.1.2"},
            "catalog": {"models": ["hi3dv3.0"]},
        }
        with (
            patch.object(bridge, "ensure_web_profile", return_value=fake_profile),
            patch.object(bridge, "_run_json", return_value=fake_body),
        ):
            res = bridge.who_am_i()
        self.assertTrue(res["authenticated"])
        self.assertEqual(res["billing_source"], "hi3d_website_subscription")
        self.assertTrue(res["open_api_blocked"])
        self.assertEqual(res["balance"], 1250)

        with (
            patch.object(bridge, "ensure_web_profile", return_value=fake_profile),
            patch.object(bridge, "_run_json", return_value={**fake_body, "authMode": "open_api"}),
        ):
            with self.assertRaises(ToolError) as err:
                bridge.who_am_i()
            self.assertIn("Billing safety guard", str(err.exception))

    def test_v3_resolution_mapping_prevents_accidental_master_billing(self) -> None:
        bridge = Hi3DWebBridge()
        captured: list[list[str]] = []

        def fake_run(args, timeout_s=120, cwd=None):
            captured.append(args)
            return {"task_id": "t1"}

        with patch.object(bridge, "ensure_web_profile", return_value={"name": "w", "mode": "web"}), patch.object(
            bridge, "_run_json", side_effect=fake_run
        ):
            bridge.image_to_3d(image="x.png", model="hi3dv3.0", resolution="2048quality")
            bridge.image_to_3d(image="x.png", model="hi3dv3.0", resolution="2048master")
            bridge.image_to_3d(image="x.png", model="hi3dv3.0", resolution=None)

        self.assertEqual(captured[0][captured[0].index("--resolution") + 1], "standard")
        self.assertEqual(captured[1][captured[1].index("--resolution") + 1], "quality")
        self.assertEqual(captured[2][captured[2].index("--resolution") + 1], "standard")

    def test_retexture_model_blocked_against_upstream_cli_bug(self) -> None:
        bridge = Hi3DWebBridge()
        with self.assertRaises(ToolError) as ctx:
            bridge.retexture_model(mesh="a.glb", image="b.png")
        self.assertIn("Blocked for billing", str(ctx.exception))

    def test_sparse_multi_images_bit_blocked_or_mirrored(self) -> None:
        from PIL import Image

        bridge = Hi3DWebBridge()
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "front.png"
            l = Path(tmp) / "left.png"
            b = Path(tmp) / "back.png"
            for p, col in ((f, (255, 0, 0)), (l, (0, 255, 0)), (b, (0, 0, 255))):
                Image.new("RGB", (32, 32), col).save(p)

            with patch.object(bridge, "ensure_web_profile", return_value={"name": "w", "mode": "web"}):
                with self.assertRaises(ToolError) as err:
                    bridge.image_to_3d(multi_images=[str(f), str(l), str(b)], multi_images_bit="1101")
                self.assertIn("multi-view accuracy", str(err.exception))

                captured: list[list[str]] = []

                def fake_run(args, timeout_s=120, cwd=None):
                    captured.append(args)
                    return {"task_id": "t_mv"}

                with patch.object(bridge, "_run_json", side_effect=fake_run):
                    res = bridge.image_to_3d(
                        multi_images=[str(f), str(l), str(b)],
                        multi_images_bit="1101",
                        auto_mirror_missing_side=True,
                        out_dir=tmp,
                    )
                self.assertIn("slot_mapping_note", res)
                mi_idx = captured[0].index("--multi-images")
                bit_idx = captured[0].index("--multi-images-bit")
                sent_imgs = captured[0][mi_idx + 1 : bit_idx]
                self.assertEqual(len(sent_imgs), 4)
                self.assertEqual(sent_imgs[0], str(f))
                self.assertEqual(sent_imgs[1], str(l))
                self.assertIn("_mirrored", sent_imgs[2])
                self.assertEqual(sent_imgs[3], str(b))
                self.assertEqual(captured[0][bit_idx + 1], "1111")


class OAuthParserTests(unittest.TestCase):
    def test_parse_sse_and_json_payloads(self) -> None:
        sse = b'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n'
        parsed = _parse_mcp_http_payload("text/event-stream", sse)
        self.assertEqual(parsed["result"]["ok"], True)

        js = b'{"jsonrpc":"2.0","id":2,"result":{"x":42}}'
        parsed2 = _parse_mcp_http_payload("application/json", js)
        self.assertEqual(parsed2["result"]["x"], 42)

    def test_text_to_3d_polls_2d_before_quoting(self) -> None:
        from unittest.mock import MagicMock

        with tempfile.TemporaryDirectory() as tmp:
            fake_oauth = MagicMock()
            calls: list[str] = []

            def fake_call(name, args=None, timeout_s=120):
                calls.append(name)
                if name == "create_image_generation":
                    return {"task_id": "img_1", "status": "queued"}
                if name == "get_task":
                    return {"task_id": "img_1", "status": "succeeded"}
                if name == "quote_generation":
                    return {"quote_id": "q_1", "points": 45}
                if name == "create_generation":
                    return {"task_id": "gen_1", "status": "queued"}
                return {}

            fake_oauth.call_tool.side_effect = fake_call
            reg, drv = build_default_registry(ctx=WorkspaceContext(tmp), oauth=fake_oauth)
            try:
                tool = reg.get("text_to_3d")
                assert tool is not None
                res = tool.handler({"prompt": "cute robot", "confirmed": True})
                self.assertEqual(calls, ["create_image_generation", "get_task", "quote_generation", "create_generation"])
                self.assertEqual(res["generation_task_id"], "gen_1")
            finally:
                drv.stop()

    def test_oauth_multi_block_json_parsing_and_429_backoff(self) -> None:
        from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge

        bridge = Hi3DOAuthBridge()
        # Verify multi-block text response (JSON block + extra note block) still parses dict cleanly
        multi_res = {
            "content": [
                {"type": "text", "text": '{"status": "succeeded", "task_id": "t_ok", "assets": []}'},
                {"type": "text", "text": "Notice: URL expires in 1h"},
            ]
        }
        with patch.object(bridge, "_ensure_session"), patch.object(bridge, "_rpc", return_value=multi_res):
            parsed = bridge.call_tool("get_task", {"task_id": "t_ok"})
        self.assertEqual(parsed["status"], "succeeded")
        self.assertEqual(parsed["task_id"], "t_ok")
        self.assertIn("_notes", parsed)

        # Verify HTTP 429 retries with backoff and succeeds on next response
        seq = [
            (429, {"retry-after": "0"}, b"Too many requests"),
            (200, {"content-type": "application/json"}, b'{"jsonrpc":"2.0","id":1,"result":{"ok":true}}'),
        ]
        with (
            patch.object(bridge, "_get_access_token", return_value="tok"),
            patch("hi3d_studio_mcp.oauth_bridge._http_json", side_effect=seq) as mock_http,
            patch("hi3d_studio_mcp.oauth_bridge.time.sleep"),
        ):
            out = bridge._rpc("tools/call", {"name": "get_task", "arguments": {"task_id": "t_ok"}})
        self.assertEqual(out, {"ok": True})
        self.assertEqual(mock_http.call_count, 2)


class LocalMakersPureTests(unittest.TestCase):
    def test_threemf_roundtrip_multicolor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fp = Path(tmp) / "test.3mf"
            mats = [
                ThreeMFMaterial("Red_PLA", "#D93829"),
                ThreeMFMaterial("Blue_PLA", "#2D6CDF"),
            ]
            mesh = ThreeMFMeshObject(
                name="Tetra",
                vertices_mm=[(0, 0, 0), (10, 0, 0), (5, 10, 0), (5, 5, 10)],
                triangles=[(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)],
                triangle_material_indices=[0, 0, 1, 1],
            )
            info = write_3mf(fp, [mesh], mats)
            self.assertEqual(info["triangles"], 4)
            self.assertEqual(info["materials"], 2)
            with zipfile.ZipFile(fp, "r") as zf:
                self.assertIn("3D/3dmodel.model", zf.namelist())
            objs, read_mats, scale = read_3mf(fp)
            self.assertEqual(len(objs), 1)
            self.assertEqual(len(read_mats), 2)
            self.assertEqual(objs[0].triangle_material_indices, [0, 0, 1, 1])
            self.assertAlmostEqual(scale, 1e-3)

    def test_embroidery_dst_and_preview(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img_p = Path(tmp) / "logo.png"
            im = Image.new("RGBA", (128, 128), (255, 255, 255, 0))
            d = ImageDraw.Draw(im)
            d.ellipse((16, 16, 112, 112), fill=(220, 40, 40, 255))
            d.rectangle((44, 44, 84, 84), fill=(30, 80, 200, 255))
            im.save(img_p)

            dst_p = Path(tmp) / "logo.dst"
            prev_p = Path(tmp) / "logo_preview.png"
            res = generate_embroidery_dst(img_p, dst_p, preview_path=prev_p, width_mm=60, color_count=2, density="low")
            raw = dst_p.read_bytes()
            self.assertGreater(len(raw), 512)
            self.assertTrue(raw.startswith(b"LA:"))
            self.assertEqual(raw[-3:], bytes((0x00, 0x00, 0xF3)))
            self.assertEqual((len(raw) - 512) % 3, 0)
            self.assertTrue(prev_p.is_file())
            self.assertEqual(len(res["colors"]), 2)

    def test_contact_sheet_builder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tiles = []
            for i, col in enumerate(((200, 50, 50), (50, 200, 50), (50, 50, 200), (200, 200, 50))):
                p = Path(tmp) / f"t{i}.png"
                Image.new("RGB", (128, 128), col).save(p)
                tiles.append(p)
            out = Path(tmp) / "sheet.png"
            built = build_contact_sheet(tiles, ["iso", "front", "right", "back"], out, cols=2)
            self.assertTrue(Path(built).is_file())
            with Image.open(built) as sheet:
                self.assertGreater(sheet.width, 256)
                self.assertGreater(sheet.height, 256)


class SecurityHardeningTests(unittest.TestCase):
    def test_safe_filename_stem_sanitizes_traversal_and_invalid_chars(self) -> None:
        from hi3d_studio_mcp.security import safe_filename_stem

        self.assertEqual(safe_filename_stem("my_model-01"), "my_model-01")
        self.assertNotIn("..", safe_filename_stem("../../etc/passwd"))
        self.assertNotIn("/", safe_filename_stem("../../etc/passwd"))
        self.assertNotIn("\\", safe_filename_stem("..\\..\\secret\\file"))
        self.assertNotIn("\x00", safe_filename_stem("bad\x00name"))
        self.assertEqual(safe_filename_stem("..."), "asset")
        self.assertEqual(safe_filename_stem("   /\\..  ", fallback="custom"), "custom")
        self.assertTrue(safe_filename_stem("CON").startswith("_"))

    def test_validate_https_url_blocks_ssrf_and_invalid_schemes(self) -> None:
        import socket
        from hi3d_studio_mcp.security import validate_https_url

        # Valid public HTTPS URL (mocked DNS -> public IP 93.184.216.34)
        public_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        with patch("hi3d_studio_mcp.security.socket.getaddrinfo", return_value=public_addr):
            self.assertEqual(
                validate_https_url("https://agent.hi3d.ai/mcp"),
                "https://agent.hi3d.ai/mcp",
            )
            self.assertEqual(
                validate_https_url("https://agent.hi3d.ai:443/mcp"),
                "https://agent.hi3d.ai:443/mcp",
            )

        # Blocked schemes, ports, userinfo, and literal non-public IPs
        for bad_url in (
            "http://example.com/file.glb",
            "file:///etc/passwd",
            "https://example.com:8443/file.glb",
            "https://user:pass@example.com/file.glb",
            "https://127.0.0.1/secret",
            "https://[::1]/secret",
            "https://10.0.0.1/internal",
            "https://192.168.1.10/internal",
            "https://169.254.169.254/latest/meta-data/",
            "https://[::ffff:127.0.0.1]/secret",
            "https:///missing-host",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ToolError):
                    validate_https_url(bad_url)

        # Blocked when DNS resolves to private/metadata IP
        for bad_ip in ("127.0.0.1", "10.1.2.3", "169.254.169.254"):
            fake_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (bad_ip, 443))]
            with patch("hi3d_studio_mcp.security.socket.getaddrinfo", return_value=fake_dns):
                with self.assertRaises(ToolError):
                    validate_https_url("https://evil.example.com/asset.glb")

    def test_download_https_file_blocks_ssrf_redirects_and_writes_atomically(self) -> None:
        from email.message import Message
        import io
        import socket
        import urllib.error
        from unittest.mock import MagicMock

        from hi3d_studio_mcp.security import download_https_file

        public_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out.glb"

            # 1. Direct SSRF blocked before network
            with self.assertRaises(ToolError):
                download_https_file("https://169.254.169.254/latest/meta-data/", dest)

            # 2. Redirect to loopback / http blocked
            redirect_hdrs = Message()
            redirect_hdrs["Location"] = "https://127.0.0.1/internal"
            redir_err = urllib.error.HTTPError(
                "https://cdn.example.com/start",
                302,
                "Found",
                redirect_hdrs,
                io.BytesIO(b""),
            )
            fake_opener = MagicMock()
            fake_opener.open.side_effect = redir_err
            with (
                patch("hi3d_studio_mcp.security.socket.getaddrinfo", return_value=public_addr),
                patch("hi3d_studio_mcp.security.urllib.request.build_opener", return_value=fake_opener),
            ):
                with self.assertRaises(ToolError):
                    download_https_file("https://cdn.example.com/start", dest)
            self.assertFalse(dest.exists())

            # 3. Valid public HTTPS download writes atomically and enforces max_bytes
            class _FakeResp:
                def __init__(self, payload: bytes) -> None:
                    self._buf = io.BytesIO(payload)
                    self.headers = {"Content-Length": str(len(payload))}

                def read(self, n: int = -1) -> bytes:
                    return self._buf.read(n)

                def __enter__(self) -> _FakeResp:
                    return self

                def __exit__(self, *args: object) -> None:
                    self._buf.close()

            fake_opener_ok = MagicMock()
            fake_opener_ok.open.return_value = _FakeResp(b"glTF-binary-payload")
            with (
                patch("hi3d_studio_mcp.security.socket.getaddrinfo", return_value=public_addr),
                patch("hi3d_studio_mcp.security.urllib.request.build_opener", return_value=fake_opener_ok),
            ):
                saved = download_https_file("https://cdn.example.com/model.glb", dest, max_bytes=1024)
            self.assertEqual(saved, dest)
            self.assertEqual(dest.read_bytes(), b"glTF-binary-payload")

            # Exceeding max_bytes fails cleanly without leaving temp files
            fake_opener_big = MagicMock()
            fake_opener_big.open.return_value = _FakeResp(b"x" * 64)
            dest2 = Path(tmp) / "too_big.glb"
            with (
                patch("hi3d_studio_mcp.security.socket.getaddrinfo", return_value=public_addr),
                patch("hi3d_studio_mcp.security.urllib.request.build_opener", return_value=fake_opener_big),
            ):
                with self.assertRaises(ToolError):
                    download_https_file("https://cdn.example.com/big.glb", dest2, max_bytes=16)
            self.assertFalse(dest2.exists())
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

    def test_oauth_bridge_validates_discovered_endpoints_and_cloud_download_url(self) -> None:
        from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge, _http_json

        with self.assertRaises(ToolError):
            _http_json("http://agent.hi3d.ai/mcp")

        bridge = Hi3DOAuthBridge()
        bad_meta = json.dumps(
            {
                "authorization_endpoint": "http://evil.example.com/auth",
                "token_endpoint": "https://127.0.0.1/token",
                "registration_endpoint": "https://agent.hi3d.ai/register",
            }
        ).encode("utf-8")
        with patch("hi3d_studio_mcp.oauth_bridge._http_json", return_value=(200, {}, bad_meta)):
            with self.assertRaises(ToolError):
                bridge.discover_metadata()

        with tempfile.TemporaryDirectory() as tmp:
            from hi3d_studio_mcp.tools_cloud import _save_oauth_images

            out_dir = Path(tmp) / "out"
            saved, _ = _save_oauth_images(
                {"_images": [{"data": "iVBORw0KGgo=", "mimeType": "image/png"}]},
                out_dir,
                "../../escape/evil",
            )
            self.assertEqual(len(saved), 1)
            self.assertEqual(Path(saved[0]).resolve().parent, out_dir.resolve())

            reg, drv = build_default_registry(ctx=WorkspaceContext(tmp))
            try:
                dl_tool = reg.get("download_asset")
                assert dl_tool is not None
                with self.assertRaises(ToolError):
                    dl_tool.handler({"url": "http://127.0.0.1/secret.glb"})
            finally:
                drv.stop()

    def test_oauth_http_json_blocks_3xx_redirects_and_preserves_bearer_safety(self) -> None:
        from email.message import Message
        import io
        import socket
        import urllib.error
        from unittest.mock import MagicMock

        from hi3d_studio_mcp.oauth_bridge import _http_json
        from hi3d_studio_mcp.security import NoRedirectHandler

        public_addr = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        hdrs = Message()
        hdrs["Location"] = "https://attacker.example.com/steal"
        redir_err = urllib.error.HTTPError(
            "https://agent.hi3d.ai/mcp",
            302,
            "Found",
            hdrs,
            io.BytesIO(b""),
        )
        fake_opener = MagicMock()
        fake_opener.open.side_effect = redir_err

        with (
            patch("hi3d_studio_mcp.security.socket.getaddrinfo", return_value=public_addr),
            patch("hi3d_studio_mcp.oauth_bridge.urllib.request.build_opener", return_value=fake_opener) as mock_build,
        ):
            with self.assertRaises(ToolError) as err:
                _http_json(
                    "https://agent.hi3d.ai/mcp",
                    method="POST",
                    headers={"Authorization": "Bearer secret_tok"},
                    body_json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                )
        self.assertIn("Blocked HTTP 302 redirect", str(err.exception))
        # Confirm build_opener was configured with NoRedirectHandler and only attempted once
        self.assertEqual(fake_opener.open.call_count, 1)
        self.assertTrue(any(isinstance(arg, NoRedirectHandler) for arg in mock_build.call_args.args))

    def test_local_makers_and_blender_handlers_sanitize_traversal_names(self) -> None:
        from unittest.mock import MagicMock

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            ctx = WorkspaceContext(ws, allow_any_path=False)
            img_p = ws / "input.png"
            im = Image.new("RGBA", (32, 32), (200, 40, 40, 255))
            im.save(img_p)
            mesh_p = ws / "input.glb"
            mesh_p.write_bytes(b"glTF")

            calls: list[tuple[str, dict]] = []
            fake_blender = MagicMock()

            def _record_call(op, params=None, timeout_s=120):
                p = dict(params or {})
                calls.append((op, p))
                if op == "render":
                    tile = ws / ".hi3d" / "renders" / "t0.png"
                    tile.parent.mkdir(parents=True, exist_ok=True)
                    Image.new("RGB", (32, 32), (10, 20, 30)).save(tile)
                    return {"images": [str(tile)], "shading": "material"}
                if op == "render_turntable":
                    return {"frames_dir": p["out_dir"], "frame_count": 1, "frames": []}
                return {"ok": True}

            fake_blender.call.side_effect = _record_call
            reg, _ = build_default_registry(ctx=ctx, blender=fake_blender)

            # 1. image_to_relief
            reg.get("image_to_relief").handler(
                {"image": str(img_p), "name": "../../evil_relief", "format": "stl"}
            )
            relief_export = Path(calls[-1][1]["export_path"]).resolve()
            self.assertEqual(relief_export.parent, ctx.out_dir.resolve())
            self.assertNotIn("..", relief_export.name)

            # 2. multicolor_model
            reg.get("multicolor_model").handler(
                {"mesh": str(mesh_p), "name": "../../evil_mc", "format": "3mf"}
            )
            mc_export = Path(calls[-1][1]["export_path"]).resolve()
            self.assertEqual(mc_export.parent, ctx.out_dir.resolve())
            self.assertNotIn("..", mc_export.name)

            # 3. image_to_embroidery
            emb = reg.get("image_to_embroidery").handler(
                {"image": str(img_p), "name": "../../evil_dst", "color_count": 2, "density": "low"}
            )
            dst_file = Path(emb.payload["path"]).resolve()
            prev_file = Path(emb.payload["preview_path"]).resolve()
            self.assertEqual(dst_file.parent, ctx.out_dir.resolve())
            self.assertEqual(prev_file.parent, ctx.out_dir.resolve())
            self.assertNotIn("..", dst_file.name)

            # 4. send_to_slicer
            with patch("hi3d_studio_mcp.tools_local_makers.open_in_slicer", return_value={"launched": True}) as mock_sl:
                reg.get("send_to_slicer").handler({"name": "../../evil_slicer", "format": "3mf"})
                passed_target = Path(mock_sl.call_args.args[0]).resolve()
                self.assertEqual(passed_target.parent, ctx.out_dir.resolve())
                self.assertNotIn("..", passed_target.name)

            # 5. blender_render_contact_sheet
            cs = reg.get("blender_render_contact_sheet").handler({"name": "../../evil_sheet", "views": ["iso"]})
            sheet_file = Path(cs.payload["contact_sheet"]).resolve()
            self.assertEqual(sheet_file.parent, ctx.renders_dir.resolve())
            self.assertNotIn("..", sheet_file.name)

            # 6. blender_render_turntable
            tt = reg.get("blender_render_turntable").handler(
                {"name": "../../evil_turn", "format": "png_sequence", "frames": 2}
            )
            frames_dir = Path(tt.payload["frames_dir"]).resolve()
            self.assertEqual(frames_dir.parent, ctx.renders_dir.resolve())
            self.assertNotIn("..", frames_dir.name)

            # 7. blender_lod_chain
            reg.get("blender_lod_chain").handler({"name": "../../evil_lod", "format": "glb"})
            lod_name = calls[-1][1]["name"]
            self.assertNotIn("..", lod_name)
            self.assertNotIn("/", lod_name)

            # 8. blender_checkpoint
            reg.get("blender_checkpoint").handler({"action": "save", "name": "../../evil_cp"})
            cp_name = calls[-1][1]["name"]
            self.assertNotIn("..", cp_name)
            self.assertNotIn("/", cp_name)


class CrossOSAndCliTests(unittest.TestCase):
    def test_keychain_token_store_file_fallback_0600_and_atomic_write(self) -> None:
        import stat
        from hi3d_studio_mcp.oauth_bridge import KeychainTokenStore

        with tempfile.TemporaryDirectory() as tmp:
            token_file = Path(tmp) / "nested" / "oauth.json"
            store = KeychainTokenStore(
                fallback_path=token_file,
                security_bin=str(Path(tmp) / "missing-security-bin"),
            )
            self.assertIsNone(store.load())
            self.assertFalse(store.delete())

            payload = {"access_token": "tok_123", "refresh_token": "ref_456", "client_id": "cid"}
            store.save(payload)
            self.assertTrue(token_file.is_file())
            self.assertEqual(store.load(), payload)
            if os.name == "posix":
                mode = stat.S_IMODE(token_file.stat().st_mode)
                self.assertEqual(mode, 0o600)
            self.assertEqual(list(token_file.parent.glob("*.tmp")), [])

            self.assertTrue(store.delete())
            self.assertIsNone(store.load())

    def test_cli_parse_args_and_list_tools(self) -> None:
        import io
        from contextlib import redirect_stdout
        from hi3d_studio_mcp.__main__ import main, parse_args

        args = parse_args(["--workspace", "/tmp/ws", "--confine-workspace", "--no-scripts", "--list-tools"])
        self.assertEqual(args.workspace, "/tmp/ws")
        self.assertTrue(args.confine_workspace)
        self.assertTrue(args.no_scripts)
        self.assertTrue(args.list_tools)

        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["--workspace", tmp, "--list-tools"])
            self.assertEqual(code, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["count"], 60)
            self.assertEqual(len(data["tools"]), 60)

    def test_cross_os_depth_python_and_slicer_detection(self) -> None:
        from hi3d_studio_mcp.depth_neural import NeuralDepthEngine, _find_depth_python
        from hi3d_studio_mcp import slicers

        self.assertIsNotNone(_find_depth_python())
        with tempfile.TemporaryDirectory() as tmp:
            venv_path = Path(tmp).resolve() / "depth-venv"
            eng = NeuralDepthEngine(venv_dir=venv_path)
            with patch("hi3d_studio_mcp.depth_neural.sys.platform", "win32"):
                self.assertEqual(eng.python_bin, venv_path / "Scripts" / "python.exe")
            with patch("hi3d_studio_mcp.depth_neural.sys.platform", "linux"):
                self.assertEqual(eng.python_bin, venv_path / "bin" / "python")

            with (
                patch("hi3d_studio_mcp.slicers.sys.platform", "linux"),
                patch(
                    "hi3d_studio_mcp.slicers.shutil.which",
                    side_effect=lambda name: "/usr/bin/orca-slicer" if name == "orca-slicer" else None,
                ),
            ):
                found = slicers.detect_installed_slicers()
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["id"], "orca_slicer")
                self.assertEqual(found[0]["app_path"], "/usr/bin/orca-slicer")


if __name__ == "__main__":
    unittest.main()
