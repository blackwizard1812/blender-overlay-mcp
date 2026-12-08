"""Transport layer for Blender Overlay MCP.

Implements:
- Asymmetric TCP framing (2 MiB IN / 48 MiB OUT).
- Thread-safe RequestFuture machine state with strict race-condition handling.
- Loopback-only socket server dispatching requests to Blender's main thread queue.
"""

from __future__ import annotations

import enum
import json
import logging
import queue
import select
import socket
import struct
import threading
import time
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from .auth import AuthManager

logger = logging.getLogger("blender_overlay.transport")

MAX_INCOMING_FRAME = 2 * 1024 * 1024       # 2 MiB
MAX_OUTGOING_FRAME = 48 * 1024 * 1024      # 48 MiB
HEADER_SIZE = 4                            # 4 bytes uint32 Big-Endian


class FramingState(enum.Enum):
    READING_HEADER = enum.auto()
    READING_PAYLOAD = enum.auto()


class RequestState(enum.Enum):
    QUEUED = enum.auto()
    RUNNING = enum.auto()
    COMPLETED = enum.auto()
    TIMED_OUT = enum.auto()
    CANCELLED = enum.auto()
    ABANDONED = enum.auto()


class RequestFuture:
    """Thread-safe state machine for synchronous requests."""

    def __init__(self, request_data: dict[str, Any]):
        self.data = request_data
        self.state = RequestState.QUEUED
        self.lock = threading.Lock()
        self.event = threading.Event()
        self.response: dict[str, Any] | None = None

    def mark_timed_out(self) -> bool:
        """Invoked by the network thread when its wait timeout expires."""
        with self.lock:
            if self.state == RequestState.QUEUED:
                self.state = RequestState.TIMED_OUT
                return True
            elif self.state == RequestState.RUNNING:
                self.state = RequestState.ABANDONED
                return False
            return False

    def mark_cancelled(self) -> bool:
        """Invoked if client disconnects while the request is still queued."""
        with self.lock:
            if self.state == RequestState.QUEUED:
                self.state = RequestState.CANCELLED
                return True
            elif self.state == RequestState.RUNNING:
                self.state = RequestState.ABANDONED
                return False
            return False

    def try_begin_execution(self) -> bool:
        """Invoked by the Blender main thread under dispatcher._execution_lock.

        Returns True if the operation may proceed, False if it was timed out or cancelled.
        """
        with self.lock:
            if self.state == RequestState.QUEUED:
                self.state = RequestState.RUNNING
                return True
            return False

    def finish_execution(self, response: dict[str, Any]) -> None:
        """Invoked by the Blender main thread when operation finishes."""
        with self.lock:
            self.response = response
            if self.state == RequestState.RUNNING:
                self.state = RequestState.COMPLETED
            self.event.set()


class FrameParser:
    """Incremental TCP stream parser handling fragmentation and size limits."""

    def __init__(self, max_payload_size: int = MAX_INCOMING_FRAME):
        self.max_payload_size = max_payload_size
        self.state = FramingState.READING_HEADER
        self.buffer = bytearray()
        self.expected_length = HEADER_SIZE

    def feed(self, chunk: bytes) -> list[bytes]:
        """Feed bytes into the parser and return any fully assembled frames."""
        self.buffer.extend(chunk)
        frames: list[bytes] = []

        while True:
            if self.state == FramingState.READING_HEADER:
                if len(self.buffer) < HEADER_SIZE:
                    break
                header_bytes = bytes(self.buffer[:HEADER_SIZE])
                del self.buffer[:HEADER_SIZE]
                self.expected_length = struct.unpack(">I", header_bytes)[0]

                if self.expected_length <= 0 or self.expected_length > self.max_payload_size:
                    raise ValueError(
                        f"Frame size {self.expected_length} bytes exceeds maximum limit ({self.max_payload_size} bytes)."
                    )
                self.state = FramingState.READING_PAYLOAD

            if self.state == FramingState.READING_PAYLOAD:
                if len(self.buffer) < self.expected_length:
                    break
                payload = bytes(self.buffer[:self.expected_length])
                del self.buffer[:self.expected_length]
                frames.append(payload)
                self.state = FramingState.READING_HEADER

        return frames


def pack_frame(payload_bytes: bytes, max_allowed: int = MAX_OUTGOING_FRAME) -> bytes:
    """Prefix bytes with 4-byte uint32 Big-Endian length."""
    length = len(payload_bytes)
    if length > max_allowed:
        raise ValueError(f"Payload size {length} exceeds maximum frame limit ({max_allowed}).")
    return struct.pack(">I", length) + payload_bytes


class TransportServer:
    """TCP server running on loopback (127.0.0.1) in a dedicated background thread."""

    def __init__(
        self,
        auth_manager: AuthManager,
        request_queue: queue.Queue[RequestFuture],
        host: str = "127.0.0.1",
        port: int = 9876,
    ):
        self.auth_manager = auth_manager
        self.request_queue = request_queue
        self.host = host
        self.port = port
        self.running = False
        self._server_sock: socket.socket | None = None
        self._listener_thread: threading.Thread | None = None
        self._client_threads: list[threading.Thread] = []
        self._active_clients: set[socket.socket] = set()
        self._clients_lock = threading.Lock()

    def start(self) -> None:
        """Start listening on the loopback socket."""
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.bind((self.host, self.port))
        self._server_sock.listen(5)
        self._server_sock.settimeout(0.5)

        self.running = True
        self._listener_thread = threading.Thread(
            target=self._accept_loop,
            name="blender_overlay_tcp_listener",
            daemon=True,
        )
        self._listener_thread.start()
        logger.info(f"TransportServer listening on {self.host}:{self.port}")

    def stop(self) -> None:
        """Stop listener, close active client sockets, and join worker threads."""
        self.running = False

        # Close all active client connections to unblock pending operations
        with self._clients_lock:
            for sock in list(self._active_clients):
                try:
                    sock.close()
                except OSError:
                    pass
            self._active_clients.clear()

        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None

        if self._listener_thread and self._listener_thread.is_alive():
            self._listener_thread.join(timeout=1.0)

        # Join and prune client threads
        for t in list(self._client_threads):
            if t.is_alive():
                t.join(timeout=0.5)
        self._client_threads.clear()
        logger.info("TransportServer stopped.")

    def _accept_loop(self) -> None:
        """Accept incoming client connections."""
        while self.running:
            try:
                if not self._server_sock:
                    break
                client_sock, client_addr = self._server_sock.accept()
                with self._clients_lock:
                    self._active_clients.add(client_sock)

                client_thread = threading.Thread(
                    target=self._handle_client,
                    args=(client_sock, client_addr),
                    name=f"blender_overlay_client_{client_addr[1]}",
                    daemon=True,
                )
                self._client_threads = [t for t in self._client_threads if t.is_alive()]
                self._client_threads.append(client_thread)
                client_thread.start()
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception as e:
                logger.error(f"Error in accept loop: {e}", exc_info=True)

    def _handle_client(self, sock: socket.socket, addr: tuple[str, int]) -> None:
        """Read framed JSON messages from a connected client and process requests."""
        logger.info(f"Client connected: {addr}")
        sock.settimeout(1.0)
        parser = FrameParser(max_payload_size=MAX_INCOMING_FRAME)

        try:
            while self.running:
                try:
                    chunk = sock.recv(65536)
                    if not chunk:
                        logger.info(f"Client disconnected gracefully: {addr}")
                        break

                    frames = parser.feed(chunk)
                    for frame in frames:
                        self._process_frame(sock, frame)

                except socket.timeout:
                    continue
                except ValueError as ve:
                    logger.warning(f"Protocol violation from {addr}: {ve}")
                    try:
                        err_resp = pack_frame(json.dumps({
                            "status": "ERROR",
                            "error": {"code": "FRAME_TOO_LARGE", "message": str(ve)}
                        }).encode("utf-8"))
                        sock.sendall(err_resp)
                    except OSError:
                        pass
                    break
                except OSError as oe:
                    logger.info(f"Socket closed for {addr}: {oe}")
                    break
                except Exception as e:
                    logger.error(f"Unexpected error handling client {addr}: {e}", exc_info=True)
                    break
        finally:
            with self._clients_lock:
                self._active_clients.discard(sock)
            try:
                sock.close()
            except OSError:
                pass

    def _process_frame(self, sock: socket.socket, frame: bytes) -> None:
        """Parse JSON payload, verify auth token, enqueue request, and monitor disconnects."""
        try:
            msg = json.loads(frame.decode("utf-8"))
        except Exception as e:
            sock.sendall(pack_frame(json.dumps({
                "status": "ERROR",
                "error": {"code": "INVALID_JSON", "message": str(e)}
            }).encode("utf-8")))
            return

        # Authenticate token via constant-time comparison
        token = msg.get("token")
        if not self.auth_manager.verify_token(token):
            logger.warning("Authentication failed: invalid or missing token.")
            sock.sendall(pack_frame(json.dumps({
                "id": msg.get("id"),
                "status": "ERROR",
                "error": {"code": "UNAUTHORIZED", "message": "Authentication token missing or invalid."}
            }).encode("utf-8")))
            return

        # Prepare future and enqueue
        future = RequestFuture(msg)
        self.request_queue.put(future)

        # Active polling loop: monitor both future event and client socket disconnect
        start_time = time.time()
        timed_out = False
        disconnected = False

        while not future.event.is_set():
            if time.time() - start_time > 30.0:
                timed_out = True
                break

            # Check if socket disconnected
            try:
                readable, _, _ = select.select([sock], [], [], 0.05)
                if readable:
                    peek = sock.recv(1, socket.MSG_PEEK)
                    if peek == b"":
                        disconnected = True
                        break
            except (socket.error, OSError):
                disconnected = True
                break

            future.event.wait(timeout=0.05)

        if disconnected:
            logger.info("Client disconnected before request completion; marking request CANCELLED.")
            future.mark_cancelled()
            return

        if timed_out and not future.event.is_set():
            future.mark_timed_out()
            try:
                sock.sendall(pack_frame(json.dumps({
                    "id": msg.get("id"),
                    "status": "ERROR",
                    "error": {"code": "TIMEOUT", "message": "Operation timed out waiting for Blender thread."}
                }).encode("utf-8")))
            except OSError:
                pass
            return

        # Check response
        response = future.response or {
            "id": msg.get("id"),
            "status": "ERROR",
            "error": {"code": "EMPTY_RESPONSE", "message": "No response was recorded."}
        }
        resp_bytes = json.dumps(response).encode("utf-8")
        try:
            sock.sendall(pack_frame(resp_bytes))
        except OSError:
            pass
