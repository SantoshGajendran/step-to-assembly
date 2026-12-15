"""FastAPI application for STEP import, model checks, BOM, and GLB cache."""

from __future__ import annotations

import base64
from collections import OrderedDict
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Literal, Optional

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .browser_utils import get_runtime_capabilities
from .decision_logger import (
    clear_decision_logs,
    dataset_readiness_summary,
    is_decision_logging_enabled,
    log_approved_decision,
    read_decision_logs,
    set_decision_logging_enabled,
)
from .job_manager import JobManager
from .model_checks import run_model_checks
from .models import (
    AssemblyNode,
    AssemblyStep,
    BomLine,
    BuildVariant,
    CustomSubassemblyGroup,
    ExportReadinessReport,
    ImportResult,
    JobStatus,
    ProjectDraft,
    ProjectFile,
    ProjectSettings,
    ProjectSummary,
    RecordedSequence,
    SequenceMatchReport,
    SimulationBadge,
    SimulationReport,
    StepPart,
    SubassemblySpec,
    UpAxisChoice,
    WorkerParseOutput,
    atomic_write_text,
    SequenceStrategyChoice,
    RunSpec,
    SequenceProvenance,
    MountingTree,
)
from .part_classifier import normalize_part_no
from .pdf_exporter import (
    _collect_leaves,
    _resolve_steps_for_export,
    export_bom_csv_bytes,
    export_bom_xlsx_bytes,
    export_interactive_html,
    export_pdf_and_pngs,
    parse_page_range,
    plan_sheets,
    summarize_sheet_plan,
)
from .pdf3d_exporter import export_3d_pdf
from .u3d_writer import QualityTier, estimate_3d_pdf_metrics
from .sequence_engine import (
    ENABLED_STRATEGIES,
    SEQUENCER_VERSION,
    _build_support_dag,
    _classify_all_units,
    _compute_kendall_tau_distance,
    _detect_joints_from_geometry,
    _get_cached_solver_context,
    _select_base_anchor,
    build_mounting_tree,
    check_single_part_path,
    compute_manual_correction_diff,
    diagnose_and_fix_sequence,
    generate_assembly_sequence,
    generate_auto_recorded_sequence,
    learn_rules_from_correction,
    replay_strategy_conformance,
    validate_manual_sequence,
)
from .simulator import (
    compute_simulation_badge,
    compute_step_state_hash,
    load_simulation_report,
    save_simulation_report,
    simulate_sequence,
)
from .sequence_scorer import reset_weights, update_pairwise
import numpy as np

from .project_migration import (
    CURRENT_PROJECT_SCHEMA_VERSION,
    apply_up_axis_to_result,
    ensure_build_variants,
    match_recorded_sequence,
    migrate_project_file,
    recompute_step_boms,
    rotate_cameras_dict,
    rotate_steps_by_matrix,
    rotation_matrix_for_up_axis,
    suggest_up_axis,
)
from .step_parser import (
    PARSER_VERSION,
    assign_instance_paths,
    build_flat_bom,
    build_top_level_bom,
    compute_file_hash,
    parse_step_file,
)
from .subassemblies import (
    apply_custom_subassembly_overrides,
    detect_subassemblies,
    find_repeated_hardware_clusters,
)
from .tessellator import export_prototypes_to_glb

ROOT_DIR = Path(__file__).resolve().parents[2]
CACHE_DIR = Path(os.environ.get("STEP_CACHE_DIR", str(ROOT_DIR / "cache")))
SAMPLES_DIR = Path(os.environ.get("STEP_SAMPLES_DIR", str(ROOT_DIR / "samples")))
DEFAULT_SAMPLES_DIR = (ROOT_DIR / "samples").resolve()
ISOLATE_PROJECTS = os.environ.get("STEP_ISOLATE_PROJECTS") == "1"
OUTPUT_DIR = Path(os.environ.get("STEP_OUTPUT_DIR", str(ROOT_DIR / "output")))
STATIC_DIR = Path(__file__).resolve().parent / "static"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
SHEET_RENDERER_DIR = ROOT_DIR / "sheet-renderer"
THREE_DIR = (ROOT_DIR / "three") if (ROOT_DIR / "three").exists() else (ROOT_DIR / "frontend" / "node_modules" / "three")
_approved_export_roots: set[Path] = {OUTPUT_DIR.resolve(), CACHE_DIR.resolve()}
# Track files/folders created by this app's export operations — only these can be opened via /api/open-path
_app_created_paths: set[Path] = set()

CACHE_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
(CACHE_DIR / "uploads").mkdir(parents=True, exist_ok=True)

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

_executor = ThreadPoolExecutor(max_workers=4)
_job_manager = JobManager(sim_report_limit=128, job_ttl_sec=3600.0)
# Compatibility aliases backed by JobManager
_jobs_lock = _job_manager.jobs_lock
_jobs = _job_manager.jobs
_job_timestamps = _job_manager.job_timestamps
_cancelled_jobs = _job_manager.cancelled_jobs
_stop_use_best_jobs = _job_manager.stop_use_best_jobs
_auto_record_meta = _job_manager.auto_record_meta
_active_project_hashes = _job_manager.active_project_hashes
_MIN_PROTECTED_RECENT = 5


def _get_hash_lock(file_hash: str) -> threading.RLock:
    return _job_manager.get_hash_lock(file_hash)


def _prune_old_jobs_locked(now: float) -> None:
    _job_manager.prune_old_jobs_locked(now)


def _register_job(job: JobStatus) -> JobStatus:
    return _job_manager.register_job(job)


def _update_job(job_id: str, **updates) -> None:
    _job_manager.update_job(job_id, **updates)


def _is_job_cancelled(job_id: str) -> bool:
    return _job_manager.is_job_cancelled(job_id)


def _discard_cancelled(job_id: str) -> None:
    _job_manager.discard_cancelled(job_id)


def _is_job_stop_use_best(job_id: str) -> bool:
    return _job_manager.is_job_stop_use_best(job_id)

MAX_UPLOAD_BYTES = int(os.environ.get("STEP_MAX_UPLOAD_MB", "250")) * 1024 * 1024
_HASH_RE = re.compile(r"^[a-f0-9]{16}$")


def _validate_file_hash(file_hash: str) -> str:
    if not _HASH_RE.match(file_hash):
        raise HTTPException(status_code=400, detail="Invalid file_hash format.")
    return file_hash


def _sanitize_upload_filename(raw_name: str) -> str:
    name = Path(raw_name or "assembly.step").name
    cleaned = re.sub(r"[^\w.\- ()]", "_", name).strip()
    return cleaned or "assembly.step"


def _collect_leaf_ids(node: AssemblyNode) -> list[str]:
    if node.node_type == "part":
        return [node.id]
    out: list[str] = []
    for c in node.children:
        out.extend(_collect_leaf_ids(c))
    return out


def _project_json_path(step_path: Path, file_hash: str) -> Path:
    """Store <step>.project.json next to the STEP file (or in cache if uploaded/isolated)."""
    uploads_root = (CACHE_DIR / "uploads").resolve()
    try:
        resolved = step_path.resolve()
        is_upload = resolved.is_relative_to(uploads_root)
        is_protected_sample = ISOLATE_PROJECTS and resolved.is_relative_to(DEFAULT_SAMPLES_DIR)
    except Exception:
        is_upload = False
        is_protected_sample = False
    if step_path.parent.exists() and not is_upload and not is_protected_sample:
        return step_path.with_suffix(".project.json")
    return CACHE_DIR / file_hash / "project.json"


def _hydrate_project_result(raw_result: ImportResult, proj_path: Path) -> ImportResult:
    """Apply saved ProjectFile (if present) and load-time up-axis rotation without mutating raw cache."""
    out = raw_result.model_copy(update={"project_file_path": str(proj_path)})
    if not out.raw_assembly_name:
        out.raw_assembly_name = out.assembly_name
    if out.settings.up_axis_suggested is None:
        out.settings = out.settings.model_copy(update={"up_axis_suggested": suggest_up_axis(out.tree)})

    if proj_path.exists():
        pf = ProjectFile.model_validate_json(proj_path.read_text(encoding="utf-8"))
        # Preserve raw suggestion unless explicitly set
        settings = pf.settings.model_copy(
            update={"up_axis_suggested": pf.settings.up_axis_suggested or out.settings.up_axis_suggested}
        )
        hydrated = apply_up_axis_to_result(out, settings.up_axis)
        migrated_pf, match_report = migrate_project_file(pf, hydrated.tree)
        hydrated.settings = settings
        hydrated.units = settings.units
        hydrated.assembly_name = settings.assembly_name_override or out.raw_assembly_name or out.assembly_name
        if migrated_pf.steps:
            hydrated.steps = migrated_pf.steps
        variants = list(migrated_pf.build_variants)
        # Ensure baseline variant has steps if v1 migration yielded empty steps
        for idx_v, bv in enumerate(variants):
            if bv.is_baseline and not bv.steps and hydrated.steps:
                variants[idx_v] = bv.model_copy(update={"steps": list(hydrated.steps)})
        active_vid = migrated_pf.active_variant_id or (variants[0].variant_id if variants else "baseline")
        active_bv = next((v for v in variants if v.variant_id == active_vid), variants[0] if variants else None)
        hydrated.build_variants = variants
        hydrated.active_variant_id = active_vid
        if active_bv is not None and not active_bv.is_baseline:
            hydrated.recorded_sequence = RecordedSequence(
                steps=active_bv.steps,
                raw_steps=active_bv.raw_steps,
                provenance=active_bv.provenance,
                updated_at=active_bv.updated_at or (migrated_pf.recorded_sequence.updated_at if migrated_pf.recorded_sequence else None),
            )
        else:
            hydrated.recorded_sequence = migrated_pf.recorded_sequence
        hydrated.sequence_match_report = match_report
        hydrated.state_hash = _saved_export_state_hash(hydrated)
        return hydrated

    hydrated = apply_up_axis_to_result(out, out.settings.up_axis)
    hydrated.recorded_sequence = None
    hydrated.sequence_match_report = None
    variants, active_vid = ensure_build_variants(
        steps=hydrated.steps,
        recorded_sequence=None,
        settings=hydrated.settings,
    )
    hydrated.build_variants = variants
    hydrated.active_variant_id = active_vid
    hydrated.state_hash = _saved_export_state_hash(hydrated)
    return hydrated


def _variant_effective_settings(base_settings: ProjectSettings, variant: Optional[BuildVariant]) -> ProjectSettings:
    if variant is None:
        return base_settings
    updates: dict = {
        "sequence_strategy": variant.sequence_strategy,
        "category_profile": variant.category_profile,
        "fastener_order": variant.fastener_order,
        "line_axis": variant.line_axis,
        "exposure_band_margin": variant.exposure_band_margin,
        "include_subassemblies": variant.include_subassemblies,
    }
    if variant.role_overrides is not None:
        updates["role_overrides"] = dict(variant.role_overrides)
    if variant.sequence_constraints is not None:
        updates["sequence_constraints"] = list(variant.sequence_constraints)
    if variant.included_subassembly_ids is not None:
        updates["included_subassembly_ids"] = list(variant.included_subassembly_ids)
    return base_settings.model_copy(update=updates)


def _resolve_variant_context(
    result: ImportResult,
    variant_id: Optional[str] = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
) -> tuple[Optional[BuildVariant], list[AssemblyStep], ProjectSettings, Literal["automatic", "recorded"]]:
    variants = list(getattr(result, "build_variants", []) or [])
    chosen: Optional[BuildVariant] = None
    if variant_id:
        chosen = next((v for v in variants if v.variant_id == variant_id), None)
    if chosen is not None:
        eff_settings = _variant_effective_settings(result.settings, chosen)
        if chosen.is_baseline:
            return chosen, list(chosen.steps or result.steps), eff_settings, "automatic"
        return chosen, list(chosen.steps), eff_settings, "recorded"
    if sequence_source == "recorded" and result.recorded_sequence and result.recorded_sequence.steps:
        active_bv = next((v for v in variants if v.variant_id == result.active_variant_id and not v.is_baseline), None)
        return active_bv, list(result.recorded_sequence.steps), _variant_effective_settings(result.settings, active_bv), "recorded"
    baseline_bv = next((v for v in variants if v.is_baseline), None)
    return baseline_bv, list(result.steps), result.settings, "automatic"


def _terminate_proc(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=1.5)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=1.5)
        except Exception:
            pass


def _run_parse_subprocess(
    step_path: Path,
    file_hash: str,
    stage_root: Path,
    progress_cb=None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> WorkerParseOutput:
    """Execute STEP parse + GLB tessellation inside an isolated killable child process."""
    backend_dir = Path(__file__).resolve().parents[1]
    proc = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-m",
            "app.parse_worker",
            "--step-path",
            str(step_path),
            "--stage-root",
            str(stage_root),
            "--file-hash",
            file_hash,
        ],
        cwd=str(backend_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    out_q: queue.Queue[Optional[str]] = queue.Queue()
    stderr_lines: list[str] = []

    def _read_stdout():
        assert proc.stdout is not None
        try:
            for line in iter(proc.stdout.readline, ""):
                out_q.put(line)
        finally:
            out_q.put(None)

    def _read_stderr():
        assert proc.stderr is not None
        for line in iter(proc.stderr.readline, ""):
            if line:
                stderr_lines.append(line.rstrip())

    t_out = threading.Thread(target=_read_stdout, daemon=True)
    t_err = threading.Thread(target=_read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    summary_file: Optional[Path] = None
    worker_err: Optional[str] = None
    eof = False

    while not eof:
        if cancel_check and cancel_check():
            _terminate_proc(proc)
            t_out.join(timeout=0.5)
            raise RuntimeError("STEP import cancelled by user.")
        try:
            line = out_q.get(timeout=0.15)
        except queue.Empty:
            if proc.poll() is not None:
                # Drain remaining queued lines briefly
                t_out.join(timeout=0.5)
                while not out_q.empty():
                    item = out_q.get_nowait()
                    if item is None:
                        eof = True
                        break
                    try:
                        ev = json.loads(item)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("type") == "progress" and progress_cb:
                        progress_cb(float(ev["pct"]), str(ev["stage"]))
                    elif ev.get("type") == "done":
                        summary_file = Path(ev["summary_file"])
                    elif ev.get("type") == "error":
                        worker_err = str(ev.get("error") or "Worker error")
                break
            continue

        if line is None:
            eof = True
            break
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        ev_type = ev.get("type")
        if ev_type == "progress" and progress_cb:
            progress_cb(float(ev["pct"]), str(ev["stage"]))
        elif ev_type == "done":
            summary_file = Path(ev["summary_file"])
        elif ev_type == "error":
            worker_err = str(ev.get("error") or "Worker parse error")

    if cancel_check and cancel_check():
        _terminate_proc(proc)
        raise RuntimeError("STEP import cancelled by user.")

    rc = proc.wait()
    t_err.join(timeout=0.5)
    if worker_err:
        raise RuntimeError(worker_err)
    if rc != 0 or summary_file is None or not summary_file.exists():
        tail = " | ".join(stderr_lines[-5:]) if stderr_lines else f"exit code {rc}"
        raise RuntimeError(f"STEP parse worker failed: {tail}")

    return WorkerParseOutput.model_validate_json(summary_file.read_text(encoding="utf-8"))


def _promote_staged_dir(staged_dir: Path, target_dir: Path, backup_dir: Path) -> None:
    """Atomically promote a staged artifact directory (`meshes/`) into `CACHE_DIR/<file_hash>/`."""
    if not staged_dir.exists():
        return

    def _replace_with_retry(src: Path, dst: Path) -> None:
        for attempt in range(5):
            try:
                os.replace(src, dst)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    if target_dir.exists():
        if backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        _replace_with_retry(target_dir, backup_dir)
    try:
        _replace_with_retry(staged_dir, target_dir)
    except Exception:
        if backup_dir.exists() and not target_dir.exists():
            _replace_with_retry(backup_dir, target_dir)
        raise


def process_step_sync(
    step_path: Path,
    progress_cb=None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> ImportResult:
    """Run full pipeline synchronously (with per-hash lock & atomic writes) and hydrate .project.json edits."""
    if cancel_check and cancel_check():
        raise RuntimeError("STEP import cancelled by user.")
    file_hash = compute_file_hash(step_path)
    proj_path = _project_json_path(step_path, file_hash)
    result_cache = CACHE_DIR / file_hash / "import_result.json"
    with _get_hash_lock(file_hash):
        if result_cache.exists():
            cached = ImportResult.model_validate_json(result_cache.read_text(encoding="utf-8"))
            meshes_ok = all(
                (CACHE_DIR / file_hash / "meshes" / f"{mid}.glb").exists() for mid in cached.glb_files
            )
            if cached.parser_version == PARSER_VERSION and meshes_ok:
                if progress_cb:
                    progress_cb(100.0, "Loaded from cache")
                updated = False
                if not cached.raw_assembly_name:
                    cached.raw_assembly_name = cached.assembly_name
                    updated = True
                if cached.project_file_path != str(proj_path):
                    cached.project_file_path = str(proj_path)
                    updated = True
                if cached.settings.up_axis_suggested is None:
                    cached.settings.up_axis_suggested = suggest_up_axis(cached.tree)
                    updated = True
                if not cached.subassemblies and cached.subassembly_count > 0:
                    cached.subassemblies = [
                        SubassemblySpec(**s) for s in detect_subassemblies(cached.tree)
                    ]
                    updated = True
                seq_ver_file = CACHE_DIR / file_hash / "sequencer_version.txt"
                seq_stale = (
                    not seq_ver_file.exists()
                    or seq_ver_file.read_text(encoding="utf-8").strip() != str(SEQUENCER_VERSION)
                )
                if (not cached.steps or seq_stale) and cached.tree.children:
                    regen_up_axis = cached.settings.up_axis_suggested or "+Y"
                    cached.steps = [
                        AssemblyStep(**s)
                        for s in generate_assembly_sequence(
                            cached.tree,
                            CACHE_DIR,
                            cached.file_hash,
                            cached.glb_files,
                            settings=cached.settings,
                            up_axis=regen_up_axis,
                            cancel_check=cancel_check,
                        )
                    ]
                    atomic_write_text(seq_ver_file, str(SEQUENCER_VERSION))
                    updated = True
                if not cached.tree.instance_path:
                    assign_instance_paths(cached.tree)
                    path_by_id = {u.id: u.instance_path for u in cached.tree.children}
                    for st in cached.steps:
                        for sp in st.parts:
                            if not sp.instance_path and sp.unit_id in path_by_id:
                                sp.instance_path = path_by_id[sp.unit_id]
                    updated = True
                if updated:
                    atomic_write_text(result_cache, cached.model_dump_json(indent=2))
                return _hydrate_project_result(cached, proj_path)

    stage_root = CACHE_DIR / f".staging_{file_hash}_{uuid.uuid4().hex[:8]}"
    try:
        worker_out = _run_parse_subprocess(
            step_path,
            file_hash,
            stage_root,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )

        if cancel_check and cancel_check():
            raise RuntimeError("STEP import cancelled by user.")

        suggested_up = suggest_up_axis(worker_out.tree)
        default_settings = ProjectSettings(up_axis="+Y", up_axis_suggested=suggested_up, solver_rule_version=3)
        subassemblies = [SubassemblySpec(**s) for s in detect_subassemblies(worker_out.tree)]
        steps = [
            AssemblyStep(**s)
            for s in generate_assembly_sequence(
                worker_out.tree,
                stage_root,
                worker_out.file_hash,
                worker_out.glb_files,
                settings=default_settings,
                up_axis=suggested_up or "+Y",
                cancel_check=cancel_check,
            )
        ]

        if cancel_check and cancel_check():
            raise RuntimeError("STEP import cancelled by user.")

        raw_result = ImportResult(
            parser_version=PARSER_VERSION,
            file_hash=worker_out.file_hash,
            filename=worker_out.filename,
            assembly_name=worker_out.assembly_name,
            raw_assembly_name=worker_out.assembly_name,
            units="mm",
            total_instances=worker_out.total_instances,
            unique_parts=worker_out.unique_parts,
            subassembly_count=len(subassemblies),
            tree=worker_out.tree,
            top_level_bom=worker_out.top_level_bom,
            flat_bom=worker_out.flat_bom,
            subassemblies=subassemblies,
            steps=steps,
            settings=default_settings,
            project_file_path=str(proj_path),
            checks=worker_out.checks,
            glb_files=worker_out.glb_files,
        )
        with _get_hash_lock(file_hash):
            target_hash_dir = CACHE_DIR / file_hash
            target_hash_dir.mkdir(parents=True, exist_ok=True)
            _promote_staged_dir(
                stage_root / file_hash / "meshes",
                target_hash_dir / "meshes",
                stage_root / "_old_meshes",
            )
            staged_cg = stage_root / file_hash / "contact_graph.json"
            if staged_cg.exists():
                atomic_write_text(target_hash_dir / "contact_graph.json", staged_cg.read_text(encoding="utf-8"))
            atomic_write_text(result_cache, raw_result.model_dump_json(indent=2))
            atomic_write_text(target_hash_dir / "sequencer_version.txt", str(SEQUENCER_VERSION))
        if progress_cb:
            progress_cb(100.0, "Done")
        # Track active project for cache pruning protection & write summary sidecar
        _job_manager.touch_active_project(file_hash)
        _write_project_summary(file_hash)
        return _hydrate_project_result(raw_result, proj_path)
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)


def _run_job(job_id: str, step_path: Path) -> None:
    def update(pct: float, stage: str) -> None:
        st = "parsing" if pct < 40 else "tessellating" if pct < 90 else "checking"
        _update_job(job_id, progress=round(pct, 1), stage=stage, status=st)

    try:
        result = process_step_sync(
            step_path,
            progress_cb=update,
            cancel_check=lambda: _is_job_cancelled(job_id),
        )
        _update_job(job_id, status="done", progress=100.0, stage="Complete", result=result)
    except Exception as exc:
        is_cancel = _is_job_cancelled(job_id)
        _update_job(
            job_id,
            status="cancelled" if is_cancel else "error",
            error=str(exc),
            stage="Cancelled" if is_cancel else "Failed",
        )
    finally:
        _discard_cancelled(job_id)


@app.post("/api/upload", response_model=JobStatus)
async def upload_step(file: UploadFile = File(...)):
    safe_name = _sanitize_upload_filename(file.filename or "")
    ext = Path(safe_name).suffix.lower()
    if ext not in {".step", ".stp"}:
        raise HTTPException(status_code=400, detail="Only .step or .stp files are supported.")

    tmp_path = CACHE_DIR / "uploads" / f".tmp_{uuid.uuid4().hex}{ext}"
    hasher = hashlib.sha256()
    total_bytes = 0
    try:
        with tmp_path.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"STEP file exceeds max upload limit ({MAX_UPLOAD_BYTES // (1024 * 1024)} MB).",
                    )
                hasher.update(chunk)
                out.write(chunk)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    file_hash = hasher.hexdigest()[:16]
    dest_dir = CACHE_DIR / "uploads" / file_hash
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_name
    with _get_hash_lock(file_hash):
        if dest.exists() and dest.stat().st_size == total_bytes:
            tmp_path.unlink(missing_ok=True)
        else:
            try:
                tmp_path.replace(dest)
            except PermissionError:
                if dest.exists():
                    tmp_path.unlink(missing_ok=True)
                else:
                    raise

    job_id = str(uuid.uuid4())[:8]
    snap = _register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued"))
    _executor.submit(_run_job, job_id, dest)
    return snap


@app.post("/api/import-sample", response_model=JobStatus)
async def import_sample(filename: str = "MD3400-1-V2.STEP"):
    sample_path = SAMPLES_DIR / Path(filename).name
    if not sample_path.exists():
        raise HTTPException(status_code=404, detail=f"Sample not found: {filename}")
    job_id = str(uuid.uuid4())[:8]
    snap = _register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued"))
    _executor.submit(_run_job, job_id, sample_path)
    return snap


@app.get("/api/jobs/{job_id}", response_model=JobStatus)
async def get_job(job_id: str):
    job = _job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/cache/{file_hash}/thumb.png")
async def get_thumb(file_hash: str):
    _validate_file_hash(file_hash)
    path = CACHE_DIR / file_hash / "thumb.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(path, media_type="image/png")


class ThumbPayload(BaseModel):
    data_url: str


def _build_project_summary(entry: Path) -> Optional[ProjectSummary]:
    imp_file = entry / "import_result.json"
    if not imp_file.exists():
        return None
    try:
        raw = ImportResult.model_validate_json(imp_file.read_text(encoding="utf-8"))
    except Exception:
        return None
    proj_path = Path(raw.project_file_path) if raw.project_file_path else (entry / "project.json")
    has_saved = proj_path.exists()
    rec_count = 0
    step_count = len(raw.steps)
    assembly_name = raw.assembly_name
    latest_mtime = imp_file.stat().st_mtime
    if has_saved:
        try:
            latest_mtime = max(latest_mtime, proj_path.stat().st_mtime)
            saved_obj = json.loads(proj_path.read_text(encoding="utf-8"))
            if saved_obj.get("steps"):
                step_count = len(saved_obj["steps"])
            if saved_obj.get("recorded_sequence") and saved_obj["recorded_sequence"].get("steps"):
                rec_count = len(saved_obj["recorded_sequence"]["steps"])
            s_ov = (saved_obj.get("settings") or {}).get("assembly_name_override")
            if s_ov:
                assembly_name = s_ov
        except Exception:
            pass
    draft_file = entry / "project.draft.json"
    has_draft = draft_file.exists()
    if has_draft:
        try:
            latest_mtime = max(latest_mtime, draft_file.stat().st_mtime)
        except Exception:
            pass
    thumb_path = entry / "thumb.png"
    updated_iso = datetime.fromtimestamp(latest_mtime, tz=timezone.utc).isoformat()
    return ProjectSummary(
        file_hash=entry.name,
        filename=raw.filename,
        assembly_name=assembly_name,
        total_instances=raw.total_instances,
        unique_parts=raw.unique_parts,
        subassembly_count=raw.subassembly_count,
        step_count=step_count,
        recorded_step_count=rec_count,
        has_saved_project=has_saved,
        has_draft=has_draft,
        updated_at=updated_iso,
        thumb_url=f"/api/cache/{entry.name}/thumb.png?v={int(thumb_path.stat().st_mtime)}" if thumb_path.exists() else None,
    )


def _write_project_summary(file_hash: str) -> Optional[ProjectSummary]:
    entry = CACHE_DIR / file_hash
    summary = _build_project_summary(entry)
    if summary is not None:
        try:
            atomic_write_text(entry / "project.summary.json", summary.model_dump_json(indent=2))
        except Exception:
            pass
    return summary


@app.get("/api/projects", response_model=list[ProjectSummary])
def list_recent_projects():
    """List valid cached projects cleanly in O(1) per project using project.summary.json sidecars."""
    summaries: list[ProjectSummary] = []
    if not CACHE_DIR.exists():
        return summaries
    for entry in CACHE_DIR.iterdir():
        if not entry.is_dir() or not _HASH_RE.match(entry.name):
            continue
        summary_file = entry / "project.summary.json"
        summary: Optional[ProjectSummary] = None
        if summary_file.exists():
            try:
                summary = ProjectSummary.model_validate_json(summary_file.read_text(encoding="utf-8"))
            except Exception:
                summary = None
        if summary is None:
            summary = _write_project_summary(entry.name)
        if summary is not None:
            summaries.append(summary)
    summaries.sort(key=lambda s: s.updated_at, reverse=True)
    return summaries


@app.post("/api/projects/{file_hash}/open", response_model=ImportResult)
def open_recent_project(file_hash: str):
    return _load_cached_result(file_hash)


@app.post("/api/projects/{file_hash}/thumb")
def save_project_thumb(file_hash: str, payload: ThumbPayload):
    _validate_file_hash(file_hash)
    prefix = "data:image/png;base64,"
    if not payload.data_url.startswith(prefix):
        raise HTTPException(status_code=400, detail="Only base64 PNG thumbnails are supported.")
    b64 = payload.data_url[len(prefix):]
    try:
        raw_bytes = base64.b64decode(b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid base64 thumbnail payload.")
    if len(raw_bytes) > 512 * 1024:
        raise HTTPException(status_code=413, detail="Thumbnail exceeds 512 KB limit.")
    if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(status_code=400, detail="Invalid PNG signature.")
    target_dir = CACHE_DIR / file_hash
    if not target_dir.exists():
        raise HTTPException(status_code=404, detail="Cached project not found")
    with _get_hash_lock(file_hash):
        thumb_path = target_dir / "thumb.png"
        tmp = target_dir / f".thumb.{uuid.uuid4().hex[:8]}.png"
        tmp.write_bytes(raw_bytes)
        os.replace(tmp, thumb_path)
        _write_project_summary(file_hash)
    return {"saved": True, "thumb_url": f"/api/cache/{file_hash}/thumb.png"}


def _directory_size_bytes(path: Path) -> int:
    total = 0
    try:
        for entry in path.rglob("*"):
            if entry.is_file():
                total += entry.stat().st_size
    except Exception:
        pass
    return total


def _prune_cache_disk_usage_locked() -> None:
    max_mb = max(256, int(os.environ.get("STEP_CACHE_MAX_MB", "20480")))
    max_bytes = max_mb * 1024 * 1024
    dirs = [
        entry
        for entry in CACHE_DIR.iterdir()
        if entry.is_dir() and entry.name != "uploads" and _HASH_RE.match(entry.name)
    ]
    total = sum(_directory_size_bytes(entry) for entry in dirs)
    if total <= max_bytes:
        return

    # Build protected set: active jobs, active drafts, session leases, newest N projects
    now = time.monotonic()
    protected: set[str] = set()

    protected.update(_job_manager.active_job_hashes())

    # Purge .trash first when cache exceeds budget
    trash_root = CACHE_DIR / ".trash"
    if trash_root.exists():
        trash_dirs = sorted(
            [d for d in trash_root.iterdir() if d.is_dir()],
            key=lambda d: d.stat().st_mtime if d.exists() else 0,
        )
        for tdir in trash_dirs:
            if total <= max_bytes:
                break
            tsize = _directory_size_bytes(tdir)
            shutil.rmtree(tdir, ignore_errors=True)
            total -= tsize
    if total <= max_bytes:
        return

    # Active drafts (projects with project.draft.json)
    for entry in CACHE_DIR.iterdir():
        if entry.is_dir() and _HASH_RE.match(entry.name):
            if (entry / "project.draft.json").exists():
                protected.add(entry.name)

    protected.update(_job_manager.get_active_project_hashes(3600.0))

    # Newest N projects by mtime (never evict)
    dirs_by_mtime = sorted(
        [d for d in dirs if d.name not in protected],
        key=lambda d: d.stat().st_mtime if d.exists() else 0,
        reverse=True
    )
    for d in dirs_by_mtime[:_MIN_PROTECTED_RECENT]:
        protected.add(d.name)

    # Sort remaining by mtime (oldest first)
    dirs_to_consider = [d for d in dirs if d.name not in protected]
    dirs_to_consider.sort(key=lambda entry: entry.stat().st_mtime if entry.exists() else 0)

    for entry in dirs_to_consider:
        if total <= max_bytes:
            break
        entry_size = _directory_size_bytes(entry)
        shutil.rmtree(entry, ignore_errors=True)
        total -= entry_size


@app.delete("/api/projects/{file_hash}")
def delete_recent_project(file_hash: str, permanent: bool = False):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        cache_dir = CACHE_DIR / file_hash
        upload_dir = CACHE_DIR / "uploads" / file_hash
        removed = cache_dir.exists() or upload_dir.exists()
        if permanent:
            if cache_dir.exists():
                shutil.rmtree(cache_dir, ignore_errors=True)
            if upload_dir.exists():
                shutil.rmtree(upload_dir, ignore_errors=True)
            _prune_cache_disk_usage_locked()
            return {"deleted": removed, "trashed": False, "file_hash": file_hash}

        trash_dir = CACHE_DIR / ".trash" / file_hash
        if trash_dir.exists():
            shutil.rmtree(trash_dir, ignore_errors=True)
        if removed:
            trash_dir.mkdir(parents=True, exist_ok=True)
            if cache_dir.exists():
                shutil.move(str(cache_dir), str(trash_dir / "cache"))
            if upload_dir.exists():
                shutil.move(str(upload_dir), str(trash_dir / "upload"))
            atomic_write_text(
                trash_dir / "trash_meta.json",
                json.dumps({"file_hash": file_hash, "trashed_at": datetime.now(timezone.utc).isoformat()}),
            )
        _prune_cache_disk_usage_locked()
        return {"deleted": removed, "trashed": removed, "file_hash": file_hash}


@app.post("/api/projects/{file_hash}/restore")
def restore_recent_project(file_hash: str):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        trash_dir = CACHE_DIR / ".trash" / file_hash
        if not trash_dir.exists():
            raise HTTPException(status_code=404, detail="Trashed project not found")
        cache_src = trash_dir / "cache"
        upload_src = trash_dir / "upload"
        cache_dst = CACHE_DIR / file_hash
        upload_dst = CACHE_DIR / "uploads" / file_hash
        if cache_src.exists():
            if cache_dst.exists():
                shutil.rmtree(cache_dst, ignore_errors=True)
            shutil.move(str(cache_src), str(cache_dst))
        if upload_src.exists():
            upload_dst.parent.mkdir(parents=True, exist_ok=True)
            if upload_dst.exists():
                shutil.rmtree(upload_dst, ignore_errors=True)
            shutil.move(str(upload_src), str(upload_dst))
        shutil.rmtree(trash_dir, ignore_errors=True)
        return {"restored": True, "file_hash": file_hash}


def _rotate_draft_backup(target_dir: Path, remove_active: bool = False) -> None:
    """Keep 1 rolling backup (project.draft.prev.json) before overwriting or clearing active draft."""
    draft_path = target_dir / "project.draft.json"
    backup_path = target_dir / "project.draft.prev.json"
    if not draft_path.exists():
        return
    try:
        raw_txt = draft_path.read_text(encoding="utf-8")
        if not backup_path.exists() or backup_path.read_text(encoding="utf-8") != raw_txt:
            atomic_write_text(backup_path, raw_txt)
    except Exception:
        pass
    if remove_active:
        draft_path.unlink(missing_ok=True)


@app.get("/api/project/{file_hash}/draft")
def get_project_draft(file_hash: str):
    _validate_file_hash(file_hash)
    target_dir = CACHE_DIR / file_hash
    draft_path = target_dir / "project.draft.json"
    backup_path = target_dir / "project.draft.prev.json"
    saved_updated_at: Optional[str] = None
    try:
        raw = _load_raw_cached_result(file_hash)
        proj_path = Path(raw.project_file_path) if raw.project_file_path else (target_dir / "project.json")
        if proj_path.exists():
            saved_obj = json.loads(proj_path.read_text(encoding="utf-8"))
            saved_updated_at = saved_obj.get("updated_at") or datetime.fromtimestamp(
                proj_path.stat().st_mtime, tz=timezone.utc
            ).isoformat()
    except Exception:
        pass
    draft: Optional[ProjectDraft] = None
    if draft_path.exists():
        try:
            draft = ProjectDraft.model_validate_json(draft_path.read_text(encoding="utf-8"))
        except Exception:
            draft = None
    backup_draft: Optional[ProjectDraft] = None
    if backup_path.exists():
        try:
            backup_draft = ProjectDraft.model_validate_json(backup_path.read_text(encoding="utf-8"))
        except Exception:
            backup_draft = None
    saved_is_newer = False
    if draft is not None and saved_updated_at:
        try:
            saved_dt = datetime.fromisoformat(saved_updated_at.replace("Z", "+00:00"))
            draft_dt = datetime.fromisoformat(draft.saved_at.replace("Z", "+00:00"))
            saved_is_newer = saved_dt > draft_dt
        except Exception:
            saved_is_newer = saved_updated_at > draft.saved_at
    return {
        "draft": draft.model_dump() if draft else None,
        "backup_draft": backup_draft.model_dump() if backup_draft else None,
        "saved_updated_at": saved_updated_at,
        "saved_is_newer": saved_is_newer,
    }


@app.put("/api/project/{file_hash}/draft")
def save_project_draft(file_hash: str, payload: ProjectDraft):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        target_dir = CACHE_DIR / file_hash
        if not (target_dir / "import_result.json").exists():
            raise HTTPException(status_code=404, detail="Cached STEP result not found")
        _rotate_draft_backup(target_dir, remove_active=False)
        capped = payload.model_copy(
            update={
                "file_hash": file_hash,
                "saved_at": payload.saved_at or datetime.now(timezone.utc).isoformat(),
                "undo_stack": payload.undo_stack[-30:],
                "redo_stack": payload.redo_stack[-30:],
            }
        )
        draft_path = target_dir / "project.draft.json"
        atomic_write_text(draft_path, capped.model_dump_json())
        _write_project_summary(file_hash)
        return {"saved": True, "saved_at": capped.saved_at}


@app.delete("/api/project/{file_hash}/draft")
def delete_project_draft(file_hash: str, purge_backups: bool = False):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        target_dir = CACHE_DIR / file_hash
        if purge_backups:
            (target_dir / "project.draft.json").unlink(missing_ok=True)
            (target_dir / "project.draft.prev.json").unlink(missing_ok=True)
        else:
            _rotate_draft_backup(target_dir, remove_active=True)
        _write_project_summary(file_hash)
        return {"deleted": True, "purged_backups": purge_backups}


class ReadinessRequest(BaseModel):
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None
    steps: Optional[list[AssemblyStep]] = None


def _apply_variant_for_export(
    result: ImportResult,
    variant_id: Optional[str] = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
) -> tuple[ImportResult, Literal["automatic", "recorded"]]:
    if not variant_id:
        return result, sequence_source
    bv, v_steps, v_settings, v_source = _resolve_variant_context(result, variant_id=variant_id, sequence_source=sequence_source)
    if bv is None:
        return result, sequence_source
    if bv.is_baseline:
        return result.model_copy(update={"settings": v_settings, "steps": v_steps}), "automatic"
    return (
        result.model_copy(
            update={
                "settings": v_settings,
                "recorded_sequence": RecordedSequence(
                    steps=v_steps,
                    raw_steps=bv.raw_steps,
                    provenance=bv.provenance,
                    updated_at=bv.updated_at,
                ),
            }
        ),
        "recorded",
    )


def _compute_export_readiness(
    result: ImportResult,
    sequence_source: Literal["automatic", "recorded"],
    override_steps: Optional[list[AssemblyStep]] = None,
    variant_id: Optional[str] = None,
) -> ExportReadinessReport:
    eff_res, eff_src = _apply_variant_for_export(result, variant_id=variant_id, sequence_source=sequence_source)
    suppressed_set = set(eff_res.settings.suppressed_leaf_ids or [])
    all_raw_leaves = _collect_leaves(eff_res.tree)
    all_leaves = [l for l in all_raw_leaves if l.id not in suppressed_set]
    suppressed_count = len(all_raw_leaves) - len(all_leaves)
    if override_steps is not None:
        raw_steps = override_steps
    elif eff_src == "recorded" and eff_res.recorded_sequence and eff_res.recorded_sequence.steps:
        raw_steps = eff_res.recorded_sequence.steps
    else:
        raw_steps = eff_res.steps

    sequenced_leaf_ids: set[str] = set()
    leaf_occurrences: dict[str, int] = {}
    unresolved_unit_ids: set[str] = set()
    collision_warning_steps: list[dict] = []
    unchecked_steps: list[dict] = []
    unchecked_items: list[dict] = []
    blank_title_steps: list[dict] = []
    known_leaf_ids = {leaf.id for leaf in all_leaves}

    for idx, st in enumerate(raw_steps, start=1):
        step_no = st.step_number or idx
        title = (st.title or "").strip()
        if not title:
            blank_title_steps.append({"step_number": step_no, "title": f"Step {step_no}"})
        bad_parts = [
            sp.part_no
            for sp in st.parts
            if not sp.collision_free and not getattr(sp, "manual_insertion", False) and not getattr(sp, "requires_loose_fit", False)
        ]
        if bad_parts:
            collision_warning_steps.append({"step_number": step_no, "title": title or f"Step {step_no}", "parts": bad_parts})
        unck_parts = [sp.part_no for sp in st.parts if not sp.collision_checked]
        if unck_parts:
            unchecked_steps.append({"step_number": step_no, "title": title or f"Step {step_no}", "parts": unck_parts})
        for sp in st.parts:
            if not sp.collision_checked:
                unchecked_items.append({
                    "unit_id": sp.unit_id,
                    "part_no": sp.part_no,
                    "reason": "edited_since_validation",
                    "step_number": step_no,
                })
        for sp in st.parts:
            part_leaf_ids = list(sp.leaf_ids)
            if sp.unit_id in known_leaf_ids:
                part_leaf_ids.append(sp.unit_id)
            if not part_leaf_ids and sp.unit_id not in suppressed_set:
                unresolved_unit_ids.add(sp.unit_id)
            for lid in set(part_leaf_ids):
                if lid in suppressed_set:
                    continue
                if lid not in known_leaf_ids:
                    unresolved_unit_ids.add(lid)
                    continue
                sequenced_leaf_ids.add(lid)
                leaf_occurrences[lid] = leaf_occurrences.get(lid, 0) + 1

    unseq_leaves = [l for l in all_leaves if l.id not in sequenced_leaf_ids]
    unseq_ids = [l.id for l in unseq_leaves]
    unseq_pns = sorted({l.part_no or l.step_name for l in unseq_leaves})
    duplicate_leaf_ids = sorted(leaf_id for leaf_id, count in leaf_occurrences.items() if count > 1)
    blockers: list[str] = []
    if len(raw_steps) == 0:
        blockers.append("No assembly steps available to export.")
    elif len(all_leaves) == 0:
        blockers.append("No active parts remaining after suppression.")
    if unchecked_steps:
        blockers.append("Fresh sequence validation is required for unchecked manual paths.")
    if duplicate_leaf_ids:
        blockers.append(f"{len(duplicate_leaf_ids)} assembly unit(s) appear more than once in the sequence.")
    if unresolved_unit_ids:
        blockers.append(f"{len(unresolved_unit_ids)} sequence reference(s) do not resolve to active assembly units.")
    can_export = len(blockers) == 0
    ready = (
        can_export
        and len(unseq_ids) == 0
        and len(collision_warning_steps) == 0
        and len(unchecked_steps) == 0
        and len(duplicate_leaf_ids) == 0
        and len(unresolved_unit_ids) == 0
        and len(blank_title_steps) == 0
    )
    return ExportReadinessReport(
        sequence_source=sequence_source,
        active_leaf_count=len(all_leaves),
        sequenced_leaf_count=len(all_leaves) - len(unseq_ids),
        suppressed_leaf_count=suppressed_count,
        unsequenced_leaf_ids=unseq_ids,
        unsequenced_part_nos=unseq_pns,
        collision_warning_steps=collision_warning_steps,
        unchecked_steps=unchecked_steps,
        duplicate_leaf_ids=duplicate_leaf_ids,
        unresolved_unit_ids=sorted(unresolved_unit_ids),
        blank_title_steps=blank_title_steps,
        unchecked_items=unchecked_items,
        blockers=blockers,
        can_export=can_export,
        ready=ready,
    )


@app.get("/api/export/{file_hash}/readiness", response_model=ExportReadinessReport)
def get_export_readiness(
    file_hash: str,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    variant_id: Optional[str] = None,
):
    result = _load_cached_result(file_hash)
    return _compute_export_readiness(result, sequence_source, variant_id=variant_id)


@app.post("/api/export/{file_hash}/readiness", response_model=ExportReadinessReport)
def post_export_readiness(file_hash: str, req: ReadinessRequest):
    result = _load_cached_result(file_hash)
    return _compute_export_readiness(result, req.sequence_source, override_steps=req.steps, variant_id=req.variant_id)


@app.get("/api/cache/{file_hash}/meshes/{mesh_file}")
async def get_mesh(file_hash: str, mesh_file: str):
    _validate_file_hash(file_hash)
    path = CACHE_DIR / file_hash / "meshes" / Path(mesh_file).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Mesh not found")
    return FileResponse(path, media_type="model/gltf-binary")


def _load_raw_cached_result(file_hash: str) -> ImportResult:
    _validate_file_hash(file_hash)
    p = CACHE_DIR / file_hash / "import_result.json"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Cached STEP result not found")
    # Track active project for cache pruning protection
    _job_manager.touch_active_project(file_hash)
    return ImportResult.model_validate_json(p.read_text(encoding="utf-8"))


def _load_cached_result(file_hash: str) -> ImportResult:
    raw = _load_raw_cached_result(file_hash)
    proj_path = Path(raw.project_file_path) if raw.project_file_path else (CACHE_DIR / file_hash / "project.json")
    # Track active project for cache pruning protection
    _job_manager.touch_active_project(file_hash)
    return _hydrate_project_result(raw, proj_path)


class OrientRequest(BaseModel):
    prev_up_axis: UpAxisChoice = "+Y"
    next_up_axis: UpAxisChoice = "+Y"
    steps: list[AssemblyStep] = []
    recorded_sequence: Optional[RecordedSequence] = None
    settings: Optional[ProjectSettings] = None


def _manual_sequence_fingerprint(steps: list[AssemblyStep]) -> str:
    rows: list[list] = []
    for st in steps:
        rows.append([
            st.step_number,
            [
                [
                    sp.unit_id,
                    list(sp.leaf_ids or []),
                    [round(float(v), 3) for v in (sp.remove_dir or [])],
                ]
                for sp in st.parts
            ],
        ])
    payload = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@app.post("/api/project/{file_hash}/orient", response_model=ImportResult)
def preview_orient_project(file_hash: str, req: OrientRequest):
    """Rotate workspace state cleanly in memory (`R_delta`) without modifying saved project.json on disk."""
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    old_up = req.prev_up_axis
    new_up = req.next_up_axis
    base_settings = req.settings or raw_result.settings
    r_delta = rotation_matrix_for_up_axis(new_up) @ rotation_matrix_for_up_axis(old_up).T

    hydrated = apply_up_axis_to_result(raw_result.model_copy(update={"project_file_path": str(proj_path)}), new_up)
    steps_in = rotate_steps_by_matrix(req.steps, r_delta) if (req.steps and new_up != old_up) else (req.steps or hydrated.steps)
    hydrated.steps = recompute_step_boms(steps_in, hydrated.tree)

    if req.recorded_sequence is not None:
        rec_steps = (
            rotate_steps_by_matrix(req.recorded_sequence.steps, r_delta)
            if new_up != old_up
            else req.recorded_sequence.steps
        )
        raw_rec_steps = (
            rotate_steps_by_matrix(req.recorded_sequence.raw_steps, r_delta)
            if new_up != old_up and req.recorded_sequence.raw_steps
            else req.recorded_sequence.raw_steps
        )
        hydrated.recorded_sequence = RecordedSequence(
            steps=recompute_step_boms(rec_steps, hydrated.tree),
            base_unit_id=req.recorded_sequence.base_unit_id,
            base_instance_path=req.recorded_sequence.base_instance_path,
            updated_at=req.recorded_sequence.updated_at,
            raw_steps=recompute_step_boms(raw_rec_steps, hydrated.tree) if raw_rec_steps else [],
            provenance=req.recorded_sequence.provenance,
        )
    else:
        hydrated.recorded_sequence = None

    next_cams = (
        rotate_cameras_dict(base_settings.subassembly_cameras, r_delta)
        if new_up != old_up and base_settings.subassembly_cameras
        else base_settings.subassembly_cameras
    )
    hydrated.settings = base_settings.model_copy(
        update={
            "up_axis": new_up,
            "up_axis_suggested": raw_result.settings.up_axis_suggested or suggest_up_axis(raw_result.tree),
            "subassembly_cameras": next_cams,
        }
    )
    hydrated.units = hydrated.settings.units
    hydrated.assembly_name = hydrated.settings.assembly_name_override or raw_result.raw_assembly_name or raw_result.assembly_name
    return hydrated


@app.put("/api/project/{file_hash}", response_model=ImportResult)
def save_project(file_hash: str, payload: ProjectFile):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        raw_result = _load_raw_cached_result(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
        current = _hydrate_project_result(raw_result, proj_path)

        old_up = payload.up_axis_at_save or current.settings.up_axis
        new_up = payload.settings.up_axis
        r_delta = rotation_matrix_for_up_axis(new_up) @ rotation_matrix_for_up_axis(old_up).T

        hydrated_for_new = apply_up_axis_to_result(raw_result, new_up)
        steps_in = rotate_steps_by_matrix(payload.steps, r_delta) if new_up != old_up else payload.steps
        saved_steps = recompute_step_boms(steps_in, hydrated_for_new.tree)

        saved_rec = None
        if payload.recorded_sequence is not None:
            rec_steps = (
                rotate_steps_by_matrix(payload.recorded_sequence.steps, r_delta)
                if new_up != old_up
                else payload.recorded_sequence.steps
            )
            saved_rec = RecordedSequence(
                steps=recompute_step_boms(rec_steps, hydrated_for_new.tree),
                base_unit_id=payload.recorded_sequence.base_unit_id,
                base_instance_path=payload.recorded_sequence.base_instance_path,
                updated_at=payload.recorded_sequence.updated_at,
                raw_steps=payload.recorded_sequence.raw_steps,
                provenance=payload.recorded_sequence.provenance,
            )
            if saved_rec.provenance is not None:
                raw_fp = _manual_sequence_fingerprint(saved_rec.raw_steps)
                final_fp = _manual_sequence_fingerprint(saved_rec.steps)
                conformance = (
                    "modified"
                    if final_fp != raw_fp
                    else (
                        "honored"
                        if saved_rec.provenance.strategy_conformance in {"modified", "repaired_not_honored"}
                        else saved_rec.provenance.strategy_conformance
                    )
                )
                saved_rec.provenance = saved_rec.provenance.model_copy(
                    update={
                        "raw_sequence_fingerprint": raw_fp,
                        "final_sequence_fingerprint": final_fp,
                        "strategy_conformance": conformance,
                        "physical_status": "unresolved",
                    }
                )

        saved_settings = payload.settings
        if new_up != old_up and payload.settings.subassembly_cameras:
            saved_settings = payload.settings.model_copy(
                update={"subassembly_cameras": rotate_cameras_dict(payload.settings.subassembly_cameras, r_delta)}
            )
        if (
            saved_rec is not None
            and saved_rec.raw_steps
            and saved_rec.steps
            and _manual_sequence_fingerprint(saved_rec.raw_steps) != _manual_sequence_fingerprint(saved_rec.steps)
            and hydrated_for_new.tree.children
        ):
            try:
                learn_units = list(hydrated_for_new.tree.children)
                if saved_rec.provenance and saved_rec.provenance.run_spec and saved_rec.provenance.run_spec.granularity == "leaves":
                    from .sequencing.core import _collect_leaves
                    learn_units = _collect_leaves(hydrated_for_new.tree)
                if learn_units:
                    _, learn_ctx = _get_cached_solver_context(
                        learn_units,
                        CACHE_DIR,
                        file_hash,
                        hydrated_for_new.glb_files,
                        float(saved_settings.tolerance_mm),
                        _effective_solver_up_axis(saved_settings),
                        build_axis=saved_settings.build_axis,
                    )
                    newly_learned = learn_rules_from_correction(
                        saved_rec.raw_steps,
                        saved_rec.steps,
                        learn_units,
                        learn_ctx,
                        settings=saved_settings,
                        cache_dir=CACHE_DIR,
                    )
                    if newly_learned:
                        saved_settings = saved_settings.model_copy(
                            update={"learned_rules": [*list(saved_settings.learned_rules or []), *newly_learned]}
                        )
            except Exception:
                pass

        now_iso = datetime.now(timezone.utc).isoformat()
        incoming_variants = list(payload.build_variants or [])
        if incoming_variants:
            rotated_variants: list[BuildVariant] = []
            for bv in incoming_variants:
                bv_steps = rotate_steps_by_matrix(bv.steps, r_delta) if new_up != old_up else bv.steps
                bv_raw = rotate_steps_by_matrix(bv.raw_steps, r_delta) if new_up != old_up else bv.raw_steps
                rotated_variants.append(
                    bv.model_copy(
                        update={
                            "steps": recompute_step_boms(bv_steps, hydrated_for_new.tree),
                            "raw_steps": recompute_step_boms(bv_raw, hydrated_for_new.tree) if bv_raw else [],
                            "updated_at": bv.updated_at or now_iso,
                        }
                    )
                )
            saved_variants, saved_active_vid = ensure_build_variants(
                steps=saved_steps,
                recorded_sequence=saved_rec,
                settings=saved_settings,
                build_variants=rotated_variants,
                active_variant_id=payload.active_variant_id,
            )
        else:
            saved_variants, saved_active_vid = ensure_build_variants(
                steps=saved_steps,
                recorded_sequence=saved_rec,
                settings=saved_settings,
                build_variants=list(current.build_variants or []),
                active_variant_id=payload.active_variant_id or current.active_variant_id,
            )
            for idx_v, bv in enumerate(saved_variants):
                if bv.is_baseline and saved_steps:
                    saved_variants[idx_v] = bv.model_copy(update={"steps": saved_steps, "updated_at": now_iso})
                elif not bv.is_baseline and bv.variant_id == saved_active_vid and saved_rec is not None:
                    saved_variants[idx_v] = bv.model_copy(
                        update={
                            "steps": saved_rec.steps,
                            "raw_steps": saved_rec.raw_steps,
                            "provenance": saved_rec.provenance,
                            "updated_at": now_iso,
                        }
                    )

        pf = ProjectFile(
            schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
            file_hash=file_hash,
            filename=raw_result.filename,
            steps=saved_steps,
            recorded_sequence=saved_rec,
            build_variants=saved_variants,
            active_variant_id=saved_active_vid,
            settings=saved_settings,
            up_axis_at_save=new_up,
            updated_at=now_iso,
        )
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        _rotate_draft_backup(CACHE_DIR / file_hash, remove_active=True)
        _write_project_summary(file_hash)
        return _hydrate_project_result(raw_result, proj_path)


class BuildVariantCreateRequest(BaseModel):
    name: str
    description: str = ""
    source_mode: Literal["empty", "baseline", "duplicate"] = "duplicate"
    source_variant_id: Optional[str] = None
    set_active: bool = True


class BuildVariantUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    steps: Optional[list[AssemblyStep]] = None
    raw_steps: Optional[list[AssemblyStep]] = None
    provenance: Optional[SequenceProvenance] = None
    sequence_strategy: Optional[SequenceStrategyChoice] = None
    category_profile: Optional[Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"]] = None
    fastener_order: Optional[Literal["after_host", "batch_end"]] = None
    line_axis: Optional[LineAxisChoice] = None
    exposure_band_margin: Optional[float] = None
    role_overrides: Optional[dict[str, Literal["base", "upright", "deck", "inner", "panel", "door", "fastener"]]] = None
    sequence_constraints: Optional[list[SequenceConstraint]] = None
    included_subassembly_ids: Optional[list[str]] = None
    include_subassemblies: Optional[bool] = None
    set_active: Optional[bool] = None


def _persist_project_variants(
    raw_result: ImportResult,
    proj_path: Path,
    current: ImportResult,
    variants: list[BuildVariant],
    active_vid: str,
) -> ImportResult:
    active_bv = next((v for v in variants if v.variant_id == active_vid), variants[0])
    baseline_bv = next((v for v in variants if v.is_baseline), None)
    steps_out = baseline_bv.steps if baseline_bv and baseline_bv.steps else current.steps
    rec_out = (
        RecordedSequence(
            steps=active_bv.steps,
            raw_steps=active_bv.raw_steps,
            provenance=active_bv.provenance,
            updated_at=active_bv.updated_at or datetime.now(timezone.utc).isoformat(),
        )
        if not active_bv.is_baseline
        else current.recorded_sequence
    )
    pf = ProjectFile(
        schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
        file_hash=raw_result.file_hash,
        filename=raw_result.filename,
        steps=steps_out,
        recorded_sequence=rec_out,
        build_variants=variants,
        active_variant_id=active_vid,
        settings=current.settings,
        up_axis_at_save=current.settings.up_axis,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )
    atomic_write_text(proj_path, pf.model_dump_json(indent=2))
    _write_project_summary(raw_result.file_hash)
    return _hydrate_project_result(raw_result, proj_path)


@app.get("/api/project/{file_hash}/variants")
def list_build_variants(file_hash: str):
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    current = _hydrate_project_result(raw_result, proj_path)
    badges: dict[str, dict] = {}
    for bv in current.build_variants:
        rep = load_simulation_report(CACHE_DIR, file_hash, variant_id=bv.variant_id)
        if rep is None and bv.is_baseline:
            rep = load_simulation_report(CACHE_DIR, file_hash, variant_id=None)
        eff_settings = _variant_effective_settings(current.settings, bv)
        badge = compute_simulation_badge(
            current.tree,
            bv.steps or current.steps,
            eff_settings,
            rep,
            variant_id=bv.variant_id,
        )
        badges[bv.variant_id] = badge.model_dump()
    return {
        "build_variants": [v.model_dump() for v in current.build_variants],
        "active_variant_id": current.active_variant_id,
        "badges": badges,
    }


@app.post("/api/project/{file_hash}/variants")
def create_build_variant(file_hash: str, req: BuildVariantCreateRequest):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        raw_result = _load_raw_cached_result(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
        current = _hydrate_project_result(raw_result, proj_path)
        variants = list(current.build_variants)
        now_iso = datetime.now(timezone.utc).isoformat()
        vid = f"var_{uuid.uuid4().hex[:8]}"
        src_bv: Optional[BuildVariant] = None
        if req.source_mode == "baseline":
            src_bv = next((v for v in variants if v.is_baseline), None)
        elif req.source_mode == "duplicate":
            target_src_id = req.source_variant_id or current.active_variant_id
            src_bv = next((v for v in variants if v.variant_id == target_src_id), variants[0] if variants else None)

        clean_name = (req.name or "").strip() or f"Build {len(variants) + 1}"
        if req.source_mode == "empty" or src_bv is None:
            new_bv = BuildVariant(
                variant_id=vid,
                name=clean_name,
                description=req.description.strip(),
                is_baseline=False,
                steps=[],
                raw_steps=[],
                sequence_strategy=current.settings.sequence_strategy,
                category_profile=current.settings.category_profile,
                fastener_order=current.settings.fastener_order,
                line_axis=current.settings.line_axis,
                exposure_band_margin=current.settings.exposure_band_margin,
                include_subassemblies=current.settings.include_subassemblies,
                created_at=now_iso,
                updated_at=now_iso,
            )
        else:
            new_bv = src_bv.model_copy(
                update={
                    "variant_id": vid,
                    "name": clean_name,
                    "description": req.description.strip() or f"Branched from {src_bv.name}",
                    "is_baseline": False,
                    "steps": [s.model_copy(deep=True) for s in src_bv.steps],
                    "raw_steps": [s.model_copy(deep=True) for s in src_bv.raw_steps],
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )
        variants.append(new_bv)
        next_active = vid if req.set_active else (current.active_variant_id or vid)
        hydrated = _persist_project_variants(raw_result, proj_path, current, variants, next_active)
        return {"variant": new_bv.model_dump(), "result": hydrated.model_dump()}


@app.get("/api/project/{file_hash}/variants/compare")
def compare_build_variants(file_hash: str, a: str, b: str):
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    current = _hydrate_project_result(raw_result, proj_path)
    var_a = next((v for v in current.build_variants if v.variant_id == a), None)
    var_b = next((v for v in current.build_variants if v.variant_id == b), None)
    if var_a is None or var_b is None:
        raise HTTPException(status_code=404, detail="One or both comparison variants not found")

    def _unit_positions(steps_list: list[AssemblyStep]) -> tuple[list[str], dict[str, tuple[int, StepPart]], set[str]]:
        order: list[str] = []
        pos_map: dict[str, tuple[int, StepPart]] = {}
        leaves: set[str] = set()
        for st in steps_list:
            for sp in st.parts:
                order.append(sp.unit_id)
                pos_map[sp.unit_id] = (st.step_number, sp)
                leaves.update(sp.leaf_ids)
        return order, pos_map, leaves

    order_a, pos_a, leaves_a = _unit_positions(var_a.steps)
    order_b, pos_b, leaves_b = _unit_positions(var_b.steps)
    kt = _compute_kendall_tau_distance(order_a, order_b)

    moved_parts: list[dict] = []
    direction_diffs: list[dict] = []
    for uid in sorted(set(pos_a.keys()) | set(pos_b.keys())):
        pa = pos_a.get(uid)
        pb = pos_b.get(uid)
        if pa is not None and pb is not None:
            sa, spa = pa
            sb, spb = pb
            if sa != sb:
                moved_parts.append({
                    "unit_id": uid,
                    "part_no": spa.part_no,
                    "from_step": sa,
                    "to_step": sb,
                })
            da = [round(float(x), 3) for x in (spa.remove_dir or [0.0, 1.0, 0.0])]
            db = [round(float(x), 3) for x in (spb.remove_dir or [0.0, 1.0, 0.0])]
            if any(abs(da[k] - db[k]) > 0.05 for k in range(3)):
                direction_diffs.append({
                    "unit_id": uid,
                    "part_no": spa.part_no,
                    "dir_a": da,
                    "dir_b": db,
                })
        elif pa is not None:
            moved_parts.append({
                "unit_id": uid,
                "part_no": pa[1].part_no,
                "from_step": pa[0],
                "to_step": None,
            })
        elif pb is not None:
            moved_parts.append({
                "unit_id": uid,
                "part_no": pb[1].part_no,
                "from_step": None,
                "to_step": pb[0],
            })

    def _variant_meta(bv: BuildVariant, leaf_set: set[str]) -> dict:
        rep = load_simulation_report(CACHE_DIR, file_hash, variant_id=bv.variant_id)
        if rep is None and bv.is_baseline:
            rep = load_simulation_report(CACHE_DIR, file_hash, variant_id=None)
        eff_s = _variant_effective_settings(current.settings, bv)
        badge = compute_simulation_badge(current.tree, bv.steps, eff_s, rep, variant_id=bv.variant_id)
        prov = bv.provenance
        return {
            "variant_id": bv.variant_id,
            "name": bv.name,
            "is_baseline": bv.is_baseline,
            "strategy_used": (prov.run_spec.resolved_strategy or prov.run_spec.requested_strategy) if prov else bv.sequence_strategy,
            "strategy_conformance": prov.strategy_conformance if prov else ("baseline" if bv.is_baseline else "legacy_unknown"),
            "step_count": len(bv.steps),
            "covered_leaves": len(leaf_set),
            "unresolved_count": sum(1 for st in bv.steps for p in st.parts if not p.collision_free),
            "sim_badge": badge.model_dump(),
        }

    return {
        "variant_a": _variant_meta(var_a, leaves_a),
        "variant_b": _variant_meta(var_b, leaves_b),
        "kendall_tau_distance": kt["distance"],
        "kendall_tau_pairs": kt["pairs"],
        "kendall_tau_normalized": round(float(kt["normalized"]), 4),
        "step_count_delta": len(var_b.steps) - len(var_a.steps),
        "moved_parts": moved_parts,
        "direction_diffs": direction_diffs,
    }


@app.patch("/api/project/{file_hash}/variants/{variant_id}")
def update_build_variant(file_hash: str, variant_id: str, req: BuildVariantUpdateRequest):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        raw_result = _load_raw_cached_result(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
        current = _hydrate_project_result(raw_result, proj_path)
        variants = list(current.build_variants)
        idx = next((i for i, v in enumerate(variants) if v.variant_id == variant_id), None)
        if idx is None:
            raise HTTPException(status_code=404, detail=f"Variant '{variant_id}' not found")
        bv = variants[idx]
        updates: dict = {"updated_at": datetime.now(timezone.utc).isoformat()}
        for field in (
            "name",
            "description",
            "raw_steps",
            "provenance",
            "sequence_strategy",
            "category_profile",
            "fastener_order",
            "line_axis",
            "exposure_band_margin",
            "role_overrides",
            "sequence_constraints",
            "included_subassembly_ids",
            "include_subassemblies",
        ):
            val = getattr(req, field)
            if val is not None:
                updates[field] = val.strip() if isinstance(val, str) and field in {"name", "description"} else val
        if req.steps is not None:
            updates["steps"] = recompute_step_boms(req.steps, current.tree)
        variants[idx] = bv.model_copy(update=updates)
        next_active = variant_id if req.set_active else (current.active_variant_id or variant_id)
        hydrated = _persist_project_variants(raw_result, proj_path, current, variants, next_active)
        return {"variant": variants[idx].model_dump(), "result": hydrated.model_dump()}


@app.delete("/api/project/{file_hash}/variants/{variant_id}")
def delete_build_variant(file_hash: str, variant_id: str):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        raw_result = _load_raw_cached_result(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
        current = _hydrate_project_result(raw_result, proj_path)
        variants = list(current.build_variants)
        if len(variants) <= 1:
            raise HTTPException(status_code=400, detail="Cannot delete the last remaining build variant.")
        remaining = [v for v in variants if v.variant_id != variant_id]
        if len(remaining) == len(variants):
            raise HTTPException(status_code=404, detail=f"Variant '{variant_id}' not found")
        sim_path = CACHE_DIR / file_hash / f"sim_report_{re.sub(r'[^a-zA-Z0-9_-]', '_', variant_id)}.json"
        sim_path.unlink(missing_ok=True)
        next_active = (
            remaining[0].variant_id
            if current.active_variant_id == variant_id or not current.active_variant_id
            else current.active_variant_id
        )
        hydrated = _persist_project_variants(raw_result, proj_path, current, remaining, next_active)
        return {"deleted": variant_id, "result": hydrated.model_dump()}


class ValidateSequenceRequest(BaseModel):
    steps: list[AssemblyStep]
    settings: Optional[ProjectSettings] = None
    run_spec: Optional[RunSpec] = None
    is_manual_edit: bool = False


def _evaluate_step_provenance(
    result: ImportResult,
    steps_objs: list[AssemblyStep],
    eff_settings: ProjectSettings,
    val_out: dict,
    run_spec: Optional[RunSpec] = None,
    is_manual_edit: bool = False,
) -> Optional[dict]:
    existing_prov = result.recorded_sequence.provenance if result.recorded_sequence else None
    eff_spec = run_spec or (existing_prov.run_spec if existing_prov else None)
    if eff_spec is None:
        return None
    raw_steps = (
        list(result.recorded_sequence.raw_steps)
        if (result.recorded_sequence and result.recorded_sequence.raw_steps)
        else list(steps_objs)
    )
    dag = val_out.get("precedence_dag") or {"nodes": [], "edges": [], "acyclic": True}
    strategy = str(eff_spec.resolved_strategy or eff_spec.requested_strategy or "auto")
    conformance, issues = replay_strategy_conformance(
        strategy,
        raw_steps,
        steps_objs,
        dag,
        is_manual_edit=is_manual_edit,
    )
    unres = int(val_out.get("unresolved_count", 0))
    phys_status: Literal["clean", "unresolved"] = "clean" if unres == 0 else "unresolved"
    gen_state: Literal["valid", "needs_review", "invalid"] = (
        "invalid" if unres > 0 else ("needs_review" if val_out.get("diagnostics") else "valid")
    )
    diff_rows = list(issues or [])
    raw_fp = _manual_sequence_fingerprint(raw_steps)
    final_fp = _manual_sequence_fingerprint(steps_objs)
    if raw_fp != final_fp:
        diff_rows.append({
            "kind": "correction_summary",
            "diff": compute_manual_correction_diff(raw_steps, steps_objs),
        })
    return SequenceProvenance(
        run_spec=eff_spec,
        raw_sequence_fingerprint=raw_fp,
        final_sequence_fingerprint=final_fp,
        strategy_conformance=conformance,  # type: ignore[arg-type]
        physical_status=phys_status,
        repair_diff=diff_rows,
        generation_state=gen_state,
    ).model_dump(mode="json")


class CheckPathRequest(BaseModel):
    unit_id: str
    remove_dir: list[float]
    obstacle_unit_ids: list[str] = []
    allow_empty_obstacles: bool = False
    settings: Optional[ProjectSettings] = None


class LogoPayload(BaseModel):
    data_url: str


class RevisionCarryoverRequest(BaseModel):
    source_hash: str
    create_variant: bool = True
    variant_name: Optional[str] = None


class SubassemblyStructureRequest(BaseModel):
    custom_groups: list[CustomSubassemblyGroup] = []
    flattened_subassembly_ids: list[str] = []


def _effective_solver_up_axis(settings: Optional[ProjectSettings]) -> str:
    """Resolve the physical gravity axis in the current tree (unrotated trees use up_axis_suggested)."""
    if settings is None:
        return "+Y"
    if settings.up_axis == "+Y" and settings.up_axis_suggested:
        return settings.up_axis_suggested
    return "+Y"


def _hydrate_for_live_settings(
    file_hash: str,
    req_settings: Optional[ProjectSettings],
) -> tuple[ImportResult, ProjectSettings]:
    """Hydrate saved project or re-rotate raw tree once when live settings override up_axis."""
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    saved_res = _hydrate_project_result(raw_result, proj_path)
    if req_settings is None:
        return saved_res, saved_res.settings
    eff_settings = req_settings.model_copy(
        update={"up_axis_suggested": req_settings.up_axis_suggested or saved_res.settings.up_axis_suggested}
    )
    if eff_settings.up_axis == saved_res.settings.up_axis:
        return saved_res, eff_settings
    # Rotate directly from unrotated raw_result so already-hydrated trees are never double-rotated
    base_raw = raw_result.model_copy(update={"project_file_path": str(proj_path)})
    if base_raw.settings.up_axis_suggested is None:
        base_raw.settings = base_raw.settings.model_copy(update={"up_axis_suggested": saved_res.settings.up_axis_suggested})
    hydrated = apply_up_axis_to_result(base_raw, eff_settings.up_axis)
    hydrated.settings = eff_settings
    return hydrated, eff_settings


@app.post("/api/project/{file_hash}/validate-sequence")
def api_validate_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Validate manual steps against support DAG & cached BVH without reordering steps (C1)."""
    result, eff_settings = _hydrate_for_live_settings(file_hash, req.settings)
    out = validate_manual_sequence(
        result.tree,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        up_axis=_effective_solver_up_axis(eff_settings),
    )
    steps_objs = recompute_step_boms([AssemblyStep(**st) for st in out["steps"]], result.tree)
    out["steps"] = [s.model_dump() for s in steps_objs]
    prov = _evaluate_step_provenance(
        result, steps_objs, eff_settings, out,
        run_spec=req.run_spec, is_manual_edit=req.is_manual_edit,
    )
    if prov is not None:
        out["provenance"] = prov
    return out


_simulate_reports = _job_manager.simulate_reports


def _cache_simulation_report(job_id: str, report: SimulationReport) -> None:
    _job_manager.cache_simulation_report(job_id, report)


class SimulateJobRequest(BaseModel):
    steps: list[AssemblyStep] = []
    settings: Optional[ProjectSettings] = None
    use_saved: bool = False
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None


@app.post("/api/project/{file_hash}/simulate", response_model=SimulationReport)
def api_simulate_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Run independent full-resolution kinematic simulation & validator disagreement audit."""
    result, eff_settings = _hydrate_for_live_settings(file_hash, req.settings)
    solver_up = _effective_solver_up_axis(eff_settings)
    val_out = validate_manual_sequence(
        result.tree,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        up_axis=solver_up,
        include_blocking_graph=False,
    )
    return simulate_sequence(
        result.tree,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        state_source="live_request",
        validator_out=val_out,
        up_axis=solver_up,
    )


@app.post("/api/project/{file_hash}/simulate-job", response_model=JobStatus)
def start_simulate_job(file_hash: str, req: SimulateJobRequest):
    """Run independent full-resolution kinematic simulation as a cancellable background job."""
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    saved_res = _hydrate_project_result(raw_result, proj_path)

    target_vid = req.variant_id
    if req.use_saved:
        if target_vid:
            _, eff_steps, eff_settings, _ = _resolve_variant_context(saved_res, variant_id=target_vid)
        else:
            eff_settings = saved_res.settings
            eff_steps = (
                saved_res.recorded_sequence.steps
                if (req.sequence_source == "recorded" and saved_res.recorded_sequence and saved_res.recorded_sequence.steps)
                else saved_res.steps
            )
        state_src: Literal["live_request", "saved_project"] = "saved_project"
    else:
        saved_res, eff_settings = _hydrate_for_live_settings(file_hash, req.settings)
        eff_steps = req.steps
        state_src = "live_request"

    solver_up = _effective_solver_up_axis(eff_settings)
    expected_state_hash = compute_step_state_hash(saved_res.tree, eff_steps, eff_settings, variant_id=target_vid)
    job_id = f"sim_{str(uuid.uuid4())[:8]}"
    snap = _register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued simulation"))

    def _run():
        def cb(pct: float, stage: str):
            _update_job(job_id, status="checking", progress=min(99.0, round(pct, 1)), stage=stage)

        try:
            val_out = validate_manual_sequence(
                saved_res.tree,
                CACHE_DIR,
                saved_res.file_hash,
                saved_res.glb_files,
                eff_steps,
                settings=eff_settings,
                up_axis=solver_up,
                include_blocking_graph=False,
            )
            rep = simulate_sequence(
                saved_res.tree,
                CACHE_DIR,
                saved_res.file_hash,
                saved_res.glb_files,
                eff_steps,
                settings=eff_settings,
                state_source="live_request",
                validator_out=val_out,
                progress_cb=cb,
                cancel_check=lambda: _is_job_cancelled(job_id),
                variant_id=target_vid,
                up_axis=solver_up,
            )
            rep = rep.model_copy(update={"state_source": state_src})
            if req.use_saved:
                with _get_hash_lock(_validate_file_hash(file_hash)):
                    cur_raw = _load_raw_cached_result(file_hash)
                    cur_proj = Path(cur_raw.project_file_path) if cur_raw.project_file_path else (CACHE_DIR / file_hash / "project.json")
                    cur_saved = _hydrate_project_result(cur_raw, cur_proj)
                    if target_vid:
                        _, cur_steps, cur_settings, _ = _resolve_variant_context(cur_saved, variant_id=target_vid)
                    else:
                        cur_settings = cur_saved.settings
                        cur_steps = (
                            cur_saved.recorded_sequence.steps
                            if (req.sequence_source == "recorded" and cur_saved.recorded_sequence and cur_saved.recorded_sequence.steps)
                            else cur_saved.steps
                        )
                    cur_state_hash = compute_step_state_hash(cur_saved.tree, cur_steps, cur_settings, variant_id=target_vid)
                    if cur_state_hash == expected_state_hash:
                        save_simulation_report(CACHE_DIR, saved_res.file_hash, rep, variant_id=target_vid)
            _cache_simulation_report(job_id, rep)
            _update_job(job_id, status="done", progress=100.0, stage=f"Simulated {len(rep.steps)} steps ({rep.verdict})")
        except Exception as exc:
            is_cancel = _is_job_cancelled(job_id)
            _update_job(
                job_id,
                status="cancelled" if is_cancel else "error",
                error=str(exc),
                stage="Cancelled" if is_cancel else "Simulation failed",
            )
        finally:
            _discard_cancelled(job_id)

    _executor.submit(_run)
    return snap


@app.get("/api/jobs/{job_id}/simulate-report", response_model=SimulationReport)
def get_simulate_report(job_id: str):
    rep = _job_manager.get_simulation_report(job_id)
    if rep is None:
        raise HTTPException(status_code=404, detail="Simulation report not found")
    return rep


@app.get("/api/project/{file_hash}/simulation-badge", response_model=SimulationBadge)
def get_simulation_badge(file_hash: str, variant_id: Optional[str] = None):
    """Compute Phase 5 export badge strictly from the saved project state on disk."""
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    saved_res = _hydrate_project_result(raw_result, proj_path)
    if variant_id:
        _, v_steps, v_settings, _ = _resolve_variant_context(saved_res, variant_id=variant_id)
        saved_rep = load_simulation_report(CACHE_DIR, file_hash, variant_id=variant_id)
        return compute_simulation_badge(saved_res.tree, v_steps, v_settings, saved_rep, variant_id=variant_id)
    saved_rep = load_simulation_report(CACHE_DIR, file_hash)
    return compute_simulation_badge(saved_res.tree, saved_res.steps, saved_res.settings, saved_rep)


@app.get("/api/project/{file_hash}/simulation-report", response_model=SimulationReport)
def get_saved_simulation_report(file_hash: str, variant_id: Optional[str] = None):
    """Return the last persisted saved-project simulation report."""
    rep = load_simulation_report(CACHE_DIR, file_hash, variant_id=variant_id)
    if rep is None:
        raise HTTPException(status_code=404, detail="No saved simulation report found")
    return rep


@app.post("/api/project/{file_hash}/approve-sequence")
def api_approve_sequence(file_hash: str, req: ValidateSequenceRequest):
    _validate_file_hash(file_hash)
    return {
        "approved": False,
        "updates_count": 0,
        "reason": "synthetic_learning_disabled",
        "detail": "Sequence approval does not synthesize or persist learned strategy weights.",
    }


@app.post("/api/settings/reset-scorer-weights")
def api_reset_scorer_weights():
    return reset_weights(CACHE_DIR)


def _run_auto_fix_core(
    file_hash: str,
    req: ValidateSequenceRequest,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    result, eff_settings = _hydrate_for_live_settings(file_hash, req.settings)
    saved_report = load_simulation_report(CACHE_DIR, result.file_hash)
    if saved_report is not None and saved_report.step_state_hash != compute_step_state_hash(
        result.tree, req.steps, eff_settings
    ):
        saved_report = None
    out = diagnose_and_fix_sequence(
        result.tree,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        up_axis=_effective_solver_up_axis(eff_settings),
        cancel_check=cancel_check,
        simulation_report=saved_report,
    )
    steps_objs = recompute_step_boms([AssemblyStep(**st) for st in out["steps"]], result.tree)
    out["steps"] = [s.model_dump() for s in steps_objs]
    prov = _evaluate_step_provenance(
        result, steps_objs, eff_settings, out,
        run_spec=req.run_spec, is_manual_edit=False,
    )
    if prov is not None:
        out["provenance"] = prov
    return out


@app.post("/api/project/{file_hash}/auto-fix")
def api_auto_fix_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Dynamically diagnose & auto-fix collision/support warnings across unlocked steps."""
    return _run_auto_fix_core(file_hash, req)


@app.post("/api/project/{file_hash}/auto-fix-job", response_model=JobStatus)
def start_auto_fix_job(file_hash: str, req: ValidateSequenceRequest):
    """Run Auto-Fix as a cancellable background job."""
    _load_raw_cached_result(file_hash)
    job_id = f"fix_{str(uuid.uuid4())[:8]}"
    snap = _register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued Auto-Fix"))

    def _run():
        try:
            _update_job(job_id, status="checking", progress=15.0, stage="Diagnosing & repairing sequence")
            out = _run_auto_fix_core(
                file_hash,
                req,
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
            _job_manager.cache_auto_fix_result(job_id, out)
            unres = int(out.get("unresolved_count", 0))
            _update_job(job_id, status="done", progress=100.0, stage=f"Auto-Fix complete ({unres} issue(s) remaining)")
        except Exception as exc:
            is_cancel = _is_job_cancelled(job_id)
            _update_job(
                job_id,
                status="cancelled" if is_cancel else "error",
                error=str(exc),
                stage="Cancelled" if is_cancel else "Auto-Fix failed",
            )
        finally:
            _discard_cancelled(job_id)

    _executor.submit(_run)
    return snap


@app.get("/api/jobs/{job_id}/auto-fix-result")
def get_auto_fix_result(job_id: str):
    out = _job_manager.get_auto_fix_result(job_id)
    if out is None:
        raise HTTPException(status_code=404, detail="Auto-Fix result not found")
    return out


@app.post("/api/project/{file_hash}/check-path")
def api_check_single_path(file_hash: str, req: CheckPathRequest):
    """Real-time clearance check for a single unit vector used by the 3D Explode Arrow Gizmo (C2)."""
    result, eff_settings = _hydrate_for_live_settings(file_hash, req.settings)
    return check_single_part_path(
        result.tree,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        req.unit_id,
        req.remove_dir,
        req.obstacle_unit_ids,
        settings=eff_settings,
        up_axis=_effective_solver_up_axis(eff_settings),
        allow_empty_obstacles=req.allow_empty_obstacles,
    )


@app.post("/api/project/{file_hash}/logo")
def sanitize_and_validate_logo(file_hash: str, payload: LogoPayload):
    """Validate/sanitize uploaded company logo data URI (PNG/JPEG <= 256 KB; SVGs raster/script stripped) (D3)."""
    _validate_file_hash(file_hash)
    du = payload.data_url or ""
    if du == "":
        return {"logo_data_uri": None}
    if len(du) > 350_000:
        raise HTTPException(status_code=413, detail="Logo exceeds 256 KB limit.")
    if du.startswith("data:image/png;base64,") or du.startswith("data:image/jpeg;base64,"):
        b64 = du.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(b64, validate=True)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid base64 image payload.")
        if len(raw_bytes) > 256 * 1024:
            raise HTTPException(status_code=413, detail="Logo exceeds 256 KB limit.")
        if du.startswith("data:image/png;base64,") and not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(status_code=400, detail="Invalid PNG signature.")
        if du.startswith("data:image/jpeg;base64,") and not raw_bytes.startswith(b"\xff\xd8"):
            raise HTTPException(status_code=400, detail="Invalid JPEG signature.")
        return {"logo_data_uri": du}
    raise HTTPException(status_code=400, detail="Only PNG or JPEG logos (max 256 KB) are supported.")


@app.get("/api/project/{file_hash}/hardware-clusters")
def get_hardware_clusters(file_hash: str):
    result = _load_cached_result(file_hash)
    return {"clusters": find_repeated_hardware_clusters(result.tree)}


@app.post("/api/project/{file_hash}/subassembly-structure", response_model=ImportResult)
def update_subassembly_structure(file_hash: str, req: SubassemblyStructureRequest):
    """Apply custom/flattened sub-assembly grouping overrides while preserving strict 1:1 leaf ownership (E3)."""
    with _get_hash_lock(_validate_file_hash(file_hash)):
        raw_result = _load_raw_cached_result(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
        current = _hydrate_project_result(raw_result, proj_path)
        new_tree = apply_custom_subassembly_overrides(
            raw_result.tree,
            req.custom_groups,
            req.flattened_subassembly_ids,
        )
        new_subs = [SubassemblySpec(**s) for s in detect_subassemblies(new_tree)]
        new_top_bom = build_top_level_bom(new_tree)
        new_settings = current.settings.model_copy(
            update={
                "custom_subassembly_groups": req.custom_groups,
                "flattened_subassembly_ids": req.flattened_subassembly_ids,
            }
        )
        new_auto = [
            AssemblyStep(**s)
            for s in generate_assembly_sequence(
                new_tree,
                CACHE_DIR,
                file_hash,
                raw_result.glb_files,
                settings=new_settings,
                up_axis="+Y",
            )
        ]
        updated_raw = raw_result.model_copy(
            update={
                "tree": new_tree,
                "subassemblies": new_subs,
                "subassembly_count": len(new_subs),
                "top_level_bom": new_top_bom,
                "steps": new_auto,
                "settings": new_settings,
            }
        )
        atomic_write_text(CACHE_DIR / file_hash / "import_result.json", updated_raw.model_dump_json(indent=2))
        return _hydrate_project_result(updated_raw, proj_path)


def _prepare_revision_carryover(file_hash: str, source_hash: str):
    target_raw = _load_raw_cached_result(file_hash)
    source = _load_cached_result(source_hash)
    src_rec = source.recorded_sequence or RecordedSequence(steps=source.steps)
    target_for_src_axis = apply_up_axis_to_result(target_raw, source.settings.up_axis)
    matched_rec, report = match_recorded_sequence(target_for_src_axis.tree, src_rec)

    valid_keys: set[str] = set()
    for leaf in _collect_leaves(target_for_src_axis.tree):
        valid_keys.add(leaf.id)
        if leaf.instance_path:
            valid_keys.add(leaf.instance_path)
    for st in matched_rec.steps:
        for sp in st.parts:
            valid_keys.add(sp.unit_id)
            if sp.instance_path:
                valid_keys.add(sp.instance_path)
            valid_keys.update(sp.leaf_ids)
            if sp.part_no or sp.step_name:
                valid_keys.add(f"{sp.part_no}::{sp.step_name}")

    carried_item_numbers = {
        k: int(v)
        for k, v in (source.settings.item_numbers or {}).items()
        if k in valid_keys
    }
    affected_steps = [st.step_number for st in matched_rec.steps]
    return target_raw, source, matched_rec, report, carried_item_numbers, affected_steps


@app.post("/api/project/{file_hash}/revision-diff")
def diff_revision(file_hash: str, req: RevisionCarryoverRequest):
    """Preview revision carry-over match counts, missing parts, and new parts without modifying disk."""
    _, source, matched_rec, report, carried_item_numbers, affected_steps = _prepare_revision_carryover(
        file_hash, req.source_hash
    )
    return {
        "report": report.model_dump(),
        "affected_steps": affected_steps,
        "source_assembly_name": source.assembly_name,
        "source_step_count": len((source.recorded_sequence.steps if source.recorded_sequence else source.steps)),
        "matched_step_count": len(matched_rec.steps),
        "carried_item_count": len(carried_item_numbers),
    }


@app.post("/api/project/{file_hash}/revision-carryover")
def carryover_from_revision(file_hash: str, req: RevisionCarryoverRequest):
    """Carry over sequence, notes, cameras, stable item numbers & metadata from another cached Rev A project onto Rev B (`file_hash`) (E2)."""
    target_raw, source, matched_rec, report, carried_item_numbers, affected_steps = _prepare_revision_carryover(
        file_hash, req.source_hash
    )
    proj_path = Path(target_raw.project_file_path) if target_raw.project_file_path else (CACHE_DIR / file_hash / "project.json")
    with _get_hash_lock(file_hash):
        existing = _hydrate_project_result(target_raw, proj_path)
        carried_settings = source.settings.model_copy(
            update={
                "up_axis": source.settings.up_axis,
                "up_axis_suggested": target_raw.settings.up_axis_suggested,
                "item_numbers": carried_item_numbers,
            }
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        variants = list(existing.build_variants)
        active_vid = existing.active_variant_id
        if req.create_variant:
            vid = f"rev_{req.source_hash[:6]}_{uuid.uuid4().hex[:4]}"
            vname = (req.variant_name or "").strip() or f"Carry-over ({source.assembly_name})"
            new_bv = BuildVariant(
                variant_id=vid,
                name=vname,
                description=f"Carried over from {source.filename}",
                is_baseline=False,
                steps=matched_rec.steps,
                raw_steps=matched_rec.raw_steps,
                provenance=matched_rec.provenance,
                sequence_strategy=carried_settings.sequence_strategy,
                category_profile=carried_settings.category_profile,
                fastener_order=carried_settings.fastener_order,
                line_axis=carried_settings.line_axis,
                exposure_band_margin=carried_settings.exposure_band_margin,
                created_at=now_iso,
                updated_at=now_iso,
            )
            variants.append(new_bv)
            active_vid = vid
        pf = ProjectFile(
            schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
            file_hash=file_hash,
            filename=target_raw.filename,
            steps=target_raw.steps,
            recorded_sequence=matched_rec,
            build_variants=variants,
            active_variant_id=active_vid,
            settings=carried_settings,
            up_axis_at_save=carried_settings.up_axis,
            updated_at=now_iso,
        )
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        _write_project_summary(file_hash)
        hydrated = _hydrate_project_result(target_raw, proj_path)
    return {
        "result": hydrated.model_dump(),
        "report": report.model_dump(),
        "affected_steps": affected_steps,
    }


@app.get("/api/export/{file_hash}/bundle")
def export_stepasm_bundle(file_hash: str, warnings_acknowledged: bool = False, state_hash: Optional[str] = None):
    """Export portable `.stepasm` (.zip) package containing manifest, STEP file, project.json, and thumbnail (E2)."""
    result = _require_export_state_hash(file_hash, state_hash)
    hash_dir = CACHE_DIR / file_hash
    upload_dir = CACHE_DIR / "uploads" / file_hash
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps(
                {
                    "bundle_version": 1,
                    "file_hash": result.file_hash,
                    "filename": result.filename,
                    "assembly_name": result.assembly_name,
                    "warnings_acknowledged": warnings_acknowledged,
                    "state_hash": result.state_hash or _saved_export_state_hash(result),
                    "mounting_tree_state_hash": (
                        result.mounting_tree.state_hash
                        if getattr(result, "mounting_tree", None)
                        else None
                    ),
                    "sequence_provenance": (
                        result.recorded_sequence.provenance.model_dump(mode="json")
                        if (
                            result.recorded_sequence
                            and result.recorded_sequence.provenance
                        )
                        else None
                    ),
                },
                indent=2,
            ),
        )
        proj_path = Path(result.project_file_path) if result.project_file_path else (hash_dir / "project.json")
        if proj_path.exists():
            zf.write(proj_path, arcname="project.json")
        thumb_path = hash_dir / "thumb.png"
        if thumb_path.exists():
            zf.write(thumb_path, arcname="thumb.png")
        step_candidates = [
            upload_dir / Path(result.filename).name,
            SAMPLES_DIR / Path(result.filename).name,
            proj_path.parent / Path(result.filename).name,
        ]
        step_src = next((p for p in step_candidates if p.exists() and p.is_file()), None)
        if step_src is not None:
            zf.write(step_src, arcname=f"model/{Path(result.filename).name}")

    safe_base = _sanitize_export_filename(f"{result.assembly_name}.stepasm") or f"{file_hash}.stepasm"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe_base}"'},
    )


_MAX_BUNDLE_UPLOAD_BYTES = 350 * 1024 * 1024
_MAX_BUNDLE_ENTRIES = 50
_ALLOWED_BUNDLE_EXTS = {".step", ".stp", ".json", ".png"}


@app.post("/api/project/import-bundle", response_model=JobStatus)
async def import_stepasm_bundle(file: UploadFile = File(...)):
    """Import `.stepasm` bundle with strict zip-slip, zip-bomb & extension validation before extracting (E2)."""
    raw_bytes = file.file.read(_MAX_BUNDLE_UPLOAD_BYTES + 1)
    if len(raw_bytes) > _MAX_BUNDLE_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Bundle exceeds max size limit (350 MB).")

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid .stepasm archive format.")

    step_entry: Optional[zipfile.ZipInfo] = None
    proj_bytes: Optional[bytes] = None
    thumb_bytes: Optional[bytes] = None
    total_uncompressed = 0

    with zf:
        infos = zf.infolist()
        if len(infos) > _MAX_BUNDLE_ENTRIES:
            raise HTTPException(status_code=400, detail="Bundle contains too many entries.")
        for info in infos:
            if info.is_dir():
                continue
            member_path = Path(info.filename)
            if member_path.is_absolute() or ".." in member_path.parts or info.filename.startswith(("/", "\\")):
                raise HTTPException(status_code=400, detail=f"Unsafe path in bundle: {info.filename}")
            ext = member_path.suffix.lower()
            if ext not in _ALLOWED_BUNDLE_EXTS:
                raise HTTPException(status_code=400, detail=f"Disallowed file type in bundle: {ext}")
            total_uncompressed += info.file_size
            if total_uncompressed > _MAX_BUNDLE_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="Bundle uncompressed size exceeds limit (350 MB).")

            data = zf.read(info.filename)
            if len(data) > _MAX_BUNDLE_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="Bundle entry exceeds size limit.")
            if ext in {".step", ".stp"}:
                step_entry = info
                step_data = data
            elif member_path.name == "project.json":
                proj_bytes = data
            elif member_path.name == "thumb.png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
                thumb_bytes = data

    if step_entry is None:
        raise HTTPException(status_code=400, detail="Bundle does not contain a .step / .stp CAD model.")

    safe_step_name = _sanitize_upload_filename(Path(step_entry.filename).name)
    file_hash = hashlib.sha256(step_data).hexdigest()[:16]
    dest_dir = CACHE_DIR / "uploads" / file_hash
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_step = dest_dir / safe_step_name
    with _get_hash_lock(file_hash):
        if not dest_step.exists():
            dest_step.write_bytes(step_data)
        if proj_bytes is not None:
            proj_target = _project_json_path(dest_step, file_hash)
            proj_target.parent.mkdir(parents=True, exist_ok=True)
            try:
                pf = ProjectFile.model_validate_json(proj_bytes.decode("utf-8"))
                atomic_write_text(proj_target, pf.model_dump_json(indent=2))
            except Exception:
                raise HTTPException(status_code=400, detail="Invalid project.json inside bundle.")
        if thumb_bytes is not None:
            tdir = CACHE_DIR / file_hash
            tdir.mkdir(parents=True, exist_ok=True)
            (tdir / "thumb.png").write_bytes(thumb_bytes)

    job_id = str(uuid.uuid4())[:8]
    snap = _register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued bundle import"))
    _executor.submit(_run_job, job_id, dest_step)
    return snap


@app.post("/api/project/{file_hash}/recompute-directions", response_model=ImportResult)
def recompute_directions(file_hash: str):
    """Recompute non-overridden explode vectors on the canonical up-axis-rotated tree."""
    with _get_hash_lock(_validate_file_hash(file_hash)):
        raw_result = _load_raw_cached_result(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
        current = _hydrate_project_result(raw_result, proj_path)

        fresh_auto = [
            AssemblyStep(**s)
            for s in generate_assembly_sequence(
                current.tree,
                CACHE_DIR,
                current.file_hash,
                current.glb_files,
                max_parts_per_step=current.settings.max_parts_per_step,
                contact_tol_mm=current.settings.tolerance_mm,
                settings=current.settings,
                up_axis="+Y",
            )
        ]
        fresh_by_unit = {sp.unit_id: sp for st in fresh_auto for sp in st.parts}

        def _refresh_steps(step_list: list[AssemblyStep]) -> list[AssemblyStep]:
            out: list[AssemblyStep] = []
            for st in step_list:
                new_parts = []
                for sp in st.parts:
                    if sp.explode_override or sp.unit_id not in fresh_by_unit:
                        new_parts.append(sp)
                    else:
                        f = fresh_by_unit[sp.unit_id]
                        new_parts.append(
                            sp.model_copy(
                                update={
                                    "center": f.center,
                                    "remove_dir": f.remove_dir,
                                    "explode_dist": f.explode_dist,
                                    "collision_checked": f.collision_checked,
                                    "collision_free": f.collision_free,
                                }
                            )
                        )
                out.append(st.model_copy(update={"parts": new_parts}))
            return recompute_step_boms(out, current.tree)

        updated_steps = _refresh_steps(current.steps)
        updated_rec = None
        if current.recorded_sequence is not None:
            updated_rec = current.recorded_sequence.model_copy(
                update={
                    "steps": _refresh_steps(current.recorded_sequence.steps),
                    "raw_steps": (
                        _refresh_steps(current.recorded_sequence.raw_steps)
                        if current.recorded_sequence.raw_steps
                        else current.recorded_sequence.raw_steps
                    ),
                }
            )
        updated_variants = [
            bv.model_copy(
                update={
                    "steps": _refresh_steps(bv.steps),
                    "raw_steps": (
                        _refresh_steps(bv.raw_steps)
                        if bv.raw_steps
                        else bv.raw_steps
                    ),
                }
            )
            for bv in current.build_variants
        ]

        pf = ProjectFile(
            schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
            file_hash=file_hash,
            filename=raw_result.filename,
            steps=updated_steps,
            recorded_sequence=updated_rec,
            build_variants=updated_variants,
            active_variant_id=current.active_variant_id,
            settings=current.settings,
            up_axis_at_save=current.settings.up_axis,
        )
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        return _hydrate_project_result(raw_result, proj_path)


@app.post("/api/project/{file_hash}/reset", response_model=ImportResult)
def reset_project(file_hash: str):
    """Reset full project: delete project.json, draft, reset settings to defaults, regenerate auto sequence."""
    with _get_hash_lock(_validate_file_hash(file_hash)):
        raw_result = _load_raw_cached_result(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
        if proj_path.exists():
            proj_path.unlink()
        _rotate_draft_backup(CACHE_DIR / file_hash, remove_active=True)
        raw_result.settings = ProjectSettings(up_axis_suggested=suggest_up_axis(raw_result.tree))
        raw_result.assembly_name = raw_result.raw_assembly_name or raw_result.assembly_name
        raw_result.units = raw_result.settings.units
        raw_result.recorded_sequence = None
        raw_result.sequence_match_report = None
        reset_up_axis = raw_result.settings.up_axis_suggested or "+Y"
        raw_result.steps = [
            AssemblyStep(**s)
            for s in generate_assembly_sequence(
                raw_result.tree,
                CACHE_DIR,
                raw_result.file_hash,
                raw_result.glb_files,
                max_parts_per_step=raw_result.settings.max_parts_per_step,
                contact_tol_mm=raw_result.settings.tolerance_mm,
                settings=raw_result.settings,
                up_axis=reset_up_axis,
            )
        ]
        cache_file = CACHE_DIR / file_hash / "import_result.json"
        atomic_write_text(cache_file, raw_result.model_dump_json(indent=2))
        return raw_result


@app.post("/api/project/{file_hash}/reset-sequence", response_model=ImportResult)
def reset_sequence_only(file_hash: str):
    """Reset only the recorded sequence: clear recorded_sequence, keep project.json, settings, role_overrides, joints, learned_rules, part_metadata intact."""
    with _get_hash_lock(_validate_file_hash(file_hash)):
        raw_result = _load_raw_cached_result(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
        # Clear recorded sequence in both import_result.json and project.json while preserving all settings and metadata
        raw_result.recorded_sequence = None
        raw_result.sequence_match_report = None
        cache_file = CACHE_DIR / file_hash / "import_result.json"
        atomic_write_text(cache_file, raw_result.model_dump_json(indent=2))
        if proj_path.exists():
            try:
                pf = ProjectFile.model_validate_json(proj_path.read_text(encoding="utf-8"))
                pf.recorded_sequence = None
                pf.updated_at = datetime.now(timezone.utc).isoformat()
                atomic_write_text(proj_path, pf.model_dump_json(indent=2))
            except Exception:
                pass
        return _hydrate_project_result(raw_result, proj_path)


@app.get("/api/project/{file_hash}/base-suggestion")
def get_base_suggestion(file_hash: str):
    """Suggest the lowest, largest-volume top-level unit as the base plate."""
    result = _load_cached_result(file_hash)
    units = result.tree.children
    if not units:
        return {"unit_id": None}
    # Score by lowest min_y (ascending) and largest volume (descending)
    def _score(u: AssemblyNode):
        min_y = u.bbox.min[1] if u.bbox else 0.0
        return (round(min_y, 1), -u.volume_mm3)

    best = min(units, key=_score)
    return {
        "unit_id": best.id,
        "part_no": best.part_no or best.step_name,
        "step_name": best.step_name,
        "instance_path": best.instance_path,
        "volume_mm3": best.volume_mm3,
    }


@app.get("/api/project/{file_hash}/auto-baseline")
def get_auto_baseline_steps(file_hash: str, up_axis: Optional[UpAxisChoice] = None):
    """Return immutable baseline auto-solved steps rotated to current up-axis without erasing settings."""
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    current = _hydrate_project_result(raw_result, proj_path)
    target_up = up_axis or current.settings.up_axis
    rotated = apply_up_axis_to_result(raw_result, target_up)
    return {
        "up_axis": target_up,
        "steps": [s.model_dump() for s in recompute_step_boms(rotated.steps, rotated.tree)],
    }


@app.get("/api/project/{file_hash}/mounting-tree")
def get_mounting_tree(file_hash: str):
    result = _load_cached_result(file_hash)
    settings = result.settings
    suppressed = set(settings.suppressed_leaf_ids or [])
    units = [
        unit
        for unit in result.tree.children
        if not ({leaf.id for leaf in _collect_leaves(unit)}.issubset(suppressed))
    ]
    if not units:
        return MountingTree(root_unit_id="", nodes=[], warnings=["No active mounting units."])

    units, ctx = _get_cached_solver_context(
        units,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        settings.tolerance_mm,
        _effective_solver_up_axis(settings),
        build_axis=settings.build_axis,
    )
    mesh_cache, intersector_cache, boxes, centers, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, principal_axes = ctx
    anchor_idx = _select_base_anchor(
        geom,
        adj,
        set(range(len(units))),
        units=units,
        anchor_unit_id=settings.anchor_unit_id,
        anchor_instance_path=settings.anchor_instance_path,
        anchor_part_no=settings.anchor_part_no,
    )
    tiers, _ = _classify_all_units(
        geom,
        adj,
        encloses,
        enclosed_by,
        settings.tolerance_mm,
        anchor_idx,
        units=units,
        role_overrides=settings.role_overrides,
    )
    holders, _holds = _build_support_dag(
        geom,
        adj,
        tiers,
        anchor_idx,
        settings.tolerance_mm,
    )
    joints = _detect_joints_from_geometry(units, ctx, settings.joints)
    return build_mounting_tree(
        units,
        ctx,
        anchor_idx,
        holders,
        joints,
        settings,
    )


class AutoRecordRequest(BaseModel):
    mode: Literal["full", "remaining", "selection"] = "remaining"
    granularity: Literal["units", "leaves"] = "units"
    existing_steps: list[AssemblyStep] = []
    selected_step_numbers: list[int] = []
    strategy: Optional[SequenceStrategyChoice] = None
    category_profile: Optional[Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"]] = None
    fastener_order: Optional[Literal["after_host", "batch_end"]] = None
    settings: Optional[ProjectSettings] = None
    target_mode: Literal["new_variant", "replace_variant"] = "replace_variant"
    variant_name: Optional[str] = None
    variant_id: Optional[str] = None


@app.post("/api/project/{file_hash}/auto-record", response_model=JobStatus)
def start_auto_record_job(file_hash: str, req: AutoRecordRequest):
    """Run dynamic collision+contact Auto-Recorder as a cancellable background job."""
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    result = _hydrate_project_result(raw_result, proj_path)
    effective_settings = req.settings or result.settings
    if effective_settings.up_axis != result.settings.up_axis:
        rotated_for_req = apply_up_axis_to_result(raw_result, effective_settings.up_axis)
        result = rotated_for_req.model_copy(
            update={
                "project_file_path": str(proj_path),
                "settings": effective_settings,
                "recorded_sequence": result.recorded_sequence,
            }
        )
    persisted_steps = result.recorded_sequence.steps if result.recorded_sequence else []
    if req.mode == "full" and any(step.locked for step in [*persisted_steps, *req.existing_steps]):
        raise HTTPException(
            status_code=409,
            detail="Full Auto-Record would overwrite locked steps; unlock them first.",
        )
    job_id = f"rec_{str(uuid.uuid4())[:8]}"
    snap = _register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued auto-record"))

    def _run():
        def cb(pct: float, stage: str):
            _update_job(
                job_id,
                status="checking",
                progress=min(99.0, round(pct, 1)),
                stage=stage,
            )

        def score_cb(scores: list[dict], best_label: Optional[str]):
            with _jobs_lock:
                meta = _auto_record_meta.setdefault(job_id, {"support_warnings": [], "interlock_warnings": []})
                meta["strategy_scores"] = scores
                if best_label:
                    meta["best_evaluated_label"] = best_label

        try:
            out = generate_auto_recorded_sequence(
                result.tree,
                CACHE_DIR,
                result.file_hash,
                result.glb_files,
                existing_steps=req.existing_steps,
                mode=req.mode,
                granularity=req.granularity,
                max_parts_per_step=effective_settings.max_parts_per_step,
                contact_tol_mm=effective_settings.tolerance_mm,
                settings=effective_settings,
                up_axis=_effective_solver_up_axis(effective_settings),
                selected_step_numbers=req.selected_step_numbers,
                strategy=req.strategy,
                category_profile=req.category_profile,
                fastener_order=req.fastener_order,
                progress_cb=cb,
                cancel_check=lambda: _is_job_cancelled(job_id),
                score_cb=score_cb,
                stop_use_best_check=lambda: _is_job_stop_use_best(job_id),
            )
            steps_objs = recompute_step_boms([AssemblyStep(**s) for s in out["steps"]], result.tree)
            raw_steps_objs = recompute_step_boms(
                [AssemblyStep(**s) for s in out.get("raw_steps", out["steps"])],
                result.tree,
            )
            run_spec = RunSpec(
                request_id=job_id,
                requested_strategy=(req.strategy or effective_settings.sequence_strategy),
                resolved_strategy=out.get("selected_strategy"),
                algorithm_version="sequence-engine-v1",
                objective_metric_version="objective-v1",
                profile=(req.category_profile or effective_settings.category_profile),
                fastener_order=(req.fastener_order or effective_settings.fastener_order),
                granularity=req.granularity,
                mode=req.mode,
                effective_anchor_unit_id=effective_settings.anchor_unit_id,
                effective_anchor_instance_path=effective_settings.anchor_instance_path,
                line_axis=effective_settings.line_axis,
                exposure_band_margin=effective_settings.exposure_band_margin,
                input_state_hash=compute_step_state_hash(
                    result.tree,
                    req.existing_steps,
                    effective_settings,
                ),
            )
            provenance = SequenceProvenance(
                run_spec=run_spec,
                raw_sequence_fingerprint=out.get("raw_sequence_fingerprint", ""),
                final_sequence_fingerprint=out.get("final_sequence_fingerprint", ""),
                strategy_conformance=out.get("strategy_conformance", "legacy_unknown"),
                physical_status=(
                    "clean"
                    if out.get("unresolved_count", 1) == 0
                    else "unresolved"
                ),
                repair_diff=out.get("repair_diff", []),
                generation_state=(
                    "invalid"
                    if out.get("unresolved_count", 0) > 0
                    else (
                        "needs_review"
                        if out.get("diagnostics")
                        else "valid"
                    )
                ),
            )
            now_iso = datetime.now(timezone.utc).isoformat()
            with _get_hash_lock(_validate_file_hash(file_hash)):
                latest_raw = _load_raw_cached_result(file_hash)
                latest_proj = Path(latest_raw.project_file_path) if latest_raw.project_file_path else (CACHE_DIR / file_hash / "project.json")
                latest_res = _hydrate_project_result(latest_raw, latest_proj)
                variants = list(latest_res.build_variants)
                strat_used = out.get("selected_strategy") or req.strategy or effective_settings.sequence_strategy
                prof_used = req.category_profile or effective_settings.category_profile
                fast_used = req.fastener_order or effective_settings.fastener_order
                target_vid = req.variant_id or latest_res.active_variant_id
                if req.target_mode == "new_variant" or not variants:
                    new_vid = f"var_{uuid.uuid4().hex[:8]}"
                    new_vname = (req.variant_name or "").strip() or f"Auto ({strat_used})"
                    new_bv = BuildVariant(
                        variant_id=new_vid,
                        name=new_vname,
                        description=f"Auto-recorded using {strat_used}",
                        is_baseline=False,
                        steps=steps_objs,
                        raw_steps=raw_steps_objs,
                        provenance=provenance,
                        sequence_strategy=req.strategy or effective_settings.sequence_strategy,
                        category_profile=prof_used,
                        fastener_order=fast_used,
                        line_axis=effective_settings.line_axis,
                        exposure_band_margin=effective_settings.exposure_band_margin,
                        strategy_alternatives=list(out.get("strategy_scores", []) or []),
                        created_at=now_iso,
                        updated_at=now_iso,
                    )
                    variants.append(new_bv)
                    next_active_vid = new_vid
                else:
                    idx_v = next((i for i, v in enumerate(variants) if v.variant_id == target_vid and not v.is_baseline), None)
                    if idx_v is not None:
                        variants[idx_v] = variants[idx_v].model_copy(
                            update={
                                "steps": steps_objs,
                                "raw_steps": raw_steps_objs,
                                "provenance": provenance,
                                "sequence_strategy": req.strategy or effective_settings.sequence_strategy,
                                "category_profile": prof_used,
                                "fastener_order": fast_used,
                                "line_axis": effective_settings.line_axis,
                                "exposure_band_margin": effective_settings.exposure_band_margin,
                                "strategy_alternatives": list(out.get("strategy_scores", []) or []),
                                "updated_at": now_iso,
                            }
                        )
                        next_active_vid = target_vid
                    else:
                        new_vid = f"rec_{uuid.uuid4().hex[:6]}"
                        new_vname = (req.variant_name or "").strip() or f"Custom Build ({strat_used})"
                        variants.append(
                            BuildVariant(
                                variant_id=new_vid,
                                name=new_vname,
                                description=f"Auto-recorded using {strat_used}",
                                is_baseline=False,
                                steps=steps_objs,
                                raw_steps=raw_steps_objs,
                                provenance=provenance,
                                sequence_strategy=req.strategy or effective_settings.sequence_strategy,
                                category_profile=prof_used,
                                fastener_order=fast_used,
                                line_axis=effective_settings.line_axis,
                                exposure_band_margin=effective_settings.exposure_band_margin,
                                strategy_alternatives=list(out.get("strategy_scores", []) or []),
                                created_at=now_iso,
                                updated_at=now_iso,
                            )
                        )
                        next_active_vid = new_vid

                updated_res = latest_res.model_copy(
                    update={
                        "recorded_sequence": RecordedSequence(
                            steps=steps_objs,
                            raw_steps=raw_steps_objs,
                            provenance=provenance,
                            updated_at=now_iso,
                        ),
                        "build_variants": variants,
                        "active_variant_id": next_active_vid,
                        "mounting_tree": (
                            MountingTree.model_validate(out["mounting_tree"])
                            if out.get("mounting_tree")
                            else None
                        ),
                    }
                )
            with _jobs_lock:
                _auto_record_meta[job_id] = {
                    "support_warnings": out["support_warnings"],
                    "interlock_warnings": out["interlock_warnings"],
                    "diagnostics": out.get("diagnostics", []),
                    "raw_warnings_count": out.get("raw_warnings_count", 0),
                    "accepted_manual_count": out.get("accepted_manual_count", 0),
                    "unresolved_count": out.get("unresolved_count", 0),
                    "selected_strategy": out.get("selected_strategy"),
                    "best_evaluated_label": out.get("best_evaluated_label"),
                    "strategy_scores": out.get("strategy_scores", []),
                    "raw_steps": out.get("raw_steps", []),
                    "raw_sequence_fingerprint": out.get("raw_sequence_fingerprint", ""),
                    "final_sequence_fingerprint": out.get("final_sequence_fingerprint", ""),
                    "strategy_conformance": out.get("strategy_conformance", "legacy_unknown"),
                    "repair_diff": out.get("repair_diff", []),
                    "run_spec": run_spec.model_dump(),
                    "mounting_tree": out.get("mounting_tree"),
                    "rung_summary": out.get("rung_summary", []),
                    "joints": out.get("joints", []),
                    "joints_confirmed_count": out.get("joints_confirmed_count", 0),
                    "joints_total_count": out.get("joints_total_count", 0),
                    "forced_precedence": out.get("forced_precedence", []),
                    "deadlock_sccs": out.get("deadlock_sccs", []),
                }
            _update_job(
                job_id,
                result=updated_res,
                status="done",
                progress=100.0,
                stage=f"Auto-recorded {len(steps_objs)} steps",
            )
        except Exception as exc:
            is_cancel = _is_job_cancelled(job_id)
            _update_job(
                job_id,
                status="cancelled" if is_cancel else "error",
                error=str(exc),
                stage="Cancelled" if is_cancel else "Auto-record failed",
            )
        finally:
            _discard_cancelled(job_id)

    _executor.submit(_run)
    return snap


@app.get("/api/jobs/{job_id}/auto-record-meta")
def get_auto_record_meta(job_id: str):
    return _job_manager.get_auto_record_meta(job_id)


@app.post("/api/jobs/{job_id}/stop-use-best")
def stop_job_and_use_best(job_id: str):
    _job_manager.request_stop_use_best(job_id)
    return {"stopping": True, "use_best": True, "job_id": job_id}


class AutofillRequest(BaseModel):
    sequenced_unit_ids: list[str] = []


@app.post("/api/project/{file_hash}/autofill", response_model=list[StepPart])
def autofill_remaining_sequence(file_hash: str, req: AutofillRequest):
    """Return remaining unsequenced units in collision-checked order, marked suggested=True."""
    result = _load_cached_result(file_hash)
    already = set(req.sequenced_unit_ids)
    remaining: list[StepPart] = []
    for st in result.steps:
        for sp in st.parts:
            if sp.unit_id not in already:
                remaining.append(sp.model_copy(update={"suggested": True}))
    return remaining


def _sanitize_export_filename(raw_name: Optional[str]) -> Optional[str]:
    if not raw_name:
        return None
    name = Path(raw_name).name
    cleaned = re.sub(r"[^\w.\- ()]", "_", name).strip()
    return cleaned or None


def _resolve_export_dir(raw_dir: Optional[str]) -> Path:
    """Resolve export directory — only the fixed OUTPUT_DIR is allowed.
    Client-supplied paths are ignored to prevent export-root injection.
    """
    return OUTPUT_DIR


def _saved_export_state_hash(result: ImportResult) -> str:
    payload = {
        "settings": result.settings.model_dump(mode="json"),
        "steps": [step.model_dump(mode="json") for step in result.steps],
        "recorded_sequence": (
            result.recorded_sequence.model_dump(mode="json")
            if result.recorded_sequence
            else None
        ),
        "build_variants": [
            bv.model_dump(mode="json")
            for bv in (getattr(result, "build_variants", []) or [])
        ],
        "active_variant_id": getattr(result, "active_variant_id", None),
        "mounting_tree": (
            result.mounting_tree.model_dump(mode="json")
            if getattr(result, "mounting_tree", None)
            else None
        ),
    }
    return hashlib.sha256(
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
    ).hexdigest()


def _require_export_state_hash(file_hash: str, state_hash: Optional[str]) -> ImportResult:
    result = _load_cached_result(file_hash)
    saved_hash = _saved_export_state_hash(result)
    if state_hash is not None and state_hash != saved_hash:
        raise HTTPException(
            status_code=409,
            detail="Unsaved settings or sequence changed; save and retry export.",
        )
    return result


class PdfExportRequest(BaseModel):
    output_dir: Optional[str] = None
    filename: Optional[str] = None
    page_range: Optional[str] = None
    step_number: Optional[int] = None
    lock_camera: Optional[bool] = None
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None
    include_subassemblies: Optional[bool] = None
    included_subassembly_ids: Optional[list[str]] = None
    warnings_acknowledged: bool = False
    state_hash: Optional[str] = None


@app.get("/api/health")
def health():
    diag = get_runtime_capabilities()
    return {
        "status": "ok",
        "default_output_dir": str(OUTPUT_DIR),
        **diag,
    }


@app.get("/api/export/{file_hash}/sheet-plan")
def get_sheet_plan_preview(
    file_hash: str,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    variant_id: Optional[str] = None,
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[str] = None,
):
    result = _load_cached_result(file_hash)
    eff_res, eff_src = _apply_variant_for_export(result, variant_id=variant_id, sequence_source=sequence_source)
    ids_list = (
        [s for s in included_subassembly_ids.split(",") if s]
        if included_subassembly_ids is not None
        else None
    )
    return summarize_sheet_plan(
        eff_res,
        sequence_source=eff_src,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=ids_list,
    )


class LiveExportStateRequest(BaseModel):
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None
    step_number: Optional[int] = None
    subassembly_id: Optional[str] = None
    include_subassemblies: Optional[bool] = None
    included_subassembly_ids: Optional[list[str]] = None
    steps: Optional[list[AssemblyStep]] = None
    recorded_sequence: Optional[RecordedSequence] = None
    clear_recorded_sequence: bool = False
    settings: Optional[ProjectSettings] = None


def _build_live_export_result(file_hash: str, req: LiveExportStateRequest) -> ImportResult:
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    base = _hydrate_project_result(raw_result, proj_path)
    if req.settings is not None and req.settings.up_axis != base.settings.up_axis:
        base = apply_up_axis_to_result(raw_result, req.settings.up_axis).model_copy(
            update={
                "project_file_path": str(proj_path),
                "settings": req.settings,
                "recorded_sequence": base.recorded_sequence,
            }
        )
    updates: dict = {}
    if req.steps is not None:
        updates["steps"] = req.steps
    if req.clear_recorded_sequence:
        updates["recorded_sequence"] = None
    elif req.recorded_sequence is not None:
        updates["recorded_sequence"] = req.recorded_sequence
    if req.settings is not None:
        updates["settings"] = req.settings
    return base.model_copy(update=updates) if updates else base


@app.post("/api/export/{file_hash}/sheet-plan")
def post_sheet_plan_preview(file_hash: str, req: LiveExportStateRequest):
    live_result = _build_live_export_result(file_hash, req)
    return summarize_sheet_plan(
        live_result,
        sequence_source=req.sequence_source,
        include_subassemblies=req.include_subassemblies,
        included_subassembly_ids=req.included_subassembly_ids,
    )


@app.post("/api/export/{file_hash}/sheet-spec")
def get_live_sheet_spec(file_hash: str, req: LiveExportStateRequest):
    """Return single sheet spec (with true total sheet numbers) for live in-editor sheet preview."""
    live_result = _build_live_export_result(file_hash, req)
    eff_settings = live_result.settings
    specs = plan_sheets(
        live_result,
        sequence_source=req.sequence_source,
        include_subassemblies=True if req.subassembly_id else eff_settings.include_subassemblies,
        included_subassembly_ids=(
            eff_settings.included_subassembly_ids if not req.subassembly_id else None
        ),
    )
    matched = None
    if req.subassembly_id:
        matched = next(
            (s for s in specs if s.get("kind") == "subassembly" and s.get("subassembly_id") == req.subassembly_id),
            None,
        )
    elif req.step_number is not None:
        matched = next(
            (s for s in specs if s.get("kind") == "step" and s.get("step_number") == req.step_number),
            None,
        )
    if matched is None and specs:
        matched = specs[0]
    return {
        "spec": matched,
        "total_sheets": len(specs),
    }


@app.post("/api/export/{file_hash}/pdf-job", response_model=JobStatus)
def start_pdf_export_job(file_hash: str, req: PdfExportRequest, request: Request):
    raw_res = _require_export_state_hash(file_hash, req.state_hash)
    result, eff_seq_src = _apply_variant_for_export(raw_res, variant_id=req.variant_id, sequence_source=req.sequence_source)
    if req.page_range:
        total_planned = len(
            plan_sheets(
                result,
                sequence_source=eff_seq_src,
                include_subassemblies=req.include_subassemblies,
                included_subassembly_ids=req.included_subassembly_ids,
            )
        )
        try:
            parse_page_range(req.page_range, total_planned)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    base_url = str(request.base_url).rstrip("/")
    out_dir = _resolve_export_dir(req.output_dir)
    safe_fname = _sanitize_export_filename(req.filename)
    use_lock = result.settings.lock_camera if req.lock_camera is None else req.lock_camera
    job_id = f"pdf_{str(uuid.uuid4())[:8]}"
    snap = _register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued PDF export"))

    def _run():
        def cb(pct: float, stage: str):
            _update_job(
                job_id,
                status="checking",
                progress=min(99.0, round(pct, 1)),
                stage=stage,
            )

        try:
            pdf_path, _ = export_pdf_and_pngs(
                result,
                base_url=base_url,
                cache_dir=CACHE_DIR,
                export_pngs=False,
                lock_camera=use_lock,
                output_dir=out_dir,
                filename=safe_fname,
                page_range=req.page_range,
                step_number=req.step_number,
                sequence_source=eff_seq_src,
                include_subassemblies=req.include_subassemblies,
                included_subassembly_ids=req.included_subassembly_ids,
                warnings_acknowledged=req.warnings_acknowledged,
                progress_cb=cb,
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
            # Track app-created path for /api/open-path security
            with _jobs_lock:
                _app_created_paths.add(pdf_path.resolve())
                _app_created_paths.add(pdf_path.parent.resolve())
            _update_job(
                job_id,
                status="done",
                progress=100.0,
                output_path=str(pdf_path),
                stage=f"Saved: {pdf_path}",
            )
        except Exception as exc:
            is_cancel = _is_job_cancelled(job_id)
            _update_job(
                job_id,
                status="cancelled" if is_cancel else "error",
                error=str(exc),
                stage="Cancelled" if is_cancel else "PDF export failed",
            )
        finally:
            _discard_cancelled(job_id)

    _executor.submit(_run)
    return snap


class Pdf3dExportRequest(BaseModel):
    output_dir: Optional[str] = None
    filename: Optional[str] = None
    quality: QualityTier = "medium"
    scope: str = "all_steps"
    selected_step_number: Optional[int] = None
    include_instruction_pages: bool = False
    include_exploded_views: bool = True
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None
    include_subassemblies: Optional[bool] = None
    included_subassembly_ids: Optional[list[str]] = None
    warnings_acknowledged: bool = False
    state_hash: Optional[str] = None


class OpenPathRequest(BaseModel):
    path: str
    # reveal_folder is ignored — we always open the containing folder for security
    reveal_folder: bool = True


@app.get("/api/export/{file_hash}/3d-estimate")
def get_3d_estimate(file_hash: str, quality: QualityTier = "medium"):
    result = _load_cached_result(file_hash)
    return estimate_3d_pdf_metrics(result, CACHE_DIR, quality=quality)


@app.post("/api/export/{file_hash}/pdf3d-job", response_model=JobStatus)
def start_pdf3d_export_job(file_hash: str, req: Pdf3dExportRequest, request: Request):
    raw_res = _require_export_state_hash(file_hash, req.state_hash)
    result, eff_seq_src = _apply_variant_for_export(raw_res, variant_id=req.variant_id, sequence_source=req.sequence_source)
    base_url = str(request.base_url).rstrip("/")
    out_dir = _resolve_export_dir(req.output_dir)
    safe_fname = _sanitize_export_filename(req.filename)
    job_id = f"pdf3d_{str(uuid.uuid4())[:8]}"
    snap = _register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued 3D PDF export"))

    def _run():
        def cb(pct: float, stage: str):
            _update_job(
                job_id,
                status="checking",
                progress=min(99.0, round(pct, 1)),
                stage=stage,
            )

        try:
            meta = export_3d_pdf(
                result,
                base_url=base_url,
                cache_dir=CACHE_DIR,
                output_dir=out_dir,
                quality=req.quality,
                scope=req.scope,  # type: ignore[arg-type]
                selected_step_number=req.selected_step_number,
                include_instruction_pages=req.include_instruction_pages,
                include_exploded_views=req.include_exploded_views,
                sequence_source=eff_seq_src,
                include_subassemblies=req.include_subassemblies,
                included_subassembly_ids=req.included_subassembly_ids,
                filename=safe_fname,
                warnings_acknowledged=req.warnings_acknowledged,
                progress_cb=cb,
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
            # Track app-created path for /api/open-path security
            pdf_path = Path(meta["pdf_path"])
            with _jobs_lock:
                _app_created_paths.add(pdf_path.resolve())
                _app_created_paths.add(pdf_path.parent.resolve())
            _update_job(
                job_id,
                status="done",
                progress=100.0,
                output_path=str(pdf_path),
                stage=f"Saved: {meta['pdf_path']} ({meta['size_mb']} MB, {meta['views_count']} views, {meta['elapsed_sec']}s)",
            )
        except Exception as exc:
            is_cancel = _is_job_cancelled(job_id)
            _update_job(
                job_id,
                status="cancelled" if is_cancel else "error",
                error=str(exc),
                stage="Cancelled" if is_cancel else "3D PDF export failed",
            )
        finally:
            _discard_cancelled(job_id)

    _executor.submit(_run)
    return snap


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    _job_manager.cancel_job(job_id)
    return {"cancelled": True, "job_id": job_id}


@app.post("/api/open-path")
def open_path(req: OpenPathRequest):
    """Open a folder containing app-created export files.
    Only folders that contain at least one file created by this app's export operations are allowed.
    Files are never opened directly — only their containing folder.
    """
    import subprocess, sys

    target = Path(req.path).resolve()
    # Always open the containing folder, never the file directly
    if target.is_file():
        target = target.parent

    # Check if target folder contains any app-created paths
    with _jobs_lock:
        allowed = any(
            p == target or p.is_relative_to(target)
            for p in _app_created_paths
        )
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail="Access denied: folder does not contain any app-created export files."
        )
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found")
    if sys.platform == "win32":
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])
    return {"opened": str(target)}


@app.get("/api/export/{file_hash}/interactive-html")
def export_interactive_3d(
    file_hash: str,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    variant_id: Optional[str] = None,
    output_dir: Optional[str] = None,
    warnings_acknowledged: bool = False,
    state_hash: Optional[str] = None,
):
    raw_res = _require_export_state_hash(file_hash, state_hash)
    result, eff_seq_src = _apply_variant_for_export(raw_res, variant_id=variant_id, sequence_source=sequence_source)
    target_dir = _resolve_export_dir(output_dir)
    html_path = export_interactive_html(result, CACHE_DIR, target_dir, sequence_source=eff_seq_src)
    # Track app-created path for /api/open-path security
    with _jobs_lock:
        _app_created_paths.add(html_path.resolve())
        _app_created_paths.add(html_path.parent.resolve())
    return FileResponse(html_path, media_type="text/html", filename=html_path.name)


@app.get("/api/export/{file_hash}/pdf")
def export_pdf(
    file_hash: str,
    request: Request,
    lock_camera: bool | None = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    variant_id: Optional[str] = None,
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[str] = None,
    state_hash: Optional[str] = None,
):
    raw_res = _require_export_state_hash(file_hash, state_hash)
    result, eff_seq_src = _apply_variant_for_export(raw_res, variant_id=variant_id, sequence_source=sequence_source)
    base_url = str(request.base_url).rstrip("/")
    use_lock = result.settings.lock_camera if lock_camera is None else lock_camera
    ids_list = (
        [s for s in included_subassembly_ids.split(",") if s]
        if included_subassembly_ids is not None
        else None
    )
    pdf_path, _ = export_pdf_and_pngs(
        result,
        base_url=base_url,
        cache_dir=CACHE_DIR,
        export_pngs=False,
        lock_camera=use_lock,
        sequence_source=eff_seq_src,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=ids_list,
    )
    # Track app-created path for /api/open-path security
    with _jobs_lock:
        _app_created_paths.add(pdf_path.resolve())
        _app_created_paths.add(pdf_path.parent.resolve())
    return FileResponse(pdf_path, media_type="application/pdf", filename=pdf_path.name)


@app.get("/api/export/{file_hash}/pngs")
def export_pngs(
    file_hash: str,
    request: Request,
    lock_camera: Optional[bool] = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    variant_id: Optional[str] = None,
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[str] = None,
    state_hash: Optional[str] = None,
):
    raw_res = _require_export_state_hash(file_hash, state_hash)
    result, eff_seq_src = _apply_variant_for_export(raw_res, variant_id=variant_id, sequence_source=sequence_source)
    base_url = str(request.base_url).rstrip("/")
    use_lock = result.settings.lock_camera if lock_camera is None else lock_camera
    ids_list = (
        [s for s in included_subassembly_ids.split(",") if s]
        if included_subassembly_ids is not None
        else None
    )
    _, zip_path = export_pdf_and_pngs(
        result,
        base_url=base_url,
        cache_dir=CACHE_DIR,
        export_pngs=True,
        lock_camera=use_lock,
        sequence_source=eff_seq_src,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=ids_list,
    )
    assert zip_path is not None
    return FileResponse(zip_path, media_type="application/zip", filename=zip_path.name)


class BomImportPreviewRequest(BaseModel):
    csv_text: str = ""


def _parse_bom_preview_rows(result: ImportResult, rows: list[dict[str, str]]) -> dict:
    valid_roles = {"base", "upright", "deck", "inner", "panel", "door", "fastener"}
    role_aliases = {
        "structure": "upright",
        "frame": "upright",
        "internal": "inner",
        "cover": "panel",
        "lid": "panel",
        "hardware": "fastener",
    }
    known_parts: dict[str, list[str]] = {}
    for line in list(result.top_level_bom or []) + list(result.flat_bom or []):
        pn = (line.part_no or line.step_name or "").strip()
        if not pn:
            continue
        norm = normalize_part_no(pn).lower()
        known_parts.setdefault(norm, [])
        if pn not in known_parts[norm]:
            known_parts[norm].append(pn)

    matched: list[dict] = []
    unmatched: list[dict] = []
    proposed_roles: dict[str, str] = {}
    proposed_meta: dict[str, dict] = {}
    for row in rows:
        norm_row = {str(k or "").strip().lower().replace(" ", "_"): str(v or "").strip() for k, v in row.items()}
        raw_pn = (
            norm_row.get("part_no")
            or norm_row.get("part_number")
            or norm_row.get("pn")
            or norm_row.get("item")
            or ""
        )
        if not raw_pn:
            continue
        targets = known_parts.get(normalize_part_no(raw_pn).lower(), [])
        raw_role = (norm_row.get("role") or norm_row.get("category") or "").lower()
        mapped_role = role_aliases.get(raw_role, raw_role)
        role_val = mapped_role if mapped_role in valid_roles else None
        meta_patch = {
            "material": norm_row.get("material") or None,
            "finish": norm_row.get("finish") or None,
            "vendor": norm_row.get("vendor") or None,
            "make_or_buy": (norm_row.get("make_or_buy") or norm_row.get("source") or "").lower()
            if (norm_row.get("make_or_buy") or norm_row.get("source") or "").lower() in {"make", "buy"}
            else "",
        }
        has_meta = any(bool(v) for v in meta_patch.values())
        if not targets:
            unmatched.append({"part_no": raw_pn, "role": role_val, "reason": "No matching part in STEP BOM"})
            continue
        for target_pn in targets:
            if role_val:
                proposed_roles[target_pn] = role_val
            if has_meta:
                proposed_meta[target_pn] = {k: v for k, v in meta_patch.items() if v != "" and v is not None}
            matched.append({
                "csv_part_no": raw_pn,
                "matched_part_no": target_pn,
                "role": role_val,
                "meta": proposed_meta.get(target_pn, {}),
            })
    return {
        "matched": matched,
        "unmatched": unmatched,
        "proposed_role_overrides": proposed_roles,
        "proposed_part_metadata": proposed_meta,
    }


@app.post("/api/project/{file_hash}/bom-import-preview")
def preview_bom_import(file_hash: str, req: BomImportPreviewRequest):
    """Parse BOM CSV/TSV text and return preview matches without mutating settings until confirmed."""
    result = _load_cached_result(file_hash)
    text = (req.csv_text or "").strip()
    if not text:
        return {"matched": [], "unmatched": [], "proposed_role_overrides": {}, "proposed_part_metadata": {}}
    dialect = csv.excel_tab if ("\t" in text.splitlines()[0] and "," not in text.splitlines()[0]) else csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    return _parse_bom_preview_rows(result, [dict(r) for r in reader])


@app.post("/api/project/{file_hash}/bom-import-preview-file")
async def preview_bom_import_file(file_hash: str, file: UploadFile = File(...)):
    """Parse uploaded BOM CSV/TSV/XLSX file and return preview matches for confirmation."""
    result = _load_cached_result(file_hash)
    data = await file.read()
    fname = (file.filename or "").lower()
    rows: list[dict[str, str]] = []
    if fname.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.active
        it = ws.iter_rows(values_only=True)
        headers = [str(c or "").strip() for c in next(it, ())]
        for r in it:
            rows.append({headers[i]: str(r[i] if i < len(r) and r[i] is not None else "") for i in range(len(headers))})
    else:
        text = data.decode("utf-8-sig", errors="replace").strip()
        if text:
            dialect = csv.excel_tab if ("\t" in text.splitlines()[0] and "," not in text.splitlines()[0]) else csv.excel
            reader = csv.DictReader(io.StringIO(text), dialect=dialect)
            rows = [dict(r) for r in reader]
    return _parse_bom_preview_rows(result, rows)


@app.get("/api/ml/decisions/status")
def get_decision_logger_status():
    return {
        "opt_in": is_decision_logging_enabled(CACHE_DIR),
        "summary": dataset_readiness_summary(read_decision_logs(CACHE_DIR)),
    }


class DecisionOptInRequest(BaseModel):
    enabled: bool


@app.post("/api/ml/decisions/opt-in")
def set_decision_logger_opt_in(req: DecisionOptInRequest):
    return set_decision_logging_enabled(CACHE_DIR, req.enabled)


@app.delete("/api/ml/decisions")
def delete_decision_logs():
    return clear_decision_logs(CACHE_DIR)


class LogDecisionRequest(BaseModel):
    product_family: str = "generic"


@app.post("/api/project/{file_hash}/log-decision")
def log_project_approved_decision(file_hash: str, req: LogDecisionRequest):
    result = _load_cached_result(file_hash)
    if not is_decision_logging_enabled(CACHE_DIR):
        return {"logged": False, "reason": "opt_in_disabled"}
    rec = result.recorded_sequence
    if rec is None or not rec.steps:
        return {"logged": False, "reason": "no_recorded_sequence"}
    raw_steps = rec.raw_steps or rec.steps
    raw_order = [sp.unit_id for st in raw_steps for sp in st.parts]
    final_order = [sp.unit_id for st in rec.steps for sp in st.parts]
    run_spec_dump = rec.provenance.run_spec.model_dump(mode="json") if (rec.provenance and rec.provenance.run_spec) else {}
    diff_summary = compute_manual_correction_diff(raw_steps, rec.steps)
    logged = log_approved_decision(
        CACHE_DIR,
        project_hash=file_hash,
        product_family=req.product_family,
        raw_unit_order=raw_order,
        final_unit_order=final_order,
        run_spec=run_spec_dump,
        correction_diff=diff_summary,
    )
    return {"logged": logged is not None, "record": logged}


@app.get("/api/export/{file_hash}/bom.csv")
def export_bom_csv(file_hash: str, state_hash: Optional[str] = None):
    result = _require_export_state_hash(file_hash, state_hash)
    fname = _sanitize_export_filename(f"{result.assembly_name}_BOM.csv") or "assembly_BOM.csv"
    return Response(
        content=export_bom_csv_bytes(result),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/api/export/{file_hash}/bom.xlsx")
def export_bom_xlsx(file_hash: str, state_hash: Optional[str] = None):
    result = _require_export_state_hash(file_hash, state_hash)
    fname = _sanitize_export_filename(f"{result.assembly_name}_BOM.xlsx") or "assembly_BOM.xlsx"
    return Response(
        content=export_bom_xlsx_bytes(result),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/", response_class=HTMLResponse)
async def index():
    dist_index = FRONTEND_DIST / "index.html"
    if dist_index.exists():
        return dist_index.read_text(encoding="utf-8")
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")

if SHEET_RENDERER_DIR.exists():
    app.mount("/sheet-renderer", StaticFiles(directory=str(SHEET_RENDERER_DIR)), name="sheet-renderer")

if THREE_DIR.exists():
    app.mount("/three", StaticFiles(directory=str(THREE_DIR)), name="three")

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
