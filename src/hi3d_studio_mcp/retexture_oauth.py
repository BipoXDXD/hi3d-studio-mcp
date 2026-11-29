"""Subscription OAuth texture quotes and explicit, at-most-once submission."""
from __future__ import annotations

import base64
import hashlib
import json
import math
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from hi3d_studio_mcp.protocol import ToolError, ToolInputError
from hi3d_studio_mcp.security import download_https_file, validate_https_url


class OAuthRetexture:
    def __init__(self, oauth, blender, ctx):
        self.oauth, self.blender, self.ctx = oauth, blender, ctx

    def _receipt(self, quote_id):
        if not isinstance(quote_id, str) or not 1 <= len(quote_id) <= 256:
            raise ToolInputError("A valid quote_id is required")
        root = self.ctx.state_dir / "oauth-texture-quotes"
        root.mkdir(mode=0o700, exist_ok=True)
        return root / (hashlib.sha256(quote_id.encode()).hexdigest() + ".json")

    def __call__(self, args):
        action = args.get("action", "quote")
        if action not in ("quote", "submit"):
            raise ToolInputError("action must be quote or submit")
        if action == "submit":
            return self._submit(args)
        if args.get("confirmed") or args.get("quote_id"):
            raise ToolInputError("Quote first; use action=submit with its quote_id and confirmed=true separately")
        if args.get("format", "glb") != "glb" or args.get("resolution", "2048quality") != "2048quality":
            raise ToolInputError("OAuth texturing uses the server's GLB output; unsupported format/master resolution. Convert locally afterwards.")
        sources = [k for k in ("mesh", "model_url", "model_task_id", "model_file_token") if args.get(k)]
        if len(sources) > 1:
            raise ToolInputError("Use only one model source: mesh, model_url, model_task_id, or model_file_token")
        local_images = ([args["image"]] if args.get("image") else []) + list(args.get("multi_images") or [])
        tokens = list(args.get("file_tokens") or [])
        historical = list(args.get("source_images") or [])
        if historical and (local_images or tokens):
            raise ToolInputError("source_images cannot be mixed with image, multi_images, or file_tokens")
        if not 1 <= len(local_images) + len(tokens) + len(historical) <= 4:
            raise ToolInputError("Provide 1 to 4 reference images, file_tokens, or source_images")
        shading = args.get("shading", 0.5)
        if not isinstance(shading, (float, int)) or isinstance(shading, bool) or not math.isfinite(shading) or not 0 <= shading <= 1 or abs(shading * 10 - round(shading * 10)) > 1e-8:
            raise ToolInputError("shading must be 0..1 in steps of 0.1")
        if args.get("version", "v3.0") not in ("v3.0", "v2.1", "v2.0") or args.get("license", "private") not in ("private", "cc-by-4.0"):
            raise ToolInputError("Unsupported OAuth version or license")
        # Resolve/validate all input paths before the first upload.
        refs = []
        for ref in local_images:
            if ref.startswith(("http://", "https://")):
                refs.append(validate_https_url(ref))
            else:
                refs.append(self.ctx.resolve_path(ref, must_exist=True))
        mesh = args.get("mesh")
        if mesh:
            mesh = validate_https_url(mesh) if mesh.startswith(("http://", "https://")) else self.ctx.resolve_path(mesh, must_exist=True)
        if args.get("model_url"):
            validate_https_url(args["model_url"])
        payload = {"version": args.get("version", "v3.0"), "pbr": args.get("pbr", True),
                   "license": args.get("license", "private"), "shading": shading}
        if historical:
            payload["source_images"] = historical
        with tempfile.TemporaryDirectory(prefix="hi3d-texture-", dir=self.ctx.state_dir) as tmp:
            tmp = Path(tmp)
            for index, ref in enumerate(refs):
                if isinstance(ref, str):
                    suffix = Path(urlsplit(ref).path).suffix.lower()
                    if suffix not in (".png", ".jpg", ".jpeg", ".webp"):
                        raise ToolInputError("Reference URL must identify a PNG/JPEG/WebP file; use source_images for historical images")
                    ref = download_https_file(ref, tmp / f"reference-{index}{suffix}", max_bytes=10 * 1024 * 1024)
                tokens.append(self.oauth.upload_local_image(ref))
            if tokens:
                payload["file_tokens"] = tokens
            if sources and sources[0] != "mesh":
                payload[sources[0]] = args[sources[0]]
            elif isinstance(mesh, str):
                payload["model_url"] = mesh
            else:
                if mesh is None:
                    mesh = tmp / "scene.glb"
                    self.blender.call("export", {"path": str(mesh), "format": "glb"})
                if mesh.suffix.lower() not in (".glb", ".stl", ".obj") or not 0 < mesh.stat().st_size <= 200 * 1024 * 1024:
                    raise ToolInputError("OAuth model upload requires GLB/STL/OBJ, at most 200 MiB")
                uploaded = self.oauth.call_tool("upload_model", {
                    "filename": mesh.name, "model_base64": base64.b64encode(mesh.read_bytes()).decode("ascii")}, timeout_s=180)
                token = uploaded.get("model_file_token") or uploaded.get("file_token") or (uploaded.get("data") or {}).get("file_token")
                if not token:
                    raise ToolError("OAuth upload_model returned no model token")
                payload["model_file_token"] = token
            quote = self.oauth.call_tool("quote_texture", payload, timeout_s=180)
        quote_id = quote.get("quote_id")
        receipt = self._receipt(quote_id)
        with receipt.open("x") as f:
            json.dump({"quote_id": quote_id, "quote": quote}, f)
        receipt.chmod(0o600)
        return {**quote, "action": "quote", "submitted": False, "auth_source": "oauth",
                "next_step": "After explicit approval of this quote, call action=submit, quote_id=<this quote>, confirmed=true. No generation was submitted."}

    def _submit(self, args):
        if args.get("confirmed") is not True:
            raise ToolInputError("Submitting a paid texture requires confirmed=true after approval of the quote")
        allowed = {"action", "quote_id", "confirmed", "poll", "poll_timeout_s", "download", "auto_load", "out", "name"}
        if set(args) - allowed:
            raise ToolInputError("Submit only the approved quote_id; do not change quoted model/image/texture parameters")
        receipt = self._receipt(args.get("quote_id"))
        if not receipt.is_file():
            raise ToolInputError("Unknown local texture quote; first use action=quote in this workspace")
        # Durable exclusive marker prevents another process or a timeout retry from charging again.
        attempt = receipt.with_suffix(".attempt.json")
        try:
            with attempt.open("x") as f:
                json.dump({"quote_id": args["quote_id"], "state": "submission_started"}, f)
            attempt.chmod(0o600)
        except FileExistsError as exc:
            raise ToolError("This quote has already been submitted or attempted; do not resubmit. Check its existing task/result.") from exc
        result = self.oauth.call_tool("create_texture", {"quote_id": args["quote_id"], "confirmed": True}, timeout_s=180)
        attempt.write_text(json.dumps({"quote_id": args["quote_id"], "state": "response_received", "result": result}))
        return {**result, "action": "submit", "submitted": True, "auth_source": "oauth"}
