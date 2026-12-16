"""Project upload, sample/bundle import, recent projects, drafts, orientation, saving, and subassemblies."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import logging
from pathlib import Path
import shutil
import uuid
import zipfile

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ..cad.geometry_utils import collect_leaves
from ..core.config import CACHE_DIR, CURRENT_SOLVER_RULE_VERSION, MAX_UPLOAD_BYTES, SAMPLES_DIR
from ..core.io_utils import atomic_write_bytes, atomic_write_text, sanitize_upload_filename
from ..core.runtime import _executor, _job_manager, main_attr
from ..project_migration import (
    CURRENT_PROJECT_SCHEMA_VERSION,
    apply_up_axis_to_result,
    ensure_build_variants,
    recompute_step_boms,
    rotate_cameras_dict,
    rotate_steps_by_matrix,
    rotation_matrix_for_up_axis,
    suggest_up_axis,
)
from ..projects.store import (
    _HASH_RE,
    get_hash_lock,
    hydrate_project_result,
    load_cached_result,
    load_raw_cached_result,
    project_json_path,
    prune_cache_disk_usage_locked,
    resolve_proj_path,
    rotate_draft_backup,
    run_import_job,
    validate_file_hash,
    write_project_summary,
)
from ..schemas.cad import SubassemblySpec
from ..schemas.export import JobStatus
from ..schemas.project import (
    BuildVariant,
    ImportResult,
    ProjectDraft,
    ProjectFile,
    ProjectSettings,
    ProjectSummary,
)
from ..schemas.requests import (
    LogoPayload,
    OrientRequest,
    SubassemblyStructureRequest,
    ThumbPayload,
)
from ..schemas.sequencing import AssemblyStep, RecordedSequence
from ..sequence_engine import (
    _get_cached_solver_context,
    generate_assembly_sequence,
    learn_rules_from_correction,
)
from ..step_parser import build_top_level_bom
from ..subassemblies import (
    apply_custom_subassembly_overrides,
    detect_subassemblies,
    find_repeated_hardware_clusters,
)
from .sequencing import effective_solver_up_axis, manual_sequence_fingerprint

router = APIRouter()
_LOGGER = logging.getLogger(__name__)
_MAX_BUNDLE_UPLOAD_BYTES = 350 * 1024 * 1024
_MAX_BUNDLE_ENTRIES = 50
_ALLOWED_BUNDLE_EXTS = {".step", ".stp", ".json", ".png"}


@router.post("/api/upload", response_model=JobStatus)
def upload_step(file: UploadFile = File(...)):
    """Stream-validate and persist uploaded STEP file, then queue parse/tessellation job."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    executor = main_attr("_executor", _executor)
    run_job_fn = main_attr("_run_job", run_import_job)

    safe_name = sanitize_upload_filename(file.filename or "", default="assembly.step")
    ext = Path(safe_name).suffix.lower()
    if ext not in {".step", ".stp"}:
        raise HTTPException(status_code=400, detail="Only .step or .stp files are supported.")

    uploads_root = cache_dir / "uploads"
    uploads_root.mkdir(parents=True, exist_ok=True)
    tmp_path = uploads_root / f".tmp_{uuid.uuid4().hex}{ext}"
    max_upload_bytes = int(main_attr("MAX_UPLOAD_BYTES", MAX_UPLOAD_BYTES))
    hasher = hashlib.sha256()
    total_bytes = 0
    try:
        with tmp_path.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                total_bytes += len(chunk)
                if total_bytes > max_upload_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"STEP file exceeds max upload limit ({max(1, max_upload_bytes // (1024 * 1024))} MB).",
                    )
                hasher.update(chunk)
                out.write(chunk)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    file_hash = hasher.hexdigest()[:16]
    dest_dir = uploads_root / file_hash
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_name
    with get_hash_lock(file_hash):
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
    snap = job_mgr.register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued"))
    executor.submit(run_job_fn, job_id, dest)
    return snap


@router.post("/api/import-sample", response_model=JobStatus)
async def import_sample(filename: str = "MD3400-1-V2.STEP"):
    """Import a bundled sample STEP assembly in background."""
    samples_dir = main_attr("SAMPLES_DIR", SAMPLES_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    executor = main_attr("_executor", _executor)
    run_job_fn = main_attr("_run_job", run_import_job)

    sample_path = samples_dir / Path(filename).name
    if not sample_path.exists():
        raise HTTPException(status_code=404, detail=f"Sample not found: {filename}")
    job_id = str(uuid.uuid4())[:8]
    snap = job_mgr.register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued"))
    executor.submit(run_job_fn, job_id, sample_path)
    return snap


@router.post("/api/project/import-bundle", response_model=JobStatus)
def import_stepasm_bundle(file: UploadFile = File(...)):
    """Import `.stepasm` bundle with strict zip-slip, zip-bomb & extension validation before extracting."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    executor = main_attr("_executor", _executor)
    run_job_fn = main_attr("_run_job", run_import_job)

    raw_bytes = file.file.read(_MAX_BUNDLE_UPLOAD_BYTES + 1)
    if len(raw_bytes) > _MAX_BUNDLE_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Bundle exceeds max size limit (350 MB).")

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid .stepasm archive format.")

    step_entry: zipfile.ZipInfo | None = None
    step_data: bytes | None = None
    proj_file: ProjectFile | None = None
    thumb_bytes: bytes | None = None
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
            chunks: list[bytes] = []
            with zf.open(info, "r") as zmember:
                while chunk := zmember.read(1024 * 1024):
                    total_uncompressed += len(chunk)
                    if total_uncompressed > _MAX_BUNDLE_UPLOAD_BYTES:
                        raise HTTPException(status_code=413, detail="Bundle uncompressed size exceeds limit (350 MB).")
                    chunks.append(chunk)
            data = b"".join(chunks)
            if ext in {".step", ".stp"}:
                step_entry = info
                step_data = data
            elif member_path.name == "project.json":
                try:
                    proj_file = ProjectFile.model_validate_json(data.decode("utf-8"))
                except Exception:
                    raise HTTPException(status_code=400, detail="Invalid project.json inside bundle.")
            elif member_path.name == "thumb.png" and data.startswith(b"\x89PNG\r\n\x1a\n"):
                thumb_bytes = data

    if step_entry is None or step_data is None:
        raise HTTPException(status_code=400, detail="Bundle does not contain a .step / .stp CAD model.")

    safe_step_name = sanitize_upload_filename(Path(step_entry.filename).name)
    file_hash = hashlib.sha256(step_data).hexdigest()[:16]
    dest_dir = cache_dir / "uploads" / file_hash
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_step = dest_dir / safe_step_name
    with get_hash_lock(file_hash):
        if proj_file is not None:
            proj_target = project_json_path(dest_step, file_hash)
            proj_target.parent.mkdir(parents=True, exist_ok=True)
            pf = proj_file.model_copy(update={"file_hash": file_hash})
            atomic_write_text(proj_target, pf.model_dump_json(indent=2))
        if not dest_step.exists():
            atomic_write_bytes(dest_step, step_data)
        if thumb_bytes is not None:
            atomic_write_bytes(cache_dir / file_hash / "thumb.png", thumb_bytes)

    job_id = str(uuid.uuid4())[:8]
    snap = job_mgr.register_job(JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued bundle import"))
    executor.submit(run_job_fn, job_id, dest_step)
    return snap


@router.get("/api/cache/{file_hash}/thumb.png")
async def get_thumb(file_hash: str):
    """Serve cached preview PNG thumbnail for a project."""
    validate_file_hash(file_hash)
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    path = cache_dir / file_hash / "thumb.png"
    if not path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(path, media_type="image/png")


@router.get("/api/cache/{file_hash}/meshes/{mesh_file}")
async def get_mesh(file_hash: str, mesh_file: str):
    """Serve cached GLB prototype mesh."""
    validate_file_hash(file_hash)
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    path = cache_dir / file_hash / "meshes" / Path(mesh_file).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Mesh not found")
    return FileResponse(path, media_type="model/gltf-binary")


@router.get("/api/projects", response_model=list[ProjectSummary])
def list_recent_projects():
    """List valid cached projects in O(1) per project using project.summary.json sidecars."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    write_summary_fn = main_attr("_write_project_summary", write_project_summary)
    summaries: list[ProjectSummary] = []
    if not cache_dir.exists():
        return summaries
    for entry in cache_dir.iterdir():
        if not entry.is_dir() or not _HASH_RE.match(entry.name):
            continue
        summary_file = entry / "project.summary.json"
        summary: ProjectSummary | None = None
        if summary_file.exists():
            try:
                summary = ProjectSummary.model_validate_json(summary_file.read_text(encoding="utf-8"))
            except Exception as exc:
                _LOGGER.warning("Corrupt project.summary.json for %s: %s", entry.name, exc)
                summary = None
        if summary is None:
            summary = write_summary_fn(entry.name)
        if summary is not None:
            summaries.append(summary)
    summaries.sort(key=lambda s: s.updated_at, reverse=True)
    return summaries


@router.post("/api/projects/{file_hash}/open", response_model=ImportResult)
def open_recent_project(file_hash: str):
    """Open a cached project and hydrate its saved edits."""
    return main_attr("_load_cached_result", load_cached_result)(file_hash)


@router.post("/api/projects/{file_hash}/thumb")
def save_project_thumb(file_hash: str, payload: ThumbPayload):
    """Save a client-captured base64 PNG thumbnail (<= 512 KB) for a cached project."""
    validate_file_hash(file_hash)
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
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
    target_dir = cache_dir / file_hash
    if not target_dir.exists():
        raise HTTPException(status_code=404, detail="Cached project not found")
    with get_hash_lock(file_hash):
        atomic_write_bytes(target_dir / "thumb.png", raw_bytes)
        main_attr("_write_project_summary", write_project_summary)(file_hash)
    return {"saved": True, "thumb_url": f"/api/cache/{file_hash}/thumb.png"}


@router.delete("/api/projects/{file_hash}")
def delete_recent_project(file_hash: str, permanent: bool = False):
    """Move a cached project to `.trash` (recoverable) or delete permanently."""
    cache_root = main_attr("CACHE_DIR", CACHE_DIR)
    prune_fn = main_attr("_prune_cache_disk_usage_locked", prune_cache_disk_usage_locked)
    with get_hash_lock(validate_file_hash(file_hash)):
        cache_dir = cache_root / file_hash
        upload_dir = cache_root / "uploads" / file_hash
        removed = cache_dir.exists() or upload_dir.exists()
        if permanent:
            if cache_dir.exists():
                shutil.rmtree(cache_dir, ignore_errors=True)
            if upload_dir.exists():
                shutil.rmtree(upload_dir, ignore_errors=True)
            prune_fn()
            return {"deleted": removed, "trashed": False, "file_hash": file_hash}

        trash_dir = cache_root / ".trash" / file_hash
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
        prune_fn()
        return {"deleted": removed, "trashed": removed, "file_hash": file_hash}


@router.post("/api/projects/{file_hash}/restore")
def restore_recent_project(file_hash: str):
    """Restore a soft-deleted project from `.trash`."""
    cache_root = main_attr("CACHE_DIR", CACHE_DIR)
    with get_hash_lock(validate_file_hash(file_hash)):
        trash_dir = cache_root / ".trash" / file_hash
        if not trash_dir.exists():
            raise HTTPException(status_code=404, detail="Trashed project not found")
        cache_src = trash_dir / "cache"
        upload_src = trash_dir / "upload"
        cache_dst = cache_root / file_hash
        upload_dst = cache_root / "uploads" / file_hash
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


@router.get("/api/project/{file_hash}/draft")
def get_project_draft(file_hash: str):
    """Fetch autosaved draft and rolling backup alongside saved-file freshness comparison."""
    validate_file_hash(file_hash)
    cache_root = main_attr("CACHE_DIR", CACHE_DIR)
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    target_dir = cache_root / file_hash
    draft_path = target_dir / "project.draft.json"
    backup_path = target_dir / "project.draft.prev.json"
    saved_updated_at: str | None = None
    with get_hash_lock(file_hash):
        try:
            raw = raw_fn(file_hash)
            proj_path = resolve_proj_path(raw, file_hash)
            if proj_path.exists():
                saved_obj = json.loads(proj_path.read_text(encoding="utf-8"))
                saved_updated_at = saved_obj.get("updated_at") or datetime.fromtimestamp(
                    proj_path.stat().st_mtime, tz=timezone.utc
                ).isoformat()
        except Exception:
            pass
        draft: ProjectDraft | None = None
        if draft_path.exists():
            try:
                draft = ProjectDraft.model_validate_json(draft_path.read_text(encoding="utf-8"))
            except Exception:
                draft = None
        backup_draft: ProjectDraft | None = None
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


@router.put("/api/project/{file_hash}/draft")
def save_project_draft(file_hash: str, payload: ProjectDraft):
    """Persist rolling draft snapshot (with bounded undo/redo history) without mutating project.json."""
    cache_root = main_attr("CACHE_DIR", CACHE_DIR)
    with get_hash_lock(validate_file_hash(file_hash)):
        target_dir = cache_root / file_hash
        if not (target_dir / "import_result.json").exists():
            raise HTTPException(status_code=404, detail="Cached STEP result not found")
        rotate_draft_backup(target_dir, remove_active=False)
        capped = payload.model_copy(
            update={
                "file_hash": file_hash,
                "saved_at": payload.saved_at or datetime.now(timezone.utc).isoformat(),
                "undo_stack": payload.undo_stack[-30:],
                "redo_stack": payload.redo_stack[-30:],
            }
        )
        atomic_write_text(target_dir / "project.draft.json", capped.model_dump_json())
        main_attr("_write_project_summary", write_project_summary)(file_hash)
        return {"saved": True, "saved_at": capped.saved_at}


@router.delete("/api/project/{file_hash}/draft")
def delete_project_draft(file_hash: str, purge_backups: bool = False):
    """Clear active project draft (and optionally rolling backup)."""
    cache_root = main_attr("CACHE_DIR", CACHE_DIR)
    with get_hash_lock(validate_file_hash(file_hash)):
        target_dir = cache_root / file_hash
        if purge_backups:
            (target_dir / "project.draft.json").unlink(missing_ok=True)
            (target_dir / "project.draft.prev.json").unlink(missing_ok=True)
        else:
            rotate_draft_backup(target_dir, remove_active=True)
        main_attr("_write_project_summary", write_project_summary)(file_hash)
        return {"deleted": True, "purged_backups": purge_backups}


@router.post("/api/project/{file_hash}/orient", response_model=ImportResult)
def preview_orient_project(file_hash: str, req: OrientRequest):
    """Rotate workspace state cleanly in memory (`R_delta`) without modifying saved project.json on disk."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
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


@router.put("/api/project/{file_hash}", response_model=ImportResult)
def save_project(file_hash: str, payload: ProjectFile):
    """Persist steps, recorded sequence, variants, and settings atomically to project.json."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
    with get_hash_lock(validate_file_hash(file_hash)):
        raw_result = raw_fn(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
        current = hydrate_fn(raw_result, proj_path)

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
                raw_fp = manual_sequence_fingerprint(saved_rec.raw_steps)
                final_fp = manual_sequence_fingerprint(saved_rec.steps)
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
            and manual_sequence_fingerprint(saved_rec.raw_steps) != manual_sequence_fingerprint(saved_rec.steps)
            and hydrated_for_new.tree.children
        ):
            try:
                learn_units = list(hydrated_for_new.tree.children)
                if saved_rec.provenance and saved_rec.provenance.run_spec and saved_rec.provenance.run_spec.granularity == "leaves":
                    learn_units = collect_leaves(hydrated_for_new.tree)
                if learn_units:
                    _, learn_ctx = _get_cached_solver_context(
                        learn_units,
                        cache_dir,
                        file_hash,
                        hydrated_for_new.glb_files,
                        float(saved_settings.tolerance_mm),
                        effective_solver_up_axis(saved_settings),
                        build_axis=saved_settings.build_axis,
                    )
                    newly_learned = learn_rules_from_correction(
                        saved_rec.raw_steps,
                        saved_rec.steps,
                        learn_units,
                        learn_ctx,
                        settings=saved_settings,
                        cache_dir=cache_dir,
                    )
                    if newly_learned:
                        existing_rules = list(saved_settings.learned_rules or [])
                        seen_rule_keys = {r.model_dump_json() for r in existing_rules}
                        deduped_new = [r for r in newly_learned if r.model_dump_json() not in seen_rule_keys]
                        if deduped_new:
                            saved_settings = saved_settings.model_copy(
                                update={"learned_rules": [*existing_rules, *deduped_new]}
                            )
            except Exception as exc:
                _LOGGER.warning("Failed to learn correction rules during save for %s: %s", file_hash, exc)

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
        proj_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        rotate_draft_backup(cache_dir / file_hash, remove_active=True)
        main_attr("_write_project_summary", write_project_summary)(file_hash)
        return hydrate_fn(raw_result, proj_path)


@router.post("/api/project/{file_hash}/logo")
def sanitize_and_validate_logo(file_hash: str, payload: LogoPayload):
    """Validate uploaded company logo data URI (PNG/JPEG <= 256 KB)."""
    validate_file_hash(file_hash)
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


@router.get("/api/project/{file_hash}/hardware-clusters")
def get_hardware_clusters(file_hash: str):
    """Identify repeated hardware fastener clusters across the assembly."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    return {"clusters": find_repeated_hardware_clusters(result.tree)}


@router.post("/api/project/{file_hash}/subassembly-structure", response_model=ImportResult)
def update_subassembly_structure(file_hash: str, req: SubassemblyStructureRequest):
    """Apply custom/flattened sub-assembly grouping overrides while preserving strict 1:1 leaf ownership."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
    seq_gen_fn = main_attr("generate_assembly_sequence", generate_assembly_sequence)

    with get_hash_lock(validate_file_hash(file_hash)):
        raw_result = raw_fn(file_hash)
        proj_path = resolve_proj_path(raw_result, file_hash)
        hydrate_fn(raw_result, proj_path)
        new_tree = apply_custom_subassembly_overrides(
            raw_result.tree,
            req.custom_groups,
            req.flattened_subassembly_ids,
        )
        new_subs = [SubassemblySpec(**s) for s in detect_subassemblies(new_tree)]
        new_top_bom = build_top_level_bom(new_tree)
        raw_settings = raw_result.settings.model_copy(
            update={
                "custom_subassembly_groups": req.custom_groups,
                "flattened_subassembly_ids": req.flattened_subassembly_ids,
            }
        )
        raw_up = raw_settings.up_axis_suggested or "+Y"
        new_auto = [
            AssemblyStep(**s)
            for s in seq_gen_fn(
                new_tree,
                cache_dir,
                file_hash,
                raw_result.glb_files,
                settings=raw_settings,
                up_axis=raw_up,
            )
        ]
        updated_raw = raw_result.model_copy(
            update={
                "tree": new_tree,
                "subassemblies": new_subs,
                "subassembly_count": len(new_subs),
                "top_level_bom": new_top_bom,
                "steps": new_auto,
                "settings": raw_settings,
            }
        )
        atomic_write_text(cache_dir / file_hash / "import_result.json", updated_raw.model_dump_json(indent=2))
        if proj_path.exists():
            try:
                pf = ProjectFile.model_validate_json(proj_path.read_text(encoding="utf-8"))
                pf_settings = pf.settings.model_copy(
                    update={
                        "custom_subassembly_groups": req.custom_groups,
                        "flattened_subassembly_ids": req.flattened_subassembly_ids,
                    }
                )
                r_up = rotation_matrix_for_up_axis(pf_settings.up_axis)
                rotated_tree = apply_up_axis_to_result(updated_raw, pf_settings.up_axis).tree
                rotated_auto = recompute_step_boms(rotate_steps_by_matrix(new_auto, r_up), rotated_tree)
                pf_variants = [
                    bv.model_copy(update={"steps": rotated_auto, "updated_at": datetime.now(timezone.utc).isoformat()})
                    if bv.is_baseline
                    else bv
                    for bv in pf.build_variants
                ]
                pf_updated = pf.model_copy(
                    update={
                        "steps": rotated_auto,
                        "build_variants": pf_variants,
                        "settings": pf_settings,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                )
                atomic_write_text(proj_path, pf_updated.model_dump_json(indent=2))
            except Exception as exc:
                _LOGGER.warning("Failed to sync project.json during subassembly update for %s: %s", file_hash, exc)
        main_attr("_write_project_summary", write_project_summary)(file_hash)
        return hydrate_fn(updated_raw, proj_path)


@router.post("/api/project/{file_hash}/recompute-directions", response_model=ImportResult)
def recompute_directions(file_hash: str):
    """Recompute non-overridden explode vectors on the canonical up-axis-rotated tree."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
    seq_gen_fn = main_attr("generate_assembly_sequence", generate_assembly_sequence)

    with get_hash_lock(validate_file_hash(file_hash)):
        raw_result = raw_fn(file_hash)
        proj_path = resolve_proj_path(raw_result, file_hash)
        current = hydrate_fn(raw_result, proj_path)

        fresh_auto = [
            AssemblyStep(**s)
            for s in seq_gen_fn(
                current.tree,
                cache_dir,
                current.file_hash,
                current.glb_files,
                max_parts_per_step=current.settings.max_parts_per_step,
                contact_tol_mm=current.settings.tolerance_mm,
                settings=current.settings,
                up_axis=effective_solver_up_axis(current.settings),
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
                    "raw_steps": _refresh_steps(bv.raw_steps) if bv.raw_steps else bv.raw_steps,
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
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        main_attr("_write_project_summary", write_project_summary)(file_hash)
        return hydrate_fn(raw_result, proj_path)


@router.post("/api/project/{file_hash}/reset", response_model=ImportResult)
def reset_project(file_hash: str):
    """Reset full project: delete project.json, draft, reset settings to defaults, regenerate auto sequence."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
    seq_gen_fn = main_attr("generate_assembly_sequence", generate_assembly_sequence)

    with get_hash_lock(validate_file_hash(file_hash)):
        raw_result = raw_fn(file_hash)
        proj_path = resolve_proj_path(raw_result, file_hash)
        if proj_path.exists():
            proj_path.unlink()
        rotate_draft_backup(cache_dir / file_hash, remove_active=True)
        raw_result.settings = ProjectSettings(
            up_axis_suggested=suggest_up_axis(raw_result.tree),
            solver_rule_version=CURRENT_SOLVER_RULE_VERSION,
        )
        raw_result.assembly_name = raw_result.raw_assembly_name or raw_result.assembly_name
        raw_result.units = raw_result.settings.units
        raw_result.recorded_sequence = None
        raw_result.sequence_match_report = None
        raw_result.build_variants = []
        raw_result.active_variant_id = None
        reset_up_axis = raw_result.settings.up_axis_suggested or "+Y"
        raw_result.steps = [
            AssemblyStep(**s)
            for s in seq_gen_fn(
                raw_result.tree,
                cache_dir,
                raw_result.file_hash,
                raw_result.glb_files,
                max_parts_per_step=raw_result.settings.max_parts_per_step,
                contact_tol_mm=raw_result.settings.tolerance_mm,
                settings=raw_result.settings,
                up_axis=reset_up_axis,
            )
        ]
        atomic_write_text(cache_dir / file_hash / "import_result.json", raw_result.model_dump_json(indent=2))
        main_attr("_write_project_summary", write_project_summary)(file_hash)
        return hydrate_fn(raw_result, proj_path)


@router.post("/api/project/{file_hash}/reset-sequence", response_model=ImportResult)
def reset_sequence_only(file_hash: str):
    """Reset recorded sequence while preserving project settings, overrides, joints, and metadata."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)

    with get_hash_lock(validate_file_hash(file_hash)):
        raw_result = raw_fn(file_hash)
        proj_path = resolve_proj_path(raw_result, file_hash)
        raw_result.recorded_sequence = None
        raw_result.sequence_match_report = None
        atomic_write_text(cache_dir / file_hash / "import_result.json", raw_result.model_dump_json(indent=2))
        if proj_path.exists():
            try:
                pf = ProjectFile.model_validate_json(proj_path.read_text(encoding="utf-8"))
                pf.recorded_sequence = None
                baseline_variants = [v for v in pf.build_variants if v.is_baseline]
                if baseline_variants:
                    pf.build_variants = baseline_variants
                    pf.active_variant_id = baseline_variants[0].variant_id
                else:
                    pf.build_variants = []
                    pf.active_variant_id = None
                pf.updated_at = datetime.now(timezone.utc).isoformat()
                atomic_write_text(proj_path, pf.model_dump_json(indent=2))
            except Exception as exc:
                _LOGGER.warning("Failed to update project.json in reset_sequence_only for %s: %s", file_hash, exc)
        main_attr("_write_project_summary", write_project_summary)(file_hash)
        return hydrate_fn(raw_result, proj_path)
