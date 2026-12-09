"""FastAPI application for STEP import, model checks, BOM, and GLB cache."""

from __future__ import annotations

import base64
from collections import OrderedDict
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
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .browser_utils import get_runtime_capabilities
from .model_checks import run_model_checks
from .models import (
    AssemblyNode,
    AssemblyStep,
    BomLine,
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
)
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
    SEQUENCER_VERSION,
    check_single_part_path,
    diagnose_and_fix_sequence,
    generate_assembly_sequence,
    generate_auto_recorded_sequence,
    validate_manual_sequence,
)
from .simulator import (
    compute_simulation_badge,
    compute_step_state_hash,
    load_simulation_report,
    simulate_sequence,
)
from .sequence_scorer import reset_weights, update_pairwise
import numpy as np

from .project_migration import (
    CURRENT_PROJECT_SCHEMA_VERSION,
    apply_up_axis_to_result,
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

CACHE_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
(CACHE_DIR / "uploads").mkdir(parents=True, exist_ok=True)

app = FastAPI(title="STEP-to-Assembly M1 API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_executor = ThreadPoolExecutor(max_workers=4)
_jobs_lock = threading.Lock()
_jobs: dict[str, JobStatus] = {}
_job_timestamps: dict[str, float] = {}
_cancelled_jobs: set[str] = set()
_auto_record_meta: dict[str, dict] = {}
_hash_locks_guard = threading.Lock()
_hash_locks: dict[str, threading.RLock] = {}


def _get_hash_lock(file_hash: str) -> threading.RLock:
    with _hash_locks_guard:
        lk = _hash_locks.get(file_hash)
        if lk is None:
            lk = threading.RLock()
            _hash_locks[file_hash] = lk
        return lk


def _prune_old_jobs_locked(now: float) -> None:
    terminal = {"done", "error", "cancelled"}
    expired = [
        jid
        for jid, j in _jobs.items()
        if j.status in terminal and (now - _job_timestamps.get(jid, now)) > 3600.0
    ]
    for jid in expired:
        _jobs.pop(jid, None)
        _job_timestamps.pop(jid, None)
        _auto_record_meta.pop(jid, None)
        _cancelled_jobs.discard(jid)


def _register_job(job: JobStatus) -> JobStatus:
    now = time.monotonic()
    with _jobs_lock:
        _prune_old_jobs_locked(now)
        _jobs[job.job_id] = job
        _job_timestamps[job.job_id] = now
        return job.model_copy(deep=True)


def _update_job(job_id: str, **updates) -> None:
    now = time.monotonic()
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            return
        for k, v in updates.items():
            setattr(job, k, v)
        _job_timestamps[job_id] = now


def _is_job_cancelled(job_id: str) -> bool:
    with _jobs_lock:
        return job_id in _cancelled_jobs


def _discard_cancelled(job_id: str) -> None:
    with _jobs_lock:
        _cancelled_jobs.discard(job_id)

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
        hydrated.recorded_sequence = migrated_pf.recorded_sequence
        hydrated.sequence_match_report = match_report
        return hydrated

    hydrated = apply_up_axis_to_result(out, out.settings.up_axis)
    hydrated.recorded_sequence = None
    hydrated.sequence_match_report = None
    return hydrated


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
                    cached.steps = [
                        AssemblyStep(**s)
                        for s in generate_assembly_sequence(
                            cached.tree,
                            CACHE_DIR,
                            cached.file_hash,
                            cached.glb_files,
                            settings=cached.settings,
                            up_axis="+Y",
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
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job.model_copy(deep=True)


@app.get("/api/cache/{file_hash}/thumb.png")
async def get_thumb(file_hash: str):
    _validate_file_hash(file_hash)
    path = CACHE_DIR / file_hash / "thumb.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(path, media_type="image/png")


class ThumbPayload(BaseModel):
    data_url: str


@app.get("/api/projects", response_model=list[ProjectSummary])
def list_recent_projects():
    """List valid cached projects cleanly for the Recent Projects dashboard."""
    summaries: list[ProjectSummary] = []
    if not CACHE_DIR.exists():
        return summaries
    for entry in CACHE_DIR.iterdir():
        if not entry.is_dir() or not _HASH_RE.match(entry.name):
            continue
        imp_file = entry / "import_result.json"
        if not imp_file.exists():
            continue
        try:
            raw = ImportResult.model_validate_json(imp_file.read_text(encoding="utf-8"))
        except Exception:
            continue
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
        summaries.append(
            ProjectSummary(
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
        )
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
    if len(b64) > 700_000:
        raise HTTPException(status_code=413, detail="Thumbnail exceeds 512 KB limit.")
    try:
        raw_bytes = base64.b64decode(b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid base64 thumbnail payload.")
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
    return {"saved": True, "thumb_url": f"/api/cache/{file_hash}/thumb.png"}


@app.delete("/api/projects/{file_hash}")
def delete_recent_project(file_hash: str):
    with _get_hash_lock(_validate_file_hash(file_hash)):
        cache_dir = CACHE_DIR / file_hash
        upload_dir = CACHE_DIR / "uploads" / file_hash
        removed = cache_dir.exists() or upload_dir.exists()
        if cache_dir.exists():
            shutil.rmtree(cache_dir, ignore_errors=True)
        if upload_dir.exists():
            shutil.rmtree(upload_dir, ignore_errors=True)
        return {"deleted": removed, "file_hash": file_hash}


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
                "undo_stack": payload.undo_stack[-25:],
                "redo_stack": payload.redo_stack[-25:],
            }
        )
        draft_path = target_dir / "project.draft.json"
        atomic_write_text(draft_path, capped.model_dump_json())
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
        return {"deleted": True, "purged_backups": purge_backups}


class ReadinessRequest(BaseModel):
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    steps: Optional[list[AssemblyStep]] = None


def _compute_export_readiness(
    result: ImportResult,
    sequence_source: Literal["automatic", "recorded"],
    override_steps: Optional[list[AssemblyStep]] = None,
) -> ExportReadinessReport:
    suppressed_set = set(result.settings.suppressed_leaf_ids or [])
    all_raw_leaves = _collect_leaves(result.tree)
    all_leaves = [l for l in all_raw_leaves if l.id not in suppressed_set]
    suppressed_count = len(all_raw_leaves) - len(all_leaves)
    if override_steps is not None:
        raw_steps = override_steps
    elif sequence_source == "recorded" and result.recorded_sequence and result.recorded_sequence.steps:
        raw_steps = result.recorded_sequence.steps
    else:
        raw_steps = result.steps

    sequenced_leaf_ids: set[str] = set()
    leaf_occurrences: dict[str, int] = {}
    unresolved_unit_ids: set[str] = set()
    collision_warning_steps: list[dict] = []
    unchecked_steps: list[dict] = []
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
        blockers=blockers,
        can_export=can_export,
        ready=ready,
    )


@app.get("/api/export/{file_hash}/readiness", response_model=ExportReadinessReport)
def get_export_readiness(
    file_hash: str,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
):
    result = _load_cached_result(file_hash)
    return _compute_export_readiness(result, sequence_source)


@app.post("/api/export/{file_hash}/readiness", response_model=ExportReadinessReport)
def post_export_readiness(file_hash: str, req: ReadinessRequest):
    result = _load_cached_result(file_hash)
    return _compute_export_readiness(result, req.sequence_source, override_steps=req.steps)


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
    return ImportResult.model_validate_json(p.read_text(encoding="utf-8"))


def _load_cached_result(file_hash: str) -> ImportResult:
    raw = _load_raw_cached_result(file_hash)
    proj_path = Path(raw.project_file_path) if raw.project_file_path else (CACHE_DIR / file_hash / "project.json")
    return _hydrate_project_result(raw, proj_path)


class OrientRequest(BaseModel):
    prev_up_axis: UpAxisChoice = "+Y"
    next_up_axis: UpAxisChoice = "+Y"
    steps: list[AssemblyStep] = []
    recorded_sequence: Optional[RecordedSequence] = None
    settings: Optional[ProjectSettings] = None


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
        hydrated.recorded_sequence = RecordedSequence(
            steps=recompute_step_boms(rec_steps, hydrated.tree),
            base_unit_id=req.recorded_sequence.base_unit_id,
            base_instance_path=req.recorded_sequence.base_instance_path,
            updated_at=req.recorded_sequence.updated_at,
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
            )

        saved_settings = payload.settings
        if new_up != old_up and payload.settings.subassembly_cameras:
            saved_settings = payload.settings.model_copy(
                update={"subassembly_cameras": rotate_cameras_dict(payload.settings.subassembly_cameras, r_delta)}
            )

        pf = ProjectFile(
            schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
            file_hash=file_hash,
            filename=raw_result.filename,
            steps=saved_steps,
            recorded_sequence=saved_rec,
            settings=saved_settings,
            up_axis_at_save=new_up,
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        _rotate_draft_backup(CACHE_DIR / file_hash, remove_active=True)
        return _hydrate_project_result(raw_result, proj_path)


class ValidateSequenceRequest(BaseModel):
    steps: list[AssemblyStep]
    settings: Optional[ProjectSettings] = None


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


@app.post("/api/project/{file_hash}/validate-sequence")
def api_validate_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Validate manual steps against support DAG & cached BVH without reordering steps (C1)."""
    result = _load_cached_result(file_hash)
    eff_settings = req.settings or result.settings
    out = validate_manual_sequence(
        result.tree,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        up_axis=_effective_solver_up_axis(eff_settings),
    )
    out["steps"] = [s.model_dump() for s in recompute_step_boms([AssemblyStep(**st) for st in out["steps"]], result.tree)]
    return out


_SIMULATION_REPORT_CACHE_LIMIT = 128
_simulate_reports: OrderedDict[str, SimulationReport] = OrderedDict()


def _cache_simulation_report(job_id: str, report: SimulationReport) -> None:
    with _jobs_lock:
        _simulate_reports[job_id] = report
        _simulate_reports.move_to_end(job_id)
        while len(_simulate_reports) > _SIMULATION_REPORT_CACHE_LIMIT:
            _simulate_reports.popitem(last=False)


class SimulateJobRequest(BaseModel):
    steps: list[AssemblyStep] = []
    settings: Optional[ProjectSettings] = None
    use_saved: bool = False
    sequence_source: Literal["automatic", "recorded"] = "automatic"


@app.post("/api/project/{file_hash}/simulate", response_model=SimulationReport)
def api_simulate_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Run independent full-resolution kinematic simulation & validator disagreement audit."""
    result = _load_cached_result(file_hash)
    eff_settings = req.settings or result.settings
    val_out = validate_manual_sequence(
        result.tree,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        up_axis=_effective_solver_up_axis(eff_settings),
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
    )


@app.post("/api/project/{file_hash}/simulate-job", response_model=JobStatus)
def start_simulate_job(file_hash: str, req: SimulateJobRequest):
    """Run independent full-resolution kinematic simulation as a cancellable background job."""
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    saved_res = _hydrate_project_result(raw_result, proj_path)

    if req.use_saved:
        eff_settings = saved_res.settings
        eff_steps = (
            saved_res.recorded_sequence.steps
            if (req.sequence_source == "recorded" and saved_res.recorded_sequence and saved_res.recorded_sequence.steps)
            else saved_res.steps
        )
        state_src: Literal["live_request", "saved_project"] = "saved_project"
    else:
        eff_settings = req.settings or saved_res.settings
        eff_steps = req.steps
        state_src = "live_request"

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
                up_axis=_effective_solver_up_axis(eff_settings),
            )
            rep = simulate_sequence(
                saved_res.tree,
                CACHE_DIR,
                saved_res.file_hash,
                saved_res.glb_files,
                eff_steps,
                settings=eff_settings,
                state_source=state_src,
                validator_out=val_out,
                progress_cb=cb,
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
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
    with _jobs_lock:
        rep = _simulate_reports.get(job_id)
        if rep is not None:
            _simulate_reports.move_to_end(job_id)
    if rep is None:
        raise HTTPException(status_code=404, detail="Simulation report not found")
    return rep


@app.get("/api/project/{file_hash}/simulation-badge", response_model=SimulationBadge)
def get_simulation_badge(file_hash: str):
    """Compute Phase 5 export badge strictly from the saved project state on disk."""
    raw_result = _load_raw_cached_result(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    saved_res = _hydrate_project_result(raw_result, proj_path)
    saved_rep = load_simulation_report(CACHE_DIR, file_hash)
    return compute_simulation_badge(saved_res.tree, saved_res.steps, saved_res.settings, saved_rep)


@app.get("/api/project/{file_hash}/simulation-report", response_model=SimulationReport)
def get_saved_simulation_report(file_hash: str):
    """Return the last persisted saved-project simulation report."""
    rep = load_simulation_report(CACHE_DIR, file_hash)
    if rep is None:
        raise HTTPException(status_code=404, detail="No saved simulation report found")
    return rep


@app.post("/api/project/{file_hash}/approve-sequence")
def api_approve_sequence(file_hash: str, req: ValidateSequenceRequest):
    result = _load_cached_result(file_hash)
    report = load_simulation_report(CACHE_DIR, result.file_hash)
    badge = compute_simulation_badge(result.tree, req.steps, req.settings or result.settings, report)
    if badge.status != "passed":
        return {"approved": False, "updates_count": 0, "reason": badge.status}
    rejected_features = {
        "travel": float(report.red_count + report.amber_count),
        "reorient": float(getattr(report, "total_reorientations", 0)),
        "unheld": float(getattr(report, "max_parts_held_estimate", 0)),
        "exposure": float(report.amber_count),
        "tool_clearance_margin": float(report.red_count),
    }
    chosen_features = {
        "travel": 0.0,
        "reorient": float(getattr(report, "total_reorientations", 0)) * 0.5,
        "unheld": 0.0,
        "exposure": 0.0,
        "tool_clearance_margin": 0.0,
    }
    data = update_pairwise(CACHE_DIR, rejected_features, chosen_features, req.settings.category_profile if req.settings else result.settings.category_profile)
    return {"approved": True, "updates_count": data["updates_count"]}


@app.post("/api/settings/reset-scorer-weights")
def api_reset_scorer_weights():
    return reset_weights(CACHE_DIR)


@app.post("/api/project/{file_hash}/auto-fix")
def api_auto_fix_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Dynamically diagnose & auto-fix collision/support warnings across unlocked steps."""
    result = _load_cached_result(file_hash)
    eff_settings = req.settings or result.settings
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
        simulation_report=saved_report,
    )
    out["steps"] = [s.model_dump() for s in recompute_step_boms([AssemblyStep(**st) for st in out["steps"]], result.tree)]
    return out


@app.post("/api/project/{file_hash}/check-path")
def api_check_single_path(file_hash: str, req: CheckPathRequest):
    """Real-time clearance check for a single unit vector used by the 3D Explode Arrow Gizmo (C2)."""
    result = _load_cached_result(file_hash)
    eff_settings = req.settings or result.settings
    return check_single_part_path(
        result.tree,
        CACHE_DIR,
        result.file_hash,
        result.glb_files,
        req.unit_id,
        req.remove_dir,
        req.obstacle_unit_ids,
        settings=eff_settings,
        up_axis=None,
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
    carried_settings = source.settings.model_copy(
        update={
            "up_axis": source.settings.up_axis,
            "up_axis_suggested": target_raw.settings.up_axis_suggested,
            "item_numbers": carried_item_numbers,
        }
    )
    pf = ProjectFile(
        schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
        file_hash=file_hash,
        filename=target_raw.filename,
        steps=target_raw.steps,
        recorded_sequence=matched_rec,
        settings=carried_settings,
        up_axis_at_save=carried_settings.up_axis,
        updated_at=datetime.now(timezone.utc).isoformat(),
    )
    with _get_hash_lock(file_hash):
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        hydrated = _hydrate_project_result(target_raw, proj_path)
    return {
        "result": hydrated.model_dump(),
        "report": report.model_dump(),
        "affected_steps": affected_steps,
    }


@app.get("/api/export/{file_hash}/bundle")
def export_stepasm_bundle(file_hash: str, warnings_acknowledged: bool = False):
    """Export portable `.stepasm` (.zip) package containing manifest, STEP file, project.json, and thumbnail (E2)."""
    result = _load_cached_result(file_hash)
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
            update={"steps": _refresh_steps(current.recorded_sequence.steps)}
        )

    with _get_hash_lock(_validate_file_hash(file_hash)):
        pf = ProjectFile(
            schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
            file_hash=file_hash,
            filename=raw_result.filename,
            steps=updated_steps,
            recorded_sequence=updated_rec,
            settings=current.settings,
            up_axis_at_save=current.settings.up_axis,
        )
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        return _hydrate_project_result(raw_result, proj_path)


@app.post("/api/project/{file_hash}/reset", response_model=ImportResult)
def reset_project(file_hash: str):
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
                up_axis="+Y",
            )
        ]
        cache_file = CACHE_DIR / file_hash / "import_result.json"
        atomic_write_text(cache_file, raw_result.model_dump_json(indent=2))
        return raw_result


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


class AutoRecordRequest(BaseModel):
    mode: Literal["full", "remaining", "selection"] = "remaining"
    granularity: Literal["units", "leaves"] = "units"
    existing_steps: list[AssemblyStep] = []
    selected_step_numbers: list[int] = []
    strategy: Optional[Literal["auto", "outside_in", "bottom_up", "inside_out", "subassembly_first", "axial_stack", "exposure_peel", "line_sweep"]] = None
    category_profile: Optional[Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"]] = None
    fastener_order: Optional[Literal["after_host", "batch_end"]] = None
    settings: Optional[ProjectSettings] = None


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
            )
            steps_objs = recompute_step_boms([AssemblyStep(**s) for s in out["steps"]], result.tree)
            updated_res = result.model_copy(
                update={
                    "recorded_sequence": RecordedSequence(steps=steps_objs),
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
                    "strategy_scores": out.get("strategy_scores", []),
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
    with _jobs_lock:
        return dict(_auto_record_meta.get(job_id, {"support_warnings": [], "interlock_warnings": []}))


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
    if not raw_dir:
        return OUTPUT_DIR
    p = Path(raw_dir).resolve()
    with _jobs_lock:
        _approved_export_roots.add(p)
    return p


class PdfExportRequest(BaseModel):
    output_dir: Optional[str] = None
    filename: Optional[str] = None
    page_range: Optional[str] = None
    step_number: Optional[int] = None
    lock_camera: Optional[bool] = None
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    include_subassemblies: Optional[bool] = None
    included_subassembly_ids: Optional[list[str]] = None
    warnings_acknowledged: bool = False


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
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[str] = None,
):
    result = _load_cached_result(file_hash)
    ids_list = (
        [s for s in included_subassembly_ids.split(",") if s]
        if included_subassembly_ids is not None
        else None
    )
    return summarize_sheet_plan(
        result,
        sequence_source=sequence_source,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=ids_list,
    )


class LiveExportStateRequest(BaseModel):
    sequence_source: Literal["automatic", "recorded"] = "automatic"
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
    result = _load_cached_result(file_hash)
    if req.page_range:
        total_planned = len(
            plan_sheets(
                result,
                sequence_source=req.sequence_source,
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
                sequence_source=req.sequence_source,
                include_subassemblies=req.include_subassemblies,
                included_subassembly_ids=req.included_subassembly_ids,
                warnings_acknowledged=req.warnings_acknowledged,
                progress_cb=cb,
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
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
    include_subassemblies: Optional[bool] = None
    included_subassembly_ids: Optional[list[str]] = None
    warnings_acknowledged: bool = False


class OpenPathRequest(BaseModel):
    path: str
    reveal_folder: bool = False


@app.get("/api/export/{file_hash}/3d-estimate")
def get_3d_estimate(file_hash: str, quality: QualityTier = "medium"):
    result = _load_cached_result(file_hash)
    return estimate_3d_pdf_metrics(result, CACHE_DIR, quality=quality)


@app.post("/api/export/{file_hash}/pdf3d-job", response_model=JobStatus)
def start_pdf3d_export_job(file_hash: str, req: Pdf3dExportRequest, request: Request):
    result = _load_cached_result(file_hash)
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
                sequence_source=req.sequence_source,
                include_subassemblies=req.include_subassemblies,
                included_subassembly_ids=req.included_subassembly_ids,
                filename=safe_fname,
                warnings_acknowledged=req.warnings_acknowledged,
                progress_cb=cb,
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
            _update_job(
                job_id,
                status="done",
                progress=100.0,
                output_path=str(meta["pdf_path"]),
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
    with _jobs_lock:
        _cancelled_jobs.add(job_id)
    return {"cancelled": True, "job_id": job_id}


@app.post("/api/open-path")
def open_path(req: OpenPathRequest):
    import subprocess, sys

    target = Path(req.path).resolve()
    if req.reveal_folder and target.is_file():
        target = target.parent
    with _jobs_lock:
        roots_snapshot = list(_approved_export_roots)
    allowed = any(target == root or target.is_relative_to(root) for root in roots_snapshot)
    if not allowed:
        raise HTTPException(status_code=403, detail="Access denied: path is outside approved export folders.")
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
    output_dir: Optional[str] = None,
    warnings_acknowledged: bool = False,
):
    result = _load_cached_result(file_hash)
    target_dir = _resolve_export_dir(output_dir)
    html_path = export_interactive_html(result, CACHE_DIR, target_dir, sequence_source=sequence_source)
    return FileResponse(html_path, media_type="text/html", filename=html_path.name)


@app.get("/api/export/{file_hash}/pdf")
def export_pdf(
    file_hash: str,
    request: Request,
    lock_camera: bool | None = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[str] = None,
):
    result = _load_cached_result(file_hash)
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
        sequence_source=sequence_source,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=ids_list,
    )
    return FileResponse(pdf_path, media_type="application/pdf", filename=pdf_path.name)


@app.get("/api/export/{file_hash}/pngs")
def export_pngs(
    file_hash: str,
    request: Request,
    lock_camera: Optional[bool] = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[str] = None,
):
    result = _load_cached_result(file_hash)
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
        sequence_source=sequence_source,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=ids_list,
    )
    assert zip_path is not None
    return FileResponse(zip_path, media_type="application/zip", filename=zip_path.name)


@app.get("/api/export/{file_hash}/bom.csv")
def export_bom_csv(file_hash: str):
    result = _load_cached_result(file_hash)
    fname = _sanitize_export_filename(f"{result.assembly_name}_BOM.csv") or "assembly_BOM.csv"
    return Response(
        content=export_bom_csv_bytes(result),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/api/export/{file_hash}/bom.xlsx")
def export_bom_xlsx(file_hash: str):
    result = _load_cached_result(file_hash)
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
