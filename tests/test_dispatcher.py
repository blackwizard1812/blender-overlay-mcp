"""Unit tests for Dispatcher."""

import unittest

from blender_overlay_addon.dispatcher import Dispatcher
from blender_overlay_addon.job_manager import JobManager


class TestDispatcher(unittest.TestCase):
    def setUp(self):
        self.job_mgr = JobManager()
        self.dispatcher = Dispatcher(job_manager=self.job_mgr)

    def test_unknown_action_returns_error(self):
        resp = self.dispatcher.dispatch({
            "id": "123",
            "type": "CALL",
            "action": "non_existent_action",
            "params": {}
        })
        self.assertEqual(resp["status"], "ERROR")
        self.assertEqual(resp["error"]["code"], "UNKNOWN_ACTION")

    def test_custom_action_registration_and_dispatch(self):
        # Register a mock function dynamically
        import sys
        import types

        mock_mod = types.ModuleType("blender_overlay_addon.overlay_ops.mock_ops")
        def mock_action(context, params):
            return {"echo": params.get("val", 42)}
        mock_mod.mock_action = mock_action
        sys.modules["blender_overlay_addon.overlay_ops.mock_ops"] = mock_mod

        self.dispatcher.register_action("mock.action", "mock_ops", "mock_action")

        resp = self.dispatcher.dispatch({
            "id": "abc",
            "type": "CALL",
            "action": "mock.action",
            "params": {"val": 100}
        })

        self.assertEqual(resp["status"], "SUCCESS")
        self.assertEqual(resp["result"], {"echo": 100})


if __name__ == "__main__":
    unittest.main()
