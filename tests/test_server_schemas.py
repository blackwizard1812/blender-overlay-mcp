"""Unit tests for Overlay Server Pydantic schemas."""

import unittest
from pydantic import ValidationError

from overlay_server.schemas.actions import (
    ApplyMaterialAction,
    CreatePrimitiveAction,
    TransformObjectAction,
)
from overlay_server.schemas.inspect import InspectSceneParams


class TestInspectSceneParams(unittest.TestCase):
    def test_default_summary(self):
        params = InspectSceneParams()
        self.assertEqual(params.mode, "summary")
        self.assertEqual(params.limit, 20)
        self.assertEqual(params.offset, 0)

    def test_object_details_requires_object_name(self):
        with self.assertRaises(ValueError):
            InspectSceneParams(mode="object_details", object_name=None)

        with self.assertRaises(ValueError):
            InspectSceneParams(mode="object_details", object_name="   ")

        params = InspectSceneParams(mode="object_details", object_name="Pillar_01")
        self.assertEqual(params.object_name, "Pillar_01")

    def test_summary_strips_type_filter(self):
        params = InspectSceneParams(mode="summary", type_filter=["MESH"])
        self.assertIsNone(params.type_filter)

    def test_limit_bounds(self):
        with self.assertRaises(ValidationError):
            InspectSceneParams(mode="objects", limit=0)
        with self.assertRaises(ValidationError):
            InspectSceneParams(mode="objects", limit=101)


class TestActionSchemas(unittest.TestCase):
    def test_create_primitive_valid(self):
        action = CreatePrimitiveAction(
            action="mesh.create_primitive",
            primitive_type="CYLINDER",
            name="Pillar",
            location=(0.0, 0.0, 1.0),
            radius=0.5,
            depth=2.0,
        )
        self.assertEqual(action.primitive_type, "CYLINDER")
        self.assertEqual(action.location, (0.0, 0.0, 1.0))

    def test_create_primitive_invalid_type(self):
        with self.assertRaises(ValidationError):
            CreatePrimitiveAction(
                action="mesh.create_primitive",
                primitive_type="INVALID_SHAPE",  # type: ignore
                name="BadShape",
            )

    def test_transform_object_valid(self):
        action = TransformObjectAction(
            action="mesh.transform",
            target_name="Cube",
            location=(1.0, 2.0, 3.0),
        )
        self.assertEqual(action.target_name, "Cube")
        self.assertEqual(action.location, (1.0, 2.0, 3.0))

    def test_apply_material_bounds(self):
        # metallic > 1.0 should fail
        with self.assertRaises(ValidationError):
            ApplyMaterialAction(
                action="material.apply_basic",
                target_object="Cube",
                material_name="Chrome",
                metallic=1.5,
            )

        # Valid material
        action = ApplyMaterialAction(
            action="material.apply_basic",
            target_object="Cube",
            material_name="Chrome",
            metallic=1.0,
            roughness=0.1,
        )
        self.assertEqual(action.metallic, 1.0)


if __name__ == "__main__":
    unittest.main()
