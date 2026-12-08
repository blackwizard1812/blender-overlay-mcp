"""Material operations for Blender Overlay MCP.

Implements declarative Principled BSDF shader construction and assignment.
"""

from __future__ import annotations

from typing import Any

try:
    import bpy
except ImportError:
    bpy = None  # type: ignore


def apply_basic_material(context: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Create or configure a Principled BSDF material and assign it to an object."""
    if bpy is None:
        raise RuntimeError("bpy is required for material operations.")

    scene = context.scene if context and hasattr(context, "scene") else bpy.context.scene

    target_name = params.get("target_object")
    if not target_name:
        raise ValueError("Parameter 'target_object' is required.")

    obj = scene.objects.get(target_name)
    if not obj:
        raise ValueError(f"Target object '{target_name}' not found.")

    mat_name = params.get("material_name", f"{target_name}_Mat")
    base_color = params.get("base_color", [0.8, 0.8, 0.8, 1.0])
    metallic = float(params.get("metallic", 0.0))
    roughness = float(params.get("roughness", 0.5))

    # Clamp ranges
    metallic = max(0.0, min(1.0, metallic))
    roughness = max(0.0, min(1.0, roughness))
    if len(base_color) == 3:
        base_color = list(base_color) + [1.0]
    elif len(base_color) != 4:
        raise ValueError("base_color must be RGBA (4 floats) or RGB (3 floats).")

    # 1. Fetch or create material
    mat = bpy.data.materials.get(mat_name)
    if not mat:
        mat = bpy.data.materials.new(name=mat_name)

    mat.use_nodes = True
    node_tree = mat.node_tree
    nodes = node_tree.nodes

    # 2. Locate Principled BSDF node by type (never localized name)
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if not bsdf:
        bsdf = nodes.new(type="ShaderNodeBsdfPrincipled")
        output_node = next((n for n in nodes if n.type == "OUTPUT_MATERIAL"), None)
        if not output_node:
            output_node = nodes.new(type="ShaderNodeOutputMaterial")
        node_tree.links.new(bsdf.outputs["BSDF"], output_node.inputs["Surface"])

    # 3. Assign shader parameters
    if "Base Color" in bsdf.inputs:
        bsdf.inputs["Base Color"].default_value = base_color
    if "Metallic" in bsdf.inputs:
        bsdf.inputs["Metallic"].default_value = metallic
    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = roughness

    # 4. Assign material to object
    if hasattr(obj.data, "materials"):
        if len(obj.data.materials) == 0:
            obj.data.materials.append(mat)
        else:
            obj.data.materials[0] = mat

    return {
        "target_object": obj.name,
        "material_name": mat.name,
        "base_color": [round(c, 3) for c in base_color],
        "metallic": round(metallic, 3),
        "roughness": round(roughness, 3),
    }
