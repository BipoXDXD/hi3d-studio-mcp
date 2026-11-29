"""Security helpers (stdlib-only): filename sanitization, HTTPS SSRF validation, safe downloads."""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
import re
import socket
import tempfile
import urllib.error
import urllib.parse
import urllib.request

from hi3d_studio_mcp import __version__
from hi3d_studio_mcp.protocol import ToolError

_INVALID_STEM_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 3
_CHUNK_SIZE = 64 * 1024


def safe_filename_stem(raw: str, fallback: str = "asset") -> str:
    """Sanitize an untrusted filename stem against path traversal and invalid OS characters."""
    if not isinstance(raw, str):
        return fallback
    cleaned = raw.replace("\x00", "").strip()
    if not cleaned:
        return fallback
    # Replace path separators and any disallowed characters with underscores
    cleaned = cleaned.replace("/", "_").replace("\\", "_")
    cleaned = _INVALID_STEM_CHARS.sub("_", cleaned)
    # Collapse any parent-directory sequences (`..`) repeatedly
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "_")
    cleaned = cleaned.strip("._- ")
    if len(cleaned) > 120:
        cleaned = cleaned[:120].rstrip("._- ")
    if not cleaned:
        return fallback
    base_upper = cleaned.split(".", 1)[0].upper()
    if base_upper in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def _validate_ip_address(addr: str) -> None:
    """Reject any IP address that is not strictly global/public."""
    host_part = addr.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(host_part)
    except ValueError as exc:
        raise ToolError(f"Invalid IP address resolved from URL: {addr!r}") from exc

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise ToolError(f"Blocked non-global IP address in URL: {ip}")


def validate_https_url(url: str) -> str:
    """Validate that `url` is a public HTTPS URL (port 443/default, no userinfo, public DNS IPs)."""
    if not isinstance(url, str):
        raise ToolError("URL must be a string")
    cleaned = url.strip()
    if not cleaned:
        raise ToolError("URL cannot be empty")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in cleaned):
        raise ToolError("URL contains invalid whitespace or control characters")

    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() != "https":
        raise ToolError(f"Only https:// URLs are allowed (got scheme {parsed.scheme!r})")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ToolError("URLs containing userinfo credentials are not allowed")

    hostname = parsed.hostname
    if not hostname:
        raise ToolError("URL must include a non-empty hostname")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ToolError(f"Invalid port in URL: {exc}") from exc
    if port not in (None, 443):
        raise ToolError(f"Only standard HTTPS port 443 is allowed (got port {port})")

    # Reject literal non-public IP hosts immediately without needing DNS
    try:
        ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        pass
    else:
        _validate_ip_address(hostname)
        return cleaned

    try:
        infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ToolError(f"Failed to resolve hostname {hostname!r}: {exc}") from exc

    if not infos:
        raise ToolError(f"Hostname {hostname!r} did not resolve to any IP address")

    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        _validate_ip_address(str(sockaddr[0]))

    return cleaned


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevents urllib from blindly following redirects without re-validating targets."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


def download_https_file(
    url: str,
    dest: Path,
    *,
    max_bytes: int = 512 * 1024 * 1024,
    timeout_s: int = 120,
) -> Path:
    """Safely download a public HTTPS URL with validated redirects, byte cap, and atomic replace."""
    current_url = validate_https_url(url)
    dest_path = Path(dest)
    opener = urllib.request.build_opener(NoRedirectHandler())
    headers = {"User-Agent": f"hi3d-studio-mcp/{__version__}"}

    redirects = 0
    while True:
        req = urllib.request.Request(current_url, headers=headers, method="GET")
        try:
            resp = opener.open(req, timeout=timeout_s)
        except urllib.error.HTTPError as exc:
            try:
                if exc.code in _REDIRECT_CODES:
                    location = exc.headers.get("Location") if exc.headers else None
                    if not location:
                        raise ToolError(f"HTTP {exc.code} redirect without Location header") from exc
                    redirects += 1
                    if redirects > _MAX_REDIRECTS:
                        raise ToolError(f"Too many redirects while downloading (max {_MAX_REDIRECTS})") from exc
                    next_url = urllib.parse.urljoin(current_url, location)
                    current_url = validate_https_url(next_url)
                    continue
                raise ToolError(f"HTTPS download failed (HTTP {exc.code}) for {current_url}") from exc
            finally:
                exc.close()
        except urllib.error.URLError as exc:
            raise ToolError(f"Network error downloading {current_url}: {exc.reason}") from exc

        tmp_path: Path | None = None
        try:
            with resp:
                content_length = resp.headers.get("Content-Length") if resp.headers else None
                if content_length is not None:
                    try:
                        declared_size = int(content_length.strip())
                    except ValueError:
                        declared_size = -1
                    if declared_size > max_bytes:
                        raise ToolError(
                            f"Remote file size ({declared_size} bytes) exceeds limit ({max_bytes} bytes)"
                        )

                dest_path.parent.mkdir(parents=True, exist_ok=True)
                fd, raw_tmp = tempfile.mkstemp(prefix=".hi3d_dl_", suffix=".tmp", dir=str(dest_path.parent))
                tmp_path = Path(raw_tmp)
                total = 0
                with os.fdopen(fd, "wb") as out_f:
                    while True:
                        chunk = resp.read(_CHUNK_SIZE)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            raise ToolError(f"Downloaded file exceeded max_bytes limit ({max_bytes} bytes)")
                        out_f.write(chunk)
                os.replace(tmp_path, dest_path)
                tmp_path = None
                return dest_path
        except ToolError:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise
        except Exception as exc:  # noqa: BLE001
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise ToolError(f"Failed while saving downloaded file to {dest_path}: {exc}") from exc
