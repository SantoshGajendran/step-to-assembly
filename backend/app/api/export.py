"""Export readiness, sheet planning/spec, 2D/3D PDF, PNG, HTML, BOM, bundle, and path-open routes."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Callable, Literal, Optional
import uuid
import zipfile

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from ..core.config import CACHE_DIR, SAMPLES_DIR
from ..core.io_utils import atomic_write_bytes, sanitize_export_filename
from ..core.runtime import (
    _app_created_paths,
    _job_manager,
    main_attr,
    resolve_export_dir,
    submit_background_job,
)
from ..export.bom_exporter import export_bom_csv_bytes, export_bom_xlsx_bytes
from ..export.interactive_html import export_interactive_html
from ..export.pdf_renderer import export_pdf_and_pngs
from ..export.readiness import (
    apply_variant_for_export,
    build_live_export_result,
    compute_export_readiness,
    require_export_state_hash,
    saved_export_state_hash,
)
from ..export.sheet_planner import parse_page_range, plan_sheets, summarize_sheet_plan
from ..pdf3d_exporter import export_3d_pdf
from ..projects.store import load_cached_result
from ..schemas.export import ExportReadinessReport, JobStatus
from ..schemas.requests import (
    LiveExportStateRequest,
    OpenPathRequest,
    Pdf3dExportRequest,
    PdfExportRequest,
    ReadinessRequest,
)
from ..u3d_writer import QualityTier, estimate_3d_pdf_metrics

router = APIRouter()


def _track_app_export_path(path: Path) -> None:
    job_mgr = main_attr("_job_manager", _job_manager)
    created = main_attr("_app_created_paths", _app_created_paths)
    with job_mgr.jobs_lock:
        created.add(path.resolve())
        created.add(path.parent.resolve())


@router.get("/api/export/{file_hash}/readiness", response_model=ExportReadinessReport)
def get_export_readiness(
    file_hash: str,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    variant_id: Optional[str] = None,
):
    """Compute pre-export readiness diagnostics for a saved project/variant."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    return compute_export_readiness(result, sequence_source, variant_id=variant_id)


@router.post("/api/export/{file_hash}/readiness", response_model=ExportReadinessReport)
def post_export_readiness(file_hash: str, req: ReadinessRequest):
    """Compute pre-export readiness diagnostics over unsaved step edits."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    return compute_export_readiness(
        result, req.sequence_source, override_steps=req.steps, variant_id=req.variant_id
    )


@router.get("/api/export/{file_hash}/bundle")
def export_stepasm_bundle(file_hash: str, warnings_acknowledged: bool = False, state_hash: Optional[str] = None):
    """Export portable `.stepasm` (.zip) package containing manifest, STEP file, project.json, and thumbnail."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    samples_dir = main_attr("SAMPLES_DIR", SAMPLES_DIR)
    result = require_export_state_hash(file_hash, state_hash)
    hash_dir = cache_dir / file_hash
    upload_dir = cache_dir / "uploads" / file_hash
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
                    "state_hash": result.state_hash or saved_export_state_hash(result),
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
            samples_dir / Path(result.filename).name,
            proj_path.parent / Path(result.filename).name,
        ]
        step_src = next((p for p in step_candidates if p.exists() and p.is_file()), None)
        if step_src is not None:
            zf.write(step_src, arcname=f"model/{Path(result.filename).name}")

    safe_base = sanitize_export_filename(f"{result.assembly_name}.stepasm") or f"{file_hash}.stepasm"
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{safe_base}"'},
    )


@router.get("/api/export/{file_hash}/sheet-plan")
def get_sheet_plan_preview(
    file_hash: str,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    variant_id: Optional[str] = None,
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[str] = None,
):
    """Return lightweight sheet count summary for saved project state."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    eff_res, eff_src = apply_variant_for_export(result, variant_id=variant_id, sequence_source=sequence_source)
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


@router.post("/api/export/{file_hash}/sheet-plan")
def post_sheet_plan_preview(file_hash: str, req: LiveExportStateRequest):
    """Return lightweight sheet count summary over unsaved client state."""
    live_result = build_live_export_result(file_hash, req)
    return summarize_sheet_plan(
        live_result,
        sequence_source=req.sequence_source,
        include_subassemblies=req.include_subassemblies,
        included_subassembly_ids=req.included_subassembly_ids,
    )


@router.post("/api/export/{file_hash}/sheet-spec")
def get_live_sheet_spec(file_hash: str, req: LiveExportStateRequest):
    """Return single sheet spec (with true total sheet numbers) for live in-editor sheet preview."""
    live_result = build_live_export_result(file_hash, req)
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


@router.post("/api/export/{file_hash}/pdf-job", response_model=JobStatus)
def start_pdf_export_job(file_hash: str, req: PdfExportRequest, request: Request):
    """Render and save multi-sheet 2D assembly work-instruction PDF in background."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    raw_res = require_export_state_hash(file_hash, req.state_hash)
    result, eff_seq_src = apply_variant_for_export(raw_res, variant_id=req.variant_id, sequence_source=req.sequence_source)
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
    resolve_dir_fn = main_attr("_resolve_export_dir", resolve_export_dir)
    out_dir = resolve_dir_fn(req.output_dir)
    safe_fname = sanitize_export_filename(req.filename)
    use_lock = result.settings.lock_camera if req.lock_camera is None else req.lock_camera
    job_id = f"pdf_{str(uuid.uuid4())[:8]}"
    initial = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued PDF export")

    def _run(cancel_check: Callable[[], bool]) -> dict:
        def cb(pct: float, stage: str):
            job_mgr.update_job(
                job_id,
                status="checking",
                progress=min(99.0, round(pct, 1)),
                stage=stage,
            )

        pdf_path, _ = export_pdf_and_pngs(
            result,
            base_url=base_url,
            cache_dir=cache_dir,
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
            cancel_check=cancel_check,
        )
        _track_app_export_path(pdf_path)
        return {"output_path": str(pdf_path), "stage": f"Saved: {pdf_path}"}

    return submit_background_job(job_id, initial, _run, fail_stage="PDF export failed")


@router.get("/api/export/{file_hash}/3d-estimate")
def get_3d_estimate(file_hash: str, quality: QualityTier = "medium"):
    """Estimate file size and polygon budget for 3D U3D PDF export."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    return estimate_3d_pdf_metrics(result, cache_dir, quality=quality)


@router.post("/api/export/{file_hash}/pdf3d-job", response_model=JobStatus)
def start_pdf3d_export_job(file_hash: str, req: Pdf3dExportRequest, request: Request):
    """Export interactive U3D 3D PDF and companion HTML viewer in background."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    raw_res = require_export_state_hash(file_hash, req.state_hash)
    result, eff_seq_src = apply_variant_for_export(raw_res, variant_id=req.variant_id, sequence_source=req.sequence_source)
    base_url = str(request.base_url).rstrip("/")
    resolve_dir_fn = main_attr("_resolve_export_dir", resolve_export_dir)
    out_dir = resolve_dir_fn(req.output_dir)
    safe_fname = sanitize_export_filename(req.filename)
    job_id = f"pdf3d_{str(uuid.uuid4())[:8]}"
    initial = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued 3D PDF export")

    def _run(cancel_check: Callable[[], bool]) -> dict:
        def cb(pct: float, stage: str):
            job_mgr.update_job(
                job_id,
                status="checking",
                progress=min(99.0, round(pct, 1)),
                stage=stage,
            )

        meta = export_3d_pdf(
            result,
            base_url=base_url,
            cache_dir=cache_dir,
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
            cancel_check=cancel_check,
        )
        pdf_path = Path(meta["pdf_path"])
        _track_app_export_path(pdf_path)
        if meta.get("html_path"):
            _track_app_export_path(Path(meta["html_path"]))
        has_3d = bool(meta.get("has_3d_annotation", True))
        fallback_reason = meta.get("fallback_reason")
        if not has_3d:
            stage_msg = (
                f"Saved flat PDF fallback (3D annotation failed: {fallback_reason or 'unknown error'}): "
                f"{meta['pdf_path']} ({meta['size_mb']} MB, {meta['elapsed_sec']}s)"
            )
        else:
            stage_msg = (
                f"Saved: {meta['pdf_path']} ({meta['size_mb']} MB, "
                f"{meta['views_count']} views, {meta['elapsed_sec']}s)"
            )
        return {
            "output_path": str(pdf_path),
            "stage": stage_msg,
        }

    return submit_background_job(job_id, initial, _run, fail_stage="3D PDF export failed")


@router.post("/api/open-path")
def open_path(req: OpenPathRequest):
    """Open an app-created export file or its containing folder."""
    job_mgr = main_attr("_job_manager", _job_manager)
    created = main_attr("_app_created_paths", _app_created_paths)
    raw_target = Path(req.path).resolve()
    target = raw_target.parent if (req.reveal_folder and raw_target.is_file()) else raw_target

    with job_mgr.jobs_lock:
        allowed = any(target == p or (p.is_file() and target == p.parent) for p in created)
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail="Access denied: path is not an app-created export file or folder.",
        )
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found")
    if sys.platform == "win32":
        if req.reveal_folder and raw_target.is_file() and raw_target.exists():
            subprocess.Popen(["explorer", "/select,", str(raw_target)])
        else:
            os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        if req.reveal_folder and raw_target.is_file() and raw_target.exists():
            subprocess.Popen(["open", "-R", str(raw_target)])
        else:
            subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])
    return {"opened": str(target)}


@router.get("/api/export/{file_hash}/interactive-html")
def export_interactive_3d(
    file_hash: str,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    variant_id: Optional[str] = None,
    output_dir: Optional[str] = None,
    warnings_acknowledged: bool = False,
    state_hash: Optional[str] = None,
):
    """Generate and stream standalone Three.js interactive HTML assembly viewer."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_res = require_export_state_hash(file_hash, state_hash)
    result, eff_seq_src = apply_variant_for_export(raw_res, variant_id=variant_id, sequence_source=sequence_source)
    target_dir = main_attr("_resolve_export_dir", resolve_export_dir)(output_dir)
    html_path = export_interactive_html(result, cache_dir, target_dir, sequence_source=eff_seq_src)
    _track_app_export_path(html_path)
    return FileResponse(html_path, media_type="text/html", filename=html_path.name)


@router.get("/api/export/{file_hash}/pdf")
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
    """Synchronously generate and stream 2D assembly work-instruction PDF."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_res = require_export_state_hash(file_hash, state_hash)
    result, eff_seq_src = apply_variant_for_export(raw_res, variant_id=variant_id, sequence_source=sequence_source)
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
        cache_dir=cache_dir,
        export_pngs=False,
        lock_camera=use_lock,
        sequence_source=eff_seq_src,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=ids_list,
    )
    _track_app_export_path(pdf_path)
    return FileResponse(pdf_path, media_type="application/pdf", filename=pdf_path.name)


@router.get("/api/export/{file_hash}/pngs")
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
    """Render all work-instruction sheets as PNGs zipped into a cached export artifact."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_res = require_export_state_hash(file_hash, state_hash)
    result, eff_seq_src = apply_variant_for_export(raw_res, variant_id=variant_id, sequence_source=sequence_source)
    base_url = str(request.base_url).rstrip("/")
    use_lock = result.settings.lock_camera if lock_camera is None else lock_camera
    ids_list = (
        [s for s in included_subassembly_ids.split(",") if s]
        if included_subassembly_ids is not None
        else None
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
        _, tmp_zip = export_pdf_and_pngs(
            result,
            base_url=base_url,
            cache_dir=cache_dir,
            output_dir=Path(tmp_dir),
            export_pngs=True,
            lock_camera=use_lock,
            sequence_source=eff_seq_src,
            include_subassemblies=include_subassemblies,
            included_subassembly_ids=ids_list,
        )
        assert tmp_zip is not None
        exports_dir = cache_dir / file_hash / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        zip_path = exports_dir / tmp_zip.name
        atomic_write_bytes(zip_path, tmp_zip.read_bytes())
    _track_app_export_path(zip_path)
    return FileResponse(zip_path, media_type="application/zip", filename=zip_path.name)


@router.get("/api/export/{file_hash}/bom.csv")
def export_bom_csv(
    file_hash: str,
    state_hash: Optional[str] = None,
    sequence_source: Optional[Literal["automatic", "recorded"]] = None,
    variant_id: Optional[str] = None,
):
    """Export flattened/top-level BOM CSV stream."""
    raw_res = require_export_state_hash(file_hash, state_hash)
    eff_in = sequence_source or (
        "recorded" if (raw_res.recorded_sequence and raw_res.recorded_sequence.steps) else "automatic"
    )
    result, eff_seq_src = apply_variant_for_export(raw_res, variant_id=variant_id, sequence_source=eff_in)
    fname = sanitize_export_filename(f"{result.assembly_name}_BOM.csv") or "assembly_BOM.csv"
    return Response(
        content=export_bom_csv_bytes(result, sequence_source=eff_seq_src),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/api/export/{file_hash}/bom.xlsx")
def export_bom_xlsx(
    file_hash: str,
    state_hash: Optional[str] = None,
    sequence_source: Optional[Literal["automatic", "recorded"]] = None,
    variant_id: Optional[str] = None,
):
    """Export formatted Excel workbook containing top-level and flat BOM tabs."""
    raw_res = require_export_state_hash(file_hash, state_hash)
    eff_in = sequence_source or (
        "recorded" if (raw_res.recorded_sequence and raw_res.recorded_sequence.steps) else "automatic"
    )
    result, eff_seq_src = apply_variant_for_export(raw_res, variant_id=variant_id, sequence_source=eff_in)
    fname = sanitize_export_filename(f"{result.assembly_name}_BOM.xlsx") or "assembly_BOM.xlsx"
    return Response(
        content=export_bom_xlsx_bytes(result, sequence_source=eff_seq_src),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
