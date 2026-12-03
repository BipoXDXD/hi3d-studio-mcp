"""Cloud tools backed strictly by the user's Hi3D website subscription (zero Open API).

Combines:
  - Hi3DWebBridge (@hi3d/hi3d-cli --mode web): 3D generation, AI retexture, poll, download, balance
  - Hi3DOAuthBridge (official OAuth 2.1 -> agent.hi3d.ai/mcp): 2D text-to-image, image edit,
    dedicated multi-view generation, exact server quotes, task history, and 1-step text_to_3d
"""

from __future__ import annotations

import base64
import math
from pathlib import Path
import tempfile
import time
from typing import Any

from hi3d_studio_mcp.blender_driver import BlenderDriver
from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import (
    ImageAttachment,
    MultimodalResult,
    ToolDefinition,
    ToolError,
    ToolInputError,
)
from hi3d_studio_mcp.security import download_https_file, safe_filename_stem, validate_https_url
from hi3d_studio_mcp.web_bridge import Hi3DWebBridge
from hi3d_studio_mcp.retexture_oauth import OAuthRetexture
from hi3d_studio_mcp.task_recovery import TaskRecovery
from hi3d_studio_mcp.native_image_web import NativeImageWeb


def _is_url(value: str) -> bool:
    return value.startswith("http://") or value.startswith("https://")


def _resolve_input_ref(value: str, ctx: WorkspaceContext) -> str:
    if _is_url(value):
        return value
    return str(ctx.resolve_path(value, must_exist=True))


def _save_oauth_images(result: dict[str, Any], out_dir: Path, prefix: str) -> tuple[list[str], list[ImageAttachment]]:
    safe_prefix = safe_filename_stem(prefix, fallback="image2d")
    saved_paths: list[str] = []
    attachments: list[ImageAttachment] = []
    raw_imgs = result.pop("_images", []) or []
    out_dir.mkdir(parents=True, exist_ok=True)
    for idx, img in enumerate(raw_imgs):
        data_b64 = img.get("data")
        mime = img.get("mimeType", "image/png")
        if not data_b64:
            continue
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(mime, ".png")
        fp = out_dir / f"{safe_prefix}_{idx}{ext}"
        fp.write_bytes(base64.b64decode(data_b64))
        saved_paths.append(str(fp))
        attachments.append(ImageAttachment(data_base64=data_b64, mime_type=mime))

    # Also check URLs inside outputs/assets if native image blocks were omitted
    if not saved_paths:
        allowed_exts = {".png", ".jpg", ".jpeg", ".webp"}
        img_entries: list[tuple[str, str]] = []
        for key in ("assets", "images", "outputs", "urls"):
            val = result.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and _is_url(item):
                        img_entries.append((item, ".png"))
                    elif isinstance(item, dict):
                        fmt = str(item.get("format") or "").upper()
                        name_low = str(item.get("name") or "").lower()
                        u = item.get("url") or item.get("image_url") or item.get("origin_url")
                        if not (isinstance(u, str) and _is_url(u)):
                            continue
                        if fmt in ("PNG", "JPG", "JPEG", "WEBP") or name_low.endswith((".png", ".jpg", ".jpeg", ".webp")):
                            ext = "." + fmt.lower().replace("jpeg", "jpg") if fmt else Path(name_low).suffix or ".png"
                            if ext not in allowed_exts:
                                ext = ".png"
                            img_entries.append((u, ext))
        ext_to_mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }
        for idx, (u, ext) in enumerate(img_entries[:4]):
            try:
                fp = out_dir / f"{safe_prefix}_{idx}{ext}"
                download_https_file(u, fp)
                saved_paths.append(str(fp))
                attachments.append(
                    ImageAttachment.from_file(fp, mime_type=ext_to_mime.get(ext.lower(), "image/png"))
                )
            except Exception:  # noqa: BLE001
                continue
    return saved_paths, attachments


def build_cloud_tools(
    web: Hi3DWebBridge,
    oauth: Hi3DOAuthBridge,
    blender: BlenderDriver,
    ctx: WorkspaceContext,
) -> list[ToolDefinition]:
    """Build all subscription-only Hi3D cloud tools (web session + OAuth 2.1)."""
    recovery = TaskRecovery(oauth, ctx)
    native_images = NativeImageWeb(oauth, web, ctx)

    def image_transport(args: dict[str, Any]) -> str:
        transport = args.get("image_transport", "oauth")
        if transport not in ("oauth", "web_native"):
            raise ToolInputError("image_transport must be oauth or web_native")
        return transport

    def native_image_tokens(result: dict[str, Any], indexes: list[int] | None = None) -> list[str]:
        """Bridge an owned web image into an OAuth quote, without regenerating it."""
        assets = [a for a in result.get("assets", [])
                  if isinstance(a, dict) and str(a.get("format", "")).upper() in ("PNG", "JPG", "JPEG", "WEBP")]
        if result.get("status") not in ("success", "succeeded", "completed") or not assets:
            raise ToolInputError("The native web image must finish before using it as an OAuth reference")
        selected = list(range(min(4, len(assets)))) if indexes is None else indexes
        if not selected or len(selected) > 4 or any(type(i) is not int or i < 0 or i >= len(assets) for i in selected):
            raise ToolInputError("Native image reference index is out of range")
        tokens = []
        with tempfile.TemporaryDirectory(prefix="native-reference-", dir=ctx.state_dir) as temp:
            for index in selected:
                asset = assets[index]
                ext = str(asset["format"]).lower().replace("jpeg", "jpg")
                path = Path(temp) / f"reference-{index}.{ext}"
                download_https_file(asset["url"], path)
                tokens.append(oauth.upload_local_image(path))
        return tokens

    def require_matching_web_account() -> None:
        """Never use a stale CLI web account after the user switches OAuth."""
        if oauth.status().get("authenticated") is not True:
            raise ToolError("Connect Hi3D OAuth first; legacy web fallback is not permitted without verifying the account.")
        account = oauth.call_tool("get_account_context", {})
        profile = (web.who_am_i().get("profile") or {})
        oauth_id = str(account.get("user_id") or "").removeprefix("c_")
        web_id = str(profile.get("userId") or "").removeprefix("c_")
        if not oauth_id or not web_id or oauth_id != web_id:
            raise ToolError("Legacy Hi3D CLI web session belongs to a different or unverified account. No operation was submitted. Use OAuth quote_generation/create_generation, oauth_get_task, or get_task_outputs instead.")

    def handle_who_am_i(_: dict[str, Any]) -> dict[str, Any]:
        oauth_info = oauth.status()
        if oauth_info.get("authenticated"):
            account = oauth.call_tool("get_account_context", {})
            web_info = {
                **account,
                "authenticated": True,
                "billing_source": "hi3d_website_subscription",
                "open_api_blocked": True,
                "balance": {"credits": account.get("available_points")},
            }
        else:
            web_info = web.who_am_i()
        blender_info = blender.status()
        return {
            **web_info,
            "oauth_bridge": oauth_info,
            "blender": {
                "ready": blender_info["ready"],
                "backend": blender_info["backend"],
            },
        }

    def handle_balance(_: dict[str, Any]) -> dict[str, Any]:
        if oauth.status().get("authenticated"):
            account = oauth.call_tool("get_balance", {})
            credits = account.get("available_points")
            if not isinstance(credits, (int, float)) or isinstance(credits, bool):
                raise ToolError("Hi3D OAuth balance response is missing numeric available_points")
            return {
                "billing_source": "hi3d_website_subscription",
                "auth_source": "oauth",
                "nickname": account.get("nickname"),
                "balance": {"credits": credits},
            }
        return web.balance()

    def handle_auth_login_web(args: dict[str, Any]) -> dict[str, Any]:
        return web.login_web(
            profile_name=args.get("profile"),
            timeout_s=int(args.get("timeout_s", 300)),
        )

    def handle_oauth_status(_: dict[str, Any]) -> dict[str, Any]:
        return oauth.status()

    def handle_oauth_login(args: dict[str, Any]) -> dict[str, Any]:
        return oauth.login(
            open_browser=bool(args.get("open_browser", True)),
            timeout_s=int(args.get("timeout_s", 180)),
        )

    def handle_oauth_logout(_: dict[str, Any]) -> dict[str, Any]:
        return oauth.logout()

    def handle_get_capabilities(_: dict[str, Any]) -> dict[str, Any]:
        return oauth.call_tool("get_capabilities", {})

    def handle_quote_generation(args: dict[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        file_tokens = list(args.get("file_tokens") or [])
        for img_path in args.get("image_paths") or []:
            resolved = ctx.resolve_path(img_path, must_exist=True)
            file_tokens.append(oauth.upload_local_image(resolved))
        if file_tokens:
            payload["file_tokens"] = file_tokens
        for key in ("prompt", "version", "model_type", "generation_type", "pbr", "license", "source_task_id", "source_image_number", "source_images"):
            if key in args and args[key] is not None:
                payload[key] = args[key]
        if payload.get("source_task_id"):
            native = native_images.query(payload["source_task_id"])
            if native is not None:
                if len(file_tokens) + 1 > 4:
                    raise ToolInputError("At most four combined image references are supported")
                number = payload.get("source_image_number", 1)
                if type(number) is not int or number < 1:
                    raise ToolInputError("source_image_number must be a positive integer")
                payload["file_tokens"] = file_tokens + native_image_tokens(native, [number - 1])
                payload.pop("source_task_id")
                payload.pop("source_image_number", None)
        elif payload.get("source_images"):
            refs = payload["source_images"]
            if not isinstance(refs, list) or len(refs) > 4:
                raise ToolInputError("source_images supports at most four references")
            native_results = [native_images.query(ref["task_id"]) for ref in refs]
            if any(result is not None for result in native_results):
                tokens = list(file_tokens)
                if len(tokens) + len(refs) > 4:
                    raise ToolInputError("At most four combined image references are supported")
                for ref, result in zip(refs, native_results):
                    if result is None:
                        result = oauth.call_tool("get_task_outputs", {"task_id": ref["task_id"]})
                    tokens.extend(native_image_tokens(result, [ref.get("image_index", 0)]))
                payload["file_tokens"] = tokens
                payload.pop("source_images")
        return oauth.call_tool("quote_generation", payload)

    def handle_create_generation(args: dict[str, Any]) -> dict[str, Any]:
        quote_id = args.get("quote_id")
        if not quote_id:
            raise ToolInputError("quote_id is required (get it from quote_generation first)")
        if args.get("confirmed") is not True:
            raise ToolInputError("confirmed=true is required to submit a paid subscription 3D generation")
        return oauth.call_tool("create_generation", {"quote_id": quote_id, "confirmed": True})

    def handle_quote_image_generation(args: dict[str, Any]) -> dict[str, Any]:
        if image_transport(args) == "web_native":
            return native_images.quote(args)
        payload = {k: v for k, v in args.items() if v is not None and k not in ("image_paths", "image_transport")}
        file_tokens = list(payload.get("file_tokens") or [])
        for img_path in args.get("image_paths") or []:
            file_tokens.append(oauth.upload_local_image(ctx.resolve_path(img_path, must_exist=True)))
        if file_tokens:
            payload["file_tokens"] = file_tokens
        return oauth.call_tool("quote_image_generation", payload)

    def handle_generate_image(args: dict[str, Any]) -> Any:
        prompt = args.get("prompt")
        if not prompt:
            raise ToolInputError("prompt is required")
        if image_transport(args) == "web_native":
            res = native_images.submit(args)
        else:
            payload: dict[str, Any] = {
                "prompt": prompt,
                "operation": args.get("operation", "text_to_image"),
                "model_name": args.get("model_name", "Nano-Banana 2"),
                "aspect_ratio": args.get("aspect_ratio", "1:1"),
                "multi_view": bool(args.get("multi_view", False)),
            }
            if args.get("style"):
                payload["style"] = args["style"]
            if args.get("presets"):
                payload["presets"] = args["presets"]
            if args.get("source_task_id"):
                payload["source_task_id"] = args["source_task_id"]
            if args.get("source_image_index") is not None:
                payload["source_image_index"] = int(args["source_image_index"])
            if args.get("source_images"):
                payload["source_images"] = args["source_images"]
            file_tokens = list(args.get("file_tokens") or [])
            for img_path in args.get("image_paths") or []:
                file_tokens.append(oauth.upload_local_image(ctx.resolve_path(img_path, must_exist=True)))
            if file_tokens:
                payload["file_tokens"] = file_tokens

            res = oauth.call_tool("create_image_generation", payload, timeout_s=240)
        task_id = res.get("task_id") or (res.get("task") or {}).get("task_id")
        # Optionally save returned images to disk
        out_dir = ctx.resolve_optional_out_dir(args.get("out"))
        prefix = safe_filename_stem(str(args.get("name") or task_id or "image2d"), fallback="image2d")
        saved, attachments = _save_oauth_images(res, out_dir, prefix)
        if saved:
            res["saved_files"] = saved
        if attachments:
            return MultimodalResult(payload=res, images=attachments)
        return res

    def handle_edit_image(args: dict[str, Any]) -> Any:
        merged = dict(args)
        merged["operation"] = "edit"
        return handle_generate_image(merged)

    def handle_list_tasks(args: dict[str, Any]) -> dict[str, Any]:
        limit = int(args.get("limit", 10))
        return oauth.call_tool("list_tasks", {"limit": max(1, min(limit, 50))})

    def handle_get_task_outputs(args: dict[str, Any]) -> Any:
        task_id = args.get("task_id")
        if not task_id:
            raise ToolInputError("task_id is required")
        if args.get("recovered_model_path"):
            recovery.remember_model(task_id, ctx.resolve_path(args["recovered_model_path"], must_exist=True))
        # Bind downloaded outputs to the identity that requested them, not a later login.
        original_user_id = recovery.account_id() if args.get("download") or args.get("auto_load") else None
        res = native_images.query(task_id, expected_user_id=original_user_id)
        if res is None:
            res = recovery.query("get_task_outputs", task_id, timeout_s=120, allow_cached=args.get("allow_cached", True),
                                 expected_user_id=original_user_id)
        if res.get("degraded"):
            return recovery.materialize(res, args, blender)
        attachments: list[ImageAttachment] = []
        if args.get("download") or args.get("auto_load"):
            out_dir = ctx.resolve_optional_out_dir(args.get("out"))
            prefix = safe_filename_stem(str(args.get("name") or task_id), fallback="asset")
            saved, attachments = _save_oauth_images(res, out_dir, prefix)
            # Also download 3D model URL if present (supporting both top-level keys and `assets` array)
            model_url = res.get("model_url") or res.get("glb_url") or (res.get("outputs") or {}).get("glb")
            model_ext = ".glb"
            if not (isinstance(model_url, str) and _is_url(model_url)):
                assets = res.get("assets") or []
                model_candidates: list[tuple[int, str, str]] = []
                for a in assets:
                    if not isinstance(a, dict):
                        continue
                    fmt = str(a.get("format") or "").upper()
                    u = a.get("url")
                    if not (isinstance(u, str) and _is_url(u)):
                        continue
                    if fmt in ("GLB", "GLTF", "OBJ", "STL", "FBX", "USDZ", "3MF"):
                        # Prefer full-resolution model over `/preview/` copy
                        prio = 0 if "/preview/" not in u else 1
                        model_candidates.append((prio, u, f".{fmt.lower()}"))
                if model_candidates:
                    model_candidates.sort(key=lambda x: x[0])
                    _, model_url, model_ext = model_candidates[0]
            if isinstance(model_url, str) and _is_url(model_url):
                fp = ctx.resolve_path(out_dir / f"{prefix}{model_ext}")
                download_https_file(model_url, fp)
                saved.append(str(fp))
                res["model_file"] = str(fp)
                if model_ext == ".glb":
                    try:
                        recovery.remember_model(task_id, fp, {**res, "task_id": task_id},
                                                expected_user_id=original_user_id)
                    except (ToolError, OSError, ValueError) as exc:
                        res["cache_warning"] = f"Output downloaded, but local recovery registration failed: {exc}"
                if args.get("auto_load"):
                    res["blender_loaded"] = blender.call("load", {"path": str(fp)})
            res["saved_files"] = saved
        else:
            raw_imgs = res.pop("_images", []) or []
            for img in raw_imgs:
                if img.get("data"):
                    attachments.append(
                        ImageAttachment(data_base64=img["data"], mime_type=img.get("mimeType", "image/png"))
                    )
        if attachments:
            return MultimodalResult(payload=res, images=attachments)
        return res

    def handle_image_to_3d(args: dict[str, Any]) -> dict[str, Any]:
        require_matching_web_account()
        image = _resolve_input_ref(args["image"], ctx) if args.get("image") else None
        multi = [_resolve_input_ref(p, ctx) for p in args["multi_images"]] if args.get("multi_images") else None
        mesh = _resolve_input_ref(args["mesh"], ctx) if args.get("mesh") else None
        if not image and not multi:
            raise ToolInputError("Provide either `image` or `multi_images`")
        out_dir = str(ctx.resolve_optional_out_dir(args.get("out"))) if (args.get("download") or args.get("auto_load")) else None
        download = bool(args.get("download") or args.get("auto_load"))
        res = web.image_to_3d(
            image=image,
            multi_images=multi,
            multi_images_bit=args.get("multi_images_bit"),
            auto_mirror_missing_side=bool(args.get("auto_mirror_missing_side", False)),
            model=args.get("model", "hi3dv3.0"),
            resolution=args.get("resolution"),
            request_type=args.get("request_type", "all"),
            output_format=args.get("format", "glb"),
            face=args.get("face"),
            pbr=bool(args.get("pbr", True)),
            shading=args.get("shading"),
            mesh=mesh,
            poll=bool(args.get("poll") or download),
            poll_timeout_s=int(args.get("poll_timeout_s", 1800)),
            download=download,
            out_dir=out_dir,
            name=safe_filename_stem(str(args["name"]), fallback="asset") if args.get("name") else None,
            cwd=ctx.workspace,
        )
        if args.get("auto_load"):
            model_file = (res.get("files") or {}).get("model")
            if model_file and Path(model_file).is_file():
                res["blender_loaded"] = blender.call("load", {"path": model_file})
        return res

    retexture_oauth = OAuthRetexture(oauth, blender, ctx)

    def handle_retexture_model(args: dict[str, Any]) -> Any:
        result = retexture_oauth(args)
        task_id = result.get("task_id") or (result.get("task") or {}).get("task_id")
        if result.get("submitted") and task_id and any(args.get(k) for k in ("poll", "download", "auto_load")):
            try:
                follow_up = handle_oauth_get_task({**args, "task_id": task_id})
                if isinstance(follow_up, MultimodalResult):
                    follow_up.payload.update(result)
                    return follow_up
                result["follow_up"] = follow_up
            except Exception as exc:
                result["follow_up_error"] = str(exc)
                result["recovery"] = "Use oauth_get_task with this task_id; never resubmit the quote."
        return result

    def handle_query_task(args: dict[str, Any]) -> dict[str, Any]:
        require_matching_web_account()
        task_id = args.get("task_id")
        if not task_id:
            raise ToolInputError("task_id is required")
        download = bool(args.get("download") or args.get("auto_load"))
        out_dir = str(ctx.resolve_optional_out_dir(args.get("out"))) if download else None
        res = web.query_task(
            task_id,
            poll=bool(args.get("poll") or download),
            poll_timeout_s=int(args.get("poll_timeout_s", 1800)),
            download=download,
            out_dir=out_dir,
            name=safe_filename_stem(str(args["name"]), fallback="asset") if args.get("name") else None,
            cwd=ctx.workspace,
        )
        if args.get("auto_load"):
            model_file = (res.get("files") or {}).get("model")
            if model_file and Path(model_file).is_file():
                res["blender_loaded"] = blender.call("load", {"path": model_file})
        return res

    def handle_download_asset(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("task_id"):
            require_matching_web_account()
        if not args.get("task_id") and not args.get("url"):
            raise ToolInputError("task_id or url is required")
        validated_url = validate_https_url(str(args["url"])) if args.get("url") else None
        safe_name = safe_filename_stem(str(args["name"]), fallback="asset") if args.get("name") else None
        out_dir = str(ctx.resolve_optional_out_dir(args.get("out")))
        res = web.download_asset(
            task_id=args.get("task_id"),
            url=validated_url,
            out_dir=out_dir,
            name=safe_name,
            cwd=ctx.workspace,
        )
        if args.get("auto_load"):
            model_file = (res.get("files") or {}).get("model") or res.get("path")
            if model_file and Path(model_file).is_file():
                res["blender_loaded"] = blender.call("load", {"path": model_file})
        return res

    def _poll_oauth_task(
        task_id: str,
        *,
        poll_interval_s: float = 10.0,
        poll_timeout_s: int = 900,
        allow_recovery: bool = False,
    ) -> dict[str, Any]:
        deadline = time.monotonic() + max(5, int(poll_timeout_s))
        interval = max(2.0, float(poll_interval_s))
        last: dict[str, Any] = {}
        while True:
            res = native_images.query(task_id)
            if res is None:
                res = (recovery.query("get_task", task_id, timeout_s=60) if allow_recovery
                       else oauth.call_tool("get_task", {"task_id": task_id}, timeout_s=60))
            if res.get("degraded"):
                res["polling_stopped"] = True
                return res
            last = res
            raw_state = str(
                res.get("status")
                or res.get("state")
                or (res.get("task") or {}).get("status")
                or (res.get("task") or {}).get("state")
                or ""
            ).lower()
            if raw_state in ("succeeded", "success", "completed", "done", "finished"):
                return res
            if raw_state in ("failed", "error", "cancelled", "canceled", "rejected"):
                raise ToolError(f"Hi3D OAuth task {task_id} failed (status={raw_state}): {res}")
            if time.monotonic() >= deadline:
                raise ToolError(
                    f"Timed out waiting for Hi3D OAuth task {task_id} after {poll_timeout_s}s "
                    f"(last status={raw_state!r}): {last}"
                )
            server_hint = res.get("next_poll_after") or (res.get("task") or {}).get("next_poll_after")
            wait_s = interval
            if server_hint is not None:
                try:
                    wait_s = max(wait_s, float(server_hint))
                except (TypeError, ValueError):
                    pass
            time.sleep(min(wait_s, 30.0))

    def handle_oauth_get_task(args: dict[str, Any]) -> Any:
        task_id = args.get("task_id")
        if not task_id:
            raise ToolInputError("task_id is required")
        if args.get("poll") or args.get("download") or args.get("auto_load"):
            task_res = _poll_oauth_task(
                task_id,
                poll_interval_s=float(args.get("poll_interval_s", 10.0)),
                poll_timeout_s=int(args.get("poll_timeout_s", 900)),
                allow_recovery=args.get("allow_cached", True),
            )
            if args.get("download") or args.get("auto_load"):
                return handle_get_task_outputs(
                    {
                        "task_id": task_id,
                        "download": True,
                        "auto_load": bool(args.get("auto_load", False)),
                        "out": args.get("out"),
                        "name": args.get("name"),
                        "allow_cached": args.get("allow_cached", True),
                    }
                )
            return task_res
        native = native_images.query(task_id)
        if native is not None:
            return native
        return recovery.query("get_task", task_id, timeout_s=60, allow_cached=args.get("allow_cached", True))

    def handle_text_to_3d(args: dict[str, Any]) -> dict[str, Any]:
        """End-to-end subscription pipeline: 2D/multi-view concept -> poll 2D -> quote -> 3D v3.0 (+ optional poll/download)."""
        prompt = args.get("prompt")
        if not prompt:
            raise ToolInputError("prompt is required")
        if args.get("confirmed") is not True:
            raise ToolInputError(
                "text_to_3d spends subscription credits for BOTH 2D concept + 3D generation. "
                "Pass confirmed=true after user approval."
            )
        generation_cap = args.get("generation_max_points")
        if generation_cap is not None and (
            type(generation_cap) not in (int, float)
            or generation_cap <= 0 or not math.isfinite(generation_cap)
        ):
            raise ToolInputError("generation_max_points must be a finite positive number")
        img_task_id = None
        gen_task_id = None
        quote_id = None
        stage = "submit_2d"
        try:
            image_args = {
                "prompt": prompt,
                "operation": "text_to_image",
                "model_name": args.get("image_model", "Nano-Banana 2"),
                "multi_view": bool(args.get("multi_view", True)),
                "aspect_ratio": "1:1",
                **({"style": args["style"]} if args.get("style") else {}),
            }
            if image_transport(args) == "web_native":
                stage = "quote_2d"
                image_quote = native_images.quote(image_args)
                stage = "submit_2d"
                submission = {**image_args, "quote_id": image_quote["quote_id"], "confirmed": True}
                if args.get("image_max_points") is not None:
                    submission["max_points"] = args["image_max_points"]
                img_res = native_images.submit(submission)
            else:
                img_res = oauth.call_tool("create_image_generation", image_args, timeout_s=240)
            img_task_id = img_res.get("task_id") or (img_res.get("task") or {}).get("task_id")
            if not img_task_id:
                raise ToolError(f"2D concept generation did not return task_id: {img_res}")

            stage = "poll_2d"
            # Wait for 2D task completion if it returned an async non-terminal state
            img_status = str(
                img_res.get("status")
                or img_res.get("state")
                or (img_res.get("task") or {}).get("status")
                or ""
            ).lower()
            if img_status not in ("succeeded", "success", "completed", "done"):
                img_res = _poll_oauth_task(
                    str(img_task_id),
                    poll_interval_s=3.0,
                    poll_timeout_s=int(args.get("image_timeout_s", 300)),
                )

            stage = "quote_3d"
            # Quote 3D generation from the completed 2D task
            quote_args: dict[str, Any] = {
                "version": args.get("version", "v3.0"),
                "model_type": args.get("model_type", "high_quality"),
                "generation_type": args.get("generation_type", "model_with_texture"),
                "pbr": bool(args.get("pbr", True)),
                "license": args.get("license", "private"),
            }
            if image_transport(args) == "web_native":
                quote_args["file_tokens"] = native_image_tokens(
                    img_res, None if args.get("multi_view", True) else [0],
                )
            else:
                if args.get("multi_view", True):
                    # Inspect actual number of generated 2D image assets (1..4) to avoid out-of-range indexes
                    img_assets = [
                        a for a in (img_res.get("assets") or [])
                        if isinstance(a, dict) and str(a.get("format") or "").upper() in ("PNG", "JPG", "JPEG", "WEBP")
                    ]
                    n_views = min(4, len(img_assets)) if img_assets else 4
                    if n_views > 1:
                        quote_args["source_images"] = [{"task_id": img_task_id, "image_index": i} for i in range(n_views)]
                    else:
                        quote_args["source_task_id"] = img_task_id
                else:
                    quote_args["source_task_id"] = img_task_id

            quote_res = oauth.call_tool("quote_generation", quote_args, timeout_s=60)
            quote_id = quote_res.get("quote_id")
            if not quote_id:
                raise ToolError(f"quote_generation did not return quote_id: {quote_res}")

            if generation_cap is not None:
                cost = quote_res.get("estimated_points")
                if type(cost) not in (int, float) or cost < 0 or not math.isfinite(cost):
                    raise ToolError("3D quote has no valid estimated_points; refusing capped submission")
                if cost > generation_cap:
                    raise ToolError(f"3D quote cost {cost} exceeds generation_max_points={generation_cap}; no 3D submission sent")
                if quote_res.get("can_submit") is not True:
                    raise ToolError("3D quote must explicitly allow submission (can_submit=true); no 3D submission sent")

            stage = "submit_3d"
            gen_res = oauth.call_tool(
                "create_generation",
                {"quote_id": quote_id, "confirmed": True},
                timeout_s=120,
            )
            gen_task_id = gen_res.get("task_id") or (gen_res.get("task") or {}).get("task_id")

            if not gen_task_id:
                raise ToolError(f"3D generation did not return task_id: {gen_res}")

            stage = "poll_3d"
            outputs_res: Any = None
            if gen_task_id and (args.get("poll") or args.get("download") or args.get("auto_load")):
                _poll_oauth_task(
                    str(gen_task_id),
                    poll_interval_s=8.0,
                    poll_timeout_s=int(args.get("poll_timeout_s", 1200)),
                )
                if args.get("download") or args.get("auto_load"):
                    stage = "download_or_load_3d"
                    out_raw = handle_get_task_outputs(
                        {
                            "task_id": str(gen_task_id),
                            "download": True,
                            "auto_load": bool(args.get("auto_load", False)),
                            "out": args.get("out"),
                            "name": args.get("name"),
                        }
                    )
                    outputs_res = out_raw.payload if isinstance(out_raw, MultimodalResult) else out_raw

            return {
                "billing_source": "main_site_personal_points",
                "image_task_id": img_task_id,
                "generation_task_id": gen_task_id,
                "quote": quote_res,
                "generation": gen_res,
                "outputs": outputs_res,
                "next_step": (
                    "Done — model downloaded/loaded."
                    if outputs_res is not None
                    else "Poll with `oauth_get_task(task_id=..., poll=true, download=true, auto_load=true)`."
                ),
            }
        except Exception as exc:
            # Preserve accepted work even when a later read/download fails.
            # An ambiguous submission failure must not trigger another paid call.
            raise ToolError(
                f"text_to_3d failed at stage={stage}; "
                f"image_task_id={img_task_id!r}; generation_task_id={gen_task_id!r}; "
                f"quote_id={quote_id!r}. Original error: {exc}. "
                "Do not resubmit the text_to_3d pipeline or replay a paid submission. "
                "Use oauth_get_task/get_task_outputs with the known task IDs to recover. "
                "If a submission returned no task ID, inspect list_tasks before any further paid action."
            ) from exc

    return [
        ToolDefinition(
            name="who_am_i",
            description=(
                "Verify Hi3D website subscription session (`mode=web`, zero Open API), "
                "live subscription credit balance, OAuth bridge status, and local headless Blender status. "
                "Call this first in a session."
            ),
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handle_who_am_i,
        ),
        ToolDefinition(
            name="balance",
            description="Query live Hi3D website subscription point balance (0 credits spent, never uses Open API).",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handle_balance,
        ),
        ToolDefinition(
            name="auth_login_web",
            description=(
                "Start the official browser PKCE login for hi3d.ai website subscription mode "
                "(renews the 14-day web session cookie without any Open API key)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "profile": {"type": "string", "description": "Optional profile name (default active web profile)."},
                    "timeout_s": {"type": "integer", "default": 300, "minimum": 30, "maximum": 600},
                },
                "additionalProperties": False,
            },
            handler=handle_auth_login_web,
        ),
        ToolDefinition(
            name="oauth_status",
            description="Check connection status of the official OAuth 2.1 bridge to https://agent.hi3d.ai/mcp.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handle_oauth_status,
        ),
        ToolDefinition(
            name="oauth_login",
            description=(
                "Authorize the official OAuth 2.1 PKCE bridge to https://agent.hi3d.ai/mcp in the browser "
                "and store tokens securely (macOS Keychain or ~/.config/hi3d-studio-mcp/oauth.json mode 0600). "
                "Unlocks 2D/multi-view generation, exact quotes, and task history using your website subscription credits."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "open_browser": {"type": "boolean", "default": True},
                    "timeout_s": {"type": "integer", "default": 180, "minimum": 30, "maximum": 600},
                },
                "additionalProperties": False,
            },
            handler=handle_oauth_login,
        ),
        ToolDefinition(
            name="oauth_logout",
            description="Remove stored OAuth tokens for agent.hi3d.ai/mcp.",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handle_oauth_logout,
        ),
        ToolDefinition(
            name="get_capabilities",
            description="Query live capabilities, versions, and 2D/3D models from agent.hi3d.ai/mcp (OAuth).",
            input_schema={"type": "object", "properties": {}, "additionalProperties": False},
            handler=handle_get_capabilities,
        ),
        ToolDefinition(
            name="quote_generation",
            description=(
                "Free exact server-side credit quote on your Hi3D subscription via agent.hi3d.ai/mcp. "
                "Supports local `image_paths` (auto-uploaded), `file_tokens`, `source_task_id`, or `source_images`."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "image_paths": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "file_tokens": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "source_task_id": {"type": "string"},
                    "source_image_number": {"type": "integer", "minimum": 1, "maximum": 30},
                    "source_images": {
                        "type": "array",
                        "maxItems": 4,
                        "items": {
                            "type": "object",
                            "properties": {
                                "task_id": {"type": "string"},
                                "image_index": {"type": "integer", "minimum": 0, "maximum": 29},
                            },
                            "required": ["task_id"],
                        },
                    },
                    "prompt": {"type": "string"},
                    "version": {"type": "string", "enum": ["v3.0", "v2.1", "v2.0"], "default": "v3.0"},
                    "model_type": {"type": "string", "enum": ["high_quality", "master", "fast", "balanced"], "default": "high_quality"},
                    "generation_type": {"type": "string", "enum": ["model_with_texture", "model_only"], "default": "model_with_texture"},
                    "pbr": {"type": "boolean", "default": True},
                    "license": {"type": "string", "enum": ["private", "cc-by-4.0"], "default": "private"},
                },
                "additionalProperties": False,
            },
            handler=handle_quote_generation,
        ),
        ToolDefinition(
            name="create_generation",
            description="Submit a quoted 3D generation using subscription credits (`confirmed=true` required).",
            input_schema={
                "type": "object",
                "properties": {
                    "quote_id": {"type": "string"},
                    "confirmed": {"type": "boolean"},
                },
                "required": ["quote_id", "confirmed"],
                "additionalProperties": False,
            },
            handler=handle_create_generation,
        ),
        ToolDefinition(
            name="quote_image_generation",
            description=("Free credit quote for subscription 2D images. For native text-to-image styles use "
                         "image_transport='web_native': verifies the same OAuth/web account and current website "
                         "price, and returns a one-use quote_id. OAuth remains the default route."),
            input_schema={
                "type": "object",
                "properties": {
                    "image_transport": {
                        "type": "string", "enum": ["oauth", "web_native"], "default": "oauth",
                        "description": "Choose before submission. web_native uses native numeric styles on the identity-matched website subscription; never retries through another route.",
                    },
                    "source_task_id": {"type": "string"},
                    "source_image_index": {"type": "integer", "minimum": 0, "maximum": 29},
                    "presets": {"type": "array", "items": {"type": "string"}},
                    "prompt": {"type": "string"},
                    "operation": {"type": "string", "enum": ["text_to_image", "edit"], "default": "text_to_image"},
                    "model_name": {"type": "string", "enum": ["Nano-Banana 2", "Nano-Banana-Pro", "Seedream v5.5", "GPT Image 2", "GPT Image 2.5"], "default": "Nano-Banana 2"},
                    "aspect_ratio": {"type": "string", "enum": ["1:1", "16:9", "9:16", "4:3", "3:4"], "default": "1:1"},
                    "multi_view": {"type": "boolean", "default": False},
                    "style": {"type": "string", "enum": ["", "stone-sculpture", "sci-fi-armor", "steampunk", "filigree-ivory", "urban-art"]},
                    "image_paths": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                },
                "required": ["prompt"],
                "additionalProperties": False,
            },
            handler=handle_quote_image_generation,
        ),
        ToolDefinition(
            name="generate_image",
            description=(
                "Generate 2D concept art or dedicated 4-view multi-view sheets on your Hi3D subscription "
                "(Nano-Banana 2/Pro, GPT Image 2/2.5, Seedream v5.5). For native style presets, choose "
                "image_transport='web_native' BEFORE submission and supply its quote_id plus confirmed=true. "
                "This uses the official website subscription, not an automatic retry after OAuth error 1003. "
                "Auto-saves completed PNGs locally and returns previews."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "image_transport": {
                        "type": "string", "enum": ["oauth", "web_native"], "default": "oauth",
                        "description": "Choose before submission. web_native uses native numeric styles on the identity-matched website subscription; never retries through another route.",
                    },
                    "quote_id": {"type": "string", "description": "Required for web_native; obtained from quote_image_generation on that route."},
                    "confirmed": {"type": "boolean", "default": False, "description": "Required true for a paid web_native submission."},
                    "max_points": {"type": "number", "exclusiveMinimum": 0},
                    "prompt": {"type": "string"},
                    "model_name": {"type": "string", "enum": ["Nano-Banana 2", "Nano-Banana-Pro", "Seedream v5.5", "GPT Image 2", "GPT Image 2.5"], "default": "Nano-Banana 2"},
                    "aspect_ratio": {"type": "string", "enum": ["1:1", "16:9", "9:16", "4:3", "3:4"], "default": "1:1"},
                    "multi_view": {"type": "boolean", "default": False},
                    "style": {"type": "string", "enum": ["", "stone-sculpture", "sci-fi-armor", "steampunk", "filigree-ivory", "urban-art"]},
                    "presets": {"type": "array", "items": {"type": "string"}},
                    "image_paths": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "source_task_id": {"type": "string"},
                    "source_image_index": {"type": "integer", "minimum": 0, "maximum": 29},
                    "out": {"type": "string", "description": "Directory to save generated images."},
                    "name": {"type": "string", "description": "Filename prefix."},
                },
                "required": ["prompt"],
                "additionalProperties": False,
            },
            handler=handle_generate_image,
        ),
        ToolDefinition(
            name="edit_image",
            description=("Edit a local image or historical task image on your subscription. OAuth is the default. "
                         "The explicit web_native route requires its quote_id and confirmed=true; its EDIT "
                         "contract supports edit presets, not the five text-to-image style selectors."),
            input_schema={
                "type": "object",
                "properties": {
                    "image_transport": {
                        "type": "string", "enum": ["oauth", "web_native"], "default": "oauth",
                        "description": "Choose before submission. web_native uses native numeric styles on the identity-matched website subscription; never retries through another route.",
                    },
                    "quote_id": {"type": "string", "description": "Required for web_native; obtained from quote_image_generation on that route."},
                    "confirmed": {"type": "boolean", "default": False, "description": "Required true for a paid web_native submission."},
                    "max_points": {"type": "number", "exclusiveMinimum": 0},
                    "prompt": {"type": "string"},
                    "style": {"type": "string", "enum": ["", "stone-sculpture", "sci-fi-armor", "steampunk", "filigree-ivory", "urban-art"]},
                    "image_paths": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "source_task_id": {"type": "string"},
                    "source_image_index": {"type": "integer", "minimum": 0, "maximum": 29},
                    "model_name": {"type": "string", "enum": ["Nano-Banana 2", "Nano-Banana-Pro", "Seedream v5.5", "GPT Image 2", "GPT Image 2.5"], "default": "Nano-Banana 2"},
                    "aspect_ratio": {"type": "string", "enum": ["1:1", "16:9", "9:16", "4:3", "3:4"], "default": "1:1"},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "required": ["prompt"],
                "additionalProperties": False,
            },
            handler=handle_edit_image,
        ),
        ToolDefinition(
            name="list_tasks",
            description="List recent Hi3D subscription MCP tasks for session recovery and reuse.",
            input_schema={
                "type": "object",
                "properties": {"limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50}},
                "additionalProperties": False,
            },
            handler=handle_list_tasks,
        ),
        ToolDefinition(
            name="oauth_get_task",
            description=(
                "Check or poll a task created on agent.hi3d.ai/mcp (OAuth 2D/3D tasks), "
                "optionally downloading outputs and auto-loading the GLB into Blender. "
                "Gateway 502/503/504 failures can return account-verified cached history/local files, "
                "explicitly marked degraded and status_source=cached. Set allow_cached=false for live-only."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "poll": {"type": "boolean", "default": False},
                    "allow_cached": {"type": "boolean", "default": True},
                    "poll_interval_s": {"type": "number", "default": 4.0, "minimum": 1.0, "maximum": 30.0},
                    "poll_timeout_s": {"type": "integer", "default": 900, "minimum": 10, "maximum": 3600},
                    "download": {"type": "boolean", "default": False},
                    "auto_load": {"type": "boolean", "default": False},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "required": ["task_id"],
                "additionalProperties": False,
            },
            handler=handle_oauth_get_task,
        ),
        ToolDefinition(
            name="get_task_outputs",
            description=("Refresh preview/download links for an OAuth task. On gateway 502/503/504, "
                         "recover a SHA-256 verified local GLB bound to the active OAuth account and task; "
                         "returns degraded=true, status_source=cached, and the original error. "
                         "recovered_model_path explicitly registers an existing GLB for a succeeded owned task. "
                         "No generation, account switch, or paid fallback. allow_cached=false requires live results."),
            input_schema={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "allow_cached": {"type": "boolean", "default": True},
                    "recovered_model_path": {"type": "string", "description": "Explicitly bind this existing GLB to the task after verifying active OAuth ownership. Never infers a binding from filenames."},
                    "download": {"type": "boolean", "default": False},
                    "auto_load": {"type": "boolean", "default": False},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "required": ["task_id"],
                "additionalProperties": False,
            },
            handler=handle_get_task_outputs,
        ),
        ToolDefinition(
            name="image_to_3d",
            description=(
                "Generate a 3D model from 1 image or 2-4 multi-view images using ONLY your Hi3D website "
                "subscription credits (never Open API). Supports hi3dv3.0 (2048quality/2048master), "
                "hitem3dv2.1/v2.0/v1.5, scene-portraitv2.1/v2.0/v1.5, poll, download, and auto_load into Blender."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "image": {"type": "string", "description": "Local image path or https URL."},
                    "multi_images": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "multi_images_bit": {"type": "string"},
                    "auto_mirror_missing_side": {
                        "type": "boolean",
                        "default": False,
                        "description": "When multi_images_bit is sparse ('1101' or '1011'), mirror the provided side image to fill the opposite side slot so hi3d-cli web mode places Back in slot 3.",
                    },
                    "model": {"type": "string", "default": "hi3dv3.0"},
                    "resolution": {"type": "string", "description": "e.g. 2048quality | 2048master | 1536fast | 1536pro"},
                    "request_type": {"type": "string", "enum": ["geometry", "texture", "all"], "default": "all"},
                    "format": {"type": "string", "enum": ["glb", "obj", "stl", "fbx", "usdz", "3mf"], "default": "glb"},
                    "face": {"type": "integer", "minimum": 100000, "maximum": 5000000},
                    "pbr": {"type": "boolean", "default": True},
                    "shading": {"type": "number", "minimum": 0, "maximum": 1},
                    "mesh": {"type": "string"},
                    "poll": {"type": "boolean", "default": False},
                    "poll_timeout_s": {"type": "integer", "default": 1800},
                    "download": {"type": "boolean", "default": False},
                    "auto_load": {"type": "boolean", "default": False, "description": "Poll, download, and load directly into the Blender session."},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_image_to_3d,
        ),
        ToolDefinition(
            name="retexture_model",
            description=(
                "Retexture via official Hi3D OAuth subscription only. Default action=quote uploads inputs and returns "
                "a FREE exact quote, never submits generation. After user approval call action=submit with that "
                "quote_id and confirmed=true (PAID). Each quote can be attempted only once. "
                "Omit the model to export the Blender scene. No CLI web or Open API fallback."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["quote", "submit"], "default": "quote"},
                    "quote_id": {"type": "string", "minLength": 1, "maxLength": 256},
                    "confirmed": {"type": "boolean", "default": False},
                    "model_file_token": {"type": "string"},
                    "model_url": {"type": "string"},
                    "model_task_id": {"type": "string"},
                    "file_tokens": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "source_images": {"type": "array", "maxItems": 4, "items": {
                        "type": "object", "properties": {"task_id": {"type": "string"},
                        "image_index": {"type": "integer", "minimum": 0, "maximum": 29}},
                        "required": ["task_id"], "additionalProperties": False}},
                    "version": {"type": "string", "enum": ["v3.0", "v2.1", "v2.0"], "default": "v3.0"},
                    "license": {"type": "string", "enum": ["private", "cc-by-4.0"], "default": "private"},
                    "mesh": {"type": "string", "description": "GLB path/URL; omit to use the current Blender scene."},
                    "image": {"type": "string", "description": "Reference image path or URL."},
                    "multi_images": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                    "resolution": {"type": "string", "enum": ["2048quality"], "default": "2048quality"},
                    "format": {"type": "string", "enum": ["glb"], "default": "glb"},
                    "pbr": {"type": "boolean", "default": True},
                    "shading": {"type": "number", "minimum": 0, "maximum": 1, "multipleOf": 0.1},
                    "poll": {"type": "boolean", "default": False},
                    "poll_timeout_s": {"type": "integer", "default": 1800},
                    "download": {"type": "boolean", "default": False},
                    "auto_load": {"type": "boolean", "default": False},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "additionalProperties": False,
            },
            handler=handle_retexture_model,
        ),
        ToolDefinition(
            name="query_task",
            description="Check or poll a Hi3D web-session task and optionally download + auto_load into Blender. On CLI 5xx, Studio reads the live completed record, verifies task/account ownership, and returns fresh GLB links without local cache or paid generation. This fallback is built into Studio and requires no CLI patch.",
            input_schema={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "poll": {"type": "boolean", "default": False},
                    "poll_timeout_s": {"type": "integer", "default": 1800},
                    "download": {"type": "boolean", "default": False},
                    "auto_load": {"type": "boolean", "default": False},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "required": ["task_id"],
                "additionalProperties": False,
            },
            handler=handle_query_task,
        ),
        ToolDefinition(
            name="download_asset",
            description="Download a finished Hi3D task's model + cover (or any URL) to disk, with optional auto_load into Blender.",
            input_schema={
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "url": {"type": "string"},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                    "auto_load": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
            handler=handle_download_asset,
        ),
        ToolDefinition(
            name="text_to_3d",
            description=(
                "One-step subscription pipeline: generates 2D/4-view concept art -> waits for 2D completion -> "
                "quotes -> submits Hi3D v3.0 3D generation (and optionally polls, downloads, and loads into Blender). "
                "Uses website subscription credits only; requires confirmed=true. For native image styles set "
                "image_transport='web_native'; the image phase uses the same-account website route, then "
                "uploads the completed images for the OAuth 3D quote. No cross-route paid retry."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "image_transport": {
                        "type": "string", "enum": ["oauth", "web_native"], "default": "oauth",
                        "description": "Choose before submission. web_native uses native numeric styles on the identity-matched website subscription; never retries through another route.",
                    },
                    "image_max_points": {"type": "number", "exclusiveMinimum": 0, "description": "Optional cap for the native web 2D phase, separate from the 3D charge."},
                    "generation_max_points": {"type": "number", "exclusiveMinimum": 0, "description": "Maximum quoted subscription points for the 3D phase. Rejects missing/invalid or excessive estimated_points before create_generation; the already-generated 2D concept remains charged and recoverable."},
                    "prompt": {"type": "string"},
                    "confirmed": {"type": "boolean"},
                    "multi_view": {"type": "boolean", "default": True},
                    "image_model": {"type": "string", "enum": ["Nano-Banana 2", "Nano-Banana-Pro", "GPT Image 2", "GPT Image 2.5"], "default": "Nano-Banana 2"},
                    "style": {"type": "string", "enum": ["", "stone-sculpture", "sci-fi-armor", "steampunk", "filigree-ivory", "urban-art"]},
                    "version": {"type": "string", "enum": ["v3.0", "v2.1", "v2.0"], "default": "v3.0"},
                    "model_type": {"type": "string", "enum": ["high_quality", "master", "fast", "balanced"], "default": "high_quality"},
                    "generation_type": {"type": "string", "enum": ["model_with_texture", "model_only"], "default": "model_with_texture"},
                    "pbr": {"type": "boolean", "default": True},
                    "license": {"type": "string", "enum": ["private", "cc-by-4.0"], "default": "private"},
                    "poll": {"type": "boolean", "default": False},
                    "download": {"type": "boolean", "default": False},
                    "auto_load": {"type": "boolean", "default": False},
                    "poll_timeout_s": {"type": "integer", "default": 1200},
                    "out": {"type": "string"},
                    "name": {"type": "string"},
                },
                "required": ["prompt", "confirmed"],
                "additionalProperties": False,
            },
            handler=handle_text_to_3d,
        ),
    ]
