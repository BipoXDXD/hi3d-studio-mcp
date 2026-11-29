"""Spec-compliant MCP JSON-RPC 2.0 server over stdio with multimodal image support."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import sys
from typing import Any, Callable, TextIO

from hi3d_studio_mcp import __version__

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

JSONRPC_VERSION = "2.0"
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")

SERVER_INSTRUCTIONS = (
    "Hi3D Studio MCP combines your Hi3D website subscription (zero paid Open API / AK-SK) "
    "with a full local headless Blender (4.2+/5.x) and 3D-printing/maker suite.\n"
    "- Billing guarantee: cloud calls ONLY use your main-site subscription points via either "
    "the identity-matched official website (legacy CLI 3D or explicit web_native 2D) or OAuth 2.1 to agent.hi3d.ai/mcp "
    "(3D, 2D/multi-view, retexturing, exact server quotes, task history).\n"
    "- Prefer official OAuth for all cloud work, including 3D: use quote_generation then "
    "create_generation; use generate_image/edit_image for 2D and oauth_get_task/get_task_outputs "
    "for existing results. Retexturing uses retexture_model(action=quote), then action=submit with the approved quote_id and confirmed=true; never retry a paid submission. who_am_i/balance also prefer OAuth. Use the CLI web bridge only "
    "for capabilities unavailable via OAuth; never fall back to paid Open API credentials.\n"
    "- For native image styles stone-sculpture, sci-fi-armor, steampunk, filigree-ivory and urban-art, "
    "choose image_transport='web_native' in quote_image_generation, then generate_image with the same "
    "inputs, quote_id and confirmed=true. This preserves native presets through numeric website IDs; "
    "the upstream OAuth 1003 is not fixed. Select the route before submission; never retry a paid failure "
    "on another route. Query/download its task with oauth_get_task/get_task_outputs. Web EDIT has separate "
    "edit presets, not these five text-to-image styles.\n"
    "- Free local makers (0 credits): image_to_relief, split_model (with real boolean pin/dovetail/ball/magnet "
    "connectors & clearance_mm), multicolor_model (k-means quantization + native multicolor 3MF), "
    "retopology (Quad/Voxel + optional texture rebake), image_to_embroidery (Tajima DST + preview), "
    "convert_mesh, and all blender_* tools.\n"
    "- Preferred workflow: check who_am_i / balance -> generate once on subscription -> edit, repair, "
    "audit, split, colorize, render previews, and export locally in Blender for free."
)


class ToolError(Exception):
    """Domain error raised by a tool; reported to the MCP client with isError=True."""


class ToolInputError(ToolError):
    """Invalid or missing tool arguments."""


@dataclass(frozen=True)
class ImageAttachment:
    """Base64 image block to attach alongside tool JSON output."""

    data_base64: str
    mime_type: str = "image/png"

    @classmethod
    def from_file(cls, path: str | Path, mime_type: str = "image/png") -> ImageAttachment:
        raw = Path(path).read_bytes()
        return cls(data_base64=base64.b64encode(raw).decode("ascii"), mime_type=mime_type)

    def to_wire(self) -> dict[str, Any]:
        return {
            "type": "image",
            "data": self.data_base64,
            "mimeType": self.mime_type,
        }


@dataclass(frozen=True)
class MultimodalResult:
    """Tool return value combining structured JSON/text with optional image previews."""

    payload: Any
    images: list[ImageAttachment] = field(default_factory=list)


@dataclass(frozen=True)
class ToolDefinition:
    """Metadata and handler for one MCP tool."""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], Any]

    def to_wire(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.input_schema,
        }


class ToolRegistry:
    """Stores MCP tool definitions keyed by unique name."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool name: {tool.name}")
        self._tools[tool.name] = tool

    def register_many(self, tools: list[ToolDefinition]) -> None:
        for tool in tools:
            self.register(tool)

    def list_tools(self) -> list[dict[str, Any]]:
        return [tool.to_wire() for tool in self._tools.values()]

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools.keys())


class McpServer:
    """Dispatches MCP JSON-RPC 2.0 requests and writes responses over stdio."""

    def __init__(
        self,
        registry: ToolRegistry,
        server_name: str = "hi3d-studio-mcp",
        server_version: str = __version__,
        instructions: str = SERVER_INSTRUCTIONS,
    ) -> None:
        self._registry = registry
        self._server_name = server_name
        self._server_version = server_version
        self._instructions = instructions

    def handle_line(self, raw_line: str) -> str | None:
        """Process one NDJSON line. Returns serialized response or None for notifications."""
        stripped = raw_line.strip()
        if not stripped:
            return None

        try:
            message = json.loads(stripped, parse_constant=_reject_json_constant)
        except (ValueError, RecursionError) as exc:
            return json.dumps(_error_response(None, ERR_PARSE, f"Parse error: {exc}"))

        response = self.handle_message(message)
        if response is None:
            return None
        # Escaping also keeps isolated Unicode surrogates off UTF-8 stdout.
        return json.dumps(response, ensure_ascii=True, allow_nan=False)

    def handle_message(self, message: Any) -> dict[str, Any] | None:
        """Process one decoded JSON-RPC message."""
        request_id = message.get("id") if isinstance(message, dict) else None
        if request_id is not None and (
            isinstance(request_id, bool)
            or not isinstance(request_id, (str, int, float))
            or isinstance(request_id, float) and not math.isfinite(request_id)
        ):
            return _error_response(None, ERR_INVALID_REQUEST, "Invalid request id")
        if not isinstance(message, dict) or message.get("jsonrpc") != JSONRPC_VERSION:
            return _error_response(request_id, ERR_INVALID_REQUEST, "Invalid JSON-RPC 2.0 request")

        method = message.get("method")
        if not isinstance(method, str) or not method:
            return _error_response(message.get("id"), ERR_INVALID_REQUEST, "Missing method")

        is_notification = "id" not in message
        params = message.get("params", {})
        if not isinstance(params, dict):
            if is_notification:
                return None
            return _error_response(request_id, ERR_INVALID_PARAMS, "params must be an object")

        if method.startswith("notifications/"):
            return None

        if method == "initialize":
            result = self._handle_initialize(params)
            return None if is_notification else _ok_response(request_id, result)

        if method == "ping":
            return None if is_notification else _ok_response(request_id, {})

        if method == "tools/list":
            result = {"tools": self._registry.list_tools()}
            return None if is_notification else _ok_response(request_id, result)

        if method == "tools/call":
            if is_notification:
                return None
            return self._handle_tool_call(request_id, params)

        if is_notification:
            return None
        return _error_response(request_id, ERR_METHOD_NOT_FOUND, f"Unknown method: {method}")

    def run_stdio(
        self,
        input_stream: TextIO | None = None,
        output_stream: TextIO | None = None,
    ) -> None:
        """Read NDJSON requests line-by-line until EOF and emit responses."""
        stdin = input_stream or sys.stdin
        stdout = output_stream or sys.stdout
        for line in stdin:
            reply = self.handle_line(line)
            if reply is not None:
                stdout.write(reply + "\n")
                stdout.flush()

    def _handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        negotiated = (
            requested
            if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        return {
            "protocolVersion": negotiated,
            "capabilities": {"tools": {}},
            "serverInfo": {
                "name": self._server_name,
                "version": self._server_version,
            },
            "instructions": self._instructions,
        }

    def _handle_tool_call(self, request_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _error_response(request_id, ERR_INVALID_PARAMS, "Missing tool name")

        tool = self._registry.get(name)
        if tool is None:
            return _error_response(request_id, ERR_INVALID_PARAMS, f"Unknown tool: {name}")

        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _error_response(request_id, ERR_INVALID_PARAMS, "arguments must be an object")

        try:
            outcome = tool.handler(arguments)
            if isinstance(outcome, MultimodalResult):
                text = _serialize_payload(outcome.payload)
                content: list[dict[str, Any]] = [{"type": "text", "text": text}]
                for img in outcome.images:
                    content.append(img.to_wire())
                result = {"content": content, "isError": False}
            else:
                result = _tool_text_result(_serialize_payload(outcome), is_error=False)
            # Serialization is part of the tool boundary, not the server loop.
            json.dumps(result, allow_nan=False)
            return _ok_response(request_id, result)
        except ToolError as exc:
            return _ok_response(request_id, _tool_text_result(str(exc), is_error=True))
        except Exception as exc:  # noqa: BLE001 — isolate unexpected tool crash from server loop
            return _ok_response(
                request_id,
                _tool_text_result(f"Internal error in {name}: {type(exc).__name__}", is_error=True),
            )


def _serialize_payload(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False)


def _ok_response(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result}


def _error_response(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": JSONRPC_VERSION,
        "id": request_id,
        "error": {"code": code, "message": message},
    }


def _tool_text_result(text: str, *, is_error: bool) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }
