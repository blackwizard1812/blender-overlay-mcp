"""Client TCP transport for Overlay MCP Server.

Implements:
- 2 MiB send-size verification prior to network transmission.
- 48 MiB receive-size handling for base64 responses.
- Big-Endian uint32 framing and socket connection management.
- Thread-safe socket locking across concurrent tool executions.
"""

from __future__ import annotations

import json
import logging
import socket
import struct
import threading
import uuid
from typing import Any

from .config import DEFAULT_HOST, DEFAULT_PORT, load_auth_token

logger = logging.getLogger("overlay_server.transport")

MAX_SEND_SIZE = 2 * 1024 * 1024        # 2 MiB
MAX_RECV_SIZE = 48 * 1024 * 1024       # 48 MiB
HEADER_SIZE = 4


class BlenderClientError(Exception):
    """Base exception for communication errors with Blender Overlay."""
    pass


class BlenderConnectionError(BlenderClientError):
    """Raised when cannot connect to Blender."""
    pass


class BlenderProtocolError(BlenderClientError):
    """Raised on protocol violation or oversized frames."""
    pass


class BlenderOverlayClient:
    """Synchronous TCP client communicating with Blender Overlay Addon.
    Thread-safe: protects the shared socket with an internal lock.
    """

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT):
        self.host = host
        self.port = port
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()

    def _ensure_connected(self) -> socket.socket:
        """Connect to Blender socket if not currently connected."""
        if self._sock is not None:
            return self._sock

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(30.0)
            sock.connect((self.host, self.port))
            self._sock = sock
            return self._sock
        except OSError as e:
            raise BlenderConnectionError(
                f"Could not connect to Blender Overlay at {self.host}:{self.port}. "
                "Ensure Blender is running with the Overlay Addon enabled."
            ) from e

    def close(self) -> None:
        """Close connection to Blender."""
        with self._lock:
            if self._sock:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None

    def send_request(
        self,
        req_type: str,
        action: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send a framed request to Blender and return parsed JSON response in a thread-safe manner."""
        token = load_auth_token()
        if not token:
            raise BlenderClientError(
                "Authentication token not found. Ensure Blender Overlay Addon is running."
            )

        req_id = f"mcp_{uuid.uuid4().hex[:8]}"
        payload = {
            "protocol": "blend-overlay/v1",
            "id": req_id,
            "token": token,
            "type": req_type,
            "action": action,
            "params": params or {},
        }

        raw_bytes = json.dumps(payload).encode("utf-8")

        # 1. Enforce 2 MiB limit on outbound requests before sending
        if len(raw_bytes) > MAX_SEND_SIZE:
            raise BlenderProtocolError(
                f"Request payload ({len(raw_bytes)} bytes) exceeds client-side maximum limit of {MAX_SEND_SIZE} bytes."
            )

        framed_msg = struct.pack(">I", len(raw_bytes)) + raw_bytes

        with self._lock:
            sock = self._ensure_connected()
            try:
                sock.sendall(framed_msg)
                return self._read_response(sock)
            except (socket.timeout, OSError) as e:
                # Invalidate socket inside lock
                if self._sock:
                    try:
                        self._sock.close()
                    except OSError:
                        pass
                    self._sock = None
                raise BlenderConnectionError(f"Socket error communicating with Blender: {e}") from e

    def _read_response(self, sock: socket.socket) -> dict[str, Any]:
        """Read 4-byte header and full payload up to 48 MiB."""
        header = self._recv_exact(sock, HEADER_SIZE)
        length = struct.unpack(">I", header)[0]

        if length <= 0 or length > MAX_RECV_SIZE:
            raise BlenderProtocolError(
                f"Incoming frame size {length} violates limits (max {MAX_RECV_SIZE} bytes)."
            )

        payload_bytes = self._recv_exact(sock, length)
        try:
            return json.loads(payload_bytes.decode("utf-8"))
        except Exception as e:
            raise BlenderProtocolError(f"Invalid JSON received from Blender: {e}") from e

    def _recv_exact(self, sock: socket.socket, num_bytes: int) -> bytes:
        """Read exactly num_bytes from stream."""
        buf = bytearray()
        while len(buf) < num_bytes:
            chunk = sock.recv(min(65536, num_bytes - len(buf)))
            if not chunk:
                raise BlenderConnectionError("Connection closed unexpectedly by Blender.")
            buf.extend(chunk)
        return bytes(buf)
