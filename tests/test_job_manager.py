"""Unit tests for JobManager and cooperative generators."""

import time
import unittest

from blender_overlay_addon.job_manager import JobManager, JobStatus


def simple_cooperative_task(context, params):
    """A test cooperative task that yields progress and returns a final dict."""
    total = params.get("steps", 5)
    for i in range(total):
        if context.is_cancelled():
            return {"cancelled": True, "completed_steps": i}
        yield (i + 1) / total
    return {"created": total, "status": "FINISHED"}


class TestJobManager(unittest.TestCase):
    def setUp(self):
        self.mgr = JobManager(max_concurrent=3, retention_ttl_sec=1.0)

    def test_job_lifecycle_completion(self):
        gen = simple_cooperative_task(None, {"steps": 3})
        # Wrap with context once created
        job = self.mgr.create_job(action="test.task", generator=None)
        job.generator = simple_cooperative_task(job.context, {"steps": 3})

        self.assertEqual(job.status, JobStatus.QUEUED)
        self.assertEqual(job.progress, 0.0)

        # Step 1
        self.mgr.tick()
        self.assertEqual(job.status, JobStatus.RUNNING)
        self.assertAlmostEqual(job.progress, 1 / 3)

        # Step 2
        self.mgr.tick()
        self.assertAlmostEqual(job.progress, 2 / 3)

        # Step 3
        self.mgr.tick()
        self.assertAlmostEqual(job.progress, 1.0)

        # Step 4 (completion via StopIteration)
        self.mgr.tick()
        self.assertEqual(job.status, JobStatus.COMPLETED)
        self.assertEqual(job.result, {"created": 3, "status": "FINISHED"})

    def test_job_cancellation(self):
        job = self.mgr.create_job(action="test.cancel", generator=None)
        job.generator = simple_cooperative_task(job.context, {"steps": 10})

        # Step 1
        self.mgr.tick()
        self.assertEqual(job.status, JobStatus.RUNNING)

        # Request cancellation
        cancel_res = self.mgr.cancel_job(job.job_id)
        self.assertTrue(cancel_res["success"])
        self.assertEqual(job.status, JobStatus.CANCELLING)

        # Next tick processes cancellation in generator
        self.mgr.tick()
        self.assertEqual(job.status, JobStatus.CANCELLED)
        self.assertEqual(job.result, {"cancelled": True, "completed_steps": 1})

    def test_max_concurrent_limit(self):
        for _ in range(3):
            self.mgr.create_job("action", None)

        with self.assertRaises(RuntimeError) as ctx:
            self.mgr.create_job("action", None)
        self.assertIn("Maximum concurrent jobs limit reached", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
