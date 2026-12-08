"""Overlay MCP Server package for Blender.
Exposes semantic tools to Claude, GPT, and other MCP clients.
"""

from .server import mcp, main

__all__ = ["mcp", "main"]
