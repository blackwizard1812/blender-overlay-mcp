"""Schema exports for Overlay MCP server."""

from .actions import (
    ApplyMaterialAction,
    CreatePrimitiveAction,
    ExecuteActionParams,
    TransformObjectAction,
)
from .inspect import InspectSceneParams

__all__ = [
    "InspectSceneParams",
    "CreatePrimitiveAction",
    "TransformObjectAction",
    "ApplyMaterialAction",
    "ExecuteActionParams",
]
