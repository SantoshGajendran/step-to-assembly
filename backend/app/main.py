"""FastAPI application for STEP import, model checks, BOM, and GLB cache."""

from __future__ import annotations

import json
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .model_checks import run_model_checks
from .models import (
    AssemblyNode,
    AssemblyStep,
    BomLine,
    ImportResult,
    JobStatus,
    ProjectFile,
    ProjectSettings,
    RecordedSequence,
    SequenceMatchReport,
    StepPart,
    SubassemblySpec,
)
from .pdf_exporter import (
    export_bom_csv_bytes,
    export_bom_xlsx_bytes,
    export_interactive_html,
    export_pdf_and_pngs,
)
from .pdf3d_exporter import export_3d_pdf
from .u3d_writer import QualityTier, estimate_3d_pdf_metrics
from .sequence_engine import generate_assembly_sequence
from .step_parser import (
    assign_instance_paths,
    build_flat_bom,
    build_top_level_bom,
    compute_file_hash,
    parse_step_file,
)
from .subassemblies import detect_subassemblies
from .tessellator import export_prototypes_to_glb

ROOT_DIR = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT_DIR / "cache"
SAMPLES_DIR = ROOT_DIR / "samples"
OUTPUT_DIR = ROOT_DIR / "output"
STATIC_DIR = Path(__file__).resolve().parent / "static"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
SHEET_RENDERER_DIR = ROOT_DIR / "sheet-renderer"
THREE_DIR = ROOT_DIR / "frontend" / "node_modules" / "three"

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

_executor = ThreadPoolExecutor(max_workers=2)
_jobs: dict[str, JobStatus] = {}
_cancelled_jobs: set[str] = set()


def _collect_leaf_ids(node: AssemblyNode) -> list[str]:
    if node.node_type == "part":
        return [node.id]
    out: list[str] = []
    for c in node.children:
        out.extend(_collect_leaf_ids(c))
    return out


def match_recorded_sequence(
    tree: AssemblyNode,
    rec: RecordedSequence,
) -> tuple[RecordedSequence, SequenceMatchReport]:
    """Match a saved RecordedSequence against a (re-)imported STEP tree by (part_no, instance_path)."""
    units_by_key: dict[tuple[str, str], AssemblyNode] = {}
    units_by_path: dict[str, AssemblyNode] = {}
    for u in tree.children:
        units_by_key[(u.part_no, u.instance_path)] = u
        if u.instance_path:
            units_by_path[u.instance_path] = u

    matched_paths: set[str] = set()
    missing_parts: list[str] = []
    matched_count = 0
    new_steps: list[AssemblyStep] = []

    for s in rec.steps:
        kept_parts: list[StepPart] = []
        for p in s.parts:
            node = units_by_key.get((p.part_no, p.instance_path)) or units_by_path.get(p.instance_path)
            if node is None:
                missing_parts.append(f"{p.part_no} ({p.instance_path or p.unit_id})")
                continue
            matched_paths.add(node.instance_path)
            matched_count += 1
            kept_parts.append(
                p.model_copy(
                    update={
                        "unit_id": node.id,
                        "leaf_ids": _collect_leaf_ids(node),
                        "instance_path": node.instance_path,
                    }
                )
            )
        if kept_parts:
            new_steps.append(s.model_copy(update={"parts": kept_parts}))

    new_parts = [
        f"{u.part_no} ({u.instance_path})"
        for u in tree.children
        if u.instance_path not in matched_paths
    ]
    base_uid = rec.base_unit_id
    if rec.base_instance_path and rec.base_instance_path in units_by_path:
        base_uid = units_by_path[rec.base_instance_path].id

    matched_rec = RecordedSequence(
        steps=_recompute_step_boms(new_steps),
        base_unit_id=base_uid,
        base_instance_path=rec.base_instance_path,
        updated_at=rec.updated_at,
    )
    report = SequenceMatchReport(
        matched_count=matched_count,
        missing_parts=missing_parts,
        new_parts=new_parts,
    )
    return matched_rec, report


def _project_json_path(step_path: Path, file_hash: str) -> Path:
    """Store <step>.project.json next to the STEP file (or in cache if uploaded)."""
    if step_path.parent.exists() and step_path.parent != (CACHE_DIR / "uploads"):
        return step_path.with_suffix(".project.json")
    return CACHE_DIR / file_hash / "project.json"


def _recompute_step_boms(steps: list[AssemblyStep]) -> list[AssemblyStep]:
    out: list[AssemblyStep] = []
    for idx, s in enumerate(steps, start=1):
        bom_counts: dict[tuple[str, str], dict] = {}
        for p in s.parts:
            key = (p.part_no, p.step_name)
            if key not in bom_counts:
                bom_counts[key] = {
                    "part_no": p.part_no,
                    "qty": 0,
                    "step_name": p.step_name,
                    "node_type": "subassembly" if p.node_type == "subassembly" else "part",
                    "volume_mm3": 0.0,
                }
            bom_counts[key]["qty"] += 1
        out.append(
            AssemblyStep(
                step_number=idx,
                title=s.title,
                notes=s.notes,
                bom=[BomLine(**v) for v in bom_counts.values()],
                parts=s.parts,
            )
        )
    return out


def process_step_sync(step_path: Path, progress_cb=None) -> ImportResult:
    """Run full M1-M3 pipeline synchronously and apply any <step>.project.json edits."""
    file_hash = compute_file_hash(step_path)
    proj_path = _project_json_path(step_path, file_hash)
    result_cache = CACHE_DIR / file_hash / "import_result.json"
    if result_cache.exists():
        if progress_cb:
            progress_cb(100.0, "Loaded from cache")
        cached = ImportResult.model_validate_json(result_cache.read_text(encoding="utf-8"))
        updated = False
        if not cached.subassemblies and cached.subassembly_count > 0:
            cached.subassemblies = [
                SubassemblySpec(**s) for s in detect_subassemblies(cached.tree)
            ]
            updated = True
        if not cached.steps and cached.tree.children:
            cached.steps = [
                AssemblyStep(**s)
                for s in generate_assembly_sequence(
                    cached.tree, CACHE_DIR, cached.file_hash, cached.glb_files
                )
            ]
            updated = True
        if not cached.tree.instance_path:
            assign_instance_paths(cached.tree)
            path_by_id = {u.id: u.instance_path for u in cached.tree.children}
            for st in cached.steps:
                for sp in st.parts:
                    if not sp.instance_path and sp.unit_id in path_by_id:
                        sp.instance_path = path_by_id[sp.unit_id]
            updated = True
        if proj_path.exists():
            pf = ProjectFile.model_validate_json(proj_path.read_text(encoding="utf-8"))
            cached.steps = _recompute_step_boms(pf.steps)
            cached.settings = pf.settings
            cached.project_file_path = str(proj_path)
            if pf.recorded_sequence is not None:
                matched_rec, match_report = match_recorded_sequence(cached.tree, pf.recorded_sequence)
                cached.recorded_sequence = matched_rec
                cached.sequence_match_report = match_report
            updated = True
        elif cached.project_file_path != str(proj_path) or cached.recorded_sequence is not None:
            cached.project_file_path = str(proj_path)
            cached.recorded_sequence = None
            cached.sequence_match_report = None
            updated = True
        if updated:
            result_cache.write_text(cached.model_dump_json(indent=2), encoding="utf-8")
        return cached

    parsed = parse_step_file(step_path, progress_cb=progress_cb)
    glb_files = export_prototypes_to_glb(
        parsed.prototypes, CACHE_DIR, parsed.file_hash, progress_cb=progress_cb
    )

    if progress_cb:
        progress_cb(90.0, "Running model checks & building BOM")
    checks = run_model_checks(parsed)
    top_bom = build_top_level_bom(parsed.tree)
    flat_bom = build_flat_bom(parsed.leaf_instances)

    sub_count = sum(
        1 for c in parsed.tree.children if c.node_type == "subassembly" and len(c.children) >= 2
    )
    # Count unique multi-part subassemblies
    seen_subs = {
        c.part_no or c.step_name
        for c in parsed.tree.children
        if c.node_type == "subassembly" and len(c.children) >= 2
    }

    subassemblies = [SubassemblySpec(**s) for s in detect_subassemblies(parsed.tree)]
    steps = [
        AssemblyStep(**s)
        for s in generate_assembly_sequence(
            parsed.tree, CACHE_DIR, parsed.file_hash, glb_files
        )
    ]

    result = ImportResult(
        file_hash=parsed.file_hash,
        filename=parsed.filename,
        assembly_name=parsed.assembly_name,
        units="mm",
        total_instances=len(parsed.leaf_instances),
        unique_parts=len(parsed.prototypes),
        subassembly_count=len(subassemblies),
        tree=parsed.tree,
        top_level_bom=top_bom,
        flat_bom=flat_bom,
        subassemblies=subassemblies,
        steps=steps,
        project_file_path=str(proj_path),
        checks=checks,
        glb_files=glb_files,
    )
    if proj_path.exists():
        pf = ProjectFile.model_validate_json(proj_path.read_text(encoding="utf-8"))
        result.steps = _recompute_step_boms(pf.steps)
        result.settings = pf.settings
    result_cache.parent.mkdir(parents=True, exist_ok=True)
    result_cache.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    if progress_cb:
        progress_cb(100.0, "Done")
    return result


def _run_job(job_id: str, step_path: Path) -> None:
    def update(pct: float, stage: str) -> None:
        job = _jobs[job_id]
        job.progress = round(pct, 1)
        job.stage = stage
        if pct < 40:
            job.status = "parsing"
        elif pct < 90:
            job.status = "tessellating"
        else:
            job.status = "checking"

    try:
        result = process_step_sync(step_path, progress_cb=update)
        _jobs[job_id].status = "done"
        _jobs[job_id].progress = 100.0
        _jobs[job_id].stage = "Complete"
        _jobs[job_id].result = result
    except Exception as exc:
        _jobs[job_id].status = "error"
        _jobs[job_id].error = str(exc)
        _jobs[job_id].stage = "Failed"


@app.post("/api/upload", response_model=JobStatus)
async def upload_step(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in {".step", ".stp"}:
        raise HTTPException(status_code=400, detail="Only .step or .stp files are supported.")
    dest = CACHE_DIR / "uploads" / Path(file.filename).name
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    job_id = str(uuid.uuid4())[:8]
    _jobs[job_id] = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued")
    _executor.submit(_run_job, job_id, dest)
    return _jobs[job_id]


@app.post("/api/import-sample", response_model=JobStatus)
async def import_sample(filename: str = "MD3400-1-V2.STEP"):
    sample_path = SAMPLES_DIR / Path(filename).name
    if not sample_path.exists():
        raise HTTPException(status_code=404, detail=f"Sample not found: {filename}")
    job_id = str(uuid.uuid4())[:8]
    _jobs[job_id] = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued")
    _executor.submit(_run_job, job_id, sample_path)
    return _jobs[job_id]


@app.get("/api/jobs/{job_id}", response_model=JobStatus)
async def get_job(job_id: str):
    if job_id not in _jobs:
        raise HTTPException(status_code=404, detail="Job not found")
    return _jobs[job_id]


@app.get("/api/cache/{file_hash}/meshes/{mesh_file}")
async def get_mesh(file_hash: str, mesh_file: str):
    path = CACHE_DIR / file_hash / "meshes" / Path(mesh_file).name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Mesh not found")
    return FileResponse(path, media_type="model/gltf-binary")


def _load_cached_result(file_hash: str) -> ImportResult:
    p = CACHE_DIR / Path(file_hash).name / "import_result.json"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Cached STEP result not found")
    return ImportResult.model_validate_json(p.read_text(encoding="utf-8"))


@app.put("/api/project/{file_hash}", response_model=ImportResult)
def save_project(file_hash: str, payload: ProjectFile):
    result = _load_cached_result(file_hash)
    result.steps = _recompute_step_boms(payload.steps)
    result.settings = payload.settings
    if payload.recorded_sequence is not None:
        result.recorded_sequence = RecordedSequence(
            steps=_recompute_step_boms(payload.recorded_sequence.steps),
            base_unit_id=payload.recorded_sequence.base_unit_id,
            base_instance_path=payload.recorded_sequence.base_instance_path,
            updated_at=payload.recorded_sequence.updated_at,
        )
    if payload.settings.assembly_name_override:
        result.assembly_name = payload.settings.assembly_name_override
    result.units = payload.settings.units

    proj_path = Path(result.project_file_path) if result.project_file_path else (CACHE_DIR / file_hash / "project.json")
    proj_path.parent.mkdir(parents=True, exist_ok=True)
    pf = ProjectFile(
        file_hash=file_hash,
        filename=result.filename,
        steps=result.steps,
        recorded_sequence=result.recorded_sequence,
        settings=result.settings,
    )
    proj_path.write_text(pf.model_dump_json(indent=2), encoding="utf-8")

    cache_file = CACHE_DIR / Path(file_hash).name / "import_result.json"
    cache_file.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


@app.post("/api/project/{file_hash}/reset", response_model=ImportResult)
def reset_project(file_hash: str):
    result = _load_cached_result(file_hash)
    if result.project_file_path:
        pp = Path(result.project_file_path)
        if pp.exists():
            pp.unlink()
    result.settings = ProjectSettings()
    result.recorded_sequence = None
    result.sequence_match_report = None
    result.steps = [
        AssemblyStep(**s)
        for s in generate_assembly_sequence(
            result.tree, CACHE_DIR, result.file_hash, result.glb_files,
            max_parts_per_step=result.settings.max_parts_per_step,
            contact_tol_mm=result.settings.tolerance_mm,
        )
    ]
    cache_file = CACHE_DIR / Path(file_hash).name / "import_result.json"
    cache_file.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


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


class PdfExportRequest(BaseModel):
    output_dir: Optional[str] = None
    filename: Optional[str] = None
    page_range: Optional[str] = None
    step_number: Optional[int] = None
    lock_camera: Optional[bool] = None
    sequence_source: Literal["automatic", "recorded"] = "automatic"


@app.get("/api/health")
def health():
    return {"status": "ok", "default_output_dir": str(OUTPUT_DIR)}


@app.post("/api/export/{file_hash}/pdf-job", response_model=JobStatus)
def start_pdf_export_job(file_hash: str, req: PdfExportRequest, request: Request):
    result = _load_cached_result(file_hash)
    base_url = str(request.base_url).rstrip("/")
    out_dir = Path(req.output_dir) if req.output_dir else OUTPUT_DIR
    use_lock = result.settings.lock_camera if req.lock_camera is None else req.lock_camera
    job_id = f"pdf_{str(uuid.uuid4())[:8]}"
    _jobs[job_id] = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued PDF export")

    def _run():
        def cb(pct: float, stage: str):
            _jobs[job_id].status = "checking" if pct < 100 else "done"
            _jobs[job_id].progress = round(pct, 1)
            _jobs[job_id].stage = stage

        try:
            pdf_path, _ = export_pdf_and_pngs(
                result,
                base_url=base_url,
                cache_dir=CACHE_DIR,
                export_pngs=False,
                lock_camera=use_lock,
                output_dir=out_dir,
                filename=req.filename,
                page_range=req.page_range,
                step_number=req.step_number,
                sequence_source=req.sequence_source,
                progress_cb=cb,
            )
            _jobs[job_id].status = "done"
            _jobs[job_id].progress = 100.0
            _jobs[job_id].stage = f"Saved: {pdf_path}"
        except Exception as exc:
            _jobs[job_id].status = "error"
            _jobs[job_id].error = str(exc)
            _jobs[job_id].stage = "PDF export failed"

    _executor.submit(_run)
    return _jobs[job_id]


class Pdf3dExportRequest(BaseModel):
    output_dir: Optional[str] = None
    filename: Optional[str] = None
    quality: QualityTier = "medium"
    scope: str = "all_steps"
    selected_step_number: Optional[int] = None
    include_instruction_pages: bool = False
    include_exploded_views: bool = True
    sequence_source: Literal["automatic", "recorded"] = "automatic"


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
    out_dir = Path(req.output_dir) if req.output_dir else OUTPUT_DIR
    job_id = f"pdf3d_{str(uuid.uuid4())[:8]}"
    _jobs[job_id] = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued 3D PDF export")

    def _run():
        def cb(pct: float, stage: str):
            _jobs[job_id].status = "checking" if pct < 100 else "done"
            _jobs[job_id].progress = round(pct, 1)
            _jobs[job_id].stage = stage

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
                filename=req.filename,
                progress_cb=cb,
                cancel_check=lambda: job_id in _cancelled_jobs,
            )
            _jobs[job_id].status = "done"
            _jobs[job_id].progress = 100.0
            _jobs[job_id].stage = (
                f"Saved: {meta['pdf_path']} ({meta['size_mb']} MB, {meta['views_count']} views, {meta['elapsed_sec']}s)"
            )
        except Exception as exc:
            _jobs[job_id].status = "error"
            _jobs[job_id].error = str(exc)
            _jobs[job_id].stage = "Cancelled" if job_id in _cancelled_jobs else "3D PDF export failed"
        finally:
            _cancelled_jobs.discard(job_id)

    _executor.submit(_run)
    return _jobs[job_id]


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    _cancelled_jobs.add(job_id)
    return {"cancelled": True, "job_id": job_id}


@app.post("/api/open-path")
def open_path(req: OpenPathRequest):
    import os, subprocess, sys
    target = Path(req.path)
    if req.reveal_folder and target.is_file():
        target = target.parent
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
def export_interactive_3d(file_hash: str):
    result = _load_cached_result(file_hash)
    html_path = export_interactive_html(result, CACHE_DIR, OUTPUT_DIR)
    return FileResponse(html_path, media_type="text/html", filename=html_path.name)


@app.get("/api/export/{file_hash}/pdf")
def export_pdf(file_hash: str, request: Request, lock_camera: bool | None = None):
    result = _load_cached_result(file_hash)
    base_url = str(request.base_url).rstrip("/")
    use_lock = result.settings.lock_camera if lock_camera is None else lock_camera
    pdf_path, _ = export_pdf_and_pngs(
        result, base_url=base_url, cache_dir=CACHE_DIR, export_pngs=False, lock_camera=use_lock
    )
    return FileResponse(pdf_path, media_type="application/pdf", filename=pdf_path.name)


@app.get("/api/export/{file_hash}/pngs")
def export_pngs(file_hash: str, request: Request, lock_camera: bool = False):
    result = _load_cached_result(file_hash)
    base_url = str(request.base_url).rstrip("/")
    _, zip_path = export_pdf_and_pngs(
        result, base_url=base_url, cache_dir=CACHE_DIR, export_pngs=True, lock_camera=lock_camera
    )
    assert zip_path is not None
    return FileResponse(zip_path, media_type="application/zip", filename=zip_path.name)


@app.get("/api/export/{file_hash}/bom.csv")
def export_bom_csv(file_hash: str):
    result = _load_cached_result(file_hash)
    return Response(
        content=export_bom_csv_bytes(result),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{result.assembly_name}_BOM.csv"'},
    )


@app.get("/api/export/{file_hash}/bom.xlsx")
def export_bom_xlsx(file_hash: str):
    result = _load_cached_result(file_hash)
    return Response(
        content=export_bom_xlsx_bytes(result),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{result.assembly_name}_BOM.xlsx"'},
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
