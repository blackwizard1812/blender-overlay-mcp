# Blender Overlay MCP

**Blender Overlay MCP** is a lightweight, secure, and token-efficient [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) gateway for Blender (compatible with Blender 4.x and 5.x).

It acts as an optimized overlay between LLM clients (such as Claude, ChatGPT, Cursor, Windsurf) and Blender, solving the critical pitfalls of raw Blender MCP integrations:

1. **Security by Design**: Completely eliminates arbitrary code execution (`execute_code`, `eval()`, `exec()`). All operations are declarative, pre-validated, and confined to an isolated operations registry. Authentication is enforced via an ephemeral 256-bit token evaluated with constant-time comparison (`hmac.compare_digest`).
2. **Token Optimization**: Reduces tool catalog overhead from ~4,500 tokens (25+ tools) down to ~350 tokens (5 semantic tools). Scene summaries consume **under 70 tokens** (compared to several thousand tokens from raw scene dumps).
3. **Cooperative Asynchronous Processing**: Monolithic heavy calculations do not lock the MCP protocol, and cooperative batch tasks yield progress periodically via `bpy.app.timers`.
4. **Transparent Viewport Previews**: Captures GPU viewport previews on demand and transmits them as native MCP `ImageContent` blocks without exposing intermediate polling complexity to the LLM.

---

## Architecture Overview

```text
┌──────────────────────────────────────────────┐
│          CLIENT LLM (Claude / GPT)           │
└──────────────────────┬───────────────────────┘
                       │ Standard MCP Protocol (STDIO / SSE)
                       │ (5 compact semantic tools)
┌──────────────────────▼───────────────────────┐
│             SERVEUR OVERLAY MCP              │
│  - FastMCP (Python 3.11+)                    │
│  - Pydantic validation & discriminated union │
│  - Outbound limit check: 2 MiB max           │
│  - Inbound image frame limit: 48 MiB max     │
│  - Transparent async capture polling loop    │
└──────────────────────┬───────────────────────┘
                       │ TCP Socket (127.0.0.1:9876)
                       │ [uint32 BE length] + JSON UTF-8
                       │ 256-bit token authentication (0600 file)
┌──────────────────────▼───────────────────────┐
│         ADDON BLENDER (HOST RUNTIME)         │
│  - Thread-safe RequestFuture machine state   │
│  - Execution lock protecting hot-reload      │
│  - Isolated bpy operations library           │
└──────────────────────────────────────────────┘
```

---

## Installation & Setup

### 1. Build and Install the Blender Addon

1. **Package the Addon**:
   Run the build script to create a clean, cache-free distribution ZIP:
   ```bash
   python3 build_addon.py
   ```
   This creates `dist/blender_overlay_addon.zip`.

2. **Install in Blender**:
   - Open Blender (4.0+ or 5.x).
   - Go to **Edit > Preferences > Add-ons**.
   - Click the dropdown (or top-right arrow) and select **Install from Disk...** (or **Install from File...**).
   - Select `dist/blender_overlay_addon.zip`.
   - Enable the checkbox for **Blender MCP Overlay Addon**.

   *(Alternatively, developers can copy or symlink the `blender_overlay_addon` folder directly into your Blender `scripts/addons/` directory).*

When enabled, the addon automatically starts the loopback TCP listener on `127.0.0.1:9876` and generates an ephemeral secret token at `~/.config/blender_overlay/auth_token` with `0600` permissions.

---

### 2. Install the Overlay MCP Server

In your Python environment (Python 3.11+ recommended):

```bash
# Clone or navigate to the repository
cd blender-overlay-mcp

# Install dependencies or install in editable mode
pip install -e .
# or:
# pip install -r requirements.txt
```

---

### 3. Configure Your MCP Client

#### For Claude Desktop
Add the server entry to `claude_desktop_config.json`:
- **macOS**: `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Linux**: `~/.config/Claude/claude_desktop_config.json`
- **Windows**: `%APPDATA%\Claude\claude_desktop_config.json`

```json
{
  "mcpServers": {
    "blender-overlay": {
      "command": "python3",
      "args": ["-m", "overlay_server.server"]
    }
  }
}
```

*(Note: If installed in a dedicated virtual environment, replace `"python3"` with the absolute path to your `.venv/bin/python`).*

---

## Tool Catalog

The Overlay MCP server exposes exactly 5 focused tools:

| Tool | Parameters | Description |
| :--- | :--- | :--- |
| `blender_inspect_scene` | `mode` (`summary`, `objects`, `object_details`, `collections`), `object_name`, `type_filter`, `limit`, `offset` | Token-compressed inspection. Default `summary` mode returns active selection, extents, and counts in < 70 tokens. |
| `blender_execute_action` | `action` (`mesh.create_primitive`, `mesh.transform`, `material.apply_basic`), `parameters` | Executes declarative scene changes with strict Pydantic validation. Zero arbitrary code. |
| `blender_get_task_status` | `job_id` | Queries status (`QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`) and progress of asynchronous jobs. |
| `blender_cancel_task` | `job_id` | Requests cooperative cancellation of an active job. |
| `blender_capture_preview` | `resolution` (default `[512, 512]`), `shading_type` (`SOLID`, `WIREFRAME`, `MATERIAL`, `RENDERED`) | Captures GPU offscreen viewport and returns a native MCP `ImageContent` PNG. Asynchronous polling is transparently handled. |

---

## Running the Automated Test Suite

A comprehensive test suite of 29 unit and integration tests is included:

```bash
python3 -m unittest discover -s tests -p "test_*.py"
```

The suite verifies:
- Asymmetric framing limits (2 MiB / 48 MiB) and TCP stream defragmentation (`test_transport_framing.py`).
- Cooperative generator job state transitions and cancellation (`test_job_manager.py`).
- Dynamic handler resolution and non-transactional hot-reload locking (`test_dispatcher.py`).
- Pydantic schema validation and cross-field constraints (`test_server_schemas.py`).
- End-to-end client-server mock communication and Base64 image decoding (`test_end_to_end_integration.py`).

---

## License

This project is licensed under the **GNU General Public License v3.0 or later (GPL-3.0-or-later)**.
See the [LICENSE](LICENSE) file for the full license text.
