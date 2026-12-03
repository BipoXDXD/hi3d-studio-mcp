"""Explicit website-native images, never an automatic OAuth submission fallback.

Contracts: public image-task client-config, website TextToImage/AppImageEditor
bundles, and the installed official CLI's uploadToStore/signedPutHeaders.
No remote calls occur at import/construction. Quotes and attempts are durable,
workspace/account bound; an attempted quote is never resubmitted, even on 1003.
"""
from __future__ import annotations

import gzip
import hashlib
import hmac
import io
import json
import math
import os
from pathlib import Path
import time
import uuid
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote as urlquote, urlencode, urlsplit
from urllib.request import Request, build_opener

from .protocol import ToolError, ToolInputError
from .security import validate_https_url
from .web_records import _NoRedirect, _owner, _web_profile

_BASE = "https://www.hi3d.ai"
_IMAGE = "/aigc/api/image-task/"
_CONFIG = _IMAGE + "client-config"
_SUBMIT = _IMAGE + "img-edit"
_RESULT = _IMAGE + "image-edit/result"
_QUOTA = _IMAGE + "image-edit/multi-view-quota"
_TOKEN = "/aigc/api/generate/tos-temp-token"
_AUDIT = "/aigc/api/public/content-audit/image"
_USER = "/aigc/api/user/info"
_CDN = "https://hitem3dstatic.zaohaowu.net"
_BUCKET = "mm-sparc3d-prod"
_ENDPOINT = "tos-accelerate.volces.com"
_REGION = "ap-southeast-1"
_STYLES = {"stone-sculpture": 1, "sci-fi-armor": 2, "steampunk": 3,
           "filigree-ivory": 4, "urban-art": 5}
_INPUTS = {"prompt", "model_name", "style", "operation", "aspect_ratio", "multi_view",
           "presets", "image_paths", "source_task_id", "source_image_index", "source_images", "image_count"}
_CONTROLS = {"image_transport", "quote_id", "confirmed", "max_points", "action", "poll",
             "poll_timeout_s", "download", "auto_load", "out", "name"}
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
_LIMIT = 10 * 1024 * 1024
_POSIX = os.name == "posix"


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ToolError(f"Missing or invalid {label}")
    return value


def _json_copy(value):
    try:
        return json.loads(json.dumps(value, allow_nan=False, ensure_ascii=True))
    except (ValueError, TypeError) as exc:
        raise ToolInputError("Arguments must be finite JSON values") from exc


def _slug(value):
    return str(value).strip().lower().replace(" ", "-")


class NativeImageWeb:
    def __init__(self, oauth, web, ctx):
        self.oauth, self.web, self.ctx = oauth, web, ctx

    def _path(self, kind, key):
        # Hash opaque task IDs, including dots; never interpolate them into paths.
        root = self.ctx.workspace / ".hi3d" / "native-image-web"
        raw = root / kind / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        path = self.ctx.resolve_path(raw)
        # Private state stays inside this workspace even with allow_any_path=True.
        try:
            path.relative_to(self.ctx.workspace.resolve())
        except ValueError as exc:
            raise ToolInputError("Native image state escapes the workspace") from exc
        if any(p.is_symlink() for p in [raw, *raw.parents] if p != self.ctx.workspace.parent):
            raise ToolInputError("Native image state cannot use symlinks")
        return path

    def _write_new(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.parent.chmod(0o700)
        path.parent.parent.chmod(0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, ensure_ascii=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        # Persist directory entry before any paid request.
        if _POSIX:
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)

    @staticmethod
    def _read(path):
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd) as stream:
                if _POSIX and os.fstat(stream.fileno()).st_mode & 0o077:
                    raise ToolError("Native image record permissions must be 0600")
                result = json.load(stream)
            if not isinstance(result, dict):
                raise ValueError()
            return result
        except (OSError, ValueError) as exc:
            raise ToolError("Cannot read private native image record") from exc

    def _request(self, method, path, owner, profile_name, *, body=None, query=None):
        allowed = {("GET", p) for p in (_USER, _CONFIG, _RESULT, _QUOTA, _TOKEN)} | {("POST", _SUBMIT), ("POST", _AUDIT)}
        if (method, path) not in allowed:
            raise ToolError("Native image endpoint is not allowed")
        session = _web_profile(profile_name, owner)
        headers = {"accept": "application/json", "content-type": "application/json", "appid": "20009406",
                   "entry-type": "main", "accept-language": "en-US", "cookie": session["cookie"]}
        if session.get("token"):
            headers["token"] = session["token"]
        if session.get("webId"):
            headers["web-id"] = session["webId"]
        url = _BASE + path + ("?" + urlencode(query) if query else "")
        data = json.dumps(body, ensure_ascii=True, allow_nan=False).encode() if body is not None else None
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with build_opener(_NoRedirect()).open(req, timeout=90) as response:
                if response.geturl() != url:
                    raise ToolError("Native image redirect refused")
                raw = response.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise ToolError("Native image response too large")
            if raw[:2] == b"\x1f\x8b":
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as zipped:
                    raw = zipped.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ToolError("Native image decompressed response too large")
            result = json.loads(raw)
        except HTTPError as exc:
            code = exc.code
            exc.close()
            raise ToolError(f"Native image HTTP {code}; no retry was sent") from None
        except (OSError, URLError, TimeoutError, ValueError):
            raise ToolError("Native image request failed; no retry was sent") from None
        if not isinstance(result, dict) or result.get("code") != 200:
            code = result.get("code") if isinstance(result, dict) else "INVALID_RESPONSE"
            # Do not leak an arbitrary upstream message/body (may contain session data).
            raise ToolError(f"Native image rejected (code {code}); no retry was sent")
        return result.get("data")

    def _identity(self, expected=None):
        account = self.oauth.call_tool("get_account_context", {})
        owner = _owner(account.get("user_id"))
        profile = self.web.ensure_web_profile()
        if not owner or owner != _owner(profile.get("userId")) or (expected is not None and owner != _owner(expected)):
            raise ToolError("OAuth/web identity changed or accounts do not match")
        name = profile.get("name")
        if not isinstance(name, str) or not name:
            raise ToolError("Missing selected web profile")
        # Verify the cookie's live identity as well as the profile's recorded userId.
        live = self._request("GET", _USER, owner, name)
        if not isinstance(live, dict) or _owner(live.get("userId")) != owner:
            raise ToolError("Live web identity does not match OAuth")
        return owner, _number(account.get("available_points"), "available_points"), name

    def _normalize(self, args):
        if not isinstance(args, dict) or set(args) - _INPUTS - _CONTROLS:
            raise ToolInputError("Unsupported native image arguments")
        args = _json_copy(args)
        operation = args.get("operation", "text_to_image")
        if operation not in ("text_to_image", "edit"):
            raise ToolInputError("operation must be text_to_image or edit")
        prompt = args.get("prompt", "")
        if not isinstance(prompt, str) or (operation == "text_to_image" and not prompt.strip()):
            raise ToolInputError("A text prompt is required")
        multi = args.get("multi_view", False)
        count = args.get("image_count", 4 if multi else 1)
        if type(multi) is not bool or type(count) is not int or not 1 <= count <= 4 or (multi and count != 4):
            raise ToolInputError("multi_view must be boolean; four views require image_count=4")
        style = args.get("style")
        if style == "":
            style = None
        if style is not None:
            if type(style) not in (str, int):
                raise ToolInputError("Invalid native style")
            style = next((k for k, v in _STYLES.items() if style == v or _slug(style) == k), None)
            if style is None:
                raise ToolInputError("Unknown native style")
        presets = args.get("presets", [])
        paths = args.get("image_paths", [])
        sources = args.get("source_images", [])
        if not all(isinstance(x, list) for x in (presets, paths, sources)):
            raise ToolInputError("presets, image_paths and source_images must be arrays")
        if not all(isinstance(x, str) and x for x in presets + paths):
            raise ToolInputError("Invalid preset or image path")
        task = args.get("source_task_id")
        index = args.get("source_image_index", 0)
        if type(index) is not int or index < 0:
            raise ToolInputError("source_image_index must be a nonnegative integer")
        if task is not None and (not isinstance(task, str) or not task):
            raise ToolInputError("Invalid source_task_id")
        if (paths and (sources or task)) or (sources and task):
            raise ToolInputError("Use one source kind: image_paths, source_task_id, or source_images")
        for source in sources:
            if isinstance(source, dict):
                source.setdefault("image_index", 0)
            if not isinstance(source, dict) or set(source) != {"task_id", "image_index"} or not isinstance(source["task_id"], str) or not source["task_id"] or type(source["image_index"]) is not int or source["image_index"] < 0:
                raise ToolInputError("source_images require task_id and nonnegative image_index")
        if len(paths) > 4 or len(sources) > 4:
            raise ToolInputError("Too many image sources")
        model = args.get("model_name", "Nano-Banana 2")
        ratio = args.get("aspect_ratio", "1:1")
        if not isinstance(model, str) or not isinstance(ratio, str):
            raise ToolInputError("model_name and aspect_ratio must be strings")
        return {"operation": operation, "prompt": prompt, "model_name": model, "style": style,
                "aspect_ratio": ratio, "multi_view": multi, "image_count": count, "presets": presets,
                "image_paths": paths, "source_task_id": task, "source_image_index": index, "source_images": sources}

    def _build(self, params, config, urls, *, quota=None):
        edit = params["operation"] == "edit"
        section = config.get("imageEdit" if edit else "textToImage", {})
        models = section.get("models", [])
        model = next((m for m in models if m.get("modelName") == params["model_name"]), None)
        if model is None:
            raise ToolInputError("Model is not offered for this operation by current client-config")
        limit = section.get("promptMaxLength")
        # JavaScript uses UTF-16 lengths. Preserve prompt verbatim; never truncate it.
        if type(limit) is not int or len(params["prompt"].encode("utf-16-le", errors="surrogatepass")) // 2 > limit:
            raise ToolInputError("Prompt exceeds current frontend limit")
        maximum = section.get("referenceImageMax")
        if type(maximum) is not int or len(urls) > maximum + int(edit):
            raise ToolInputError("Too many references for current configuration")
        native_id = None
        if params["style"] is not None:
            if edit:
                raise ToolInputError("Native styles are not exposed by the web EDIT contract; style was not removed")
            native_id = _STYLES[params["style"]]
            entry = next((x for x in section.get("styles", []) if type(x.get("key")) is int and x["key"] == native_id), None)
            if not entry or _slug(entry.get("label")) != params["style"]:
                raise ToolError("Native style label/ID changed in client-config; quote again after review")
        cost = _number(model.get("cost"), "model cost")
        if not edit:
            if params["presets"]:
                raise ToolInputError("Text frontend accepts style, not edit presets")
            if params["aspect_ratio"] not in section.get("aspectRatios", []):
                raise ToolInputError("Unsupported aspect ratio")
            if params["multi_view"]:
                if model.get("supportsMultiView") is not True:
                    raise ToolInputError("Model does not support four views")
                cost = _number(model.get("multiViewCost"), "multi-view cost")
            else:
                cost *= params["image_count"]
            body = {"editTaskType": "TEXT_TO_IMAGE_MULTI_VIEW" if params["multi_view"] else "TEXT_TO_IMAGE",
                    "modelName": params["model_name"], "prompt": params["prompt"], "aspectRatio": params["aspect_ratio"],
                    "imageCount": params["image_count"], "multiView": params["multi_view"],
                    "baseImageUrl": "", "referenceImageUrls": urls, "presets": []}
            if native_id is not None:
                body["style"] = native_id
        else:
            if not urls:
                raise ToolInputError("EDIT requires a base image")
            if params["aspect_ratio"] != "1:1" or (not params["multi_view"] and params["image_count"] != 1):
                raise ToolInputError("EDIT has no aspect_ratio or image_count control in the public contract")
            if any(p not in model.get("supportedPresets", []) for p in params["presets"]):
                raise ToolInputError("Preset is not supported by this edit model")
            body = {"editTaskType": "MULTI_VIEW" if params["multi_view"] else "EDIT", "sceneType": "GENERIC",
                    "modelName": params["model_name"], "baseImageUrl": urls[0]}
            if params["prompt"]:
                body["prompt"] = params["prompt"]
            if params["presets"]:
                body["presets"] = params["presets"]
            if len(urls) > 1:
                body["referenceImageUrls"] = urls[1:]
            if params["multi_view"]:
                if len(urls) != 1 or params["presets"]:
                    raise ToolInputError("MULTI_VIEW uses one base image and no edit presets")
                remaining = _number((quota or {}).get("freeRemaining"), "multi-view free quota")
                cost = 0 if remaining > 0 else _number(section.get("multiViewCostAfterFree"), "multi-view price")
        return body, cost, native_id

    def _local(self, value):
        from PIL import Image
        path = self.ctx.resolve_path(value, must_exist=True)
        if not path.is_file() or path.suffix.lower() not in _MIME or not 0 < path.stat().st_size <= _LIMIT:
            raise ToolInputError("Local image must be PNG/JPEG/WebP, at most 10 MiB")
        data = path.read_bytes()
        if len(data) > _LIMIT:
            raise ToolInputError("Local image exceeds upload limit")
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in ("PNG", "JPEG", "WEBP") or max(image.size) > 4096:
                    raise ValueError()
                image.verify()
        except (OSError, ValueError) as exc:
            raise ToolInputError("Invalid image or dimensions exceed 4096") from exc
        return path, data

    def _source_urls(self, params, owner):
        refs = params["source_images"] or ([{"task_id": params["source_task_id"], "image_index": params["source_image_index"]}] if params["source_task_id"] else [])
        urls, cached = [], {}
        for ref in refs:
            task = ref["task_id"]
            if task not in cached:
                result = self.query(task, expected_user_id=owner)
                if result is None:
                    result = self.oauth.call_tool("get_task_outputs", {"task_id": task})
                assets = result.get("assets", [])
                cached[task] = [a for a in assets if isinstance(a, dict) and str(a.get("format", "")).upper() in ("PNG", "JPG", "JPEG", "WEBP")]
            assets = cached[task]
            if ref["image_index"] >= len(assets):
                raise ToolInputError("Source image index is outside existing image assets")
            urls.append(validate_https_url(assets[ref["image_index"]].get("url")))
        return urls

    def _upload_local_image_url(self, path, data, owner, profile_name, operation):
        # Faithful stdlib port of the official CLI's 35-line signedPutHeaders.
        # Fixed international-production target; never load custom env endpoints/proxies.
        token = self._request("GET", _TOKEN, owner, profile_name)
        if not isinstance(token, dict):
            raise ToolError("Missing website upload token")
        for key, expected in (("region", _REGION), ("endpoint", _ENDPOINT), ("bucket", _BUCKET), ("assetHostBase", _CDN), ("cdnHost", _CDN)):
            if key in token and token[key] != expected:
                raise ToolError("Website upload target differs from the approved official target")
        access = token.get("accessKeyId") or token.get("AccessKeyId")
        secret = token.get("secretAccessKey") or token.get("SecretAccessKey") or token.get("accessKeySecret")
        session = token.get("sessionKey") or token.get("sessionToken") or token.get("SessionToken")
        if not all(isinstance(x, str) and x and not any(c.isspace() for c in x) for x in (access, secret, session)):
            raise ToolError("Invalid temporary website upload credentials")
        self._identity(owner)
        key = f"FE/static/img/{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}{path.suffix.lower()}"
        host = _BUCKET + "." + _ENDPOINT
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        date = timestamp[:8]
        digest = hashlib.sha256(data).hexdigest()
        headers = {"host": host, "content-type": _MIME[path.suffix.lower()], "x-tos-content-sha256": digest,
                   "x-tos-date": timestamp, "x-tos-security-token": session}
        signed = ";".join(sorted(headers))
        canonical = "".join(f"{k}:{headers[k].strip()}\n" for k in sorted(headers))
        request = "\n".join(("PUT", urlquote("/" + key, safe="/-_.~"), "", canonical, signed, digest))
        scope = f"{date}/{_REGION}/tos/request"
        signing = secret.encode()
        for value in (date, _REGION, "tos", "request"):
            signing = hmac.new(signing, value.encode(), hashlib.sha256).digest()
        string = "\n".join(("TOS4-HMAC-SHA256", timestamp, scope, hashlib.sha256(request.encode()).hexdigest()))
        signature = hmac.new(signing, string.encode(), hashlib.sha256).hexdigest()
        del headers["host"]
        headers.update({"authorization": f"TOS4-HMAC-SHA256 Credential={access}/{scope}, SignedHeaders={signed}, Signature={signature}", "content-length": str(len(data))})
        url = f"https://{host}/{key}"
        try:
            with build_opener(_NoRedirect()).open(Request(url, data=data, headers=headers, method="PUT"), timeout=90) as response:
                if response.geturl() != url or not 200 <= response.status < 300:
                    raise ToolError("Website upload rejected or redirected")
        except (OSError, URLError, TimeoutError):
            raise ToolError("Website upload failed; no retry was sent") from None
        self._identity(owner)
        self._request("POST", _AUDIT, owner, profile_name, body={"auditPoint": "IMAGE_EDIT_INPUT" if operation == "edit" else "TEXT_TO_IMAGE_INPUT", "tosKey": key})
        return validate_https_url(_CDN + "/" + key)

    def quote(self, args):
        params = self._normalize(args)
        cap = _number(args["max_points"], "max_points") if "max_points" in args else math.inf
        # Validate every path before uploading even the first reference.
        locals_ = [self._local(p) for p in params["image_paths"]]
        owner, available, profile = self._identity()
        config = self._request("GET", _CONFIG, owner, profile)
        urls = self._source_urls(params, owner)
        quota = self._request("GET", _QUOTA, owner, profile) if params["operation"] == "edit" and params["multi_view"] else None
        # Preflight with placeholders before any upload/audit mutation.
        self._build(params, config, urls + ["<local-image>"] * len(locals_), quota=quota)
        for path, data in locals_:
            urls.append(self._upload_local_image_url(path, data, owner, profile, params["operation"]))
        body, cost, style_id = self._build(params, config, urls, quota=quota)
        _, available, _ = self._identity(owner)
        quote_id = str(uuid.uuid4())
        created = time.time()
        receipt = {"schema": 1, "quote_id": quote_id, "owner": owner, "created_at": created,
                   "expires_at": created + 900, "parameters": params, "payload": body,
                   "estimated_points": cost, "style_native_id": style_id}
        self._write_new(self._path("quotes", quote_id), receipt)
        return {"quote_id": quote_id, "estimated_points": cost, "available_points": available,
                "parameters": _json_copy(params), "style_native_id": style_id, "expires_at": receipt["expires_at"],
                "transport": "web_native", "can_submit": cost <= available and cost <= cap,
                "submitted": False, "billing_source": "main_site_personal_points"}

    def submit(self, args):
        if not isinstance(args, dict) or args.get("confirmed") is not True:
            raise ToolInputError("quote_id and confirmed=true are required")
        quote_id = args.get("quote_id")
        try:
            if not isinstance(quote_id, str) or str(uuid.UUID(quote_id)) != quote_id:
                raise ValueError()
        except ValueError as exc:
            raise ToolInputError("Invalid quote_id") from exc
        receipt = self._read(self._path("quotes", quote_id))
        if receipt.get("quote_id") != quote_id or time.time() >= receipt["expires_at"]:
            raise ToolError("Quote expired or does not match; request a new quote")
        if set(args) - _INPUTS - _CONTROLS:
            raise ToolInputError("Unsupported submit arguments")
        changed = {k: v for k, v in args.items() if k in _INPUTS}
        merged = {**receipt["parameters"], **changed}
        if self._normalize(merged) != receipt["parameters"]:
            raise ToolInputError("Arguments differ from the approved quote")
        owner, available, profile = self._identity(receipt["owner"])
        params, original = receipt["parameters"], receipt["payload"]
        config = self._request("GET", _CONFIG, owner, profile)
        quota = self._request("GET", _QUOTA, owner, profile) if params["operation"] == "edit" and params["multi_view"] else None
        urls = ([original["baseImageUrl"]] if params["operation"] == "edit" else []) + original.get("referenceImageUrls", [])
        for url in urls:
            validate_https_url(url)
        body, cost, style_id = self._build(params, config, urls, quota=quota)
        if body != original or cost != receipt["estimated_points"]:
            raise ToolError("Price or model/style configuration changed; request a new quote")
        cap = _number(args["max_points"], "max_points") if "max_points" in args else math.inf
        if cost > cap or cost > available:
            raise ToolError("Current cost exceeds max_points or available balance")
        _, available, _ = self._identity(owner)
        if time.time() >= receipt["expires_at"]:
            raise ToolError("Quote expired during validation; request a new quote")
        if cost > available:
            raise ToolError("Available balance changed before submission")
        attempt = self._path("attempts", quote_id)
        try:
            self._write_new(attempt, {"owner": owner, "quote_id": quote_id, "state": "submission_started", "created_at": time.time()})
        except FileExistsError as exc:
            raise ToolError("Quote already attempted; never resubmit after error or timeout") from exc
        # Exactly one paid POST. Marker remains on every failure, including timeout/1003.
        result = self._request("POST", _SUBMIT, owner, profile, body=body)
        task_id = result.get("taskId") if isinstance(result, dict) else None
        if not isinstance(task_id, str) or not task_id or len(task_id) > 2048 or any(ord(c) < 32 for c in task_id):
            raise ToolError("Submission returned no valid task ID; quote remains consumed")
        manifest = {"schema": 1, "owner": owner, "task_id": task_id, "quote_id": quote_id,
                    "created_at": time.time(), "parameters": params, "style_native_id": style_id,
                    "estimated_points": cost}
        try:
            self._write_new(self._path("tasks", task_id), manifest)
            # A separate receipt links an attempt to its exact opaque task.
            self._write_new(self._path("submitted", quote_id), manifest)
        except (OSError, ToolError):
            raise ToolError(
                f"Submission accepted but local receipt could not be saved: task_id={task_id}, "
                f"quote_id={quote_id}. Keep these IDs; do not resubmit."
            ) from None
        return {"task_id": task_id, "status": "created", "state": "created", "task_type": "image2d",
                "assets": [], "transport": "web_native", "style_native_id": style_id, "submitted": True,
                "quote_id": quote_id, "estimated_points": cost}

    def query(self, task_id, expected_user_id=None):
        if not isinstance(task_id, str) or not task_id:
            return None
        path = self._path("tasks", task_id)
        if not path.is_file():
            return None  # Critically: no account lookup or network for OAuth/unknown jobs.
        manifest = self._read(path)
        if manifest.get("task_id") != task_id:
            raise ToolError("Native image manifest/task mismatch")
        if expected_user_id is not None and _owner(expected_user_id) != manifest["owner"]:
            raise ToolError("Native image manifest belongs to a different account")
        owner, _, profile = self._identity(manifest["owner"])
        result = self._request("GET", _RESULT, owner, profile, query={"taskId": task_id})
        if not isinstance(result, dict) or result.get("taskId") != task_id:
            raise ToolError("Website returned a different image task")
        for field in ("userId", "uniqueUserId", "user_id"):
            if result.get(field) and _owner(result[field]) != owner:
                raise ToolError("Website task belongs to a different account")
        assets = []
        for url in result.get("resultImageUrls", []) or []:
            if not url:
                continue
            url = validate_https_url(url)
            suffix = Path(urlsplit(url).path).suffix.lower()
            fmt = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}.get(suffix)
            if fmt is None:
                raise ToolError("Image result URL has no supported image format")
            assets.append({"format": fmt, "url": url})
        self._identity(owner)
        state = result.get("state")
        if not isinstance(state, str):
            raise ToolError("Image result has no state")
        return {"task_id": task_id, "status": state, "state": state, "task_type": "image2d", "assets": assets,
                "transport": "web_native", "style_native_id": manifest["style_native_id"],
                "parameters": _json_copy(manifest["parameters"]), "progress": result.get("percentage", 0),
                "error": "Website image generation failed" if state == "failed" else None}
