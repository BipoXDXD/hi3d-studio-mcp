"""Persistent headless Blender 5.3+ worker driver.

Spawns Blender in background mode (`blender -b --factory-startup --disable-autoexec
-noaudio --python blender_executor.py`) and communicates over a dedicated prefixed
JSON-line protocol (`HI3D_STUDIO:`), keeping the `.blend` session hot across tool calls
with automatic crash recovery and clean process shutdown.
"""

from __future__ import annotations

import atexit
from dataclasses import dataclass
import json
import os
import queue
from pathlib import Path
import shutil
import subprocess
import threading
import time
from typing import Any

from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolError

PROTO_PREFIX = "HI3D_STUDIO:"
EXECUTOR_PATH = Path(__file__).resolve().parent / "blender_executor.py"

WELL_KNOWN_BLENDER_PATHS = (
    "/Applications/Blender.app/Contents/MacOS/Blender",
    "/opt/homebrew/bin/blender",
    "/usr/local/bin/blender",
    "/usr/bin/blender",
)


@dataclass(frozen=True)
class BlenderBackend:
    kind: str  # "app" | "python"
    path: str
    version: str
    source: str


def detect_blender_backends() -> list[BlenderBackend]:
    """Discover installed Blender apps or Python `bpy` interpreters."""
    found: list[BlenderBackend] = []
    seen: set[str] = set()

    pinned = os.environ.get("HI3D_BLENDER", "").strip()
    candidates: list[tuple[str, str, str]] = []
    if pinned:
        if pinned.startswith("app:"):
            candidates.append(("app", pinned[4:], "env"))
        elif pinned.startswith("python:"):
            candidates.append(("python", pinned[7:], "env"))
        elif Path(pinned).exists():
            candidates.append(("app", pinned, "env"))

    on_path = shutil.which("blender")
    if on_path:
        candidates.append(("app", on_path, "path"))
    for p in WELL_KNOWN_BLENDER_PATHS:
        if Path(p).is_file():
            candidates.append(("app", p, "well-known"))

    # Also inspect managed bpy envs created by hi3d-cli if present
    managed_root = Path(os.environ.get("HI3D_BLENDER_HOME", Path.home() / ".hi3d" / "blender")) / "envs"
    if managed_root.is_dir():
        for py in sorted(managed_root.glob("*/bin/python*")):
            if py.is_file() and os.access(py, os.X_OK):
                candidates.append(("python", str(py), "managed"))

    for kind, path_str, source in candidates:
        real = str(Path(path_str).resolve())
        if real in seen:
            continue
        seen.add(real)
        ver = _probe_version(kind, path_str)
        if ver:
            found.append(BlenderBackend(kind=kind, path=path_str, version=ver, source=source))

    return found


def _probe_version(kind: str, path_str: str) -> str | None:
    try:
        if kind == "app":
            proc = subprocess.run(
                [path_str, "--version"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0 and proc.stdout:
                first = proc.stdout.strip().splitlines()[0]
                return first.replace("Blender ", "").strip()
        else:
            proc = subprocess.run(
                [path_str, "-c", "import bpy; print(bpy.app.version_string)"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip().splitlines()[-1]
    except Exception:  # noqa: BLE001
        return None
    return None


class BlenderDriver:
    """Thread-safe controller for a persistent headless Blender executor subprocess."""

    def __init__(self, ctx: WorkspaceContext) -> None:
        self._ctx = ctx
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._backend: BlenderBackend | None = None
        self._req_id = 0
        self._stderr_tail: list[str] = []
        self._stderr_thread: threading.Thread | None = None
        self._stdout_packets: queue.Queue[str | None] = queue.Queue()
        self._session_opened = False
        atexit.register(self.stop)

    def status(self) -> dict[str, Any]:
        backends = detect_blender_backends()
        chosen = backends[0] if backends else None
        return {
            "ready": chosen is not None,
            "backend": (
                {
                    "kind": chosen.kind,
                    "path": chosen.path,
                    "blender": chosen.version,
                    "source": chosen.source,
                }
                if chosen
                else None
            ),
            "candidates": [
                {"kind": b.kind, "path": b.path, "blender": b.version, "source": b.source}
                for b in backends
            ],
            "executor_running": self._is_alive(),
            "workspace": str(self._ctx.workspace),
            "session_file": str(self._ctx.session_file),
            "session_exists": self._ctx.session_file.is_file(),
            "checkpoints_dir": str(self._ctx.checkpoints_dir),
            "scripts_enabled": self._ctx.allow_scripts,
        }

    def _is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _drain_stderr(self, stream: Any) -> None:
        try:
            for line in stream:
                text = line.rstrip()
                if text:
                    self._stderr_tail.append(text)
                    if len(self._stderr_tail) > 80:
                        self._stderr_tail = self._stderr_tail[-80:]
        except Exception:  # noqa: BLE001
            return

    @staticmethod
    def _drain_stdout(stream: Any, packets: queue.Queue[str | None]) -> None:
        try:
            for line in stream:
                if line.startswith(PROTO_PREFIX):
                    packets.put(line)
        finally:
            packets.put(None)

    def _start_locked(self) -> None:
        if self._is_alive():
            return
        backends = detect_blender_backends()
        if not backends:
            raise ToolError(
                "No Blender 4.2+ installation or managed bpy environment found. "
                "Install Blender (`brew install --cask blender`) or set HI3D_BLENDER."
            )
        backend = backends[0]
        self._backend = backend
        self._stderr_tail = []

        src_root = str(Path(__file__).resolve().parent.parent)
        env = os.environ.copy()
        existing_pp = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{src_root}{os.pathsep}{existing_pp}" if existing_pp else src_root

        if backend.kind == "app":
            cmd = [
                backend.path,
                "-b",
                "--factory-startup",
                "--disable-autoexec",
                "-noaudio",
                "--python",
                str(EXECUTOR_PATH),
                "--",
                "--channel",
                "stdio",
            ]
        else:
            cmd = [backend.path, str(EXECUTOR_PATH), "--channel", "stdio"]

        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr,
            args=(self._proc.stderr,),
            daemon=True,
        )
        self._stderr_thread.start()
        self._stdout_packets = queue.Queue()
        threading.Thread(
            target=self._drain_stdout,
            args=(self._proc.stdout, self._stdout_packets),
            daemon=True,
        ).start()

        # Wait for ready handshake event
        ready = self._read_packet_locked(timeout_s=45)
        if ready.get("event") != "ready":
            self.stop_locked()
            raise ToolError(f"Blender executor unexpected handshake: {ready}")

        # Open persistent session file
        self._session_opened = False
        self._call_raw_locked(
            "session",
            {"action": "open", "path": str(self._ctx.session_file)},
            timeout_s=45,
        )
        self._session_opened = True

    def _read_packet_locked(self, timeout_s: float) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdout is not None
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                line = self._stdout_packets.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                tail = "\n".join(self._stderr_tail[-15:])
                raise ToolError(
                    f"Blender executor exited unexpectedly (code {self._proc.returncode}).\n{tail}"
                )
            stripped = line.strip()
            if not stripped.startswith(PROTO_PREFIX):
                continue
            payload_str = stripped[len(PROTO_PREFIX) :]
            try:
                pkt = json.loads(payload_str)
            except json.JSONDecodeError:
                continue
            if not isinstance(pkt, dict) or pkt.get("event") == "log":
                continue
            return pkt
        raise ToolError(f"Timed out waiting for Blender executor response after {timeout_s}s")

    def _call_raw_locked(
        self,
        op: str,
        args: dict[str, Any],
        *,
        timeout_s: float = 300,
    ) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdin is not None
        self._req_id += 1
        rid = self._req_id
        msg = json.dumps({"id": rid, "op": op, "args": args}, ensure_ascii=False)
        try:
            self._proc.stdin.write(msg + "\n")
            self._proc.stdin.flush()
        except BrokenPipeError as exc:
            self.stop_locked()
            raise ToolError("Lost pipe to Blender executor; retry the operation.") from exc

        deadline = time.monotonic() + timeout_s
        while True:
            pkt = self._read_packet_locked(timeout_s=max(0, deadline - time.monotonic()))
            if pkt.get("id") != rid:
                continue
            if not pkt.get("ok"):
                err = pkt.get("error") or {}
                err_type = err.get("type", "BlenderError")
                err_msg = err.get("message", "Unknown Blender error")
                raise ToolError(f"[{err_type}] {err_msg}")
            return pkt.get("result") or {}

    def call(
        self,
        op: str,
        args: dict[str, Any] | None = None,
        *,
        timeout_s: float = 300,
    ) -> dict[str, Any]:
        with self._lock:
            try:
                self._start_locked()
                return self._call_raw_locked(op, args or {}, timeout_s=timeout_s)
            except ToolError:
                # Always restart worker on timeout or unexpected death so stdio packet framing never desyncs
                self.stop_locked()
                raise

    def stop_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._session_opened = False
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                try:
                    proc.stdin.write(json.dumps({"id": 0, "op": "quit", "args": {}}) + "\n")
                    proc.stdin.flush()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
        except Exception:  # noqa: BLE001
            pass
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass

    def stop(self) -> None:
        with self._lock:
            self.stop_locked()
