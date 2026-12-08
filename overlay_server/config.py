"""Configuration module for Overlay MCP server."""

from __future__ import annotations

import os
import sys

DEFAULT_HOST = os.environ.get("BLENDER_OVERLAY_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("BLENDER_OVERLAY_PORT", "9876"))


def get_default_token_path() -> str:
    """Return default location of the authentication token file."""
    if sys.platform == "win32":
        base_dir = os.environ.get("LOCALAPPDATA", os.path.expanduser("~\\AppData\\Local"))
        target_dir = os.path.join(base_dir, "blender_overlay")
    else:
        target_dir = os.path.expanduser("~/.config/blender_overlay")
    return os.path.join(target_dir, "auth_token")


def load_auth_token(custom_path: str | None = None) -> str | None:
    """Load token from environment variable or secret file."""
    env_token = os.environ.get("BLENDER_OVERLAY_TOKEN")
    if env_token:
        return env_token.strip()

    token_path = custom_path or get_default_token_path()
    if os.path.exists(token_path):
        try:
            with open(token_path, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return None
    return None
