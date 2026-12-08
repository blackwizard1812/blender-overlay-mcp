"""Job Manager for asynchronous and cooperative background operations in Blender.

Implements:
- Generator-based cooperative tasks yielding progress (0.0 to 1.0).
- Retrieval of final result via StopIteration.value.
- Full state machine: QUEUED, RUNNING, CANCELLING, CANCELLED, COMPLETED, FAILED, EXPIRED.
- Cooperative cancellation checks.
- Retention TTL and eviction.
"""

from __future__ import annotations

import enum
import logging
import time
import uuid
from typing import Any, Generator

logger = logging.getLogger("blender_overlay.job_manager")


class JobStatus(enum.Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    CANCELLING = "CANCELLING"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


class JobContext:
    """Context object passed to cooperative generator jobs."""

    def __init__(self, job_id: str):
        self.job_id = job_id
        self._cancel_requested = False

    def is_cancelled(self) -> bool:
        """Returns True if the client requested cancellation."""
        return self._cancel_requested

    def request_cancel(self) -> None:
        self._cancel_requested = True


class Job:
    """Tracks a single asynchronous task."""

    def __init__(
        self,
        job_id: str,
        action: str,
        generator: Generator[float, None, Any] | None = None,
    ):
        self.job_id = job_id
        self.action = action
        self.generator = generator
        self.context = JobContext(job_id)
        self.status = JobStatus.QUEUED
        self.progress = 0.0
        self.result: Any = None
        self.error: str | None = None
        self.created_at = time.time()
        self.started_at: float | None = None
        self.completed_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize status for protocol responses."""
        data: dict[str, Any] = {
            "job_id": self.job_id,
            "action": self.action,
            "job_status": self.status.value,
            "progress": round(self.progress, 3),
        }
        if self.status == JobStatus.COMPLETED:
            data["result"] = self.result
        elif self.status == JobStatus.FAILED:
            data["error"] = self.error
        elif self.status == JobStatus.CANCELLED:
            data["cancelled"] = True
            if self.result is not None:
                data["partial_result"] = self.result
        return data


class JobManager:
    """Manages cooperative generator execution and TTL retention."""

    def __init__(self, max_concurrent: int = 5, retention_ttl_sec: float = 300.0):
        self.max_concurrent = max_concurrent
        self.retention_ttl_sec = retention_ttl_sec
        self.jobs: dict[str, Job] = {}

    def create_job(
        self,
        action: str,
        generator: Generator[float, None, Any],
    ) -> Job:
        """Create and register a new cooperative job."""
        self._cleanup_expired()

        active_count = sum(
            1 for j in self.jobs.values()
            if j.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.CANCELLING)
        )
        if active_count >= self.max_concurrent:
            raise RuntimeError(f"Maximum concurrent jobs limit reached ({self.max_concurrent}).")

        job_id = f"job_{uuid.uuid4().hex[:12]}"
        job = Job(job_id=job_id, action=action, generator=generator)
        self.jobs[job_id] = job
        return job

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        """Request cancellation of an active job."""
        job = self.jobs.get(job_id)
        if not job:
            return {"success": False, "message": f"Job {job_id} not found."}

        if job.status == JobStatus.QUEUED:
            job.status = JobStatus.CANCELLED
            job.completed_at = time.time()
            return {"success": True, "status": job.status.value}
        elif job.status == JobStatus.RUNNING:
            job.context.request_cancel()
            job.status = JobStatus.CANCELLING
            return {"success": True, "status": job.status.value, "message": "Cancellation requested."}
        else:
            return {
                "success": False,
                "status": job.status.value,
                "message": f"Job is already in terminal state {job.status.value}.",
            }

    def get_status(self, job_id: str) -> dict[str, Any] | None:
        """Retrieve current status of a job."""
        job = self.jobs.get(job_id)
        if not job:
            return None
        return job.to_dict()

    def tick(self) -> None:
        """Advance running cooperative jobs by one generator step.

        Called by Blender's main timer loop.
        """
        for job in list(self.jobs.values()):
            if job.status in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.CANCELLING):
                self._step_job(job)

        self._cleanup_expired()

    def _step_job(self, job: Job) -> None:
        """Execute one iteration of a cooperative generator."""
        if job.generator is None:
            return

        if job.status == JobStatus.QUEUED:
            job.status = JobStatus.RUNNING
            job.started_at = time.time()

        try:
            # Advance generator by one slice
            progress_val = next(job.generator)
            if isinstance(progress_val, (int, float)):
                job.progress = max(0.0, min(1.0, float(progress_val)))
        except StopIteration as e:
            # Task finished: StopIteration.value contains the return value
            job.completed_at = time.time()
            job.result = e.value
            if job.context.is_cancelled():
                job.status = JobStatus.CANCELLED
            else:
                job.status = JobStatus.COMPLETED
                job.progress = 1.0
            job.generator = None
        except Exception as e:
            logger.error(f"Job {job.job_id} raised unhandled exception: {e}", exc_info=True)
            job.completed_at = time.time()
            job.error = str(e)
            job.status = JobStatus.FAILED
            job.generator = None

    def _cleanup_expired(self) -> None:
        """Purge jobs that exceeded retention TTL."""
        now = time.time()
        for job_id, job in list(self.jobs.items()):
            if job.completed_at and (now - job.completed_at > self.retention_ttl_sec):
                job.status = JobStatus.EXPIRED
                del self.jobs[job_id]
