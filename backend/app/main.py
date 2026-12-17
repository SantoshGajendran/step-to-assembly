"""FastAPI application entrypoint, router/static mounts, and compatibility exports."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import ALL_ROUTERS
from .api.sequencing import (
    api_approve_sequence,
    effective_solver_up_axis as _effective_solver_up_axis,
    evaluate_step_provenance as _evaluate_step_provenance,
    hydrate_for_live_settings as _hydrate_for_live_settings,
    manual_sequence_fingerprint as _manual_sequence_fingerprint,
)
from .core.config import (
    CACHE_DIR,
    DEFAULT_SAMPLES_DIR,
    FRONTEND_DIST,
    ISOLATE_PROJECTS,
    MAX_UPLOAD_BYTES,
    OUTPUT_DIR,
    ROOT_DIR,
    SAMPLES_DIR,
    SHEET_RENDERER_DIR,
    STATIC_DIR,
    THREE_DIR,
)
from .core.io_utils import (
    directory_size_bytes as _directory_size_bytes,
    sanitize_export_filename as _sanitize_export_filename,
    sanitize_upload_filename as _sanitize_upload_filename,
)
from .core.runtime import (
    _app_created_paths,
    _approved_export_roots,
    _executor,
    _job_manager,
    resolve_export_dir as _resolve_export_dir,
)
from .export.readiness import (
    apply_variant_for_export as _apply_variant_for_export,
    build_live_export_result as _build_live_export_result,
    compute_export_readiness as _compute_export_readiness,
    require_export_state_hash as _require_export_state_hash,
    saved_export_state_hash as _saved_export_state_hash,
)
from .projects.store import (
    _MIN_PROTECTED_RECENT,
    build_project_summary as _build_project_summary,
    get_hash_lock as _get_hash_lock,
    hydrate_project_result as _hydrate_project_result,
    load_cached_result as _load_cached_result,
    load_raw_cached_result as _load_raw_cached_result,
    process_step_sync,
    project_json_path as _project_json_path,
    promote_staged_dir as _promote_staged_dir,
    prune_cache_disk_usage_locked as _prune_cache_disk_usage_locked,
    resolve_proj_path as _resolve_proj_path,
    rotate_draft_backup as _rotate_draft_backup,
    run_import_job as _run_job,
    run_parse_subprocess as _run_parse_subprocess,
    validate_file_hash as _validate_file_hash,
    write_project_summary as _write_project_summary,
)
from .projects.variants import (
    persist_project_variants as _persist_project_variants,
    resolve_variant_context as _resolve_variant_context,
    variant_effective_settings as _variant_effective_settings,
)
from .schemas.requests import (
    AutoRecordRequest,
    AutofillRequest,
    BomImportPreviewRequest,
    BuildVariantCreateRequest,
    BuildVariantUpdateRequest,
    CheckPathRequest,
    DecisionOptInRequest,
    LiveExportStateRequest,
    LogDecisionRequest,
    LogoPayload,
    OpenPathRequest,
    OrientRequest,
    Pdf3dExportRequest,
    PdfExportRequest,
    ReadinessRequest,
    RevisionCarryoverRequest,
    SimulateJobRequest,
    SubassemblyStructureRequest,
    ThumbPayload,
    ValidateSequenceRequest,
)
from .models import (
    AssemblyNode,
    AssemblyStep,
    ImportResult,
    JobStatus,
    ProjectFile,
    ProjectSettings,
    SequenceProvenance,
    SimulationReport,
    StepPart,
)
from .project_migration import match_recorded_sequence
from .sequence_engine import generate_assembly_sequence, validate_manual_sequence
from .simulator import simulate_sequence

CACHE_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
(CACHE_DIR / "uploads").mkdir(parents=True, exist_ok=True)

_jobs_lock = _job_manager.jobs_lock
_jobs = _job_manager.jobs
_job_timestamps = _job_manager.job_timestamps
_cancelled_jobs = _job_manager.cancelled_jobs
_stop_use_best_jobs = _job_manager.stop_use_best_jobs
_auto_record_meta = _job_manager.auto_record_meta
_active_project_hashes = _job_manager.active_project_hashes
_register_job = _job_manager.register_job

app = FastAPI(title="STEP-to-Assembly M1 API", version="0.1.0")
# Restrict CORS to loopback origins only — prevents external websites from calling the local API
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,
)


@app.exception_handler(HTTPException)
async def _http_exception_handler(request: Request, exc: HTTPException):
    detail = exc.detail
    if isinstance(detail, dict):
        payload = {
            "error_code": detail.get("error_code") or f"HTTP_{exc.status_code}",
            "detail": detail.get("detail") or str(detail),
            "context": {
                "path": request.url.path,
                "method": request.method,
                "status_code": exc.status_code,
                **(detail.get("context") or {}),
            },
        }
    else:
        payload = {
            "error_code": f"HTTP_{exc.status_code}",
            "detail": str(detail),
            "context": {"path": request.url.path, "method": request.method, "status_code": exc.status_code},
        }
    return JSONResponse(status_code=exc.status_code, content=payload)


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "error_code": "VALIDATION_ERROR",
            "detail": "Request validation failed",
            "context": {"path": request.url.path, "method": request.method, "errors": exc.errors()},
        },
    )


def _maybe_rebuild_frontend() -> None:
    """Rebuild `frontend/dist` automatically when launched via uvicorn (skipped in pytest/workers)."""
    if (
        "pytest" in sys.modules
        or os.environ.get("PYTEST_CURRENT_TEST")
        or os.environ.get("SKIP_FRONTEND_BUILD") == "1"
    ):
        return
    if not any("uvicorn" in str(arg).lower() for arg in sys.argv):
        return
    frontend_dir = ROOT_DIR / "frontend"
    if not (frontend_dir / "package.json").exists():
        return
    dist_index = frontend_dir / "dist" / "index.html"
    if dist_index.exists():
        dist_mtime = dist_index.stat().st_mtime
        src_dir = frontend_dir / "src"
        latest_src = max(
            (p.stat().st_mtime for p in src_dir.rglob("*") if p.is_file()),
            default=0.0,
        )
        pkg_mtime = (frontend_dir / "package.json").stat().st_mtime
        if max(latest_src, pkg_mtime) <= dist_mtime:
            return
    npm_bin = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm_bin:
        print("[startup] Warning: npm not found; skipping frontend build.")
        return
    print("[startup] Rebuilding frontend/dist via `npm run build`...")
    res = subprocess.run([npm_bin, "run", "build"], cwd=str(frontend_dir), check=False)
    if res.returncode != 0:
        print(f"[startup] Warning: frontend build exited with code {res.returncode}; serving existing dist.")


_maybe_rebuild_frontend()

for router in ALL_ROUTERS:
    app.include_router(router)

if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")

if SHEET_RENDERER_DIR.exists():
    app.mount("/sheet-renderer", StaticFiles(directory=str(SHEET_RENDERER_DIR)), name="sheet-renderer")

if THREE_DIR.exists():
    app.mount("/three", StaticFiles(directory=str(THREE_DIR)), name="three")

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
