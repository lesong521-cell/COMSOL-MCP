"""Asynchronous study solve job manager with bounded completed-job retention."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from comsol_mcp.models import JobRecord


class JobUnavailableError(RuntimeError):
    """The job manager cannot accept another solve."""


class JobManager:
    """Runs study solves asynchronously in a single-worker pool for COMSOL safety."""

    def __init__(self, max_completed_jobs: int = 200, max_pending_jobs: int = 32) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="comsol-solve")
        self._lock = threading.Lock()
        self._jobs: dict[str, JobRecord] = {}
        self._completed_order: list[str] = []
        self._max_completed_jobs = max(1, int(max_completed_jobs))
        self._max_pending_jobs = max(1, int(max_pending_jobs))
        self._closed = False

    def _evict_completed_locked(self) -> None:
        while len(self._completed_order) > self._max_completed_jobs:
            oldest_id = self._completed_order.pop(0)
            rec = self._jobs.get(oldest_id)
            if rec is not None and rec.status in {"succeeded", "failed"}:
                del self._jobs[oldest_id]

    def submit(
        self,
        model_id: str,
        study_tag: str,
        fn: Callable[[], dict[str, Any]],
    ) -> JobRecord:
        """Schedule a solve callable and immediately return its queued JobRecord."""
        job_id = uuid.uuid4().hex[:12]
        record = JobRecord(job_id=job_id, model_id=model_id, study_tag=study_tag)

        def _runner() -> None:
            with self._lock:
                if self._closed:
                    return
                record.status = "running"
                record.started_at = time.time()
            try:
                res = fn()
                end = time.time()
                with self._lock:
                    record.finished_at = end
                    record.elapsed_sec = round(end - (record.started_at or end), 3)
                    record.result = res
                    record.status = "succeeded" if res.get("ok", False) else "failed"
                    if not res.get("ok", False):
                        record.error = "; ".join(res.get("errors", [])) or "Solve failed"
                    self._completed_order.append(job_id)
                    self._evict_completed_locked()
            except Exception as exc:
                end = time.time()
                with self._lock:
                    record.finished_at = end
                    record.elapsed_sec = round(end - (record.started_at or end), 3)
                    record.status = "failed"
                    record.error = str(exc)
                    self._completed_order.append(job_id)
                    self._evict_completed_locked()

        with self._lock:
            if self._closed:
                raise JobUnavailableError("Solve job manager is shutting down.")
            if len(self._jobs) - len(self._completed_order) >= self._max_pending_jobs:
                raise JobUnavailableError("Solve queue is full. Wait for an active job to finish.")
            self._executor.submit(_runner)
            self._jobs[job_id] = record
        return record

    def get_status(self, job_id: str) -> dict[str, Any] | None:
        """Return serialized job status dictionary or None if unknown."""
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                return None
            elapsed = rec.elapsed_sec
            if elapsed is None and rec.started_at is not None:
                elapsed = round(time.time() - rec.started_at, 3)
            return {
                "job_id": rec.job_id,
                "model_id": rec.model_id,
                "study_tag": rec.study_tag,
                "status": rec.status,
                "elapsed_sec": elapsed,
                "result": rec.result,
                "error": rec.error,
            }

    def shutdown(self) -> None:
        """Finish the running solve and cancel work that has not started."""
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=True, cancel_futures=True)
        with self._lock:
            for record in self._jobs.values():
                if record.status == "queued":
                    record.status = "failed"
                    record.error = "Solve cancelled during server shutdown."
                    record.finished_at = time.time()
                    self._completed_order.append(record.job_id)
            self._evict_completed_locked()
