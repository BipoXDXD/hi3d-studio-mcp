"""Workspace path management, sandboxing, and standard output directories."""

from __future__ import annotations

import os
from pathlib import Path

from hi3d_studio_mcp.protocol import ToolInputError

DEFAULT_WORKSPACE_DIR = Path.home() / ".local" / "share" / "hi3d-studio-mcp" / "workspace"


class WorkspaceContext:
    """Resolves and validates local file paths for Hi3D Studio operations."""

    def __init__(
        self,
        workspace: str | Path | None = None,
        *,
        allow_any_path: bool = True,
        allow_scripts: bool = True,
    ) -> None:
        raw_ws = workspace or os.environ.get("HI3D_STUDIO_WORKSPACE") or os.environ.get("HI3D_WORKSPACE")
        if raw_ws:
            ws = Path(raw_ws).expanduser().resolve()
        else:
            cwd = Path.cwd().resolve()
            # Many MCP launchers start with cwd == "/"; fall back to a writable user workspace.
            ws = DEFAULT_WORKSPACE_DIR.resolve() if str(cwd) == "/" else cwd
        ws.mkdir(parents=True, exist_ok=True)
        self.workspace = ws
        self.allow_any_path = allow_any_path
        self.allow_scripts = allow_scripts

    @property
    def state_dir(self) -> Path:
        path = self.workspace / ".hi3d"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def session_file(self) -> Path:
        return self.state_dir / "session.blend"

    @property
    def renders_dir(self) -> Path:
        path = self.state_dir / "renders"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def checkpoints_dir(self) -> Path:
        path = self.state_dir / "checkpoints"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def out_dir(self) -> Path:
        raw = os.environ.get("HI3D_OUT_DIR")
        path = Path(raw).expanduser().resolve() if raw else (self.workspace / "hi3d-out")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def resolve_path(self, raw_path: str | Path, *, must_exist: bool = False) -> Path:
        """Resolve a relative or absolute path and enforce workspace confinement when enabled."""
        if not raw_path or not str(raw_path).strip():
            raise ToolInputError("Path cannot be empty")
        candidate = Path(str(raw_path)).expanduser()
        if not candidate.is_absolute():
            candidate = self.workspace / candidate
        resolved = candidate.resolve()
        if not self.allow_any_path:
            try:
                resolved.relative_to(self.workspace)
            except ValueError as exc:
                raise ToolInputError(
                    f"PATH_OUTSIDE_WORKSPACE: {resolved} is outside workspace {self.workspace}"
                ) from exc
        if must_exist and not resolved.exists():
            raise ToolInputError(f"File not found: {resolved}")
        return resolved

    def resolve_optional_out_dir(self, raw_dir: str | None) -> Path:
        target = self.resolve_path(raw_dir) if raw_dir else self.out_dir
        target.mkdir(parents=True, exist_ok=True)
        return target
