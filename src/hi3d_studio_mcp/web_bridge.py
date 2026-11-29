"""Strict subscription-only bridge to the official @hi3d/hi3d-cli in `web` mode.

SECURITY / BILLING GUARANTEE:
This module NEVER reads Open Platform AK/SK keys and explicitly strips
HI3D_CLIENT_ID, HI3D_CLIENT_SECRET, and HI3D_BASE_URL from every subprocess
environment. Before any paid cloud call it verifies that the active profile
is `mode == "web"`, ensuring all cloud debits come exclusively from the user's
hi3d.ai website subscription balance.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
import shutil
import subprocess
from typing import Any

from hi3d_studio_mcp.protocol import ToolError
from hi3d_studio_mcp.web_records import RecordIdentityError, read_completed_record
from hi3d_studio_mcp.security import download_https_file


class CLICommandError(ToolError):
    """Preserve structured CLI codes so only server failures use fallback."""

    def __init__(self, code: Any, message: str, status: Any = None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.status = status

    @property
    def is_server_error(self) -> bool:
        for value in (self.code, self.status):
            try:
                if 500 <= int(value) <= 599:
                    return True
            except (TypeError, ValueError):
                pass
        return False

DEFAULT_NODE_CANDIDATES = (
    str(Path.home() / ".local/share/fnm/aliases/default/bin/node"),
    "/opt/homebrew/bin/node",
    "/usr/local/bin/node",
)

DEFAULT_CLI_CANDIDATES = (
    str(Path.home() / ".local/share/hi3d-api/node_modules/@hi3d/hi3d-cli/bin/hi3d-cli.mjs"),
)

FORBIDDEN_API_ENV_VARS = (
    "HI3D_CLIENT_ID",
    "HI3D_CLIENT_SECRET",
    "HI3D_BASE_URL",
    "HI3D_AK",
    "HI3D_SK",
)


def _find_node() -> str:
    env_node = os.environ.get("HI3D_NODE_BIN", "").strip()
    if env_node and Path(env_node).is_file():
        return env_node
    found = shutil.which("node")
    if found:
        return found
    for candidate in DEFAULT_NODE_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    raise ToolError("Node.js (>= 18) not found; required to invoke @hi3d/hi3d-cli web bridge.")


def _find_cli_mjs() -> str | None:
    env_cli = os.environ.get("HI3D_CLI_MJS", "").strip()
    if env_cli and Path(env_cli).is_file():
        return env_cli
    for candidate in DEFAULT_CLI_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


class Hi3DWebBridge:
    """Invokes the official @hi3d/hi3d-cli strictly in website subscription mode."""

    def __init__(
        self,
        *,
        profile: str | None = None,
        node_bin: str | None = None,
        cli_mjs: str | None = None,
    ) -> None:
        self._profile = profile or os.environ.get("HI3D_WEB_PROFILE")
        self._node_bin = node_bin
        self._cli_mjs = cli_mjs

    def _build_command(self, args: list[str]) -> list[str]:
        cli_mjs = self._cli_mjs or _find_cli_mjs()
        paid = bool(args and args[0] == "image_to_3d")
        guard = Path(__file__).with_name("paid_cli_guard.mjs")
        if paid and not guard.is_file():
            raise ToolError("Studio paid-call guard is missing; refusing to start a paid CLI command")
        if cli_mjs:
            node = self._node_bin or _find_node()
            preload = ["--import", guard.as_uri()] if paid else []
            return [node, *preload, cli_mjs, *args]
        global_cli = shutil.which("hi3d-cli")
        if global_cli:
            if paid:
                script = Path(global_cli).resolve()
                if script.suffix not in (".mjs", ".js", ".cjs"):
                    raise ToolError("Cannot safely preload this CLI launcher; set HI3D_CLI_MJS to its JavaScript entrypoint")
                return [self._node_bin or _find_node(), "--import", guard.as_uri(), str(script), *args]
            return [global_cli, *args]
        raise ToolError(
            "@hi3d/hi3d-cli not found. Install it or set HI3D_CLI_MJS to hi3d-cli.mjs."
        )

    def _clean_env(self) -> dict[str, str]:
        env = os.environ.copy()
        for key in FORBIDDEN_API_ENV_VARS:
            env.pop(key, None)
        env["HI3D_NO_UPDATE_CHECK"] = "1"
        if self._profile:
            env["HI3D_PROFILE"] = self._profile
        return env

    def _run_json(
        self,
        args: list[str],
        *,
        timeout_s: int = 120,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        cmd = self._build_command(args)
        env = self._clean_env()
        if args and args[0] == "image_to_3d":
            # No earlier user preloads may capture fetch before our paid-call guard.
            env.pop("NODE_OPTIONS", None)
            # The guard targets the official submission path, not custom replacements.
            env.pop("HI3D_WEB_CONSTANTS_JSON", None)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env=env,
                cwd=str(cwd) if cwd else None,
            )
        except subprocess.TimeoutExpired as exc:
            raise ToolError(f"hi3d-cli command timed out after {timeout_s}s: {' '.join(args[:2])}") from exc
        except OSError as exc:
            raise ToolError(f"Failed to execute hi3d-cli: {exc}") from exc

        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        if not stdout:
            raise ToolError(f"hi3d-cli returned empty output (exit {proc.returncode}): {stderr[:500]}")

        try:
            data = json.loads(stdout)
        except json.JSONDecodeError as exc:
            # Handle rare case where extra lines precede the JSON document
            last_brace = stdout.rfind("{")
            first_brace = stdout.find("{")
            if first_brace != -1 and last_brace > first_brace:
                try:
                    data = json.loads(stdout[first_brace:])
                except json.JSONDecodeError:
                    raise ToolError(f"Invalid JSON from hi3d-cli: {stdout[:500]}") from exc
            else:
                raise ToolError(f"Invalid JSON from hi3d-cli: {stdout[:500]}") from exc

        if not data.get("ok"):
            err = data.get("error") or {}
            code = err.get("code", "CLI_ERROR")
            msg = err.get("message") or stderr or "Unknown hi3d-cli error"
            raise CLICommandError(code, msg, err.get("status", data.get("status")))
        return data.get("body", data)

    def list_profiles(self) -> dict[str, Any]:
        return self._run_json(["configure", "list"], timeout_s=30)

    def ensure_web_profile(self) -> dict[str, Any]:
        """Verify that the active profile uses `mode == 'web'` (never paid AK/SK)."""
        cfg = self.list_profiles()
        profiles = cfg.get("profiles") or []
        target_name = self._profile or cfg.get("current")
        active = next((p for p in profiles if p.get("name") == target_name), None)
        if active is None:
            # Auto-pick the first web profile if current is unset
            active = next((p for p in profiles if p.get("mode") == "web"), None)
            if active is not None:
                self._profile = active["name"]
        if active is None:
            raise ToolError(
                "No hi3d.ai web subscription profile found. Run `auth_login_web` (or "
                "`hi3d-cli login --mode web`) to sign in with your hi3d.ai subscription account."
            )
        if active.get("mode") != "web":
            raise ToolError(
                f"Blocked for billing safety: profile '{active.get('name')}' uses mode "
                f"'{active.get('mode')}' (paid Open API). Switch to a 'web' subscription profile "
                "or run `auth_login_web`."
            )
        if not active.get("hasCookie"):
            raise ToolError(
                f"Web profile '{active.get('name')}' has no active session cookie. "
                "Run `auth_login_web` to sign in via browser."
            )
        return active

    def who_am_i(self) -> dict[str, Any]:
        profile = self.ensure_web_profile()
        body = self._run_json(["who_am_i"], timeout_s=30)
        if body.get("authMode") != "web_session":
            raise ToolError(
                f"Billing safety guard triggered: expected authMode='web_session', got {body.get('authMode')!r}."
            )
        return {
            "authenticated": True,
            "billing_source": "hi3d_website_subscription",
            "open_api_blocked": True,
            "profile": profile,
            "balance": body.get("balance"),
            "base_url": body.get("baseUrl"),
            "cli_version": (body.get("client") or {}).get("version"),
            "cloud_supported": ["image_to_3d", "retexture_model", "query_task", "download_asset", "balance"],
            "local_free_makers": [
                "image_to_relief",
                "split_model",
                "multicolor_model",
                "retopology",
                "image_to_embroidery",
                "convert_mesh",
                "send_to_slicer",
                "blender_maker_preset",
            ],
            "ultra_pricing_reference": {
                "plan": "Ultra (10,000 credits/mo, 30 concurrent tasks, 15 free retries/task)",
                "v3_0_quality_geometry": 30,
                "v3_0_quality_with_texture_pbr": 45,
                "v3_0_master_geometry": 130,
                "v3_0_master_with_texture_pbr": 145,
                "v2_1_fast_with_texture_pbr": 25,
                "stylized_texture_pbr": 15,
                "website_multicolor_discounted": 10,
                "website_maker_workshop_daily_free": 12,
                "website_retopology_beta": 0,
                "website_embroidery_beta": 0,
                "local_hi3d_studio_makers": 0,
            },
            "catalog": body.get("catalog"),
        }

    def balance(self) -> dict[str, Any]:
        profile = self.ensure_web_profile()
        body = self._run_json(["balance"], timeout_s=30)
        return {
            "billing_source": "hi3d_website_subscription",
            "profile": profile.get("name"),
            "nickname": profile.get("nickName"),
            "balance": body.get("balance", body.get("totalBalance", body)),
        }

    def login_web(self, *, profile_name: str | None = None, timeout_s: int = 300) -> dict[str, Any]:
        """Run the official browser PKCE login for hi3d.ai subscription mode."""
        args = ["login", "--mode", "web", "--timeout", str(int(timeout_s))]
        if profile_name:
            args.extend(["--profile", profile_name])
        return self._run_json(args, timeout_s=int(timeout_s) + 15)

    def image_to_3d(
        self,
        *,
        image: str | None = None,
        multi_images: list[str] | None = None,
        multi_images_bit: str | None = None,
        auto_mirror_missing_side: bool = False,
        model: str = "hi3dv3.0",
        resolution: str | None = None,
        request_type: str = "all",
        output_format: str = "glb",
        face: int | None = None,
        pbr: bool = True,
        shading: float | None = None,
        mesh: str | None = None,
        poll: bool = False,
        poll_timeout_s: int = 1800,
        download: bool = False,
        out_dir: str | None = None,
        name: str | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        self.ensure_web_profile()
        resolved_multi = list(multi_images) if multi_images else None
        resolved_bit = multi_images_bit
        slot_note: str | None = None

        # WORKAROUND for @hi3d/hi3d-cli v2.1.2 upstream bug:
        # WebClient.submitWeb() ignores `multi_images_bit` and packs urls[0..3] densely into
        # [Front, Left, Right, Rear]. Passing sparse 3-view arrays like "1101" (Front+Left+Back)
        # would wrongly place Back into the Right slot!
        if resolved_multi and resolved_bit:
            clean_bit = resolved_bit.strip()
            if len(clean_bit) == 4 and set(clean_bit) <= {"0", "1"}:
                ones = clean_bit.count("1")
                if ones != len(resolved_multi):
                    raise ToolError(
                        f"multi_images_bit={clean_bit!r} has {ones} active slot(s), but {len(resolved_multi)} "
                        "image(s) were provided."
                    )
                is_sparse = "0" in clean_bit.rstrip("0")
                if is_sparse:
                    if auto_mirror_missing_side and clean_bit in ("1101", "1011"):
                        from PIL import Image, ImageOps
                        import tempfile

                        side_idx = 1  # Left (for 1101) or Right (for 1011)
                        src_side = Path(resolved_multi[side_idx])
                        if not src_side.is_file():
                            raise ToolError(
                                f"auto_mirror_missing_side requires a local side image file, got {resolved_multi[side_idx]!r}."
                            )
                        mirror_dir = Path(out_dir) if out_dir else Path(tempfile.gettempdir()) / "hi3d_studio_mirror"
                        mirror_dir.mkdir(parents=True, exist_ok=True)
                        mirrored_path = mirror_dir / f"{src_side.stem}_mirrored{src_side.suffix or '.jpg'}"
                        with Image.open(src_side) as im:
                            ImageOps.mirror(im).save(mirrored_path)
                        if clean_bit == "1101":
                            # [Front, Left, Back] -> [Front, Left, Right(mirrored), Back]
                            resolved_multi = [resolved_multi[0], resolved_multi[1], str(mirrored_path), resolved_multi[2]]
                        else:
                            # [Front, Right, Back] -> [Front, Left(mirrored), Right, Back]
                            resolved_multi = [resolved_multi[0], str(mirrored_path), resolved_multi[1], resolved_multi[2]]
                        resolved_bit = "1111"
                        slot_note = (
                            f"Mirrored side view to {mirrored_path} and expanded sparse multi_images_bit "
                            f"{clean_bit!r} -> '1111' to avoid @hi3d/hi3d-cli v2.1.2 web-mode slot shift."
                        )
                    else:
                        raise ToolError(
                            f"Blocked for multi-view accuracy: @hi3d/hi3d-cli v2.1.2 web mode ignores sparse "
                            f"multi_images_bit={clean_bit!r} and packs images sequentially into [Front, Left, Right, Rear], "
                            f"which would put your Back view in the wrong slot. Provide all 4 views ('1111'), or set "
                            f"`auto_mirror_missing_side=true` (for symmetric subjects with '1101'/'1011') to fill the missing side."
                        )

        args = ["image_to_3d"]
        if image:
            args.append(image)
        if resolved_multi:
            args.extend(["--multi-images", *resolved_multi])
        if resolved_bit:
            args.extend(["--multi-images-bit", resolved_bit])
        if model:
            args.extend(["--model", model])
        # WORKAROUND for @hi3d/hi3d-cli v2.1.2 upstream bug:
        # On hi3d.ai web v3.0, server modelType "standard" = Quality (45 pts) and "quality" = Master (145 pts).
        # hi3d-cli's mapResolution("2048quality") wrongly returns "quality" (charging 145 pts Master!).
        mapped_resolution = resolution
        if (model or "hi3dv3.0").startswith("hi3dv3"):
            res_low = (resolution or "2048quality").lower()
            if res_low in ("2048quality", "quality", "high_quality", "standard"):
                mapped_resolution = "standard"
            elif res_low in ("2048master", "master"):
                mapped_resolution = "quality"
        if mapped_resolution:
            args.extend(["--resolution", mapped_resolution])
        if request_type:
            args.extend(["--request-type", request_type])
        if output_format:
            args.extend(["--format", output_format])
        if face is not None:
            args.extend(["--face", str(int(face))])
        if pbr is False:
            args.append("--no-pbr")
        if shading is not None:
            args.extend(["--shading", str(float(shading))])
        if mesh:
            args.extend(["--mesh", mesh])
        if poll or download:
            args.append("--poll")
            args.extend(["--poll-timeout-s", str(int(poll_timeout_s))])
        if download:
            args.append("--download")
        if out_dir:
            args.extend(["--out", out_dir])
        if name:
            args.extend(["--name", name])

        timeout = (int(poll_timeout_s) + 60) if (poll or download) else 180
        res = self._run_json(args, timeout_s=timeout, cwd=cwd)
        res["billing_source"] = "hi3d_website_subscription"
        if slot_note:
            res["slot_mapping_note"] = slot_note
        return res

    def retexture_model(
        self,
        *,
        mesh: str,
        image: str | None = None,
        multi_images: list[str] | None = None,
        resolution: str = "2048quality",
        output_format: str = "glb",
        pbr: bool = True,
        shading: float | None = None,
        poll: bool = False,
        poll_timeout_s: int = 1800,
        download: bool = False,
        out_dir: str | None = None,
        name: str | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        # Guard against upstream @hi3d/hi3d-cli v2.1.2 bug: WebClient.submitImageTo3D ignores `mesh`
        # and `requestType='texture'`, silently generating a brand-new 3D mesh for 145 pts instead of retexturing!
        raise ToolError(
            "Blocked for billing & correctness safety: upstream @hi3d/hi3d-cli v2.1.2 web mode ignores "
            "`mesh` in retexture_model and would charge for a new full 3D generation instead of retexturing. "
            "Use Hi3D web UI Stylized Texture (https://www.hi3d.ai/workspace?panel=texture, 15 pts), "
            "or local `blender_uv_bake` / `multicolor_model` (0 pts)."
        )

    def query_task(
        self,
        task_id: str,
        *,
        poll: bool = False,
        poll_timeout_s: int = 1800,
        download: bool = False,
        out_dir: str | None = None,
        name: str | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        profile = self.ensure_web_profile()
        args = ["query_task", task_id]
        if poll or download:
            args.append("--poll")
            args.extend(["--poll-timeout-s", str(int(poll_timeout_s))])
        if download:
            args.append("--download")
        if out_dir:
            args.extend(["--out", out_dir])
        if name:
            args.extend(["--name", name])
        timeout = (int(poll_timeout_s) + 60) if (poll or download) else 60
        try:
            res = self._run_json(args, timeout_s=timeout, cwd=cwd)
        except CLICommandError as primary:
            if not primary.is_server_error:
                raise
            try:
                res = read_completed_record(
                    task_id, profile_name=profile["name"], expected_user_id=profile.get("userId", "")
                )
            except RecordIdentityError:
                raise
            except ToolError:
                raise primary from None
            res["primary_error_code"] = primary.code
            if download:
                stem = re.sub(r"[^\w.-]+", "_", name or task_id)[:60].strip(".") or "asset"
                directory = Path(out_dir) if out_dir else (cwd or Path.cwd()) / "hi3d-out"
                files = {}
                for key, url, filename in (
                    ("model", res["url"], f"{stem}.glb"),
                    ("cover", res.get("cover_url"), f"{stem}_cover.webp"),
                ):
                    if url:
                        destination = directory / filename
                        download_https_file(url, destination)
                        files[key] = str(destination)
                res["files"] = files
        res["billing_source"] = "hi3d_website_subscription"
        return res

    def download_asset(
        self,
        *,
        task_id: str | None = None,
        url: str | None = None,
        out_dir: str | None = None,
        name: str | None = None,
        cwd: Path | None = None,
    ) -> dict[str, Any]:
        args = ["download_asset"]
        if task_id:
            self.ensure_web_profile()
            args.append(task_id)
        if url:
            args.extend(["--url", url])
        if out_dir:
            args.extend(["--out", out_dir])
        if name:
            args.extend(["--name", name])
        try:
            return self._run_json(args, timeout_s=180, cwd=cwd)
        except CLICommandError as exc:
            if task_id and not url and exc.is_server_error:
                return self.query_task(task_id, download=True, out_dir=out_dir, name=name, cwd=cwd)
            raise
