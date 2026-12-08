"""Pydantic schema for scene inspection with cross-field validation constraints."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, model_validator


class InspectSceneParams(BaseModel):
    mode: Literal["summary", "objects", "object_details", "collections"] = Field(
        default="summary",
        description="Type of inspection. 'summary' is compact (<80 tokens). 'objects' lists objects. 'object_details' inspects a specific object. 'collections' lists collections."
    )
    object_name: str | None = Field(
        default=None,
        description="Name of the target object. Mandatory if mode is 'object_details', ignored otherwise."
    )
    type_filter: list[Literal["MESH", "CAMERA", "LIGHT", "CURVE", "EMPTY"]] | None = Field(
        default=None,
        description="Optional list of object types to filter (only valid when mode is 'objects')."
    )
    collection_name: str | None = Field(
        default=None,
        description="Optional collection name to scope objects search."
    )
    limit: int = Field(
        default=20,
        ge=1,
        le=100,
        description="Pagination limit (applies to 'objects' and 'collections')."
    )
    offset: int = Field(
        default=0,
        ge=0,
        description="Pagination offset (applies to 'objects' and 'collections')."
    )

    @model_validator(mode="after")
    def validate_cross_field_rules(self) -> "InspectSceneParams":
        if self.mode == "object_details":
            if not self.object_name or not self.object_name.strip():
                raise ValueError("Parameter 'object_name' is strictly required when mode is 'object_details'.")
        elif self.mode in ("summary", "collections"):
            if self.type_filter:
                self.type_filter = None
        return self
