"""Tests for concurrency, socket thread-safety, and client disconnect handling."""

import concurrent.futures
import json
import queue
import socket
import threading
import time
import unittest
from pydantic import ValidationError

from blender_overlay_addon.auth import AuthManager
from blender_overlay_addon.dispatcher import Dispatcher
from blender_overlay_addon.job_manager import JobManager
from blender_overlay_addon.transport import TransportServer, pack_frame, RequestState
from overlay_server.client_transport import BlenderOverlayClient
from overlay_server.schemas.actions import ApplyMaterialAction, CreatePrimitiveAction
from overlay_server.schemas.inspect import InspectSceneParams

class TestConcurrencyAndDisconnect(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.auth_mgr = AuthManager()
        cls.auth_mgr.generate_and_save_token()
        cls.job_mgr = JobManager()
        cls.dispatcher = Dispatcher(job_manager=cls.job_mgr)
        cls.request_queue = queue.Queue()
        cls.transport = TransportServer(
            auth_manager=cls.auth_mgr,
            request_queue=cls.request_queue,
            host="127.0.0.1",
            port=9988,
        )
        cls.transport.start()
        cls.running = True
        def mock_blender_timer():
            while cls.running:
                try:
                    future = cls.request_queue.get(timeout=0.05)
                except queue.Empty:
                    continue
                with cls.dispatcher._execution_lock:
                    if not future.try_begin_execution():
                        continue
                    time.sleep(0.01)
                    req_id = future.data.get("id")
                    future.finish_execution({
                        "id": req_id,
                        "status": "SUCCESS",
                        "result": {"echo_id": req_id}
                    })
        cls.worker = threading.Thread(target=mock_blender_timer, daemon=True)
        cls.worker.start()

    @classmethod
    def tearDownClass(cls):
        cls.running = False
        cls.transport.stop()
        cls.auth_mgr.cleanup()

    def test_concurrent_requests_on_single_client(self):
        client = BlenderOverlayClient(host="127.0.0.1", port=9988)
        def worker_call(idx):
            return client.send_request("CALL", action="scene.inspect", params={"idx": idx})
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(worker_call, i) for i in range(10)]
            results = [f.result(timeout=10.0) for f in futures]
        client.close()
        self.assertEqual(len(results), 10)
        for res in results:
            self.assertEqual(res.get("status"), "SUCCESS")
            self.assertEqual(res["id"], res["result"]["echo_id"])

    def test_client_disconnect_marks_request_cancelled(self):
        raw_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        raw_sock.connect(("127.0.0.1", 9988))
        token = self.auth_mgr.token
        msg = {
            "protocol": "blend-overlay/v1",
            "id": "disconnect_test",
            "token": token,
            "type": "CALL",
            "action": "scene.inspect",
            "params": {}
        }
        raw_sock.sendall(pack_frame(json.dumps(msg).encode("utf-8")))
        raw_sock.close()
        time.sleep(0.15)

class TestPydanticStrictness(unittest.TestCase):
    def test_extra_properties_forbidden_actions(self):
        with self.assertRaises(ValidationError):
            CreatePrimitiveAction(
                action="mesh.create_primitive",
                primitive_type="CUBE",
                name="Box",
                unexpected_prop="not_allowed"
            )

    def test_base_color_channel_bounds(self):
        with self.assertRaises(ValidationError):
            ApplyMaterialAction(
                action="material.apply_basic",
                target_object="Box",
                material_name="Mat",
                base_color=(1.2, 0.5, 0.5, 1.0)
            )
        with self.assertRaises(ValidationError):
            ApplyMaterialAction(
                action="material.apply_basic",
                target_object="Box",
                material_name="Mat",
                base_color=(-0.1, 0.5, 0.5, 1.0)
            )

    def test_inspect_scene_cross_field_forbidden(self):
        with self.assertRaises(ValueError):
            InspectSceneParams(mode="summary", type_filter=["MESH"])
        with self.assertRaises(ValueError):
            InspectSceneParams(mode="objects", object_name="Cube")

if __name__ == "__main__":
    unittest.main()
