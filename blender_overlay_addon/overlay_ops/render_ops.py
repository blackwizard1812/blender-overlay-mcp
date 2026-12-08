"""Viewport and render operations for Blender Overlay MCP.

Implements GPUOffScreen capture, shading restoration, and Base64 PNG encoding.
"""

from __future__ import annotations

import base64
import os
import tempfile
from typing import Any

try:
    import bpy
    import gpu
    import numpy as np
except ImportError:
    bpy = None  # type: ignore
    gpu = None  # type: ignore
    np = None  # type: ignore


def capture_preview(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Capture the active 3D Viewport into an in-memory PNG Base64 string."""
    if bpy is None:
        raise RuntimeError("bpy is required for capture operations.")

    if bpy.app.background:
        raise RuntimeError(
            "Viewport capture is unavailable: Blender is running in background/headless mode "
            "without an active GPU window context."
        )

    res = params.get("resolution", [512, 512])
    max_w = max(64, min(1024, int(res[0])))
    max_h = max(64, min(1024, int(res[1])))
    shading_type = str(params.get("shading_type", "SOLID")).upper()

    screen = getattr(bpy.context, "screen", None)
    if not screen or not screen.areas:
        raise RuntimeError("No active workspace screen found.")

    area = next((a for a in screen.areas if a.type == "VIEW_3D"), None)
    if not area:
        raise RuntimeError("No active 3D Viewport (VIEW_3D) found in the current screen layout.")

    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    space = area.spaces.active
    if not region or not space:
        raise RuntimeError("Active 3D Viewport window region is not ready.")

    # Save original shading type to restore on exit
    orig_shading = getattr(space.shading, "type", None) if hasattr(space, "shading") else None

    try:
        # Configure temporary shading type if requested
        if hasattr(space, "shading") and hasattr(space.shading, "type"):
            if shading_type in ("WIREFRAME", "SOLID", "MATERIAL", "RENDERED"):
                space.shading.type = shading_type

        src_w, src_h = region.width, region.height
        scale = min(max_w / max(1, src_w), max_h / max(1, src_h), 1.0)
        width = max(1, int(src_w * scale))
        height = max(1, int(src_h * scale))

        r3d = space.region_3d
        view_matrix = r3d.view_matrix
        win_matrix = r3d.window_matrix

        offscreen = gpu.types.GPUOffScreen(width, height)
        temp_img_path = None
        try:
            offscreen.draw_view3d(
                bpy.context.scene,
                bpy.context.view_layer,
                space,
                region,
                view_matrix,
                win_matrix,
                do_color_management=True,
            )
            buf = offscreen.texture_color.read()
        finally:
            offscreen.free()

        buf.dimensions = width * height * 4
        if np is None:
            raise RuntimeError("NumPy is required to process GPU texture buffer.")

        pixels = np.asarray(buf, dtype=np.float32) / 255.0

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            temp_img_path = tmp.name

        img_datablock = None
        try:
            img_datablock = bpy.data.images.new("overlay_preview_temp", width, height, alpha=True)
            img_datablock.pixels.foreach_set(pixels.ravel())
            img_datablock.filepath_raw = temp_img_path
            img_datablock.file_format = "PNG"
            img_datablock.save()

            with open(temp_img_path, "rb") as f:
                png_bytes = f.read()

            b64_str = base64.b64encode(png_bytes).decode("ascii")
        finally:
            if img_datablock and img_datablock.name in bpy.data.images:
                bpy.data.images.remove(img_datablock)
            if temp_img_path and os.path.exists(temp_img_path):
                try:
                    os.remove(temp_img_path)
                except OSError:
                    pass

        return {
            "mime_type": "image/png",
            "resolution": [width, height],
            "image_base64": b64_str,
        }
    finally:
        # Guarantee restoration of the user viewport shading state
        if orig_shading is not None and hasattr(space, "shading"):
            space.shading.type = orig_shading
