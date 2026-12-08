"""End-to-End integration test testing Overlay Server Tools with Addon Transport.
Tests socket communication, authentication, Pydantic validation, and response formatting.
"""

import base64
import json
import queue
import threading
import time
import unittest

from blender_overlay_addon.auth import AuthManager
from blender_overlay_addon.dispatcher import Dispatcher
from blender_overlay_addon.job_manager import JobManager
from blender_overlay_addon.transport import TransportServer
from overlay_server import server
from overlay_server.client_transport import BlenderOverlayClient
from overlay_server.schemas.actions import CreatePrimitiveAction


class TestEndToEndOverlay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 1. Initialize Addon Backend on port 9899 (to avoid conflict with running instances)
        cls.auth_mgr = AuthManager()
        cls.auth_mgr.generate_and_save_token()

        cls.job_mgr = JobManager()
        cls.dispatcher = Dispatcher(job_manager=cls.job_mgr)
        cls.request_queue = queue.Queue()

        cls.transport = TransportServer(
            auth_manager=cls.auth_mgr,
            request_queue=cls.request_queue,
            host="127.0.0.1",
            port=9899,
        )
        cls.transport.start()

        # 2. Worker thread simulating Blender's main thread timer loop
        cls.running = True
        def fake_blender_timer():
            while cls.running:
                try:
                    future = cls.request_queue.get(timeout=0.1)
                except queue.Empty:
                    continue

                with cls.dispatcher._execution_lock:
                    if not future.try_begin_execution():
                        continue
                    # Provide dummy scene inspect / mesh response
                    action = future.data.get("action")
                    if action == "scene.inspect":
                        res = {
                            "unit_system": "METRIC",
                            "objects_count": 1,
                            "active_object": "Cube",
                            "selected_objects": ["Cube"],
                            "scene_extents": {"min": [-1, -1, -1], "max": [1, 1, 1]},
                        }
                    elif action == "mesh.create_primitive":
                        params = future.data.get("params", {})
                        res = {
                            "name": params.get("name", "TestPrim"),
                            "type": "MESH",
                            "created": True,
                            "polycount": 32,
                        }
                    elif action == "render.capture_preview":
                        res = {
                            "mime_type": "image/png",
                            "resolution": [512, 512],
                            # 1x1 transparent PNG in base64
                            "image_base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==",
                        }
                        future.finish_execution({
                            "id": future.data.get("id"),
                            "status": "ACCEPTED",
                            "job_id": "job_mock_capture",
                            "immediate_result": res,
                        })
                        continue
                    else:
                        res = {"status": "mock_ok"}

                    future.finish_execution({
                        "id": future.data.get("id"),
                        "status": "SUCCESS",
                        "execution_time_ms": 1.2,
                        "result": res,
                    })

        cls.worker = threading.Thread(target=fake_blender_timer, daemon=True)
        cls.worker.start()

        # 3. Configure overlay client to point to port 9899
        server._client = BlenderOverlayClient(host="127.0.0.1", port=9899)

    @classmethod
    def tearDownClass(cls):
        cls.running = False
        cls.transport.stop()
        cls.auth_mgr.cleanup()

    def test_tool_blender_inspect_scene(self):
        output = server.blender_inspect_scene(mode="summary")
        parsed = json.loads(output)
        self.assertEqual(parsed["unit_system"], "METRIC")
        self.assertEqual(parsed["active_object"], "Cube")

    def test_tool_blender_execute_action_create_primitive(self):
        action_param = CreatePrimitiveAction(
            action="mesh.create_primitive",
            primitive_type="CYLINDER",
            name="Tower",
            location=(0.0, 0.0, 2.0),
            scale=(1.0, 1.0, 4.0),
        )
        output = server.blender_execute_action(params=action_param)
        parsed = json.loads(output)
        self.assertTrue(parsed["created"])
        self.assertEqual(parsed["name"], "Tower")

    def test_tool_blender_execute_action_validation_error(self):
        from pydantic import ValidationError
        with self.assertRaises(ValidationError):
            CreatePrimitiveAction(
                action="mesh.create_primitive",
                primitive_type="NOT_A_PRIMITIVE",  # type: ignore
                name="Bad",
            )

    def test_tool_blender_capture_preview(self):
        contents = server.blender_capture_preview(resolution=(512, 512), shading_type="SOLID")
        self.assertEqual(len(contents), 2)
        # Check ImageContent
        img_content = contents[0]
        self.assertEqual(img_content.type, "image")
        self.assertEqual(img_content.mimeType, "image/png")
        self.assertIsInstance(img_content.data, str)
        decoded = base64.b64decode(img_content.data)
        self.assertGreater(len(decoded), 10)


if __name__ == "__main__":
    unittest.main()
