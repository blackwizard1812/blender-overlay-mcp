"""Blender Overlay Addon - Secure, Minimalist MCP Bridge for Blender.

Eliminates arbitrary code execution (no execute_code, eval, or exec).
Exposes a deterministic, declarative operations catalog over a loopback TCP socket.
"""

from __future__ import annotations

import logging
import queue
from typing import Any

bl_info = {
    "name": "Blender MCP Overlay Addon",
    "author": "Erwan / Assistant",
    "version": (1, 0, 0),
    "blender": (4, 0, 0),
    "location": "Background TCP Service (127.0.0.1:9876)",
    "description": "Secure, token-efficient overlay bridge for Blender and Model Context Protocol",
    "category": "Interface",
}

try:
    import bpy
except ImportError:
    bpy = None  # type: ignore

from .auth import AuthManager
from .dispatcher import Dispatcher
from .job_manager import JobManager
from .transport import RequestFuture, TransportServer

logger = logging.getLogger("blender_overlay")

# Global addon state
_auth_manager: AuthManager | None = None
_job_manager: JobManager | None = None
_dispatcher: Dispatcher | None = None
_transport_server: TransportServer | None = None
_request_queue: queue.Queue[RequestFuture] | None = None


def _drain_queue_timer() -> float | None:
    """Timer callback executing on Blender's main UI thread.

    Drains queued requests and advances cooperative background jobs.
    """
    global _request_queue, _dispatcher, _job_manager
    if _request_queue is None or _dispatcher is None or _job_manager is None:
        return None

    # 1. Drain pending incoming requests
    while not _request_queue.empty():
        try:
            future = _request_queue.get_nowait()
        except queue.Empty:
            break

        # Acquire execution lock before checking state to avoid race condition
        with _dispatcher._execution_lock:
            if not future.try_begin_execution():
                # Already timed out or cancelled while queued
                continue

            try:
                # Execute action safely on Blender main thread
                response = _dispatcher.dispatch(future.data, context=bpy.context if bpy else None)
                future.finish_execution(response)
            except Exception as e:
                logger.error(f"Execution error in operation: {e}", exc_info=True)
                future.finish_execution({
                    "id": future.data.get("id"),
                    "status": "ERROR",
                    "error": {"code": type(e).__name__, "message": str(e)},
                })

    # 2. Advance any cooperative jobs
    try:
        with _dispatcher._execution_lock:
            _job_manager.tick()
    except Exception as e:
        logger.error(f"Error ticking JobManager: {e}", exc_info=True)

    # Return float interval (50ms) to keep timer alive
    return 0.05


def register() -> None:
    """Register addon and start TCP bridge."""
    global _auth_manager, _job_manager, _dispatcher, _transport_server, _request_queue

    logger.info("Initializing Blender MCP Overlay Addon...")
    _auth_manager = AuthManager()
    _auth_manager.generate_and_save_token()

    _job_manager = JobManager()
    _dispatcher = Dispatcher(job_manager=_job_manager)
    _request_queue = queue.Queue()

    _transport_server = TransportServer(
        auth_manager=_auth_manager,
        request_queue=_request_queue,
        host="127.0.0.1",
        port=9876,
    )
    _transport_server.start()

    if bpy is not None:
        if not bpy.app.timers.is_registered(_drain_queue_timer):
            bpy.app.timers.register(_drain_queue_timer, persistent=True)

    logger.info("Blender MCP Overlay Addon successfully registered and running.")


def unregister() -> None:
    """Unregister addon, stop background threads, and cleanup."""
    global _auth_manager, _job_manager, _dispatcher, _transport_server, _request_queue

    logger.info("Stopping Blender MCP Overlay Addon...")

    if bpy is not None:
        if bpy.app.timers.is_registered(_drain_queue_timer):
            bpy.app.timers.unregister(_drain_queue_timer)

    if _transport_server is not None:
        _transport_server.stop()
        _transport_server = None

    if _auth_manager is not None:
        _auth_manager.cleanup()
        _auth_manager = None

    _job_manager = None
    _dispatcher = None
    _request_queue = None

    logger.info("Blender MCP Overlay Addon stopped and cleaned up.")


if __name__ == "__main__":
    register()
