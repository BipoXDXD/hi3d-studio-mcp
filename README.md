# hi3d-studio-mcp

[![CI](https://github.com/BipoXDXD/hi3d-studio-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/BipoXDXD/hi3d-studio-mcp/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

A local, subscription-only **Model Context Protocol (MCP)** stdio server for **Hi3D** (`hi3d.ai`) paired with a **headless Blender (4.2+/5.x)** 3D-modeling, rigging, rendering, and 3D-printing maker studio — exposing **60 tools** compatible with **Claude Code**, **OpenAI Codex**, **Antigravity**, **Claude Desktop**, **Cursor**, and any standard MCP stdio client.

> **Community Disclaimer:** This is an independent, unofficial open-source project and is **not** affiliated with, endorsed by, or maintained by Hi3D or Blender Foundation. All Hi3D cloud operations use only your own official `hi3d.ai` website subscription session or official OAuth 2.1 flow to `https://agent.hi3d.ai/mcp`.

[Installation](#installation) · [Known limitations](docs/known-limitations.md) ·
[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

---

## Key Highlights

- **Strict Subscription-Only Billing Guard (Zero Paid Open API):** Strips `HI3D_CLIENT_ID`, `HI3D_CLIENT_SECRET`, `HI3D_BASE_URL`, `HI3D_AK`, and `HI3D_SK` from every subprocess environment and blocks any `mode != "web"` CLI profile so cloud calls never spend separate paid Open API credits.
- **Dual Subscription Cloud Bridge (20 tools):**
  - **Official OAuth 2.1 (`https://agent.hi3d.ai/mcp`):** PKCE S256 + RFC 7591 Dynamic Client Registration + token auto-refresh, stored in **macOS Keychain** or an atomic `0600` file (`~/.config/hi3d-studio-mcp/oauth.json`) on Linux/Windows.
  - **Web Session Bridge (`@hi3d/hi3d-cli --mode web`):** 3D generation (single & multi-view with sparse-slot protection and v3.0 resolution guard), task polling, downloads, and live balance.
- **Zero-Credit Local Makers (8 tools):** Relief meshes (luminance or local **Depth Anything V2 Small ONNX**), planar/angled model splitting with real boolean connectors (`pin`, `dovetail`, `ball`, `magnet` + `clearance_mm`), k-means++ multicolor AMS `.3mf` export, Quad/Voxel retopology, binary **Tajima `.dst`** embroidery digitizing, universal mesh conversion, and cross-OS slicer handoff.
- **Persistent Headless Blender Studio (32 tools):** Hot `.blend` session across calls, Cycles GPU/CPU preview & contact-sheet renders (multimodal PNGs returned directly to your MCP client), 360° MP4/GIF turntables, 3D-printing audits, hollowing with surface-snapped drain holes, auto-rigging (21-bone Humanoid or Rigify IK/FK) + posing, UV baking, LOD chains, and named undo checkpoints.
- **Minimal Footprint:** Pure Python 3.11+ stdlib MCP JSON-RPC 2.0 server with a single runtime dependency (`Pillow`).

---

## Validation and recovery

[Real-call validation of all 60 tool names (1.3.5)](docs/validation-real-1.3.5.md):
40 local tools, 11 free cloud tools, 6 paid generation/edit tools and 3 auth tools
have real-call evidence, with no mocks counted. Each row states its tested scope;
slicer detection, checkpoint listing and existing neural setup status are limited
checks, not proof of every option. The consolidation identifies which evidence
comes from 1.3.4 and which calls exercised the installed 1.3.5.

See [paid-call safeguards and separate image/3D caps](docs/paid-call-safeguards-1.3.5.md)
and the [earlier check with offline tests explicitly identified](docs/validation-60-tools-1.3.4.md).

### Native image presets (1.3.4)

For the five native text-to-image style presets, use `image_transport="web_native"`
on `quote_image_generation`, then pass its `quote_id` and `confirmed=true` to
`generate_image` on the same route. Studio sends the website's native numeric
style ID, keeps the original prompt, and uses the same verified subscription
account. Query and download with `oauth_get_task` / `get_task_outputs`.

This route is selected before charging; it never retries a failed OAuth
submission. OAuth remains the default and its upstream 1003 is not claimed fixed.
See [the controlled comparison, usage and limits](docs/native-image-route-1.3.4.md).

### Validation and live task recovery

[Operational validation and limitations (2026-11-29)](docs/validation-2026-11-29.md)
records real operations for all 60 tools: 57 native Codex MCP tools and three
authentication tools over real stdio MCP in an isolated process. It distinguishes tested
modes from untested combinations and records 89 passing offline tests.

For historical CLI 5xx errors, `query_task` and task-based `download_asset`
use Studio's own live completed-record reader after account and task checks.
This path refreshes remote results without a local model cache and survives
CLI updates because it does not patch the CLI. It is separate from the
explicitly cached OAuth recovery described below. See
[reader details](scripts/README-query-record-fallback.md).

`send_to_slicer` requires an already installed slicer. Do not install an
application or optional dependency on the user's machine without approval.

### Recovering task reads when the OAuth gateway returns 502

`oauth_get_task` and `get_task_outputs` first query the official OAuth service.
On a structured gateway rejection reporting HTTP 502, 503, or 504, the Studio can
return explicitly cached results, after a fresh OAuth account check. This does
not retry or submit a generation and never switches to legacy CLI credentials.

- `oauth_get_task` can recover task metadata from the current account's recent
  history. A degraded poll stops immediately instead of treating cached progress
  as a live update. Internal generation pipelines still require live state.
- `get_task_outputs` requires a locally registered, self-contained GLB whose
  SHA-256 still matches. Successful GLB downloads are registered automatically.
- To bind an existing recovered GLB explicitly, call `get_task_outputs` with
  `task_id` and `recovered_model_path`. Registration requires that the task is
  succeeded and present in the active account's recent OAuth history. A filename
  alone never establishes ownership or binds a file to a task.
- Results include `degraded: true`, `status_source: "cached"`,
  `live_refresh_succeeded: false`, `status_refresh_error`, `model_file`, and local
  `assets` with SHA-256. They do not contain refreshed download URLs.
- `download: true` with `out` copies the verified local file; conflicting files
  are not overwritten. `auto_load: true` loads it through local Blender.
- `allow_cached: false` requests live results only. Authentication, permission,
  and NOT_FOUND errors never fall back. Missing or modified files remain errors.

Metadata is stored under `.hi3d/task-output-cache/`, scoped by account and task.
It contains local paths and hashes, not OAuth tokens or signed download URLs.
No general outage recovery is promised for a new task without known history or
local outputs. Reload the MCP connection after installing code changes.

## Installation

### Option 1: Run directly with `uvx` (recommended, zero manual venv setup)

```bash
uvx --from git+https://github.com/BipoXDXD/hi3d-studio-mcp.git hi3d-studio-mcp --version
```

### Option 2: Install globally or into an existing environment with `pip`

```bash
pip install "git+https://github.com/BipoXDXD/hi3d-studio-mcp.git"
hi3d-studio-mcp --version
```

### Option 3: Clone and install in a local `.venv`

```bash
git clone https://github.com/BipoXDXD/hi3d-studio-mcp.git
cd hi3d-studio-mcp
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .
hi3d-studio-mcp --list-tools
```

---

## MCP Client Configuration

### Claude Code

**CLI one-liner:**

```bash
claude mcp add hi3d-studio -- uvx --from git+https://github.com/BipoXDXD/hi3d-studio-mcp.git hi3d-studio-mcp
```

**Project-level `.mcp.json`** (or user-level **`~/.claude.json`** under `"mcpServers"`):

```json
{
  "mcpServers": {
    "hi3d-studio": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/BipoXDXD/hi3d-studio-mcp.git",
        "hi3d-studio-mcp"
      ]
    }
  }
}
```

### OpenAI Codex

**CLI one-liner:**

```bash
codex mcp add hi3d-studio -- uvx --from git+https://github.com/BipoXDXD/hi3d-studio-mcp.git hi3d-studio-mcp
```

**`~/.codex/config.toml`:**

```toml
[mcp_servers.hi3d-studio]
command = "uvx"
args = [
  "--from",
  "git+https://github.com/BipoXDXD/hi3d-studio-mcp.git",
  "hi3d-studio-mcp"
]
```

### Antigravity / Claude Desktop / Cursor (generic stdio MCP JSON)

```json
{
  "mcpServers": {
    "hi3d-studio": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/BipoXDXD/hi3d-studio-mcp.git",
        "hi3d-studio-mcp",
        "--workspace",
        "/path/to/your/3d-workspace"
      ]
    }
  }
}
```

*(If you installed via `pip` or `.venv`, replace `"command": "uvx"` and `"args"` with `"command": "hi3d-studio-mcp"` or `"/path/to/.venv/bin/hi3d-studio-mcp"`.)*

---

## Optional Prerequisites by Module

The server starts and serves all schemas with only Python 3.11+ and `Pillow`. Install optional runtimes only for the modules you use:

| Module | Requirement | Notes |
| --- | --- | --- |
| **OAuth 2.1 Cloud Bridge** (`generate_image`, `text_to_3d`, quotes, task history) | Hi3D website account + browser | Run `oauth_login` once. Tokens are stored in macOS Keychain or `~/.config/hi3d-studio-mcp/oauth.json` (`0600`). |
| **Web Session Bridge** (`who_am_i`, `balance`, `image_to_3d`, `query_task`, `download_asset`) | Node.js >= 18 + `@hi3d/hi3d-cli` | Install with `npm i -g @hi3d/hi3d-cli` (or set `HI3D_CLI_MJS`), then run `auth_login_web` or `hi3d-cli login --mode web`. |
| **Headless Blender Studio & Local 3D Makers** | Blender 4.2+ / 5.x | Auto-detected from `HI3D_BLENDER`, `PATH`, or standard install paths. Uses Metal/CUDA/CPU Cycles automatically. |
| **Neural Depth Relief** (`image_to_relief(depth_mode="neural")`) | `uv` | `depth_setup` creates an isolated venv (`~/.local/share/hi3d-studio-mcp/depth-venv`) and caches Depth Anything V2 Small ONNX (~99 MB). |
| **360° Turntable Video/GIF** (`blender_render_turntable`) | `ffmpeg` | Must be on `PATH` to encode rendered frames into MP4 or GIF. |
| **Slicer Handoff** (`send_to_slicer`) | Local 3D slicer app | Detects Bambu Studio, OrcaSlicer, PrusaSlicer, Creality Print, ElegooSlicer, Snapmaker, and UltiMaker Cura on macOS, Linux, and Windows. |

---

Legacy `image_to_3d`, `query_task`, and task-based `download_asset` also require
an authenticated OAuth session for the same account. The Studio verifies both
identities before using the CLI. A web-only login still supports web identity and
balance checks, but not these guarded task operations.

## Tool Catalog (60 Tools)

### 1. Hi3D Subscription Cloud Tools (20 tools)

| Tool | Purpose |
| --- | --- |
| `who_am_i` | Verify web-session mode (`open_api_blocked: true`), balance, OAuth status, and Blender readiness. |
| `balance` | Query live Hi3D website subscription point balance (0 credits spent). |
| `auth_login_web` | Run browser PKCE login for `hi3d.ai` web subscription mode. |
| `oauth_status` | Inspect OAuth 2.1 connection status to `https://agent.hi3d.ai/mcp`. |
| `oauth_login` | Authorize OAuth 2.1 PKCE bridge in browser and save tokens securely. |
| `oauth_logout` | Remove stored OAuth 2.1 tokens. |
| `get_capabilities` | Query live models, versions, and capabilities from `agent.hi3d.ai/mcp`. |
| `quote_generation` | Free exact server-side credit quote for 3D generation (auto-uploads local images). |
| `create_generation` | Submit a quoted 3D generation (`confirmed=true` required). |
| `quote_image_generation` | Free exact credit quote for 2D text-to-image, edit, or multi-view generation. |
| `generate_image` | Generate 2D concept art or 4-view sheets, auto-save PNGs, and return inline previews. |
| `edit_image` | Edit a local image or historical Hi3D task image on your subscription. |
| `list_tasks` | List recent subscription MCP tasks for recovery and reuse. |
| `oauth_get_task` | Inspect or poll an OAuth 2D/3D task, optionally downloading and auto-loading into Blender. |
| `get_task_outputs` | Refresh output links for an OAuth task, optionally downloading and loading into Blender. |
| `image_to_3d` | Generate 3D models from 1–4 images on subscription (`hi3dv3.0`, `hitem3dv2.1`, etc.) with `auto_load`. |
| `retexture_model` | OAuth subscription retexturing: free `action=quote`, then paid `action=submit` with the approved quote and `confirmed=true`; no CLI fallback. |
| `query_task` | Check/poll a task; on CLI 5xx, use Studio's live completed-record reader with task/account checks. No CLI patch, local cache, or paid generation. Optional download + Blender load. |
| `download_asset` | Download a finished task or validated public HTTPS URL with optional `auto_load`. |
| `text_to_3d` | One-step pipeline: 2D/4-view concept -> poll -> quote -> 3D v3.0 (`confirmed=true` required). |

### 2. Zero-Credit Local Makers (8 tools)

| Tool | Purpose |
| --- | --- |
| `depth_setup` | Install or verify the isolated local Depth Anything V2 Small ONNX environment. |
| `image_to_relief` | Build watertight 3D relief meshes (`luminance` or `neural` depth) and export `stl`/`glb`/`3mf`/`obj`/`png`/`exr`. |
| `split_model` | Planar/angled split with real boolean joints (`pin`/`dovetail`/`ball`/`magnet` + `clearance_mm`), `preview_only`, `loose`, and `material` modes. |
| `multicolor_model` | Perceptual k-means++ color quantization (1–8 colors or `palette_hex`) + AMS-ready `.3mf` (`by_material` or `single`). |
| `retopology` | Local Quad (Quadriflow with auto manifold prep) or Voxel retopology (20k–200k faces) + optional texture rebake. |
| `image_to_embroidery` | Convert an image into a binary Tajima `.dst` embroidery stitch file + PNG preview. |
| `convert_mesh` | Convert across `glb`, `gltf`, `obj`, `stl`, `fbx`, `usdz`, `ply`, `3mf`, and `blend` with optional repair/scale. |
| `send_to_slicer` | Detect installed slicers (`list_only=true`) or export and open `.3mf`/`.stl` directly in your local slicer. |

### 3. Headless Blender Studio (32 tools)

| Category | Tools |
| --- | --- |
| **Lifecycle & Session** | `blender_status`, `blender_doctor`, `blender_load`, `blender_inspect`, `blender_session`, `blender_checkpoint`, `blender_run_script` |
| **Rendering & Media** | `blender_render_preview`, `blender_render_contact_sheet`, `blender_render_turntable` |
| **Export & Print Prep** | `blender_export`, `blender_export_3mf`, `blender_print_audit`, `blender_maker_preset`, `blender_hollow`, `blender_add_base`, `blender_lay_flat` |
| **Transform & Topology** | `blender_scale_to_size`, `blender_center`, `blender_transform`, `blender_decimate`, `blender_repair`, `blender_split_loose`, `blender_join`, `blender_delete_objects`, `blender_apply_modifiers`, `blender_boolean`, `blender_sculpt_smooth` |
| **Game & Character** | `blender_uv_bake`, `blender_lod_chain`, `blender_auto_rig`, `blender_pose_rig` |

---

## CLI Flags & Environment Variables

### CLI Flags

| Flag | Description |
| --- | --- |
| `--workspace PATH` | Working directory for `.hi3d/` session state, checkpoints, renders, and default `hi3d-out/` exports. |
| `--confine-workspace` | Validate managed paths against `--workspace`; combine with `--no-scripts`. This is not an OS sandbox. |
| `--no-scripts` | Disable arbitrary Python execution in `blender_run_script`. |
| `--list-tools` | Print the full 60-tool JSON catalog to stdout and exit. |
| `--version` | Print the package version and exit. |

### Environment Variables

| Variable | Description |
| --- | --- |
| `HI3D_STUDIO_WORKSPACE` / `HI3D_WORKSPACE` | Default workspace path when `--workspace` is omitted. |
| `HI3D_OUT_DIR` | Override default output directory (defaults to `<workspace>/hi3d-out`). |
| `HI3D_BLENDER` | Pin Blender executable (`app:/path/to/blender`, `python:/path/to/python`, or direct path). |
| `HI3D_BLENDER_HOME` | Directory to search for managed `bpy` virtualenvs (default `~/.hi3d/blender`). |
| `HI3D_WEB_PROFILE` | Specific `@hi3d/hi3d-cli` web profile name to use. |
| `HI3D_NODE_BIN` | Explicit path to Node.js binary (>= 18). |
| `HI3D_CLI_MJS` | Explicit path to `@hi3d/hi3d-cli/bin/hi3d-cli.mjs`. |
| `HI3D_DEPTH_VENV` | Override isolated Depth Anything V2 virtualenv directory (default `~/.local/share/hi3d-studio-mcp/depth-venv`). |

---

## Billing & Security Guarantees

- **Zero Paid Open API Usage:** Open Platform environment variables (`HI3D_CLIENT_ID`, `HI3D_CLIENT_SECRET`, `HI3D_BASE_URL`, `HI3D_AK`, `HI3D_SK`) are stripped before every CLI invocation; profiles with `mode != "web"` are rejected.
- **Explicit Spend Confirmation:** `create_generation` and `text_to_3d` require `confirmed=true`.
- **SSRF & Download Hardening:** All HTTPS fetches (`oauth_bridge.py`, `download_https_file`, `download_asset`) enforce `https://` on port 443, reject embedded userinfo (`user:pass@`), resolve DNS to verify every target IP is strictly global/public (blocking loopback, RFC1918 private, link-local/metadata `169.254.169.254`, multicast, reserved, and IPv4-mapped non-public addresses), validate up to 3 redirect hops, enforce a streaming byte cap, and write atomically via `os.replace`.
- **Path-Traversal Protection:** Output filename prefixes and `name` parameters are sanitized with `safe_filename_stem` before constructing paths in `out_dir`; `--confine-workspace` enforces strict workspace boundaries.
- **Credential Hygiene:** OAuth tokens are stored in **macOS Keychain** (`hi3d-studio-mcp-oauth`) on macOS and `~/.config/hi3d-studio-mcp/oauth.json` (mode `0600`, atomic write) on Linux/Windows — never inside your workspace or repository.

---

## Development & Testing

See the [individual 60-handler matrix](docs/coverage-1.3.0.md) for real operations,
mocks and remaining limits.

Version 1.3.3 adds [skin export and diagnostic regressions](docs/skin-export-and-diagnostics-1.3.3.md).
Validation: **152 offline tests** and **13 real-Blender regressions** passed.
GLB/glTF now preserves all skin influences by default; `all_influences=false`
explicitly requests four-influence compatibility and may change deformation.

The 1.3.2 offline validation recorded **134 unit tests passed** after
[restoring native image-style selectors](docs/oauth-image-styles.md). Native
OAuth error 1003 remains unresolved. The earlier
**27 real-Blender tests** are recorded in [the maintenance record](docs/maintenance-1.3.0.md).

See [CONTRIBUTING.md](CONTRIBUTING.md) for safe reproduction and test commands.
CI builds and installs a wheel, checks documentation and runs offline tests plus
the catalog on Linux (Python 3.11–3.14), macOS and Windows (Python 3.14).
Real-Blender integration and paid cloud validation are separate from CI.

Expanded option coverage: [real operations, six fixes, and remaining limits](docs/validation-options-2026-11-29.md). Verified on macOS: 89 offline unit tests plus 8 real-Blender regression tests. No software was installed for this expanded run.

[Independent revalidation of the published code (2026-11-29)](docs/revalidation-2026-11-29.md)
records another successful run of those existing suites, checkout/runtime comparisons,
and the published commit's CI result. This documentation update adds no production
code or tests; the real-Blender regressions were run locally, not by GitHub CI.

```bash
# Run the full offline unit test suite (0 skips, warnings as errors)
PYTHONPATH=src python3 -W error -m unittest discover -s tests -v

# Verify CLI tool catalog
PYTHONPATH=src python3 -m hi3d_studio_mcp --list-tools

# Run optional local end-to-end Blender integration tests (requires Blender installed)
PYTHONPATH=src python3 -m unittest tests/integration_blender_e2e.py -v
PYTHONPATH=src python3 -m unittest tests/integration_scope_regressions.py -v
PYTHONPATH=src python3 -m unittest discover -s tests -p integration_skin_export.py -v
```

---

## License

MIT License — see [LICENSE](LICENSE).
