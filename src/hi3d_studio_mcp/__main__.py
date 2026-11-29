"""CLI & stdio MCP entrypoint for Hi3D Studio MCP."""

from __future__ import annotations

import argparse
import json
import signal
import sys

from hi3d_studio_mcp import __version__
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import McpServer
from hi3d_studio_mcp.registry import build_default_registry


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="hi3d-studio-mcp",
        description="Subscription-only Hi3D Studio MCP server + Blender 4.2+/5.x headless suite.",
    )
    parser.add_argument("--workspace", default=None, help="Workspace directory for session & outputs.")
    parser.add_argument(
        "--confine-workspace",
        action="store_true",
        help="Restrict local file reads/writes strictly to --workspace.",
    )
    parser.add_argument(
        "--no-scripts",
        action="store_true",
        help="Disable arbitrary Python execution in blender_run_script.",
    )
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="Print JSON tool catalog and exit.",
    )
    parser.add_argument("--version", action="version", version=f"hi3d-studio-mcp {__version__}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    ctx = WorkspaceContext(
        workspace=args.workspace,
        allow_any_path=not args.confine_workspace,
        allow_scripts=not args.no_scripts,
    )
    registry, blender = build_default_registry(ctx=ctx)

    if args.list_tools:
        print(json.dumps({"version": __version__, "count": len(registry.names()), "tools": registry.list_tools()}, indent=2))
        return 0

    def _shutdown(*_: object) -> None:
        blender.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    server = McpServer(registry)
    try:
        server.run_stdio()
    finally:
        blender.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
