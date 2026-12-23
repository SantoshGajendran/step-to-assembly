"""Thread-safe JobManager service encapsulating job state, caches, and per-project locks.

Lock acquisition order:
1. Acquire `hash_lock(file_hash)` BEFORE `jobs_lock` if both are needed.
2. NEVER acquire `hash_locks_guard` or any `hash_lock` while holding `jobs_lock`.
"""

from __future__ import annotations

from collections import OrderedDict
import threading
import time
from typing import Optional

from .models import JobStatus, SimulationReport

_PENDING_CANCEL_TTL_SEC = 60.0
_PENDING_CANCEL_MAX = 512


class JobManager:
    """Centralized thread-safe registry for background jobs, metadata, and project RWLocks."""

    def __init__(self, sim_report_limit: int = 128, job_ttl_sec: float = 3600.0) -> None:
        self._sim_report_limit = sim_report_limit
        self._job_ttl_sec = job_ttl_sec
        self.jobs_lock = threading.RLock()
        self.jobs: dict[str, JobStatus] = {}
        self.job_timestamps: dict[str, float] = {}
        self.job_file_hashes: dict[str, str] = {}
        self.cancelled_jobs: set[str] = set()
        self.stop_use_best_jobs: set[str] = set()
        self.pending_cancels: OrderedDict[str, float] = OrderedDict()
        self.pending_stop_use_best: OrderedDict[str, float] = OrderedDict()
        self.auto_record_meta: dict[str, dict] = {}
        self.simulate_reports: OrderedDict[str, SimulationReport] = OrderedDict()
        self.auto_fix_results: OrderedDict[str, dict] = OrderedDict()

        self._hash_locks_guard = threading.RLock()
        self._hash_locks: dict[str, threading.RLock] = {}
        self.active_project_hashes: dict[str, float] = {}

    def get_hash_lock(self, file_hash: str) -> threading.RLock:
        with self._hash_locks_guard:
            lk = self._hash_locks.get(file_hash)
            if lk is None:
                lk = threading.RLock()
                self._hash_locks[file_hash] = lk
            return lk

    def touch_active_project(self, file_hash: str) -> None:
        with self._hash_locks_guard:
            self.active_project_hashes[file_hash] = time.monotonic()

    def get_active_project_hashes(self, lease_sec: float = 3600.0) -> set[str]:
        now = time.monotonic()
        with self._hash_locks_guard:
            return {h for h, ts in self.active_project_hashes.items() if (now - ts) < lease_sec}

    def prune_old_jobs_locked(self, now: float) -> None:
        terminal = {"done", "error", "cancelled"}
        expired = [
            jid
            for jid, j in self.jobs.items()
            if j.status in terminal and (now - self.job_timestamps.get(jid, now)) > self._job_ttl_sec
        ]
        for jid in expired:
            self.jobs.pop(jid, None)
            self.job_timestamps.pop(jid, None)
            self.job_file_hashes.pop(jid, None)
            self.auto_record_meta.pop(jid, None)
            self.cancelled_jobs.discard(jid)
            self.stop_use_best_jobs.discard(jid)

    def register_job(self, job: JobStatus, file_hash: Optional[str] = None) -> JobStatus:
        now = time.monotonic()
        with self.jobs_lock:
            self.prune_old_jobs_locked(now)
            self._prune_pending_locked(now, self.pending_cancels)
            self._prune_pending_locked(now, self.pending_stop_use_best)
            self.jobs[job.job_id] = job
            self.job_timestamps[job.job_id] = now
            if file_hash:
                self.job_file_hashes[job.job_id] = file_hash
            if job.job_id in self.pending_cancels:
                self.pending_cancels.pop(job.job_id, None)
                self.cancelled_jobs.add(job.job_id)
            if job.job_id in self.pending_stop_use_best:
                self.pending_stop_use_best.pop(job.job_id, None)
                self.stop_use_best_jobs.add(job.job_id)
            return job.model_copy(deep=True)

    def update_job(self, job_id: str, **updates) -> None:
        now = time.monotonic()
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if job is None:
                return
            for k, v in updates.items():
                setattr(job, k, v)
            self.job_timestamps[job_id] = now

    def get_job(self, job_id: str) -> Optional[JobStatus]:
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            return job.model_copy(deep=True) if job is not None else None

    def active_job_hashes(self) -> set[str]:
        with self.jobs_lock:
            out: set[str] = set()
            for j in self.jobs.values():
                if j.status not in {"done", "error", "cancelled"}:
                    if j.result and getattr(j.result, "file_hash", None):
                        out.add(j.result.file_hash)
                    fh = self.job_file_hashes.get(j.job_id)
                    if fh:
                        out.add(fh)
                    out.add(j.job_id)
            return out

    @staticmethod
    def _prune_pending_locked(now: float, pending: OrderedDict[str, float]) -> None:
        expired = [jid for jid, ts in pending.items() if (now - ts) > _PENDING_CANCEL_TTL_SEC]
        for jid in expired:
            pending.pop(jid, None)
        while len(pending) > _PENDING_CANCEL_MAX:
            pending.popitem(last=False)

    def cancel_job(self, job_id: str) -> None:
        now = time.monotonic()
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if job is not None:
                if job.status not in {"done", "error", "cancelled"}:
                    self.cancelled_jobs.add(job_id)
                return
            self._prune_pending_locked(now, self.pending_cancels)
            self.pending_cancels[job_id] = now
            self.pending_cancels.move_to_end(job_id)
            self._prune_pending_locked(now, self.pending_cancels)

    def is_job_cancelled(self, job_id: str) -> bool:
        with self.jobs_lock:
            return job_id in self.cancelled_jobs

    def discard_cancelled(self, job_id: str) -> None:
        with self.jobs_lock:
            self.cancelled_jobs.discard(job_id)
            self.stop_use_best_jobs.discard(job_id)
            self.pending_cancels.pop(job_id, None)
            self.pending_stop_use_best.pop(job_id, None)

    def request_stop_use_best(self, job_id: str) -> None:
        now = time.monotonic()
        with self.jobs_lock:
            job = self.jobs.get(job_id)
            if job is not None:
                if job.status not in {"done", "error", "cancelled"}:
                    self.stop_use_best_jobs.add(job_id)
                return
            self._prune_pending_locked(now, self.pending_stop_use_best)
            self.pending_stop_use_best[job_id] = now
            self.pending_stop_use_best.move_to_end(job_id)
            self._prune_pending_locked(now, self.pending_stop_use_best)

    def is_job_stop_use_best(self, job_id: str) -> bool:
        with self.jobs_lock:
            return job_id in self.stop_use_best_jobs

    def set_auto_record_meta(self, job_id: str, meta: dict) -> None:
        with self.jobs_lock:
            self.auto_record_meta[job_id] = meta

    def get_auto_record_meta(self, job_id: str) -> dict:
        with self.jobs_lock:
            return dict(self.auto_record_meta.get(job_id, {"support_warnings": [], "interlock_warnings": []}))

    def cache_simulation_report(self, job_id: str, report: SimulationReport) -> None:
        with self.jobs_lock:
            self.simulate_reports[job_id] = report
            self.simulate_reports.move_to_end(job_id)
            while len(self.simulate_reports) > self._sim_report_limit:
                self.simulate_reports.popitem(last=False)

    def get_simulation_report(self, job_id: str) -> Optional[SimulationReport]:
        with self.jobs_lock:
            rep = self.simulate_reports.get(job_id)
            if rep is not None:
                self.simulate_reports.move_to_end(job_id)
            return rep

    def cache_auto_fix_result(self, job_id: str, out: dict) -> None:
        with self.jobs_lock:
            self.auto_fix_results[job_id] = out
            self.auto_fix_results.move_to_end(job_id)
            while len(self.auto_fix_results) > 64:
                self.auto_fix_results.popitem(last=False)

    def get_auto_fix_result(self, job_id: str) -> Optional[dict]:
        with self.jobs_lock:
            out = self.auto_fix_results.get(job_id)
            if out is not None:
                self.auto_fix_results.move_to_end(job_id)
            return out
