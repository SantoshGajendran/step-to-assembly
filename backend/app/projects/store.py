"""Project disk cache, hydration, subprocess parse runner, summary sidecars, and cache pruning."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Callable, Optional
import uuid

from fastapi import HTTPException

from ..core.config import (
    CACHE_DIR,
    CURRENT_SOLVER_RULE_VERSION,
    DEFAULT_SAMPLES_DIR,
    ISOLATE_PROJECTS,
)
from ..core.io_utils import atomic_write_text, directory_size_bytes
from ..core.runtime import _job_manager, main_attr
from ..project_migration import (
    apply_up_axis_to_result,
    ensure_build_variants,
    migrate_project_file,
    suggest_up_axis,
)
from ..schemas.cad import SubassemblySpec, WorkerParseOutput
from ..schemas.project import (
    ImportResult,
    ProjectFile,
    ProjectSettings,
    ProjectSummary,
)
from ..schemas.sequencing import AssemblyStep, RecordedSequence
from ..sequence_engine import SEQUENCER_VERSION, generate_assembly_sequence
from ..simulator import compute_step_state_hash
from ..step_parser import PARSER_VERSION, assign_instance_paths, compute_file_hash
from ..subassemblies import detect_subassemblies

_LOGGER = logging.getLogger(__name__)
_HASH_RE = re.compile(r"^[0-9a-f]{12,64}$")
_MIN_PROTECTED_RECENT = 5


def validate_file_hash(file_hash: str) -> str:
    """Validate that a route parameter is a clean lowercase hex hash."""
    if not _HASH_RE.match(file_hash):
        raise HTTPException(status_code=400, detail="Invalid file_hash format.")
    return file_hash


def get_hash_lock(file_hash: str) -> threading.RLock:
    """Return the per-project reentrant lock managed by the global JobManager."""
    return main_attr("_job_manager", _job_manager).get_hash_lock(file_hash)


def resolve_proj_path(raw_result: ImportResult, file_hash: str) -> Path:
    """Resolve `project.json` path safely, falling back to CACHE_DIR if an external path vanished."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    if raw_result.project_file_path:
        candidate = Path(raw_result.project_file_path)
        if candidate.exists() or candidate.parent.exists():
            return candidate
    return cache_dir / file_hash / "project.json"


def project_json_path(step_path: Path, file_hash: str) -> Path:
    """Store <step>.project.json next to the STEP file (or in cache if uploaded/isolated)."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    uploads_root = (cache_dir / "uploads").resolve()
    try:
        resolved = step_path.resolve()
        is_upload = resolved.is_relative_to(uploads_root)
        is_protected_sample = main_attr("ISOLATE_PROJECTS", ISOLATE_PROJECTS) and resolved.is_relative_to(DEFAULT_SAMPLES_DIR)
    except Exception:
        is_upload = False
        is_protected_sample = False
    if step_path.parent.exists() and not is_upload and not is_protected_sample:
        return step_path.with_suffix(".project.json")
    return cache_dir / file_hash / "project.json"


def rotate_draft_backup(target_dir: Path, remove_active: bool = False) -> None:
    """Keep 1 rolling backup (project.draft.prev.json) before overwriting or clearing active draft."""
    draft_path = target_dir / "project.draft.json"
    backup_path = target_dir / "project.draft.prev.json"
    if not draft_path.exists():
        return
    try:
        raw_draft = draft_path.read_text(encoding="utf-8")
        atomic_write_text(backup_path, raw_draft)
    except Exception:
        pass
    if remove_active:
        try:
            draft_path.unlink(missing_ok=True)
        except Exception:
            pass


def _saved_state_hash_for_hydrated(hydrated: ImportResult) -> str:
    custom_fn = main_attr("_saved_export_state_hash", None)
    if callable(custom_fn):
        return custom_fn(hydrated)
    active_bv = next(
        (v for v in (hydrated.build_variants or []) if v.variant_id == hydrated.active_variant_id),
        None,
    )
    if active_bv is not None and active_bv.is_baseline:
        active_steps = active_bv.steps or hydrated.steps
        seq_source = "automatic"
    elif hydrated.recorded_sequence and hydrated.recorded_sequence.steps:
        active_steps = hydrated.recorded_sequence.steps
        seq_source = "recorded"
    else:
        active_steps = hydrated.steps
        seq_source = "automatic"
    return compute_step_state_hash(
        hydrated.tree,
        active_steps,
        hydrated.settings,
        variant_id=hydrated.active_variant_id,
        sequence_source=seq_source,
    )


def hydrate_project_result(raw_result: ImportResult, proj_path: Path) -> ImportResult:
    """Apply saved ProjectFile (if present) and load-time up-axis rotation without mutating raw cache."""
    out = raw_result.model_copy(update={"project_file_path": str(proj_path)})
    if not out.raw_assembly_name:
        out.raw_assembly_name = out.assembly_name
    if out.settings.up_axis_suggested is None:
        out.settings = out.settings.model_copy(update={"up_axis_suggested": suggest_up_axis(out.tree)})

    if proj_path.exists():
        pf = ProjectFile.model_validate_json(proj_path.read_text(encoding="utf-8"))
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
        hydrated.state_hash = _saved_state_hash_for_hydrated(hydrated)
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
    hydrated.state_hash = _saved_state_hash_for_hydrated(hydrated)
    return hydrated


_RAW_RESULT_MEMO: dict[tuple[str, str], tuple[int, int, ImportResult]] = {}


def load_raw_cached_result(file_hash: str) -> ImportResult:
    """Load the unhydrated cached ImportResult from disk under per-project lock."""
    validate_file_hash(file_hash)
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    with get_hash_lock(file_hash):
        p = cache_dir / file_hash / "import_result.json"
        if not p.exists():
            raise HTTPException(status_code=404, detail="Cached STEP result not found")
        job_mgr.touch_active_project(file_hash)
        st = p.stat()
        memo_key = (str(p), file_hash)
        cached = _RAW_RESULT_MEMO.get(memo_key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2].model_copy(deep=True)
        res = ImportResult.model_validate_json(p.read_text(encoding="utf-8"))
        if len(_RAW_RESULT_MEMO) >= 16:
            _RAW_RESULT_MEMO.clear()
        _RAW_RESULT_MEMO[memo_key] = (st.st_mtime_ns, st.st_size, res)
        return res.model_copy(deep=True)


def load_cached_result(file_hash: str) -> ImportResult:
    """Load and hydrate the cached project result under per-project lock."""
    validate_file_hash(file_hash)
    job_mgr = main_attr("_job_manager", _job_manager)
    with get_hash_lock(file_hash):
        raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
        raw = raw_fn(file_hash)
        proj_path = resolve_proj_path(raw, file_hash)
        job_mgr.touch_active_project(file_hash)
        hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
        return hydrate_fn(raw, proj_path)


def build_project_summary(entry: Path) -> Optional[ProjectSummary]:
    """Build lightweight home-screen summary metadata from a project cache directory."""
    imp_file = entry / "import_result.json"
    if not imp_file.exists():
        return None
    try:
        raw = ImportResult.model_validate_json(imp_file.read_text(encoding="utf-8"))
    except Exception:
        return None
    proj_path = resolve_proj_path(raw, entry.name)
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


def write_project_summary(file_hash: str) -> Optional[ProjectSummary]:
    """Persist `project.summary.json` sidecar atomically for fast home-screen listing."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    entry = cache_dir / file_hash
    with get_hash_lock(file_hash):
        summary = build_project_summary(entry)
        if summary is not None:
            try:
                atomic_write_text(entry / "project.summary.json", summary.model_dump_json(indent=2))
            except Exception as exc:
                _LOGGER.warning("Failed to write summary sidecar for %s: %s", file_hash, exc)
        return summary


def prune_cache_disk_usage_locked() -> None:
    """Evict .trash first, then oldest unprotected project caches, when cache budget is exceeded."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    max_mb = max(256, int(os.environ.get("STEP_CACHE_MAX_MB", "20480")))
    max_bytes = max_mb * 1024 * 1024

    trash_root = cache_dir / ".trash"
    dirs = [
        entry
        for entry in cache_dir.iterdir()
        if entry.is_dir() and entry.name != "uploads" and _HASH_RE.match(entry.name)
    ]
    total = sum(directory_size_bytes(entry) for entry in dirs)
    trash_size = directory_size_bytes(trash_root) if trash_root.exists() else 0
    if (total + trash_size) <= max_bytes:
        return

    if trash_root.exists() and (total + trash_size) > max_bytes:
        trash_dirs = sorted(
            [d for d in trash_root.iterdir() if d.is_dir()],
            key=lambda d: d.stat().st_mtime if d.exists() else 0,
        )
        for tdir in trash_dirs:
            if (total + trash_size) <= max_bytes:
                break
            tsize = directory_size_bytes(tdir)
            shutil.rmtree(tdir, ignore_errors=True)
            trash_size = max(0, trash_size - tsize)
    if total <= max_bytes:
        return

    protected: set[str] = set()
    protected.update(job_mgr.active_job_hashes())
    for entry in dirs:
        if (entry / "project.draft.json").exists():
            protected.add(entry.name)
    protected.update(job_mgr.get_active_project_hashes(3600.0))

    dirs_by_mtime = sorted(
        [d for d in dirs if d.name not in protected],
        key=lambda d: d.stat().st_mtime if d.exists() else 0,
        reverse=True,
    )
    for d in dirs_by_mtime[:_MIN_PROTECTED_RECENT]:
        protected.add(d.name)

    dirs_to_consider = [d for d in dirs if d.name not in protected]
    dirs_to_consider.sort(key=lambda entry: entry.stat().st_mtime if entry.exists() else 0)

    for entry in dirs_to_consider:
        if total <= max_bytes:
            break
        with get_hash_lock(entry.name):
            if not entry.exists() or (entry / "project.draft.json").exists():
                continue
            entry_size = directory_size_bytes(entry)
            shutil.rmtree(entry, ignore_errors=True)
            total = max(0, total - entry_size)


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


def run_parse_subprocess(
    step_path: Path,
    file_hash: str,
    stage_root: Path,
    progress_cb=None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> WorkerParseOutput:
    """Execute STEP parse + GLB tessellation inside an isolated killable child process."""
    backend_dir = Path(__file__).resolve().parents[2]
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


def promote_staged_dir(staged_dir: Path, target_dir: Path, backup_dir: Path) -> None:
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
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    seq_gen_fn = main_attr("generate_assembly_sequence", generate_assembly_sequence)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
    file_hash = compute_file_hash(step_path)
    proj_path = project_json_path(step_path, file_hash)
    result_cache = cache_dir / file_hash / "import_result.json"
    with get_hash_lock(file_hash):
        if result_cache.exists():
            cached = ImportResult.model_validate_json(result_cache.read_text(encoding="utf-8"))
            meshes_ok = all(
                (cache_dir / file_hash / "meshes" / f"{mid}.glb").exists() for mid in cached.glb_files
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
                seq_ver_file = cache_dir / file_hash / "sequencer_version.txt"
                seq_stale = (
                    not seq_ver_file.exists()
                    or seq_ver_file.read_text(encoding="utf-8").strip() != str(SEQUENCER_VERSION)
                )
                if (not cached.steps or seq_stale) and cached.tree.children:
                    regen_up_axis = cached.settings.up_axis_suggested or "+Y"
                    cached.steps = [
                        AssemblyStep(**s)
                        for s in seq_gen_fn(
                            cached.tree,
                            cache_dir,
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
                return hydrate_fn(cached, proj_path)

        stage_root = cache_dir / f".staging_{file_hash}_{uuid.uuid4().hex[:8]}"
        try:
            worker_out = run_parse_subprocess(
                step_path,
                file_hash,
                stage_root,
                progress_cb=progress_cb,
                cancel_check=cancel_check,
            )
            if cancel_check and cancel_check():
                raise RuntimeError("STEP import cancelled by user.")

            suggested_up = suggest_up_axis(worker_out.tree)
            default_settings = ProjectSettings(
                up_axis="+Y",
                up_axis_suggested=suggested_up,
                solver_rule_version=CURRENT_SOLVER_RULE_VERSION,
            )
            subassemblies = [SubassemblySpec(**s) for s in detect_subassemblies(worker_out.tree)]
            steps = [
                AssemblyStep(**s)
                for s in seq_gen_fn(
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
            target_hash_dir = cache_dir / file_hash
            target_hash_dir.mkdir(parents=True, exist_ok=True)
            promote_staged_dir(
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
            job_mgr.touch_active_project(file_hash)
            write_project_summary(file_hash)
            return hydrate_fn(raw_result, proj_path)
        finally:
            shutil.rmtree(stage_root, ignore_errors=True)


def run_import_job(job_id: str, step_path: Path) -> None:
    """Execute background STEP import and publish progress/completion to JobManager."""
    job_mgr = main_attr("_job_manager", _job_manager)
    proc_fn = main_attr("process_step_sync", process_step_sync)

    def update(pct: float, stage: str) -> None:
        st = "parsing" if pct < 40 else "tessellating" if pct < 90 else "checking"
        job_mgr.update_job(job_id, progress=round(pct, 1), stage=stage, status=st)

    try:
        result = proc_fn(
            step_path,
            progress_cb=update,
            cancel_check=lambda: job_mgr.is_job_cancelled(job_id),
        )
        job_mgr.update_job(job_id, status="done", progress=100.0, stage="Complete", result=result)
    except Exception as exc:
        is_cancel = job_mgr.is_job_cancelled(job_id)
        job_mgr.update_job(
            job_id,
            status="cancelled" if is_cancel else "error",
            error=str(exc),
            stage="Cancelled" if is_cancel else "Failed",
        )
    finally:
        job_mgr.discard_cancelled(job_id)
