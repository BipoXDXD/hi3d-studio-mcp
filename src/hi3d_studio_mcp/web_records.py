"""Read completed subscription records independently of the CLI's task endpoint.

Uses the selected CLI web session in memory. Never writes credentials, renews
sessions, follows redirects with credentials, or calls a mutating endpoint.
"""
from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .protocol import ToolError

RECORD_ENDPOINT = "https://www.hi3d.ai/aigc/api/generate/user/record-pre-sign-flat"


class RecordIdentityError(ToolError):
    """Never treat a mismatching task or account as a successful fallback."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _owner(value: Any) -> str:
    return str(value or "").removeprefix("c_")


def _https(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlsplit(value)
    return parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username and not parsed.password


def _web_profile(name: str, expected_user_id: str) -> dict[str, Any]:
    config_dir = Path(os.environ.get("HI3D_CONFIG_DIR") or Path.home() / ".hi3d")
    try:
        profile = json.loads((config_dir / "config.json").read_text())["profiles"][name]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ToolError("Cannot read the selected Hi3D web profile") from exc
    if not isinstance(profile, dict) or profile.get("mode") != "web":
        raise ToolError("Record lookup requires a web subscription profile")
    if not expected_user_id or _owner(profile.get("userId")) != _owner(expected_user_id):
        raise RecordIdentityError("Web profile identity changed before record lookup")
    if not profile.get("cookie"):
        raise ToolError("Record lookup requires an authenticated web session")
    if str(profile.get("webBase") or "https://www.hi3d.ai").rstrip("/") != "https://www.hi3d.ai":
        raise ToolError("Record lookup supports only the official Hi3D website")
    # Return only web-session fields; never use Open Platform credentials.
    return {k: profile.get(k) for k in ("cookie", "token", "webId")}


def normalize_record(record: Any, task_id: str, expected_user_id: str) -> dict[str, Any]:
    if not isinstance(record, dict) or record.get("generateId") != task_id:
        raise RecordIdentityError("Record lookup did not return the requested task")
    if not _owner(expected_user_id) or _owner(record.get("uniqueUserId")) != _owner(expected_user_id):
        raise RecordIdentityError("Record owner does not match the active CLI account")
    if record.get("target") != "model3d" or not _https(record.get("model3DGlbUrl")):
        raise ToolError("Record lookup did not return a completed GLB model")
    cover = record.get("imageResize512Url") or record.get("imageResize200Url") or record.get("url")
    return {
        "task_id": task_id, "state": "success", "progress": 100,
        "id": record.get("itemId"), "url": record["model3DGlbUrl"],
        "cover_url": cover if _https(cover) else None,
        "faces": record.get("numFaces"), "vertices": record.get("numVertices"),
        "textured": record.get("whetherTex"), "resolution": record.get("voxelResolution"),
        "version": record.get("version"), "model_type": record.get("modelType"),
        "query_source": "studio_live_record", "cache_used": False,
        "fallback_reason": "BATCH_RESULT_SERVER_ERROR", "raw": record,
    }


def read_completed_record(task_id: str, *, profile_name: str, expected_user_id: str) -> dict[str, Any]:
    profile = _web_profile(profile_name, expected_user_id)
    headers = {
        "accept": "application/json", "appid": "20009406", "entry-type": "main",
        "web-id": profile.get("webId") or "", "tz": os.environ.get("TZ", "UTC"),
        "accept-language": "en-US", "user-agent": "hi3d-studio-mcp/1.2.0",
        "cookie": profile["cookie"],
    }
    if profile.get("token"):
        headers["token"] = profile["token"]
    request = Request(RECORD_ENDPOINT + "?" + urlencode({"recordId": task_id}), headers=headers, method="GET")
    try:
        with build_opener(_NoRedirect()).open(request, timeout=30) as response:
            raw = response.read(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024:
            raise ToolError("Hi3D record response is too large")
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        payload = json.loads(raw)
    except HTTPError as exc:
        code = exc.code
        exc.close()
        raise ToolError(f"Hi3D record read returned HTTP {code}") from None
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise ToolError("Hi3D record read failed") from None
    if not isinstance(payload, dict) or payload.get("code") != 200:
        raise ToolError("Hi3D record read did not return success")
    return normalize_record(payload.get("data"), task_id, expected_user_id)
