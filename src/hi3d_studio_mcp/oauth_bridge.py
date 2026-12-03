"""Official OAuth 2.1 + Streamable HTTP MCP client for https://agent.hi3d.ai/mcp.

Uses the documented public OAuth 2.1 discovery endpoints of agent.hi3d.ai:
  - Dynamic Client Registration (RFC 7591)
  - Authorization Code + PKCE S256 with local 127.0.0.1 loopback callback
  - Automatic refresh_token renewal
  - Secure credential storage in macOS Keychain (never plain-text repo files)

This unlocks the subscription features exclusive to agent.hi3d.ai/mcp:
  - 2D text-to-image, image editing, and dedicated multi-view generation
    (Nano-Banana 2, Nano-Banana-Pro, Seedream v4.5, GPT Image 2)
  - Exact server-side credit quotes (quote_generation / quote_image_generation)
  - Account history (list_tasks) and historical image reuse (source_images)
"""

from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from hi3d_studio_mcp import __version__
from hi3d_studio_mcp.protocol import ToolError
from hi3d_studio_mcp.security import NoRedirectHandler, validate_https_url

AGENT_MCP_URL = "https://agent.hi3d.ai/mcp"
OAUTH_METADATA_URL = "https://agent.hi3d.ai/.well-known/oauth-authorization-server"
KEYCHAIN_SERVICE = "hi3d-studio-mcp-oauth"
KEYCHAIN_ACCOUNT = "agent.hi3d.ai"
DEFAULT_FALLBACK_TOKEN_PATH = Path.home() / ".config" / "hi3d-studio-mcp" / "oauth.json"
DEFAULT_SCOPES = "account:read generation:create task:read"


def _diagnostic_fields(value: Any, depth: int = 0) -> dict[str, Any]:
    """Select bounded correlation metadata; never copy free-form remote content.

    Only data/upstream are traversed, at most two edges (seven objects).
    Fixed key lookups also bound work for wide or cyclic input dictionaries.
    Opaque IDs are not proof of provenance: only these named fields are trusted
    as correlation IDs, with URL/JWT/cookie and non-ASCII syntax excluded.
    """
    if not isinstance(value, dict) or depth > 2:
        return {}
    selected: dict[str, Any] = {}
    for key in ("request_id", "trace_id", "x-request-id", "x-trace-id",
                "request-id", "trace-id", "traceparent", "cf-ray"):
        item = value.get(key)
        if not isinstance(item, str) or not 0 < len(item) <= 128:
            continue
        pattern = r"[A-Za-z0-9][A-Za-z0-9_-]*"
        if key == "traceparent":
            pattern = r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}"
        elif key == "cf-ray":
            pattern = r"[0-9a-fA-F]{16}(?:-[A-Z]{3})?"
        if re.fullmatch(pattern, item):
            selected[key] = item
    for key in ("code", "upstream_code", "http_status", "upstream_http_status"):
        item = value.get(key)
        lower, upper = (100, 599) if "http_status" in key else (-(2**31), 2**31 - 1)
        if type(item) is int and lower <= item <= upper:
            selected[key] = item
        elif key == "code" and item == "GATEWAY_REJECTED":
            selected[key] = item
    if depth < 2:
        for key in ("data", "upstream"):
            nested = _diagnostic_fields(value.get(key), depth + 1)
            if nested:
                selected[key] = nested
    return selected


def _diagnostic_error_text(
    summary: str, *, status: Any = None, headers: Any = None,
    rpc: Any = None, details: Any = None,
) -> str:
    """Render selected metadata in the text that the MCP error boundary emits."""
    diagnostics = _diagnostic_fields({"http_status": status})
    # HTTP headers can contribute only correlation IDs, never body codes/data.
    selected_headers = _diagnostic_fields(headers)
    for key in ("code", "upstream_code", "http_status", "upstream_http_status", "data", "upstream"):
        selected_headers.pop(key, None)
    for key, fields in (("headers", selected_headers),
                        ("rpc", _diagnostic_fields(rpc)),
                        ("tool", _diagnostic_fields(details))):
        if fields:
            diagnostics[key] = fields
    return summary + "\nDiagnostics: " + json.dumps(diagnostics, sort_keys=True)


class OAuthToolError(ToolError):
    """Remote tool failure with structured details for narrowly scoped recovery."""

    def __init__(
        self, name: str, details: dict[str, Any], text: str, *,
        transport: dict[str, Any] | None = None,
    ) -> None:
        # Preserve historical service text and recovery details. Only the new
        # diagnostics block is sanitized; this is not a sanitizer for that text.
        transport = transport if isinstance(transport, dict) else {}
        super().__init__(_diagnostic_error_text(
            f"Hi3D OAuth tool '{name}' failed: {text}", status=transport.get("http_status"),
            headers=transport.get("headers"), details=details,
        ))
        self.tool_name = name
        self.details = details


class KeychainTokenStore:
    """Stores OAuth client & token JSON securely in macOS Keychain or a 0600 file fallback."""

    def __init__(
        self,
        service: str = KEYCHAIN_SERVICE,
        account: str = KEYCHAIN_ACCOUNT,
        *,
        fallback_path: Path | None = None,
        security_bin: str = "/usr/bin/security",
    ) -> None:
        self._service = service
        self._account = account
        self._fallback_path = fallback_path or DEFAULT_FALLBACK_TOKEN_PATH
        self._security_bin = security_bin

    def _use_keychain(self) -> bool:
        return sys.platform == "darwin" and Path(self._security_bin).is_file()

    @property
    def storage_description(self) -> str:
        if self._use_keychain():
            return f"macOS Keychain ({self._service})"
        return f"local file ({self._fallback_path})"

    def load(self) -> dict[str, Any] | None:
        if not self._use_keychain():
            return self._load_file()
        proc = subprocess.run(
            [
                self._security_bin,
                "find-generic-password",
                "-s",
                self._service,
                "-a",
                self._account,
                "-w",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            return None
        raw = proc.stdout.strip()
        if not raw:
            return None
        # macOS security may hex-encode strings containing non-ASCII or newlines
        if len(raw) % 2 == 0 and all(c in "0123456789abcdefABCDEF" for c in raw):
            try:
                raw = bytes.fromhex(raw).decode("utf-8")
            except Exception:  # noqa: BLE001
                pass
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None

    def save(self, data: dict[str, Any]) -> None:
        if not self._use_keychain():
            self._save_file(data)
            return
        payload = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
        proc = subprocess.run(
            [
                self._security_bin,
                "add-generic-password",
                "-U",
                "-s",
                self._service,
                "-a",
                self._account,
                "-w",
                payload,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            raise ToolError(f"Failed to save OAuth token to macOS Keychain: {proc.stderr.strip()}")

    def delete(self) -> bool:
        if not self._use_keychain():
            return self._delete_file()
        proc = subprocess.run(
            [
                self._security_bin,
                "delete-generic-password",
                "-s",
                self._service,
                "-a",
                self._account,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode == 0

    def _load_file(self) -> dict[str, Any] | None:
        if not self._fallback_path.is_file():
            return None
        try:
            raw = self._fallback_path.read_text(encoding="utf-8").strip()
            if not raw:
                return None
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def _save_file(self, data: dict[str, Any]) -> None:
        payload = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
        parent = self._fallback_path.parent
        parent.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            try:
                os.chmod(parent, 0o700)
            except OSError:
                pass
        tmp_path: Path | None = None
        try:
            fd, raw_tmp = tempfile.mkstemp(prefix=".oauth_", suffix=".tmp", dir=str(parent))
            tmp_path = Path(raw_tmp)
            if os.name == "posix":
                os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_path, self._fallback_path)
            tmp_path = None
            if os.name == "posix":
                os.chmod(self._fallback_path, 0o600)
        except OSError as exc:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise ToolError(f"Failed to save OAuth token to {self._fallback_path}: {exc}") from exc

    def _delete_file(self) -> bool:
        if not self._fallback_path.is_file():
            return False
        try:
            self._fallback_path.unlink()
            return True
        except OSError:
            return False


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body_json: dict[str, Any] | None = None,
    body_form: dict[str, str] | None = None,
    timeout_s: int = 60,
) -> tuple[int, dict[str, str], bytes]:
    safe_url = validate_https_url(url)
    req_headers = {"User-Agent": f"hi3d-studio-mcp/{__version__}"}
    if headers:
        req_headers.update(headers)
    data: bytes | None = None
    if body_json is not None:
        data = json.dumps(body_json).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif body_form is not None:
        data = urllib.parse.urlencode(body_form).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

    req = urllib.request.Request(safe_url, data=data, headers=req_headers, method=method)
    opener = urllib.request.build_opener(NoRedirectHandler())
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp_headers, resp.read()
    except urllib.error.HTTPError as exc:
        try:
            if 300 <= exc.code < 400:
                location = exc.headers.get("Location") if exc.headers else None
                raise ToolError(
                    f"Blocked HTTP {exc.code} redirect from {safe_url}"
                    + (f" to {location}" if location else "")
                ) from exc
            resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            return exc.code, resp_headers, exc.read()
        finally:
            exc.close()
    except urllib.error.URLError as exc:
        raise ToolError(f"Network error contacting {safe_url}: {exc.reason}") from exc


def _parse_mcp_http_payload(content_type: str, raw: bytes) -> dict[str, Any]:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return {}
    if "text/event-stream" in content_type.lower() or text.startswith("event:") or text.startswith("data:"):
        last_msg: dict[str, Any] | None = None
        for line in text.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if not chunk or chunk == "[DONE]":
                    continue
                try:
                    parsed = json.loads(chunk)
                    if isinstance(parsed, dict):
                        last_msg = parsed
                except json.JSONDecodeError:
                    continue
        if last_msg is not None:
            return last_msg
        raise ToolError(f"Unparseable SSE response from agent.hi3d.ai/mcp: {text[:400]}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ToolError(f"Invalid JSON from agent.hi3d.ai/mcp: {text[:400]}") from exc


class Hi3DOAuthBridge:
    """Official OAuth 2.1 + Streamable HTTP client for agent.hi3d.ai/mcp."""

    def __init__(
        self,
        *,
        store: KeychainTokenStore | None = None,
        mcp_url: str = AGENT_MCP_URL,
        metadata_url: str = OAUTH_METADATA_URL,
    ) -> None:
        self._store = store or KeychainTokenStore()
        self._mcp_url = mcp_url
        self._metadata_url = metadata_url
        self._session_id: str | None = None
        self._rpc_id = 0
        self._lock = threading.Lock()

    def discover_metadata(self) -> dict[str, Any]:
        status, _, raw = _http_json(self._metadata_url, timeout_s=20)
        if status != 200:
            raise ToolError(f"OAuth metadata discovery failed (HTTP {status}).")
        meta = json.loads(raw.decode("utf-8"))
        if not isinstance(meta, dict):
            raise ToolError("OAuth metadata discovery returned an invalid payload.")
        for key in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
            val = meta.get(key)
            if val is not None:
                meta[key] = validate_https_url(str(val))
        return meta

    def status(self) -> dict[str, Any]:
        data = self._store.load()
        if not data or not data.get("access_token"):
            return {
                "authenticated": False,
                "endpoint": self._mcp_url,
                "hint": "Run `oauth_login` to authorize agent.hi3d.ai/mcp with your Hi3D subscription account.",
            }
        expires_at = float(data.get("expires_at") or 0)
        now = time.time()
        return {
            "authenticated": True,
            "endpoint": self._mcp_url,
            "client_id": data.get("client_id"),
            "has_refresh_token": bool(data.get("refresh_token")),
            "expires_in_seconds": max(0, int(expires_at - now)) if expires_at else None,
            "expired": bool(expires_at and now >= expires_at - 30),
            "scope": data.get("scope"),
        }

    def logout(self) -> dict[str, Any]:
        self._session_id = None
        deleted = self._store.delete()
        return {"logged_out": True, "keychain_entry_removed": deleted}

    def login(self, *, open_browser: bool = True, timeout_s: int = 180) -> dict[str, Any]:
        """Execute official OAuth 2.1 Authorization Code + PKCE S256 login via loopback callback."""
        meta = self.discover_metadata()
        auth_endpoint = validate_https_url(str(meta.get("authorization_endpoint") or ""))
        token_endpoint = validate_https_url(str(meta.get("token_endpoint") or ""))
        reg_endpoint = validate_https_url(str(meta.get("registration_endpoint") or ""))

        # Start ephemeral local callback server
        captured: dict[str, Any] = {}
        done_event = threading.Event()

        class CallbackHandler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                captured["code"] = (qs.get("code") or [None])[0]
                captured["state"] = (qs.get("state") or [None])[0]
                captured["error"] = (qs.get("error") or [None])[0]
                captured["error_description"] = (qs.get("error_description") or [None])[0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                ok_html = (
                    "<html><body style='font-family:system-ui;padding:32px'>"
                    "<h2>Hi3D Studio MCP Authorized</h2>"
                    "<p>You can close this tab and return to your MCP client.</p>"
                    "</body></html>"
                )
                self.wfile.write(ok_html.encode("utf-8"))
                done_event.set()

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        server = HTTPServer(("127.0.0.1", 0), CallbackHandler)
        server_started = False
        try:
            port = server.server_address[1]
            redirect_uri = f"http://127.0.0.1:{port}/callback"

            # Dynamic Client Registration (RFC 7591)
            reg_status, _, reg_raw = _http_json(
                reg_endpoint,
                method="POST",
                body_json={
                    "client_name": "Hi3D Studio MCP",
                    "redirect_uris": [redirect_uri],
                    "grant_types": ["authorization_code", "refresh_token"],
                    "response_types": ["code"],
                    "token_endpoint_auth_method": "none",
                },
                timeout_s=20,
            )
            if reg_status not in (200, 201):
                raise ToolError(
                    f"OAuth Dynamic Client Registration failed (HTTP {reg_status}): "
                    f"{reg_raw.decode('utf-8', errors='replace')[:400]}"
                )
            reg_data = json.loads(reg_raw.decode("utf-8"))
            client_id = reg_data.get("client_id")
            if not client_id:
                raise ToolError("OAuth registration succeeded but returned no client_id.")

            # PKCE S256
            code_verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
            digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
            code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
            state = secrets.token_urlsafe(24)

            query = urllib.parse.urlencode(
                {
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "scope": DEFAULT_SCOPES,
                    "state": state,
                    "code_challenge": code_challenge,
                    "code_challenge_method": "S256",
                    "resource": self._mcp_url,
                },
                quote_via=urllib.parse.quote,
            )
            authorize_url = f"{auth_endpoint}?{query}"

            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            server_started = True
            print(f"OAUTH_AUTHORIZE_URL: {authorize_url}", file=sys.stderr, flush=True)
            if open_browser:
                opened = False
                if sys.platform == "darwin":
                    try:
                        subprocess.Popen(["open", authorize_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        opened = True
                    except Exception:
                        pass
                if not opened:
                    webbrowser.open(authorize_url)
            if not done_event.wait(timeout=timeout_s):
                raise ToolError(
                    f"OAuth browser authorization timed out after {timeout_s}s. "
                    f"Authorize manually at: {authorize_url}"
                )
        finally:
            if server_started:
                server.shutdown()
            server.server_close()

        if captured.get("error"):
            raise ToolError(
                f"OAuth authorization rejected: {captured['error']} "
                f"({captured.get('error_description') or ''})"
            )
        if captured.get("state") != state or not captured.get("code"):
            raise ToolError("OAuth callback state mismatch or missing authorization code.")

        tok_status, _, tok_raw = _http_json(
            token_endpoint,
            method="POST",
            body_form={
                "grant_type": "authorization_code",
                "code": captured["code"],
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": code_verifier,
                "resource": self._mcp_url,
            },
            timeout_s=30,
        )
        if tok_status != 200:
            raise ToolError(
                f"OAuth token exchange failed (HTTP {tok_status}): "
                f"{tok_raw.decode('utf-8', errors='replace')[:400]}"
            )
        tok = json.loads(tok_raw.decode("utf-8"))
        expires_in = float(tok.get("expires_in") or 3600)
        stored = {
            "client_id": client_id,
            "token_endpoint": token_endpoint,
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token"),
            "scope": tok.get("scope", DEFAULT_SCOPES),
            "expires_at": time.time() + expires_in,
        }
        self._store.save(stored)
        self._session_id = None
        return {
            "authenticated": True,
            "endpoint": self._mcp_url,
            "scope": stored["scope"],
            "has_refresh_token": bool(stored["refresh_token"]),
            "expires_in_seconds": int(expires_in),
            "storage": self._store.storage_description,
        }

    def _get_access_token(self) -> str:
        data = self._store.load()
        if not data or not data.get("access_token"):
            raise ToolError(
                "OAuth bridge to agent.hi3d.ai/mcp is not authorized yet. "
                "Call `oauth_login` once to sign in via your browser."
            )
        expires_at = float(data.get("expires_at") or 0)
        if expires_at and time.time() >= expires_at - 60:
            refresh_token = data.get("refresh_token")
            if refresh_token:
                data = self._refresh(data)
            else:
                raise ToolError("OAuth access token expired and no refresh_token is available. Run `oauth_login`.")
        return str(data["access_token"])

    def _refresh(self, data: dict[str, Any]) -> dict[str, Any]:
        raw_endpoint = data.get("token_endpoint") or self.discover_metadata().get("token_endpoint")
        token_endpoint = validate_https_url(str(raw_endpoint or ""))
        status, _, raw = _http_json(
            token_endpoint,
            method="POST",
            body_form={
                "grant_type": "refresh_token",
                "refresh_token": data["refresh_token"],
                "client_id": data["client_id"],
            },
            timeout_s=30,
        )
        if status != 200:
            raise ToolError(
                f"OAuth token refresh failed (HTTP {status}). Run `oauth_login` to reconnect."
            )
        tok = json.loads(raw.decode("utf-8"))
        expires_in = float(tok.get("expires_in") or 3600)
        updated = {
            **data,
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token") or data.get("refresh_token"),
            "expires_at": time.time() + expires_in,
        }
        self._store.save(updated)
        return updated

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    def _notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        token = self._get_access_token()
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-03-26",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        try:
            _http_json(self._mcp_url, method="POST", headers=headers, body_json=payload, timeout_s=15)
        except Exception:  # noqa: BLE001 — notifications are best-effort
            pass

    def _rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: int = 120,
        _retry_session: bool = True,
    ) -> dict[str, Any]:
        token = self._get_access_token()
        # A paid submission must never be replayed after an ambiguous response.
        paid_submission = method == "tools/call" and str((params or {}).get("name", "")).startswith("create_")
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-03-26",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id

        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": method,
            "params": params or {},
        }
        status, resp_headers, raw = _http_json(
            self._mcp_url,
            method="POST",
            headers=headers,
            body_json=payload,
            timeout_s=timeout_s,
        )
        # Respect rate limits (HTTP 429 / 503) with exponential backoff + Retry-After header
        backoff_s = 5.0
        for _ in range(0 if paid_submission else 4):
            if status not in (429, 503):
                break
            ra = resp_headers.get("retry-after")
            wait_s = backoff_s
            if ra:
                try:
                    wait_s = max(wait_s, float(ra))
                except ValueError:
                    pass
            time.sleep(min(wait_s, 60.0))
            backoff_s *= 2.0
            status, resp_headers, raw = _http_json(
                self._mcp_url,
                method="POST",
                headers=headers,
                body_json=payload,
                timeout_s=timeout_s,
            )
        if status == 401 and not paid_submission:
            # Retry once after token refresh
            stored = self._store.load()
            if stored and stored.get("refresh_token"):
                refreshed = self._refresh(stored)
                headers["Authorization"] = f"Bearer {refreshed['access_token']}"
                status, resp_headers, raw = _http_json(
                    self._mcp_url,
                    method="POST",
                    headers=headers,
                    body_json=payload,
                    timeout_s=timeout_s,
                )
        if status in (400, 404) and paid_submission:
            # Invalidate for the next explicit call; never replay this submission.
            self._session_id = None
        if status in (400, 404) and self._session_id is not None and _retry_session and method != "initialize" and not paid_submission:
            # Remote MCP session expired — reinitialize cleanly and retry once
            self._session_id = None
            self._ensure_session()
            return self._rpc(method, params, timeout_s=timeout_s, _retry_session=False)
        if status not in (200, 202):
            raise ToolError(_diagnostic_error_text(
                f"agent.hi3d.ai/mcp returned HTTP {status}: "
                f"{raw.decode('utf-8', errors='replace')[:500]}",
                status=status, headers=resp_headers,
            ))
        if "mcp-session-id" in resp_headers:
            self._session_id = resp_headers["mcp-session-id"]
        try:
            msg = _parse_mcp_http_payload(resp_headers.get("content-type", ""), raw)
        except ToolError as exc:
            raise ToolError(_diagnostic_error_text(
                str(exc), status=status, headers=resp_headers,
            )) from None
        if "error" in msg:
            err = msg["error"]
            raise ToolError(_diagnostic_error_text(
                f"agent.hi3d.ai/mcp error {err.get('code')}: {err.get('message')}",
                status=status, headers=resp_headers, rpc=err,
            ))
        result = msg.get("result", msg)
        if isinstance(result, dict) and result.get("isError"):
            result = dict(result)
            # Overwrite any upstream field of this name; it is local transport
            # metadata only, filtered again before rendering an exception.
            result["_studio_error_transport"] = {
                "http_status": status, "headers": _diagnostic_fields(resp_headers),
            }
        return result

    def _ensure_session(self) -> None:
        if self._session_id is not None:
            return
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "hi3d-studio-mcp", "version": __version__},
            },
            timeout_s=30,
            _retry_session=False,
        )
        self._notify("notifications/initialized")

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, *, timeout_s: int = 180) -> dict[str, Any]:
        with self._lock:
            self._ensure_session()
            res = self._rpc(
                "tools/call",
                {"name": name, "arguments": arguments or {}},
                timeout_s=timeout_s,
            )
        if res.get("isError"):
            texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
            details = res.get("structuredContent")
            if not isinstance(details, dict) or not details:
                details = {}
                for text in texts:
                    try:
                        decoded = json.loads(text)
                        if isinstance(decoded, dict):
                            details = decoded
                            break
                    except (ValueError, TypeError):
                        continue
            raise OAuthToolError(
                name, details, ' '.join(texts).strip(),
                transport=res.get("_studio_error_transport"),
            )
        parsed: dict[str, Any] = {"raw_content": res.get("content", [])}
        structured = res.get("structuredContent")
        texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
        images = [c for c in res.get("content", []) if c.get("type") == "image"]
        if isinstance(structured, dict) and structured:
            parsed = dict(structured)
        elif texts:
            joined = "\n".join(texts).strip()
            decoded = None
            try:
                decoded = json.loads(joined)
            except json.JSONDecodeError:
                # Some endpoints (e.g. get_task / get_task_outputs) return a JSON text block plus extra note blocks
                notes: list[str] = []
                for t in texts:
                    ts = t.strip()
                    if decoded is None:
                        try:
                            cand = json.loads(ts)
                            if isinstance(cand, dict):
                                decoded = cand
                                continue
                        except json.JSONDecodeError:
                            pass
                    if ts:
                        notes.append(ts)
                if isinstance(decoded, dict) and notes:
                    decoded["_notes"] = notes
            if isinstance(decoded, dict):
                parsed = decoded
            elif decoded is not None:
                parsed = {"result": decoded}
            else:
                parsed = {"text": joined}
        if images:
            parsed["_images"] = images
        parsed["billing_source"] = "main_site_personal_points"
        return parsed

    def upload_local_image(self, path: Path) -> str:
        """Read a local image (<= 10 MiB) and upload it via agent.hi3d.ai/mcp `upload_input`."""
        raw = path.read_bytes()
        if len(raw) > 10 * 1024 * 1024:
            raise ToolError(f"Image exceeds 10 MiB OAuth upload limit: {path} ({len(raw)} bytes)")
        mime, _ = mimetypes.guess_type(str(path))
        if mime not in ("image/png", "image/jpeg", "image/webp"):
            ext = path.suffix.lower()
            mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(ext)
        if not mime:
            raise ToolError(f"Unsupported image format for upload_input: {path.suffix} (use png/jpg/webp)")
        b64 = base64.b64encode(raw).decode("ascii")
        res = self.call_tool("upload_input", {"image_base64": b64, "mime_type": mime}, timeout_s=90)
        token = res.get("file_token") or (res.get("data") or {}).get("file_token")
        if not token:
            raise ToolError(f"upload_input did not return file_token: {res}")
        return str(token)
