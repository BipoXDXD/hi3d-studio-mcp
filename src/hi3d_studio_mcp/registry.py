"""Assembles the full Hi3D Studio MCP tool registry (60 tools, zero paid Open API)."""

from __future__ import annotations

from hi3d_studio_mcp.blender_driver import BlenderDriver
from hi3d_studio_mcp.depth_neural import NeuralDepthEngine
from hi3d_studio_mcp.oauth_bridge import Hi3DOAuthBridge
from hi3d_studio_mcp.paths import WorkspaceContext
from hi3d_studio_mcp.protocol import ToolRegistry
from hi3d_studio_mcp.tools_blender import build_blender_tools
from hi3d_studio_mcp.tools_cloud import build_cloud_tools
from hi3d_studio_mcp.tools_local_makers import build_local_maker_tools
from hi3d_studio_mcp.web_bridge import Hi3DWebBridge


def build_default_registry(
    ctx: WorkspaceContext | None = None,
    web: Hi3DWebBridge | None = None,
    oauth: Hi3DOAuthBridge | None = None,
    blender: BlenderDriver | None = None,
    depth_engine: NeuralDepthEngine | None = None,
) -> tuple[ToolRegistry, BlenderDriver]:
    """Create the unified ToolRegistry with cloud subscription tools, local makers, and Blender 5.3 suite."""
    workspace = ctx or WorkspaceContext()
    web_bridge = web or Hi3DWebBridge()
    oauth_bridge = oauth or Hi3DOAuthBridge()
    blender_driver = blender or BlenderDriver(workspace)
    depth = depth_engine or NeuralDepthEngine()

    registry = ToolRegistry()
    # 20 subscription-only cloud tools (hi3d-cli web mode + OAuth 2.1 agent.hi3d.ai/mcp)
    registry.register_many(build_cloud_tools(web_bridge, oauth_bridge, blender_driver, workspace))
    # 8 zero-credit local makers (relief + Depth Anything V2, split, multicolor, retopo, embroidery, convert, slicer)
    registry.register_many(build_local_maker_tools(blender_driver, workspace, depth))
    # 30 headless Blender 5.3 Metal GPU studio tools
    registry.register_many(build_blender_tools(blender_driver, workspace))
    return registry, blender_driver
