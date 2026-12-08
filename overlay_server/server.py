"""FastMCP Server for Blender Overlay.

Exposes exactly 5 semantic, token-optimized tools:
1. blender_inspect_scene
2. blender_execute_action
3. blender_get_task_status
4. blender_cancel_task
5. blender_capture_preview (transparent async polling to ImageContent)
"""

from __future__ import annotations

import base64
import json
import logging
import time
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

from .client_transport import BlenderClientError, BlenderOverlayClient
from .schemas.actions import (
    ApplyMaterialAction,
    CreatePrimitiveAction,
    TransformObjectAction,
)
from .schemas.inspect import InspectSceneParams

logger = logging.getLogger("overlay_server")

mcp = FastMCP(
    "Blender Overlay",
    instructions=(
        "Overlay MCP server for Blender. Provides token-efficient, deterministic scene queries, "
        "procedural primitive generation, and on-demand viewport previews without arbitrary code execution."
    ),
)

_client = BlenderOverlayClient()


@mcp.tool()
def blender_inspect_scene(
    mode: Literal["summary", "objects", "object_details", "collections"] = "summary",
    object_name: str | None = None,
    type_filter: list[Literal["MESH", "CAMERA", "LIGHT", "CURVE", "EMPTY"]] | None = None,
    collection_name: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> str:
    """Inspect the Blender scene state with minimal token overhead.

    - 'summary': Compact overview of unit settings, object counts, active selection, and global extents (< 80 tokens).
    - 'objects': Filtered and paginated list of objects in the scene.
    - 'object_details': Detailed transform, dimensions, and mesh metrics for a specific object (requires object_name).
    - 'collections': Hierarchical list of collections and object counts.
    """
    try:
        # Validate through Pydantic model
        params = InspectSceneParams(
            mode=mode,
            object_name=object_name,
            type_filter=type_filter,
            collection_name=collection_name,
            limit=limit,
            offset=offset,
        )
    except ValueError as ve:
        return f"Parameter validation error: {ve}"

    try:
        resp = _client.send_request("CALL", action="scene.inspect", params=params.model_dump(exclude_none=True))
    except BlenderClientError as e:
        return f"Error communicating with Blender: {e}"

    if resp.get("status") == "ERROR":
        err = resp.get("error", {})
        return f"Blender Error ({err.get('code', 'UNKNOWN')}): {err.get('message', 'No detail provided.')}"

    result = resp.get("result", {})
    return json.dumps(result, indent=2)


@mcp.tool()
def blender_execute_action(
    action: Literal["mesh.create_primitive", "mesh.transform", "material.apply_basic"],
    parameters: dict[str, Any],
) -> str:
    """Execute a deterministic, declarative modification in the Blender scene.

    Supported actions:
    - 'mesh.create_primitive': Creates a primitive ('CUBE', 'CYLINDER', 'SPHERE', 'PLANE') with specified location/scale.
    - 'mesh.transform': Updates location, rotation_euler, or scale of target_name.
    - 'material.apply_basic': Creates or assigns a Principled BSDF material (base_color, metallic, roughness).
    """
    # 1. Validate through strict Pydantic models
    try:
        if action == "mesh.create_primitive":
            validated = CreatePrimitiveAction(action=action, **parameters)
        elif action == "mesh.transform":
            validated = TransformObjectAction(action=action, **parameters)
        elif action == "material.apply_basic":
            validated = ApplyMaterialAction(action=action, **parameters)
        else:
            return f"Unsupported action: '{action}'."
    except Exception as e:
        return f"Parameter validation error for action '{action}': {e}"

    # 2. Transmit to Blender
    try:
        resp = _client.send_request("CALL", action=action, params=validated.model_dump(exclude_none=True))
    except BlenderClientError as e:
        return f"Error communicating with Blender: {e}"

    if resp.get("status") == "ERROR":
        err = resp.get("error", {})
        return f"Blender Execution Error ({err.get('code', 'UNKNOWN')}): {err.get('message')}"

    return json.dumps(resp.get("result", {}), indent=2)


@mcp.tool()
def blender_get_task_status(job_id: str) -> str:
    """Query progress and result of an asynchronous task."""
    try:
        resp = _client.send_request("JOB_POLL", params={"job_id": job_id})
    except BlenderClientError as e:
        return f"Error communicating with Blender: {e}"

    if resp.get("status") == "ERROR":
        err = resp.get("error", {})
        return f"Job Error: {err.get('message')}"

    return json.dumps(resp.get("result", {}), indent=2)


@mcp.tool()
def blender_cancel_task(job_id: str) -> str:
    """Request cooperative cancellation of a background task."""
    try:
        resp = _client.send_request("JOB_CANCEL", params={"job_id": job_id})
    except BlenderClientError as e:
        return f"Error communicating with Blender: {e}"

    return json.dumps(resp.get("result", {}), indent=2)


@mcp.tool()
def blender_capture_preview(
    resolution: tuple[int, int] = (512, 512),
    shading_type: Literal["WIREFRAME", "SOLID", "MATERIAL", "RENDERED"] = "SOLID",
) -> list[ImageContent | TextContent]:
    """Capture a live GPU viewport snapshot returned natively as an MCP image.

    Transparently orchestrates asynchronous offscreen rendering and polling.
    """
    params = {
        "resolution": list(resolution),
        "shading_type": shading_type,
    }

    try:
        # Step 1: Launch async capture
        resp = _client.send_request("CALL_ASYNC", action="render.capture_preview", params=params)
    except BlenderClientError as e:
        return [TextContent(type="text", text=f"Error initiating capture: {e}")]

    if resp.get("status") == "ERROR":
        err = resp.get("error", {})
        return [TextContent(type="text", text=f"Capture Error: {err.get('message')}")]

    # Check for immediate completion or extract job_id
    if "immediate_result" in resp:
        result_data = resp["immediate_result"]
    else:
        job_id = resp.get("job_id")
        if not job_id:
            return [TextContent(type="text", text="Error: No job_id returned for async capture.")]

        # Step 2: Transparent local polling loop
        start_poll = time.time()
        timeout_sec = 15.0
        result_data = None

        while time.time() - start_poll < timeout_sec:
            time.sleep(0.08)
            poll_resp = _client.send_request("JOB_POLL", params={"job_id": job_id})
            if poll_resp.get("status") == "SUCCESS":
                job_data = poll_resp.get("result", {})
                status = job_data.get("job_status")
                if status == "COMPLETED":
                    result_data = job_data.get("result")
                    break
                elif status in ("FAILED", "CANCELLED"):
                    return [TextContent(type="text", text=f"Capture job terminated with status {status}: {job_data.get('error')}")]

        if result_data is None:
            return [TextContent(type="text", text=f"Capture timed out after {timeout_sec}s.")]

    # Step 3: Validate base64 string and create native MCP ImageContent
    raw_b64 = result_data.get("image_base64", "")
    try:
        # Validate that it is legitimate base64 data
        base64.b64decode(raw_b64)
    except Exception as e:
        return [TextContent(type="text", text=f"Failed to decode image payload: {e}")]

    width, height = result_data.get("resolution", resolution)
    return [
        ImageContent(
            type="image",
            data=raw_b64,
            mimeType="image/png",
        ),
        TextContent(
            type="text",
            text=f"Viewport preview ({width}x{height}px, {shading_type} shading).",
        ),
    ]


def main():
    """Main entrypoint for running the Overlay MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
