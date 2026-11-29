"""Account-bound recovery for read-only OAuth task queries.

Never submits jobs, uses legacy CLI credentials, or treats cached state as live.
Only explicitly registered or successfully downloaded self-contained GLBs are
served locally. Every read verifies the active OAuth identity and file digest.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import tempfile
from typing import Any
from urllib.parse import urlsplit

from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolError, ToolInputError
from hi3d_studio_mcp.security import safe_filename_stem


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _glb_info(path: Path) -> dict[str, Any]:
    with path.open("rb") as stream:
        header = stream.read(20)
        if len(header) != 20:
            raise ToolInputError("Local recovery requires a complete GLB 2.0 file")
        magic, version, size, chunk_size, chunk_type = struct.unpack("<5I", header)
        if (magic != 0x46546C67 or version != 2 or size != path.stat().st_size
                or chunk_type != 0x4E4F534A or not 0 < chunk_size <= min(size - 20, 16 * 1024 * 1024)):
            raise ToolInputError("Invalid GLB header or length; local recovery refused")
        try:
            doc = json.loads(stream.read(chunk_size))
        except (ValueError, UnicodeError) as exc:
            raise ToolInputError("Invalid GLB JSON; local recovery refused") from exc
        if (not isinstance(doc, dict) or not doc.get("meshes")
                or any(b.get("uri") for b in doc.get("buffers", []))
                or any(i.get("uri") for i in doc.get("images", []))):
            raise ToolInputError("Recovery requires a self-contained GLB with mesh data")
    return {"path": str(path), "format": "GLB", "bytes": size, "sha256": _digest(path)}


def _task_metadata(task: dict[str, Any], task_id: str) -> dict[str, Any]:
    # Do not persist access-bearing URLs, image data, quotes, or arbitrary payloads.
    keys = ("task_type", "status", "stage", "progress", "summary", "created_at", "status_refreshed_at")
    result = {k: task[k] for k in keys if k in task and isinstance(task[k], (str, int, float, type(None)))}
    result["task_id"] = task_id
    url = task.get("model_page_url")
    if isinstance(url, str):
        parsed = urlsplit(url)
        if (parsed.scheme == "https" and parsed.netloc == "www.hi3d.ai"
                and "/3d-model/" in parsed.path and not parsed.query and not parsed.fragment):
            result["model_page_url"] = url
    return result


def gateway_error(exc: ToolError) -> dict[str, Any] | None:
    details = getattr(exc, "details", None)
    if not isinstance(details, dict) or details.get("code") != "GATEWAY_REJECTED":
        return None
    if not re.search(r"\bhttp\s*=\s*(502|503|504)\b", str(details.get("message", ""))):
        return None
    return {k: details[k] for k in ("code", "message", "retryable", "request_id", "trace_id") if k in details}


class TaskRecovery:
    def __init__(self, oauth: Any, ctx: WorkspaceContext) -> None:
        self.oauth = oauth
        self.ctx = ctx

    def account_id(self) -> str:
        account = self.oauth.call_tool("get_account_context", {})
        user_id = account.get("user_id")
        if not isinstance(user_id, str) or not user_id.strip():
            raise ToolError("Cannot verify active OAuth account; cached task recovery refused")
        return user_id

    def _path(self, user_id: str, task_id: str) -> Path:
        digest = lambda value: hashlib.sha256(value.encode()).hexdigest()
        # Validate the complete path before creating directories or reading a manifest.
        return self.ctx.resolve_path(self.ctx.workspace / ".hi3d" / "task-output-cache" / digest(user_id) / (digest(task_id) + ".json"))

    def _check_account(self, expected_user_id: str) -> None:
        if self.account_id() != expected_user_id:
            raise ToolError("OAuth account changed during task recovery; operation refused")

    @staticmethod
    def _check_task_owner(task: dict[str, Any], user_id: str) -> None:
        if task.get("user_id") is not None and task["user_id"] != user_id:
            raise ToolError("Task owner does not match the verified OAuth account")

    def _history_task(self, task_id: str) -> dict[str, Any] | None:
        history = self.oauth.call_tool("list_tasks", {"limit": 50})
        return next((t for t in history.get("tasks", []) if isinstance(t, dict) and t.get("task_id") == task_id), None)

    def remember_model(self, task_id: str, path: Path, task: dict[str, Any] | None = None,
                       *, expected_user_id: str | None = None) -> dict[str, Any]:
        """Explicit registration checks ownership; callers may supply a live owned response."""
        user_id = self.account_id()
        if expected_user_id is not None and user_id != expected_user_id:
            raise ToolError("OAuth account changed before cache registration; operation refused")
        if task is not None and not expected_user_id:
            raise ToolInputError("Live task registration requires its original verified OAuth account")
        if task is None:
            task = self._history_task(task_id)
            if not task or task.get("status") not in ("succeeded", "success", "completed", "done", "finished"):
                raise ToolInputError("Register only a succeeded task present in the active OAuth account history")
        if task.get("task_id") != task_id:
            raise ToolInputError("Local output task ID does not match the requested task")
        self._check_task_owner(task, user_id)
        asset = _glb_info(self.ctx.resolve_path(path, must_exist=True))
        self._check_account(user_id)
        entry = {"schema_version": 1, "user_id": user_id, "task_id": task_id,
                 "registered_at": _now(), "task": _task_metadata(task, task_id), "asset": asset}
        target = self._path(user_id, task_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".write-", dir=target.parent)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(entry, stream, ensure_ascii=False)
            os.replace(tmp, target)
        finally:
            Path(tmp).unlink(missing_ok=True)
        return entry

    def _local(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        try:
            entry = json.loads(self._path(user_id, task_id).read_text())
            if (entry.get("schema_version") != 1 or entry.get("user_id") != user_id
                    or entry.get("task_id") != task_id or entry.get("task", {}).get("task_id") != task_id):
                return None
            asset = entry["asset"]
            path = self.ctx.resolve_path(asset["path"], must_exist=True)
            if asset != _glb_info(path):
                return None
            return entry
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ToolError):
            return None

    def query(self, name: str, task_id: str, *, timeout_s: int, allow_cached: bool = True,
              expected_user_id: str | None = None) -> dict[str, Any]:
        if name not in ("get_task", "get_task_outputs"):
            raise ToolInputError("TaskRecovery accepts read-only task queries only")
        try:
            result = self.oauth.call_tool(name, {"task_id": task_id}, timeout_s=timeout_s)
            if expected_user_id is not None:
                self._check_account(expected_user_id)
                self._check_task_owner(result, expected_user_id)
            return result
        except ToolError as original:
            error = gateway_error(original)
            if error is None or not allow_cached:
                raise
            try:
                user_id = self.account_id()
                if expected_user_id is not None and user_id != expected_user_id:
                    raise ToolError("OAuth account changed during task query; operation refused")
                local = self._local(user_id, task_id)
                try:
                    task = self._history_task(task_id)
                except ToolError:
                    task = None
                if task is None and local is not None:
                    task = local["task"]
                if task is None or (name == "get_task_outputs" and local is None):
                    raise ToolError("No verified local outputs or owned history entry is available")
                self._check_task_owner(task, user_id)
                self._check_account(user_id)
                result = _task_metadata(task, task_id)
                result.update({
                    "view": "task_outputs" if name == "get_task_outputs" else "task",
                    "user_id": user_id, "status_source": "cached", "live_refresh_succeeded": False,
                    "degraded": True, "status_refresh_error": error,
                    "recovery_source": "verified_local_cache" if local else "oauth_history",
                    "recovery_checked_at": _now(), "billing_source": "hi3d_website_subscription",
                    "notice": "Live task refresh failed. Status is cached; local files are SHA-256 verified. No generation was submitted.",
                    "assets": [],
                })
                if local:
                    asset = {**local["asset"], "source": "local_verified"}
                    result.update({"assets": [asset], "model_file": asset["path"],
                                   "saved_files": [asset["path"]], "cache_registered_at": local["registered_at"]})
                return result
            except ToolError as recovery_error:
                raise ToolError(f"{original}\nLocal recovery unavailable: {recovery_error}") from original

    def materialize(self, result: dict[str, Any], args: dict[str, Any], blender: Any) -> dict[str, Any]:
        """Use an already verified local GLB; never fetch a stale remote URL."""
        source = self.ctx.resolve_path(result["model_file"], must_exist=True)
        target = source
        if args.get("out") and (args.get("download") or args.get("auto_load")):
            folder = self.ctx.resolve_optional_out_dir(args["out"])
            stem = safe_filename_stem(str(args.get("name") or result["task_id"]), fallback="asset")
            target = self.ctx.resolve_path(folder / (stem + ".glb"))
            if target.resolve() != source:
                if target.exists():
                    if not target.is_file() or _digest(target) != result["assets"][0]["sha256"]:
                        raise ToolInputError("Output file already exists with different content; it was not overwritten")
                else:
                    created = False
                    try:
                        with target.open("xb") as dest:
                            created = True
                            with source.open("rb") as src:
                                shutil.copyfileobj(src, dest)
                    except Exception:
                        # Only remove our own incomplete exclusive-create destination.
                        if created:
                            target.unlink()
                        raise
        result["model_file"] = str(target)
        result["saved_files"] = [str(target)]
        if args.get("auto_load"):
            result["blender_loaded"] = blender.call("load", {"path": str(target)})
        return result
