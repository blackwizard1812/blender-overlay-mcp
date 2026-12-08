"""Dispatcher and Hot-Reload engine for Blender Overlay MCP.

Implements:
- Shared execution lock (_execution_lock) protecting operations and hot-reload.
- Dynamic symbol resolution on sys.modules to prevent stale function references.
- Routing for CALL, CALL_ASYNC, JOB_POLL, JOB_CANCEL, and SYSTEM_RELOAD.
"""

from __future__ import annotations

import importlib
import logging
import sys
import threading
import time
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    import bpy
    from .job_manager import JobManager

logger = logging.getLogger("blender_overlay.dispatcher")


class Dispatcher:
    """Routes declarative action requests to isolated bpy operations."""

    def __init__(self, job_manager: JobManager):
        self.job_manager = job_manager
        self._execution_lock = threading.Lock()
        # Registry maps action_name -> (module_subname, function_name)
        self._registry: dict[str, tuple[str, str]] = {}
        self._register_default_actions()

    def _register_default_actions(self) -> None:
        """Register the closed catalog of deterministic operations."""
        # Scene operations
        self._registry["scene.inspect"] = ("scene_ops", "inspect_scene")

        # Mesh operations
        self._registry["mesh.create_primitive"] = ("mesh_ops", "create_primitive")
        self._registry["mesh.transform"] = ("mesh_ops", "transform_object")

        # Material operations
        self._registry["material.apply_basic"] = ("material_ops", "apply_basic_material")

        # Render operations
        self._registry["render.capture_preview"] = ("render_ops", "capture_preview")

    def register_action(self, action: str, module_subname: str, func_name: str) -> None:
        """Register a custom operation handler."""
        self._registry[action] = (module_subname, func_name)

    def dispatch(self, request: dict[str, Any], context: Any = None) -> dict[str, Any]:
        """Dispatch a validated request to the appropriate handler.

        Called by Blender's main thread (inside _drain_queue_timer) under _execution_lock.
        """
        req_id = request.get("id")
        req_type = request.get("type", "CALL")
        action = request.get("action")
        params = request.get("params", {})

        start_time = time.time()

        # 1. System administrative commands
        if req_type == "SYSTEM_RELOAD":
            return self.execute_system_reload(req_id)

        # 2. Job control commands
        if req_type == "JOB_POLL" or action == "job.get_status":
            job_id = params.get("job_id")
            if not job_id:
                return {
                    "id": req_id,
                    "status": "ERROR",
                    "error": {"code": "MISSING_PARAM", "message": "job_id is required for polling."},
                }
            status_data = self.job_manager.get_status(job_id)
            if not status_data:
                return {
                    "id": req_id,
                    "status": "ERROR",
                    "error": {"code": "JOB_NOT_FOUND", "message": f"Job {job_id} not found."},
                }
            return {
                "id": req_id,
                "status": "SUCCESS",
                "result": status_data,
            }

        if req_type == "JOB_CANCEL" or action == "job.cancel":
            job_id = params.get("job_id")
            if not job_id:
                return {
                    "id": req_id,
                    "status": "ERROR",
                    "error": {"code": "MISSING_PARAM", "message": "job_id is required for cancellation."},
                }
            cancel_res = self.job_manager.cancel_job(job_id)
            return {
                "id": req_id,
                "status": "SUCCESS" if cancel_res.get("success") else "ERROR",
                "result": cancel_res,
            }

        # 3. Business operations (CALL and CALL_ASYNC)
        if not action or action not in self._registry:
            return {
                "id": req_id,
                "status": "ERROR",
                "error": {
                    "code": "UNKNOWN_ACTION",
                    "message": f"Action '{action}' is not in the allowed operations catalog.",
                },
            }

        module_subname, func_name = self._registry[action]
        handler = self._resolve_handler(module_subname, func_name)
        if handler is None:
            return {
                "id": req_id,
                "status": "ERROR",
                "error": {
                    "code": "HANDLER_NOT_RESOLVED",
                    "message": f"Could not dynamically resolve handler {func_name} in {module_subname}.",
                },
            }

        # Handle Asynchronous launch
        if req_type == "CALL_ASYNC":
            try:
                # If handler returns a generator, register as cooperative job
                # Otherwise, execute synchronously and complete immediately
                gen_or_result = handler(context, params)
                if hasattr(gen_or_result, "__iter__") and hasattr(gen_or_result, "__next__"):
                    job = self.job_manager.create_job(action=action, generator=gen_or_result)
                    return {
                        "id": req_id,
                        "status": "ACCEPTED",
                        "job_id": job.job_id,
                        "poll_interval_ms": 100,
                    }
                else:
                    # Monolithic immediate completion
                    job_id = f"job_mono_{int(time.time()*1000)}"
                    return {
                        "id": req_id,
                        "status": "ACCEPTED",
                        "job_id": job_id,
                        "immediate_result": gen_or_result,
                    }
            except Exception as e:
                logger.error(f"Error launching async action {action}: {e}", exc_info=True)
                return {
                    "id": req_id,
                    "status": "ERROR",
                    "error": {"code": type(e).__name__, "message": str(e)},
                }

        # Handle Synchronous execution
        try:
            result = handler(context, params)
            elapsed_ms = round((time.time() - start_time) * 1000, 2)
            return {
                "id": req_id,
                "status": "SUCCESS",
                "execution_time_ms": elapsed_ms,
                "result": result,
            }
        except Exception as e:
            elapsed_ms = round((time.time() - start_time) * 1000, 2)
            logger.error(f"Error executing synchronous action {action}: {e}", exc_info=True)
            return {
                "id": req_id,
                "status": "ERROR",
                "execution_time_ms": elapsed_ms,
                "error": {"code": type(e).__name__, "message": str(e)},
            }

    def _resolve_handler(self, module_subname: str, func_name: str) -> Callable | None:
        """Dynamically resolve handler from sys.modules using the real __package__."""
        pkg = __package__
        if not pkg:
            raise RuntimeError("Cannot resolve overlay_ops: __package__ is not defined.")
        full_mod_name = f"{pkg}.overlay_ops.{module_subname}"

        mod = sys.modules.get(full_mod_name)
        if mod is None:
            try:
                mod = importlib.import_module(full_mod_name)
            except Exception as e:
                logger.error(f"Failed to import module {full_mod_name}: {e}")
                return None

        handler = getattr(mod, func_name, None)
        if not callable(handler):
            logger.error(f"Symbol {func_name} in {full_mod_name} is not callable.")
            return None

        return handler

    def execute_system_reload(self, req_id: str | None = None) -> dict[str, Any]:
        """Perform sequential non-transactional hot-reload of overlay_ops modules."""
        pkg = __package__
        if not pkg:
            return {
                "id": req_id,
                "status": "ERROR",
                "error": {"code": "RELOAD_FAILED", "message": "Cannot determine __package__ for hot-reload."},
            }

        modules = [
            f"{pkg}.overlay_ops.scene_ops",
            f"{pkg}.overlay_ops.mesh_ops",
            f"{pkg}.overlay_ops.material_ops",
            f"{pkg}.overlay_ops.render_ops",
        ]

        reloaded = []
        try:
            for mod_name in modules:
                if mod_name in sys.modules:
                    importlib.reload(sys.modules[mod_name])
                else:
                    importlib.import_module(mod_name)
                reloaded.append(mod_name)

            logger.info(f"Successfully reloaded modules: {reloaded}")
            return {
                "id": req_id,
                "status": "SUCCESS",
                "result": {"reloaded_modules": reloaded},
            }
        except Exception as e:
            logger.critical(f"Hot-reload failed mid-process: {e}", exc_info=True)
            return {
                "id": req_id,
                "status": "ERROR",
                "error": {
                    "code": "HOT_RELOAD_FAILED",
                    "message": f"Reload failed at {reloaded[-1] if reloaded else 'start'}: {str(e)}",
                    "partially_reloaded": reloaded,
                },
            }
