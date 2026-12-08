"""Unit tests for Transport and Auth layers of Blender Overlay MCP.
Executable with standard Python (unittest) without requiring Blender.
"""

import os
import stat
import struct
import tempfile
import unittest

from blender_overlay_addon.auth import AuthManager
from blender_overlay_addon.transport import (
    FrameParser,
    RequestFuture,
    RequestState,
    pack_frame,
    MAX_INCOMING_FRAME,
)


class TestAuthManager(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.token_path = os.path.join(self.temp_dir.name, "auth_token")
        self.auth = AuthManager(self.token_path)

    def tearDown(self):
        self.auth.cleanup()
        self.temp_dir.cleanup()

    def test_generate_and_save_token_permissions(self):
        token = self.auth.generate_and_save_token()
        self.assertIsNotNone(token)
        self.assertEqual(len(token), 64)  # 256 bits = 64 hex chars
        self.assertTrue(os.path.exists(self.token_path))

        # Check POSIX file permissions (0600)
        mode = os.stat(self.token_path).st_mode
        self.assertEqual(stat.S_IMODE(mode), 0o600)

    def test_verify_token(self):
        token = self.auth.generate_and_save_token()
        self.assertTrue(self.auth.verify_token(token))
        self.assertFalse(self.auth.verify_token("invalid_token_hex"))
        self.assertFalse(self.auth.verify_token(None))

    def test_cleanup_removes_file(self):
        self.auth.generate_and_save_token()
        self.assertTrue(os.path.exists(self.token_path))
        self.auth.cleanup()
        self.assertFalse(os.path.exists(self.token_path))
        self.assertIsNone(self.auth.token)


class TestFraming(unittest.TestCase):
    def test_pack_and_parse_single_frame(self):
        parser = FrameParser()
        raw = b'{"action": "ping"}'
        packet = pack_frame(raw)
        self.assertEqual(len(packet), 4 + len(raw))

        frames = parser.feed(packet)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0], raw)

    def test_fragmented_header(self):
        parser = FrameParser()
        raw = b'{"hello": "world"}'
        packet = pack_frame(raw)

        # Feed 2 bytes of header, then remaining 2 bytes + payload
        frames = parser.feed(packet[:2])
        self.assertEqual(frames, [])
        frames = parser.feed(packet[2:])
        self.assertEqual(frames, [raw])

    def test_fragmented_payload(self):
        parser = FrameParser()
        raw = b'{"message": "A" * 1000}'
        packet = pack_frame(raw)

        split = 10
        frames1 = parser.feed(packet[:split])
        self.assertEqual(frames1, [])
        frames2 = parser.feed(packet[split:])
        self.assertEqual(frames2, [raw])

    def test_multiple_frames_in_single_chunk(self):
        parser = FrameParser()
        msg1 = b'{"id": 1}'
        msg2 = b'{"id": 2}'
        packet = pack_frame(msg1) + pack_frame(msg2)

        frames = parser.feed(packet)
        self.assertEqual(frames, [msg1, msg2])

    def test_frame_size_exceeding_limit_raises_error(self):
        parser = FrameParser(max_payload_size=2 * 1024 * 1024)
        oversized = 3 * 1024 * 1024
        header = struct.pack(">I", oversized)

        with self.assertRaises(ValueError) as ctx:
            parser.feed(header)
        self.assertIn("exceeds maximum limit", str(ctx.exception))


class TestRequestFuture(unittest.TestCase):
    def test_normal_lifecycle(self):
        future = RequestFuture({"type": "CALL"})
        self.assertEqual(future.state, RequestState.QUEUED)

        # Main thread begins execution
        started = future.try_begin_execution()
        self.assertTrue(started)
        self.assertEqual(future.state, RequestState.RUNNING)

        # Main thread completes
        future.finish_execution({"status": "SUCCESS"})
        self.assertEqual(future.state, RequestState.COMPLETED)
        self.assertTrue(future.event.is_set())
        self.assertEqual(future.response, {"status": "SUCCESS"})

    def test_timeout_before_execution_prevents_start(self):
        future = RequestFuture({"type": "CALL"})
        # Network thread times out while request is in queue
        timed_out = future.mark_timed_out()
        self.assertTrue(timed_out)
        self.assertEqual(future.state, RequestState.TIMED_OUT)

        # Blender thread tries to start later: MUST FAIL
        started = future.try_begin_execution()
        self.assertFalse(started)
        self.assertEqual(future.state, RequestState.TIMED_OUT)

    def test_cancellation_before_execution_prevents_start(self):
        future = RequestFuture({"type": "CALL"})
        cancelled = future.mark_cancelled()
        self.assertTrue(cancelled)
        self.assertEqual(future.state, RequestState.CANCELLED)

        started = future.try_begin_execution()
        self.assertFalse(started)
        self.assertEqual(future.state, RequestState.CANCELLED)

    def test_timeout_during_execution_marks_abandoned(self):
        future = RequestFuture({"type": "CALL"})
        started = future.try_begin_execution()
        self.assertTrue(started)
        self.assertEqual(future.state, RequestState.RUNNING)

        # Network thread times out while operation is running
        timed_out = future.mark_timed_out()
        self.assertFalse(timed_out)  # Was already RUNNING
        self.assertEqual(future.state, RequestState.ABANDONED)

        # Operation finishes, state remains ABANDONED (not COMPLETED)
        future.finish_execution({"status": "SUCCESS"})
        self.assertEqual(future.state, RequestState.ABANDONED)
        self.assertTrue(future.event.is_set())


if __name__ == "__main__":
    unittest.main()
