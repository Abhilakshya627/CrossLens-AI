"""
Thread-safe Background Job Queue and Progress Tracker for CrossLens AI.

Enables asynchronous background execution of long-running operations:
- Multi-page document ingestion and normalization
- Embedding generation across large chunk sets
- Batch verification and evidence relationship extraction
- Multimodal OCR / vision inspection
"""

from __future__ import annotations

import concurrent.futures
import datetime
import logging
import threading
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional


LOGGER = logging.getLogger(__name__)


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


@dataclass
class Job:
    id: str
    job_type: str
    status: str = "pending"  # pending, processing, completed, failed
    progress: int = 0  # 0 to 100
    step: str = "Queued"
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class JobManager:
    """
    Manages in-process background worker execution with live progress reporting.
    """

    def __init__(self, max_workers: int = 4):
        self._jobs: Dict[str, Job] = {}
        self._lock = threading.Lock()
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="CrossLensWorker"
        )

    def create_job(self, job_type: str, step: str = "Queued") -> Job:
        job_id = uuid.uuid4().hex
        now = utc_now_iso()
        job = Job(id=job_id, job_type=job_type, step=step, created_at=now, updated_at=now)
        with self._lock:
            self._jobs[job_id] = job
        return job

    def get_job(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self, limit: int = 50) -> List[Job]:
        with self._lock:
            all_jobs = sorted(
                self._jobs.values(),
                key=lambda j: j.created_at,
                reverse=True
            )
            return all_jobs[:limit]

    def update_progress(self, job_id: str, progress: int, step: str):
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.status = "processing"
                job.progress = max(0, min(100, int(progress)))
                job.step = step
                job.updated_at = utc_now_iso()

    def complete_job(self, job_id: str, result: Dict[str, Any]):
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.status = "completed"
                job.progress = 100
                job.step = "Completed"
                job.result = result
                job.updated_at = utc_now_iso()

    def fail_job(self, job_id: str, error: str):
        with self._lock:
            job = self._jobs.get(job_id)
            if job:
                job.status = "failed"
                job.step = "Failed"
                job.error = error
                job.updated_at = utc_now_iso()

    def submit(
        self,
        job_type: str,
        target_fn: Callable[..., Any],
        *args: Any,
        **kwargs: Any
    ) -> Job:
        """
        Creates a job and submits target_fn for execution in the thread pool.
        target_fn receives a `progress_callback(percent, step_name)` as its first argument.
        """
        job = self.create_job(job_type)

        def worker_task():
            def progress_callback(percent: int, step_name: str):
                self.update_progress(job.id, percent, step_name)

            try:
                progress_callback(5, "Processing started")
                result = target_fn(progress_callback, *args, **kwargs)
                self.complete_job(job.id, result if isinstance(result, dict) else {"data": result})
            except Exception as exc:
                LOGGER.exception("Background job %s (%s) failed", job.id, job_type)
                self.fail_job(job.id, str(exc))

        self._executor.submit(worker_task)
        return job

    def shutdown(self, wait: bool = False):
        self._executor.shutdown(wait=wait)


# Global job manager singleton instance
DEFAULT_JOB_MANAGER = JobManager()
