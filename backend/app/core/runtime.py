"""Shared runtime state, job execution wrapper, and dynamic app.main monkeypatch lookup."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from typing import Any, Callable, Optional, TypeVar

from ..job_manager import JobManager
from ..models import JobStatus
from .config import CACHE_DIR, OUTPUT_DIR

T = TypeVar("T")

_executor = ThreadPoolExecutor(max_workers=4)
_job_manager = JobManager(sim_report_limit=128, job_ttl_sec=3600.0)
_approved_export_roots: set[Path] = {OUTPUT_DIR.resolve(), CACHE_DIR.resolve()}
_app_created_paths: set[Path] = set()


def main_attr(name: str, default: T) -> T:
    """Resolve an attribute through the matching package's `main` module so monkeypatches apply cleanly."""
    pkg_prefix = __name__.rsplit(".", 2)[0]
    mod = sys.modules.get(f"{pkg_prefix}.main")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def submit_background_job(
    job_id: str,
    initial_job: JobStatus,
    runner: Callable[[Callable[[], bool]], Optional[dict]],
    *,
    fail_stage: str = "Failed",
) -> JobStatus:
    """Register and execute a cancellable background job with uniform error/cancellation handling."""
    jm = main_attr("_job_manager", _job_manager)
    executor = main_attr("_executor", _executor)
    snap = jm.register_job(initial_job)

    def _wrapped() -> None:
        try:
            done_updates = runner(lambda: jm.is_job_cancelled(job_id))
            if isinstance(done_updates, dict):
                jm.update_job(job_id, status="done", progress=100.0, **done_updates)
        except Exception as exc:
            is_cancel = jm.is_job_cancelled(job_id)
            jm.update_job(
                job_id,
                status="cancelled" if is_cancel else "error",
                error=str(exc),
                stage="Cancelled" if is_cancel else fail_stage,
            )
        finally:
            jm.discard_cancelled(job_id)

    executor.submit(_wrapped)
    return snap


def resolve_export_dir(raw_dir: Optional[str]) -> Path:
    """Always resolve exports to OUTPUT_DIR to block arbitrary export-root injection."""
    return main_attr("OUTPUT_DIR", OUTPUT_DIR)
