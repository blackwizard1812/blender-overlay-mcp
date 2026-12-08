"""Scene inspection operations for Blender Overlay MCP.

Provides lightweight, token-compressed summaries and filtered queries.
"""

from __future__ import annotations

import math
from typing import Any

try:
    import bpy
    import mathutils
except ImportError:
    bpy = None  # type: ignore
    mathutils = None  # type: ignore


def _get_object_world_bbox(obj: Any) -> tuple[list[float], list[float]] | None:
    """Calculate world-space Axis Aligned Bounding Box for an object."""
    if not hasattr(obj, "bound_box") or not obj.bound_box:
        return None
    world_mat = obj.matrix_world
    coords = [world_mat @ mathutils.Vector(corner) for corner in obj.bound_box]
    min_x = min(c.x for c in coords)
    max_x = max(c.x for c in coords)
    min_y = min(c.y for c in coords)
    max_y = max(c.y for c in coords)
    min_z = min(c.z for c in coords)
    max_z = max(c.z for c in coords)
    return [round(min_x, 3), round(min_y, 3), round(min_z, 3)], [round(max_x, 3), round(max_y, 3), round(max_z, 3)]


def inspect_scene(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Execute declarative scene inspection."""
    if bpy is None:
        raise RuntimeError("bpy is not available outside Blender runtime.")

    scene = context.scene if context and hasattr(context, "scene") else bpy.context.scene
    mode = params.get("mode", "summary")

    if mode == "summary":
        return _inspect_summary(scene)
    elif mode == "objects":
        return _inspect_objects(scene, params)
    elif mode == "object_details":
        return _inspect_object_details(scene, params)
    elif mode == "collections":
        return _inspect_collections(scene, params)
    else:
        raise ValueError(f"Unknown inspection mode: '{mode}'. Allowed: summary, objects, object_details, collections.")


def _inspect_summary(scene: Any) -> dict[str, Any]:
    """Return an ultra-compact summary of scene state (< 80 tokens)."""
    objects = scene.objects
    total_count = len(objects)

    active_obj = bpy.context.view_layer.objects.active.name if bpy.context.view_layer.objects.active else None
    selected_objs = [o.name for o in bpy.context.selected_objects][:10]

    # Calculate global scene extents across mesh objects
    min_coords = [float("inf"), float("inf"), float("inf")]
    max_coords = [float("-inf"), float("-inf"), float("-inf")]
    mesh_found = False

    for obj in objects:
        if obj.type == "MESH":
            bbox = _get_object_world_bbox(obj)
            if bbox:
                mesh_found = True
                b_min, b_max = bbox
                for i in range(3):
                    min_coords[i] = min(min_coords[i], b_min[i])
                    max_coords[i] = max(max_coords[i], b_max[i])

    extents = None
    if mesh_found:
        extents = {
            "min": [round(c, 2) for c in min_coords],
            "max": [round(c, 2) for c in max_coords],
        }

    return {
        "unit_system": scene.unit_settings.system,
        "objects_count": total_count,
        "active_object": active_obj,
        "selected_objects": selected_objs,
        "scene_extents": extents,
        "collections": [c.name for c in scene.collection.children][:10],
    }


def _inspect_objects(scene: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Return paginated, filtered list of scene objects."""
    type_filter = set(params.get("type_filter") or [])
    collection_name = params.get("collection_name")
    limit = max(1, min(100, int(params.get("limit", 20))))
    offset = max(0, int(params.get("offset", 0)))

    # Source objects pool
    if collection_name:
        col = bpy.data.collections.get(collection_name)
        if not col:
            raise ValueError(f"Collection '{collection_name}' not found.")
        source_objects = col.objects
    else:
        source_objects = scene.objects

    filtered = []
    for obj in source_objects:
        if type_filter and obj.type not in type_filter:
            continue
        filtered.append(obj)

    total_matched = len(filtered)
    page_objects = filtered[offset : offset + limit]

    items = []
    for o in page_objects:
        loc = [round(o.location.x, 2), round(o.location.y, 2), round(o.location.z, 2)]
        item: dict[str, Any] = {
            "name": o.name,
            "type": o.type,
            "location": loc,
            "visible": o.visible_get(),
        }
        if o.type == "MESH" and o.data:
            item["polycount"] = len(o.data.polygons)
        items.append(item)

    return {
        "total": total_matched,
        "limit": limit,
        "offset": offset,
        "objects": items,
    }


def _inspect_object_details(scene: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Return detailed structural information for one specific object."""
    name = params.get("object_name")
    if not name:
        raise ValueError("Parameter 'object_name' is required for mode 'object_details'.")

    obj = scene.objects.get(name)
    if not obj:
        raise ValueError(f"Object '{name}' not found in scene '{scene.name}'.")

    details: dict[str, Any] = {
        "name": obj.name,
        "type": obj.type,
        "location": [round(c, 3) for c in obj.location],
        "rotation_euler_deg": [round(math.degrees(c), 1) for c in obj.rotation_euler],
        "scale": [round(c, 3) for c in obj.scale],
        "dimensions": [round(c, 3) for c in obj.dimensions],
        "visible": obj.visible_get(),
        "materials": [slot.material.name for slot in obj.material_slots if slot.material],
    }

    if obj.type == "MESH" and obj.data:
        mesh = obj.data
        details["mesh"] = {
            "vertices": len(mesh.vertices),
            "edges": len(mesh.edges),
            "polygons": len(mesh.polygons),
        }
        bbox = _get_object_world_bbox(obj)
        if bbox:
            details["world_bbox"] = {"min": bbox[0], "max": bbox[1]}

    return details


def _inspect_collections(scene: Any, params: dict[str, Any]) -> dict[str, Any]:
    """List collections with object counts."""
    limit = max(1, min(100, int(params.get("limit", 20))))
    offset = max(0, int(params.get("offset", 0)))

    cols = list(bpy.data.collections)
    total = len(cols)
    page = cols[offset : offset + limit]

    items = []
    for c in page:
        items.append({
            "name": c.name,
            "objects_count": len(c.objects),
            "children_collections": [child.name for child in c.children],
        })

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "collections": items,
    }
