"""Mesh operations for Blender Overlay MCP.

Implements pre-validation, isolated bmesh geometric construction,
and atomic linking at the commit point.
"""

from __future__ import annotations

import math
from typing import Any

try:
    import bmesh
    import bpy
    import mathutils
except ImportError:
    bmesh = None  # type: ignore
    bpy = None  # type: ignore
    mathutils = None  # type: ignore


def create_primitive(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Create a primitive mesh object deterministically using bmesh."""
    if bpy is None or bmesh is None:
        raise RuntimeError("bpy and bmesh are required for mesh operations.")

    scene = context.scene if context and hasattr(context, "scene") else bpy.context.scene

    prim_type = str(params.get("primitive_type", "CUBE")).upper()
    name = str(params.get("name", prim_type.capitalize()))
    location = params.get("location", [0.0, 0.0, 0.0])
    rotation = params.get("rotation", [0.0, 0.0, 0.0])
    scale = params.get("scale", [1.0, 1.0, 1.0])

    if len(location) != 3 or len(rotation) != 3 or len(scale) != 3:
        raise ValueError("location, rotation, and scale must each contain exactly 3 float values.")

    # 1. Create mesh datablock in isolation
    mesh_data = bpy.data.meshes.new(f"{name}_mesh")
    bm = bmesh.new()

    try:
        if prim_type == "CUBE":
            size = float(params.get("size", 2.0))
            bmesh.ops.create_cube(bm, size=size)
        elif prim_type == "CYLINDER":
            radius = float(params.get("radius", 1.0))
            depth = float(params.get("depth", 2.0))
            segments = int(params.get("segments", 32))
            bmesh.ops.create_cone(
                bm,
                cap_ends=True,
                cap_tris=False,
                segments=segments,
                radius1=radius,
                radius2=radius,
                depth=depth,
            )
        elif prim_type == "SPHERE":
            radius = float(params.get("radius", 1.0))
            segments = int(params.get("segments", 32))
            ring_count = int(params.get("ring_count", 16))
            bmesh.ops.create_uvsphere(
                bm,
                u_segments=segments,
                v_segments=ring_count,
                radius=radius,
            )
        elif prim_type == "PLANE":
            size = float(params.get("size", 2.0))
            bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=size / 2.0)
        else:
            raise ValueError(f"Unsupported primitive type: '{prim_type}'. Allowed: CUBE, CYLINDER, SPHERE, PLANE.")

        # Write bmesh into mesh data
        bm.to_mesh(mesh_data)
    finally:
        bm.free()

    # 2. Instantiate Object
    obj = bpy.data.objects.new(name, mesh_data)
    obj.location = location
    obj.rotation_euler = rotation
    obj.scale = scale

    # 3. Commit point: link to active collection or scene master collection
    target_collection = scene.collection
    target_collection.objects.link(obj)

    # Set as active and selected
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)

    # Calculate polycount and bounding box
    polycount = len(mesh_data.polygons)
    bbox_coords = [obj.matrix_world @ mathutils.Vector(corner) for corner in obj.bound_box]
    min_x = min(c.x for c in bbox_coords)
    max_x = max(c.x for c in bbox_coords)
    min_y = min(c.y for c in bbox_coords)
    max_y = max(c.y for c in bbox_coords)
    min_z = min(c.z for c in bbox_coords)
    max_z = max(c.z for c in bbox_coords)

    return {
        "name": obj.name,
        "type": obj.type,
        "created": True,
        "world_bbox": {
            "min": [round(min_x, 3), round(min_y, 3), round(min_z, 3)],
            "max": [round(max_x, 3), round(max_y, 3), round(max_z, 3)],
        },
        "polycount": polycount,
    }


def transform_object(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Apply transforms to an existing target object."""
    if bpy is None:
        raise RuntimeError("bpy is required for transform operations.")

    scene = context.scene if context and hasattr(context, "scene") else bpy.context.scene

    target_name = params.get("target_name")
    if not target_name:
        raise ValueError("Parameter 'target_name' is required.")

    obj = scene.objects.get(target_name)
    if not obj:
        raise ValueError(f"Target object '{target_name}' not found in scene '{scene.name}'.")

    if "location" in params and params["location"] is not None:
        loc = params["location"]
        if len(loc) != 3:
            raise ValueError("location must have 3 coordinates.")
        obj.location = loc

    if "rotation_euler" in params and params["rotation_euler"] is not None:
        rot = params["rotation_euler"]
        if len(rot) != 3:
            raise ValueError("rotation_euler must have 3 angle values (radians).")
        obj.rotation_euler = rot

    if "scale" in params and params["scale"] is not None:
        s = params["scale"]
        if len(s) != 3:
            raise ValueError("scale must have 3 factors.")
        obj.scale = s

    # Update dependency graph
    bpy.context.view_layer.update()

    return {
        "name": obj.name,
        "location": [round(c, 3) for c in obj.location],
        "rotation_euler": [round(c, 3) for c in obj.rotation_euler],
        "scale": [round(c, 3) for c in obj.scale],
        "dimensions": [round(c, 3) for c in obj.dimensions],
    }
