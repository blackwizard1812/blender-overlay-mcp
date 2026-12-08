"""Pydantic schemas for deterministic scene actions with discriminated unions."""

from __future__ import annotations

from typing import Annotated, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, field_validator


class CreatePrimitiveAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["mesh.create_primitive"]
    primitive_type: Literal["CUBE", "CYLINDER", "SPHERE", "PLANE"] = Field(
        description="Type of geometric primitive to instantiate."
    )
    name: str = Field(min_length=1, max_length=64, description="Unique name for the created object.")
    location: tuple[float, float, float] = Field(default=(0.0, 0.0, 0.0), description="[X, Y, Z] world position.")
    rotation: tuple[float, float, float] = Field(default=(0.0, 0.0, 0.0), description="[X, Y, Z] Euler angles in radians.")
    scale: tuple[float, float, float] = Field(default=(1.0, 1.0, 1.0), description="[X, Y, Z] scale multipliers.")
    radius: float | None = Field(default=None, gt=0, description="Radius for cylinder or sphere.")
    depth: float | None = Field(default=None, gt=0, description="Height/depth for cylinder.")
    segments: int | None = Field(default=None, ge=3, le=128, description="Number of circular segments.")
    ring_count: int | None = Field(default=None, ge=3, le=128, description="Rings for UV sphere.")
    size: float | None = Field(default=None, gt=0, description="Size for plane or cube.")


class TransformObjectAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["mesh.transform"]
    target_name: str = Field(min_length=1, description="Name of the object to modify.")
    location: tuple[float, float, float] | None = Field(default=None, description="New [X, Y, Z] location.")
    rotation_euler: tuple[float, float, float] | None = Field(default=None, description="New [X, Y, Z] Euler rotation in radians.")
    scale: tuple[float, float, float] | None = Field(default=None, description="New [X, Y, Z] scale multipliers.")


class ApplyMaterialAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["material.apply_basic"]
    target_object: str = Field(min_length=1, description="Name of the object receiving the material.")
    material_name: str = Field(min_length=1, max_length=64, description="Name of the material.")
    base_color: tuple[float, float, float, float] = Field(
        default=(0.8, 0.8, 0.8, 1.0),
        description="RGBA color values (each 0.0 to 1.0)."
    )
    metallic: float = Field(default=0.0, ge=0.0, le=1.0, description="Metallic coefficient (0.0 to 1.0).")
    roughness: float = Field(default=0.5, ge=0.0, le=1.0, description="Surface roughness (0.0 to 1.0).")

    @field_validator("base_color")
    @classmethod
    def validate_rgba_bounds(cls, v: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        for i, channel in enumerate(v):
            if not (0.0 <= channel <= 1.0):
                raise ValueError(f"Color channel {i} ({channel}) is out of bounds [0.0, 1.0].")
        return v


# Discriminated union by action field
ExecuteActionParams = Annotated[
    Union[CreatePrimitiveAction, TransformObjectAction, ApplyMaterialAction],
    Field(discriminator="action"),
]
