"""Authentication module for Blender Overlay MCP.

Manages ephemeral 256-bit authentication token in a 0600-permission file.
Enforces constant-time token comparison via hmac.compare_digest.
"""

import os
import sys
import secrets
import hmac
import logging

logger = logging.getLogger("blender_overlay.auth")

DEFAULT_TOKEN_DIR = os.path.expanduser("~/.config/blender_overlay")
TOKEN_FILENAME = "auth_token"


def get_token_path() -> str:
    """Return the absolute path to the authentication token file."""
    if sys.platform == "win32":
        base_dir = os.environ.get("LOCALAPPDATA", os.path.expanduser("~\\AppData\\Local"))
        target_dir = os.path.join(base_dir, "blender_overlay")
    else:
        target_dir = DEFAULT_TOKEN_DIR
    return os.path.join(target_dir, TOKEN_FILENAME)


class AuthManager:
    """Handles token generation, secure storage, and constant-time verification."""

    def __init__(self, token_path: str | None = None):
        self.token_path = token_path or get_token_path()
        self._token: str | None = None

    @property
    def token(self) -> str | None:
        return self._token

    def generate_and_save_token(self) -> str:
        """Generate a random 256-bit token and write it to a 0600-permission file."""
        self._token = secrets.token_hex(32)
        target_dir = os.path.dirname(self.token_path)
        os.makedirs(target_dir, mode=0o700, exist_ok=True)

        # Open exclusively with 0600 permissions, ensuring existing file permissions are fixed
        if os.path.exists(self.token_path):
            try:
                os.remove(self.token_path)
            except OSError:
                pass

        flags = os.O_CREAT | os.O_WRONLY | os.O_TRUNC
        fd = os.open(self.token_path, flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with open(fd, "w", encoding="utf-8") as f:
                f.write(self._token.strip())
        except Exception:
            # If open(fd) fails, ensure file descriptor is closed
            try:
                os.close(fd)
            except OSError:
                pass
            raise

        logger.info(f"Auth token generated and written to {self.token_path} with 0600 permissions.")
        return self._token

    def read_token(self) -> str | None:
        """Read token from file (used by external MCP client)."""
        if not os.path.exists(self.token_path):
            return None
        with open(self.token_path, "r", encoding="utf-8") as f:
            self._token = f.read().strip()
        return self._token

    def verify_token(self, provided_token: str | None) -> bool:
        """Verify token in constant time using hmac.compare_digest."""
        if not self._token or not provided_token:
            return False
        return hmac.compare_digest(self._token, provided_token)

    def cleanup(self) -> None:
        """Remove the token file on shutdown."""
        if os.path.exists(self.token_path):
            try:
                os.remove(self.token_path)
                logger.info(f"Auth token file removed: {self.token_path}")
            except OSError as e:
                logger.warning(f"Could not remove auth token file: {e}")
        self._token = None
