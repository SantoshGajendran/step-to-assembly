"""FastAPI application for STEP import, model checks, BOM, and GLB cache."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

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
    build_step_pdf_filename,
    compute_step_content_hash,
    export_bom_csv_bytes,
    export_bom_xlsx_bytes,
    export_interactive_html,
    export_pdf_and_pngs,
    export_steps_advanced,
    render_step_preview,
    sanitise_filename,
)
from .pdf3d_exporter import export_3d_pdf
from .u3d_writer import QualityTier, estimate_3d_pdf_metrics
from .holder_graph import build_holder_graph, detect_up_axis, select_base_units, unit_bbox
from .sequence_engine import assign_node_roles, build_contact_graph, generate_assembly_sequence, validate_sequence
from .step_parser import (
    assign_instance_paths,
    build_flat_bom,
    build_top_level_bom,
    compute_file_hash,
    parse_step_file,
)
from .subassemblies import detect_subassemblies
from .tessellator import export_prototypes_to_glb
from .project_bundle import (
    AsmProjManifest,
    AsmProjProjectPayload,
    AsmProjSourceModel,
    AsmProjUiState,
    acquire_lock,
    check_lock,
    compute_sha256_full,
    diff_assembly_against_project,
    is_file_readonly,
    migrate_legacy_project_json,
    read_asmproj_raw,
    register_windows_asmproj_association,
    release_lock,
    save_asmproj,
    utc_now_iso,
)
from .projects_index import ProjectsIndex

ROOT_DIR = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT_DIR / "cache"
SAMPLES_DIR = ROOT_DIR / "samples"
OUTPUT_DIR = ROOT_DIR / "output"
PROJECTS_DIR = ROOT_DIR / "projects"
AUTOSAVE_DIR = CACHE_DIR / "autosave"
RECENT_PROJECTS_FILE = CACHE_DIR / "recent_projects.json"
STATIC_DIR = Path(__file__).resolve().parent / "static"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
SHEET_RENDERER_DIR = ROOT_DIR / "sheet-renderer"
THREE_DIR = ROOT_DIR / "frontend" / "node_modules" / "three"

CACHE_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
AUTOSAVE_DIR.mkdir(parents=True, exist_ok=True)
(CACHE_DIR / "uploads").mkdir(parents=True, exist_ok=True)
TRASH_DIR = PROJECTS_DIR / ".trash"
PROJECTS_INDEX = ProjectsIndex(
    CACHE_DIR / "projects_index.db",
    CACHE_DIR / "project_thumbs",
    default_watch_dir=PROJECTS_DIR,
)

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
            s.model_copy(
                update={
                    "step_number": idx,
                    "bom": [BomLine(**v) for v in bom_counts.values()],
                }
            )
        )
    return out


def process_step_sync(step_path: Path, progress_cb=None) -> ImportResult:
    """Run full M1-M3 pipeline synchronously and apply any <step>.project.json edits."""
    file_hash = compute_file_hash(step_path)
    (CACHE_DIR / file_hash).mkdir(parents=True, exist_ok=True)
    (CACHE_DIR / file_hash / "source_path.txt").write_text(str(step_path.resolve()), encoding="utf-8")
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
        if any(c.role is None for c in cached.tree.children):
            assign_node_roles(cached.tree)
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

    assign_node_roles(parsed.tree)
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


@app.get("/api/cache/{file_hash}/part-meta/{mesh_id}")
async def get_part_meta(file_hash: str, mesh_id: str):
    """Return cached geometric metadata (triangle count, estimated hole count, LOD flag)."""
    safe_hash = Path(file_hash).name
    safe_mesh = Path(mesh_id).name
    meta_dir = CACHE_DIR / safe_hash / "part_meta"
    meta_file = meta_dir / f"{safe_mesh}.json"
    if meta_file.exists():
        return json.loads(meta_file.read_text(encoding="utf-8"))

    glb_path = CACHE_DIR / safe_hash / "meshes" / f"{safe_mesh}.glb"
    if not glb_path.exists():
        raise HTTPException(status_code=404, detail="Mesh not found")

    import trimesh

    tri_count = 0
    hole_count = 0
    area_mm2 = 0.0
    try:
        mesh = trimesh.load(str(glb_path), force="mesh")
        if isinstance(mesh, trimesh.Trimesh):
            tri_count = int(len(mesh.faces))
            area_mm2 = round(float(mesh.area), 2)
            # Topological genus estimate for through-holes: g = 1 - euler / 2
            if tri_count > 0 and tri_count <= 150000:
                euler = int(mesh.euler_number)
                if mesh.is_watertight:
                    hole_count = max(0, int(round(1 - euler / 2)))
    except Exception:
        pass

    meta = {
        "mesh_id": safe_mesh,
        "triangle_count": tri_count,
        "hole_count": hole_count,
        "area_mm2": area_mm2,
        "is_heavy_lod": tri_count > 25000,
        "material": None,
        "mass_g": None,
    }
    meta_dir.mkdir(parents=True, exist_ok=True)
    meta_file.write_text(json.dumps(meta), encoding="utf-8")
    return meta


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


class ValidateSequenceRequest(BaseModel):
    steps: Optional[list[AssemblyStep]] = None


@app.post("/api/project/{file_hash}/validate-sequence")
def api_validate_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Validate any sequence (automatic or manual) against holder, overlap, and path constraints."""
    result = _load_cached_result(file_hash)
    steps_dicts = [
        s.model_dump()
        for s in (
            req.steps
            if req.steps is not None
            else (
                result.recorded_sequence.steps
                if (result.recorded_sequence and result.recorded_sequence.steps)
                else result.steps
            )
        )
    ]
    import trimesh

    mesh_cache = {}
    mesh_dir = CACHE_DIR / file_hash / "meshes"
    for mid in result.glb_files:
        mp = mesh_dir / f"{mid}.glb"
        if mp.exists():
            try:
                m = trimesh.load(str(mp), force="mesh")
                if isinstance(m, trimesh.Trimesh):
                    mesh_cache[mid] = m
            except Exception:
                pass
    base_uid = result.recorded_sequence.base_unit_id if result.recorded_sequence else None
    return validate_sequence(
        result.tree.children,
        steps_dicts,
        mesh_cache=mesh_cache,
        settings=result.settings,
        base_unit_id=base_uid,
    )


@app.get("/api/project/{file_hash}/why-order")
def get_why_order(file_hash: str):
    """Return per-part holders, rule, and violations from the constructive planner."""
    explain_path = CACHE_DIR / file_hash / "sequence_explain.json"
    if not explain_path.exists():
        result = _load_cached_result(file_hash)
        generate_assembly_sequence(
            result.tree,
            CACHE_DIR,
            file_hash,
            result.glb_files,
            max_parts_per_step=result.settings.max_parts_per_step,
            contact_tol_mm=result.settings.sequencer.contact_tolerance_mm,
            settings=result.settings,
        )
    if explain_path.exists():
        return json.loads(explain_path.read_text(encoding="utf-8"))
    return {"violations": [], "disagreements": [], "by_unit_id": {}}


class RegenerateRequest(BaseModel):
    mode: Literal["all", "unlocked_only"] = "unlocked_only"
    current_steps: Optional[list[AssemblyStep]] = None


@app.post("/api/project/{file_hash}/regenerate-sequence", response_model=ImportResult)
def regenerate_suggested_sequence(file_hash: str, req: RegenerateRequest):
    """Regenerate automatic sequence (all or unlocked steps only) without losing locked steps."""
    result = _load_cached_result(file_hash)
    base_uid = result.recorded_sequence.base_unit_id if result.recorded_sequence else None
    raw_steps = generate_assembly_sequence(
        result.tree,
        CACHE_DIR,
        file_hash,
        result.glb_files,
        max_parts_per_step=result.settings.max_parts_per_step,
        contact_tol_mm=result.settings.sequencer.contact_tolerance_mm,
        settings=result.settings,
        base_unit_id=base_uid,
    )
    regen_steps = [AssemblyStep.model_validate(s) for s in raw_steps]

    if req.mode == "unlocked_only" and req.current_steps:
        locked_steps = [s for s in req.current_steps if s.locked]
        locked_uids = {p.unit_id for s in locked_steps for p in s.parts}
        if locked_steps:
            filtered_regen: list[AssemblyStep] = []
            for s in regen_steps:
                rem_parts = [p for p in s.parts if p.unit_id not in locked_uids]
                if rem_parts:
                    filtered_regen.append(s.model_copy(update={"parts": rem_parts}))
            final_steps = _recompute_step_boms(locked_steps + filtered_regen)
        else:
            final_steps = _recompute_step_boms(regen_steps)
    else:
        final_steps = _recompute_step_boms(regen_steps)

    result.steps = final_steps
    (CACHE_DIR / file_hash / "import_result.json").write_text(
        result.model_dump_json(indent=2), encoding="utf-8"
    )
    return result


@app.get("/api/project/{file_hash}/holder-graph")
def get_holder_graph(file_hash: str):
    """Build and return the dynamic holder (support) graph for all top-level units."""
    result = _load_cached_result(file_hash)
    units = result.tree.children
    if not units:
        return {"up_axis_idx": 1, "up_sign": 1, "base_indices": [], "base_band_max": 0.0, "cycles": [], "nodes": []}
    boxes = [unit_bbox(u) for u in units]
    seq_cfg = result.settings.sequencer
    adj = build_contact_graph(units, tol_mm=seq_cfg.contact_tolerance_mm)
    up_idx, up_sign = detect_up_axis(boxes, result.settings.up_axis)
    base_uid = result.recorded_sequence.base_unit_id if result.recorded_sequence else None
    base_indices = select_base_units(units, boxes, adj, up_idx, up_sign, seq_cfg, base_unit_id=base_uid)
    return build_holder_graph(units, boxes, adj, up_idx, up_sign, base_indices, seq_cfg)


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


class StepPreviewRequest(BaseModel):
    step_id: str
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    lock_camera: Optional[bool] = None


class StepsExportRequest(BaseModel):
    output_dir: Optional[str] = None
    filename: Optional[str] = None
    step_id: Optional[str] = None
    step_ids: Optional[list[str]] = None
    page_range: Optional[str] = None
    step_number: Optional[int] = None
    separate_files: bool = False
    collision_mode: Literal["ask", "overwrite", "revision"] = "revision"
    export_png: bool = False
    export_svg: bool = False
    export_csv: bool = False
    lock_camera: Optional[bool] = None
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    project_id: Optional[str] = None


_job_cancel_flags: dict[str, bool] = {}


@app.get("/api/health")
def health():
    return {"status": "ok", "default_output_dir": str(OUTPUT_DIR)}


# --- W1: .asmproj Project Files, Save/Save As/Open, Autosave & Recovery ---

def _is_temp_or_autosave(p: Path) -> bool:
    try:
        rp = str(p.resolve()).lower()
        temp_dir = str(Path(tempfile.gettempdir()).resolve()).lower()
        auto_dir = str(AUTOSAVE_DIR.resolve()).lower()
        return rp.startswith(auto_dir) or rp.startswith(temp_dir) or rp.endswith(".recovery.asmproj")
    except Exception:
        return False


def _record_recent_project(entry: dict) -> None:
    fp = entry.get("file_path", "")
    if not fp or _is_temp_or_autosave(Path(fp)):
        return
    items: list[dict] = []
    if RECENT_PROJECTS_FILE.exists():
        try:
            items = json.loads(RECENT_PROJECTS_FILE.read_text(encoding="utf-8"))
        except Exception:
            items = []
    items = [it for it in items if it.get("file_path") != fp and not _is_temp_or_autosave(Path(it.get("file_path", "")))]
    items.insert(0, entry)
    RECENT_PROJECTS_FILE.write_text(json.dumps(items[:25], indent=2), encoding="utf-8")


def _resolve_step_source(file_hash: str) -> Optional[Path]:
    sp_txt = CACHE_DIR / Path(file_hash).name / "source_path.txt"
    if sp_txt.exists():
        p = Path(sp_txt.read_text(encoding="utf-8").strip())
        if p.exists():
            return p
    return None


class AsmProjSaveRequest(BaseModel):
    file_hash: str
    target_path: Optional[str] = None
    project_id: Optional[str] = None
    name: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    notes: str = ""
    embed_step: bool = True
    save_mode: Literal["save", "save_as", "save_copy"] = "save"
    steps: list[AssemblyStep] = Field(default_factory=list)
    recorded_sequence: Optional[RecordedSequence] = None
    locks: list[str] = Field(default_factory=list)
    named_variants: dict[str, RecordedSequence] = Field(default_factory=dict)
    role_overrides: dict[str, str] = Field(default_factory=dict)
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    library_overrides: dict = Field(default_factory=dict)
    user_data: dict = Field(default_factory=dict)
    ui_state: AsmProjUiState = Field(default_factory=AsmProjUiState)
    thumbnail_b64: Optional[str] = None
    created_at: Optional[str] = None
    save_count: int = 0


@app.get("/api/asmproj/defaults")
def get_asmproj_defaults():
    return {"projects_dir": str(PROJECTS_DIR), "embed_step_default": True}


@app.get("/api/asmproj/recent")
def get_recent_projects():
    """Return non-temp/non-autosave projects directly from the unified ProjectsIndex."""
    rows = PROJECTS_INDEX.list_projects(include_trashed=False, sort_by="modified_at")
    out = []
    for r in rows:
        fp = Path(r["file_path"])
        if _is_temp_or_autosave(fp):
            continue
        out.append({
            "project_id": r["id"],
            "name": r["name"],
            "file_path": r["file_path"],
            "modified_at": r["modified_at"],
            "source_filename": r["source_step_name"],
            "state": "Missing" if not fp.exists() else r["state"],
            "missing": not fp.exists(),
        })
    return out


@app.post("/api/asmproj/new-from-step")
async def new_project_from_step(
    name: str = Form(...),
    folder: str = Form(str(PROJECTS_DIR)),
    start_mode: Literal["empty", "auto"] = Form("auto"),
    embed_step: bool = Form(True),
    step_path: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
):
    if file is not None and file.filename:
        dest = CACHE_DIR / "uploads" / Path(file.filename).name
        dest.write_bytes(await file.read())
        src_step = dest
    elif step_path:
        src_step = Path(step_path)
        if not src_step.exists():
            raise HTTPException(status_code=404, detail=f"STEP file not found: {src_step}")
    else:
        raise HTTPException(status_code=400, detail="Provide either a STEP file upload or step_path")

    result = process_step_sync(src_step)
    safe_name = "".join(c if c.isalnum() or c in "._- " else "_" for c in name).strip() or result.assembly_name
    target = Path(folder) / f"{safe_name}.asmproj"
    now_iso = utc_now_iso()
    manifest = AsmProjManifest(
        project_id=str(uuid.uuid4()),
        name=name.strip() or result.assembly_name,
        created_at=now_iso,
        modified_at=now_iso,
        save_count=1,
        source_model=AsmProjSourceModel(
            filename=result.filename,
            sha256=compute_sha256_full(src_step),
            file_hash=result.file_hash,
            size_bytes=src_step.stat().st_size,
            embed_mode="embedded" if embed_step else "linked",
            linked_path=str(src_step),
        ),
    )
    init_rec = RecordedSequence(steps=[]) if start_mode == "empty" else None
    payload = AsmProjProjectPayload(
        steps=result.steps,
        recorded_sequence=init_rec,
        settings=result.settings,
    )
    saved = save_asmproj(target, manifest, payload, AsmProjUiState(), step_source_path=src_step)
    if not _is_temp_or_autosave(saved):
        PROJECTS_INDEX.upsert_from_asmproj(saved, action="created", mark_opened=True)
        _record_recent_project({
            "project_id": manifest.project_id,
            "name": manifest.name,
            "file_path": str(saved),
            "modified_at": manifest.modified_at,
            "source_filename": result.filename,
        })
    return open_asmproj_endpoint(AsmProjOpenRequest(file_path=str(saved)))


@app.get("/api/asmproj/recovery")
def list_autosave_recovery():
    out = []
    for p in sorted(AUTOSAVE_DIR.glob("*.recovery.asmproj"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            manifest, _, _, _, _, _, _ = read_asmproj_raw(p)
            out.append({
                "recovery_path": str(p),
                "project_id": manifest.project_id,
                "name": manifest.name,
                "modified_at": manifest.modified_at,
                "source_filename": manifest.source_model.filename,
            })
        except Exception:
            continue
    return out


@app.delete("/api/asmproj/recovery/{project_id}")
def discard_autosave_recovery(project_id: str):
    rec = AUTOSAVE_DIR / f"{Path(project_id).name}.recovery.asmproj"
    if rec.exists():
        rec.unlink()
    return {"discarded": True}


@app.post("/api/asmproj/save")
def save_asmproj_endpoint(req: AsmProjSaveRequest):
    import base64

    result = _load_cached_result(req.file_hash)
    step_src = _resolve_step_source(req.file_hash)
    sha = compute_sha256_full(step_src) if step_src else req.file_hash
    size_b = step_src.stat().st_size if step_src else 0

    if req.target_path:
        target = Path(req.target_path)
        if target.suffix.lower() != ".asmproj":
            target = target.with_suffix(".asmproj")
    else:
        safe_name = "".join(c if c.isalnum() or c in "._- " else "_" for c in req.name).strip() or "Untitled"
        target = PROJECTS_DIR / f"{safe_name}.asmproj"

    if target.exists() and is_file_readonly(target) and req.save_mode == "save":
        raise HTTPException(status_code=423, detail="Project file is read-only. Use Save As to write a new file.")

    proj_id = (
        str(uuid.uuid4())
        if (req.save_mode in ("save_as", "save_copy") or not req.project_id)
        else req.project_id
    )
    now_iso = utc_now_iso()
    manifest = AsmProjManifest(
        project_id=proj_id,
        name=req.name,
        description=req.description,
        tags=req.tags,
        notes=req.notes,
        created_at=now_iso if req.save_mode in ("save_as", "save_copy") or not req.created_at else req.created_at,
        modified_at=now_iso,
        save_count=1 if req.save_mode in ("save_as", "save_copy") else req.save_count + 1,
        source_model=AsmProjSourceModel(
            filename=result.filename,
            sha256=sha,
            file_hash=req.file_hash,
            size_bytes=size_b,
            embed_mode="embedded" if (req.embed_step and step_src is not None) else "linked",
            linked_path=str(step_src) if step_src else None,
        ),
    )
    payload = AsmProjProjectPayload(
        steps=_recompute_step_boms(req.steps),
        recorded_sequence=req.recorded_sequence,
        locks=req.locks,
        named_variants=req.named_variants,
        role_overrides=req.role_overrides,
        settings=req.settings,
        library_overrides=req.library_overrides,
        user_data=req.user_data,
    )
    thumb_bytes = None
    if req.thumbnail_b64 and "," in req.thumbnail_b64:
        try:
            thumb_bytes = base64.b64decode(req.thumbnail_b64.split(",", 1)[1])
        except Exception:
            thumb_bytes = None

    saved_path = save_asmproj(
        target,
        manifest,
        payload,
        req.ui_state,
        step_source_path=step_src,
        thumbnail_bytes=thumb_bytes,
    )

    if req.save_mode != "save_copy" and not _is_temp_or_autosave(saved_path):
        acquire_lock(saved_path)
        _record_recent_project({
            "project_id": manifest.project_id,
            "name": manifest.name,
            "file_path": str(saved_path),
            "modified_at": manifest.modified_at,
            "source_filename": result.filename,
        })
        PROJECTS_INDEX.upsert_from_asmproj(
            saved_path, action="saved" if req.save_mode == "save" and req.save_count > 0 else "created"
        )
        rec = AUTOSAVE_DIR / f"{manifest.project_id}.recovery.asmproj"
        if rec.exists():
            rec.unlink()

    return {
        "file_path": str(saved_path),
        "manifest": manifest.model_dump(),
        "backup_path": str(saved_path.with_name(saved_path.name + ".bak")),
    }


@app.post("/api/asmproj/autosave")
def autosave_asmproj_endpoint(req: AsmProjSaveRequest):
    result = _load_cached_result(req.file_hash)
    step_src = _resolve_step_source(req.file_hash)
    proj_id = req.project_id or f"unsaved_{req.file_hash}"
    rec_path = AUTOSAVE_DIR / f"{Path(proj_id).name}.recovery.asmproj"
    manifest = AsmProjManifest(
        project_id=proj_id,
        name=req.name or result.assembly_name,
        created_at=req.created_at or utc_now_iso(),
        modified_at=utc_now_iso(),
        save_count=req.save_count,
        source_model=AsmProjSourceModel(
            filename=result.filename,
            sha256=req.file_hash,
            file_hash=req.file_hash,
            embed_mode="linked",
            linked_path=str(step_src) if step_src else None,
        ),
    )
    payload = AsmProjProjectPayload(
        steps=req.steps,
        recorded_sequence=req.recorded_sequence,
        locks=req.locks,
        named_variants=req.named_variants,
        role_overrides=req.role_overrides,
        settings=req.settings,
        library_overrides=req.library_overrides,
        user_data=req.user_data,
    )
    save_asmproj(rec_path, manifest, payload, req.ui_state, create_backup=False)
    return {"recovery_path": str(rec_path), "project_id": proj_id}


class AsmProjOpenRequest(BaseModel):
    file_path: str
    read_only: bool = False
    use_backup: bool = False
    relink_step_path: Optional[str] = None
    treat_as_updated: bool = False


@app.post("/api/asmproj/open")
def open_asmproj_endpoint(req: AsmProjOpenRequest):
    target = Path(req.file_path)
    actual_path = target.with_name(target.name + ".bak") if req.use_backup else target
    bak_exists = target.with_name(target.name + ".bak").exists()

    try:
        extract_dir = CACHE_DIR / "asmproj_sources" / target.stem
        manifest, payload, ui_state, _, extracted_step, migrated_from, newer_ro = read_asmproj_raw(
            actual_path, extract_source_dir=extract_dir
        )
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=json.dumps({
                "error": f"Corrupted or unreadable project file: {exc}",
                "backup_available": bak_exists and not req.use_backup,
            }),
        )

    lock_info = check_lock(target)
    file_ro = is_file_readonly(target)
    effective_ro = req.read_only or newer_ro or file_ro
    if lock_info is not None and not req.read_only:
        return {
            "lock_conflict": lock_info,
            "backup_available": bak_exists,
            "manifest": manifest.model_dump(),
        }

    step_path: Optional[Path] = extracted_step
    if req.relink_step_path:
        rp = Path(req.relink_step_path)
        if not rp.exists():
            raise HTTPException(status_code=404, detail=f"Relink STEP file not found: {rp}")
        step_path = rp
    elif step_path is None and manifest.source_model.linked_path:
        lp = Path(manifest.source_model.linked_path)
        if lp.exists():
            step_path = lp

    if step_path is None or not step_path.exists():
        return {
            "relink_required": True,
            "manifest": manifest.model_dump(),
            "expected_filename": manifest.source_model.filename,
            "expected_sha256": manifest.source_model.sha256,
        }

    actual_sha = compute_sha256_full(step_path)
    hash_mismatch = (
        bool(manifest.source_model.sha256)
        and actual_sha != manifest.source_model.sha256
        and manifest.source_model.file_hash != actual_sha[:16]
    )

    result = process_step_sync(step_path)
    model_diff = None
    if hash_mismatch:
        model_diff = diff_assembly_against_project(result.tree, payload.recorded_sequence, payload.steps)
        if not req.treat_as_updated:
            return {
                "hash_mismatch": True,
                "expected_sha256": manifest.source_model.sha256,
                "actual_sha256": actual_sha,
                "relinked_path": str(step_path),
                "model_diff": model_diff.model_dump(),
                "manifest": manifest.model_dump(),
            }

    result.settings = payload.settings
    if payload.steps:
        result.steps = _recompute_step_boms(payload.steps)
    if payload.recorded_sequence is not None:
        matched_rec, match_report = match_recorded_sequence(result.tree, payload.recorded_sequence)
        result.recorded_sequence = matched_rec
        result.sequence_match_report = match_report
    if payload.settings.assembly_name_override:
        result.assembly_name = payload.settings.assembly_name_override
    (CACHE_DIR / result.file_hash / "import_result.json").write_text(
        result.model_dump_json(indent=2), encoding="utf-8"
    )

    if not effective_ro and not req.use_backup and not _is_temp_or_autosave(target):
        acquire_lock(target)
        _record_recent_project({
            "project_id": manifest.project_id,
            "name": manifest.name,
            "file_path": str(target),
            "modified_at": manifest.modified_at,
            "source_filename": result.filename,
        })
        PROJECTS_INDEX.upsert_from_asmproj(target, action="opened", mark_opened=True)

    return {
        "file_path": str(target),
        "manifest": manifest.model_dump(),
        "payload": payload.model_dump(),
        "ui_state": ui_state.model_dump(),
        "result": result.model_dump(),
        "read_only": effective_ro,
        "newer_version_warning": newer_ro,
        "recovered_from_backup": req.use_backup,
        "migrated_from_version": migrated_from,
        "model_diff": model_diff.model_dump() if model_diff else None,
    }


class AsmProjCloseRequest(BaseModel):
    file_path: str


@app.post("/api/asmproj/close")
def close_asmproj_endpoint(req: AsmProjCloseRequest):
    release_lock(Path(req.file_path))
    return {"closed": True}


@app.get("/api/asmproj/export-bundle")
def export_project_bundle(file_path: str):
    """Export a self-contained .asmproj bundle with embedded STEP file for sharing."""
    src_proj = Path(file_path)
    manifest, payload, ui_state, thumb, extracted_step, _, _ = read_asmproj_raw(
        src_proj, extract_source_dir=CACHE_DIR / "asmproj_sources" / src_proj.stem
    )
    step_src = extracted_step or (
        Path(manifest.source_model.linked_path) if manifest.source_model.linked_path else None
    )
    out_bundle = CACHE_DIR / f"{src_proj.stem}_bundle.asmproj"
    save_asmproj(
        out_bundle,
        manifest,
        payload,
        ui_state,
        step_source_path=step_src,
        thumbnail_bytes=thumb,
        force_embed=True,
        create_backup=False,
    )
    return FileResponse(out_bundle, filename=out_bundle.name, media_type="application/zip")


@app.post("/api/asmproj/import-bundle")
async def import_project_bundle(file: UploadFile = File(...)):
    dest = PROJECTS_DIR / Path(file.filename or "imported.asmproj").name
    if dest.exists():
        dest = PROJECTS_DIR / f"{dest.stem}_{uuid.uuid4().hex[:6]}.asmproj"
    content = await file.read()
    dest.write_bytes(content)
    return open_asmproj_endpoint(AsmProjOpenRequest(file_path=str(dest)))


class MigrateLegacyRequest(BaseModel):
    legacy_json_path: str
    out_asmproj_path: Optional[str] = None
    embed_step: bool = True


@app.post("/api/asmproj/migrate-legacy")
def migrate_legacy_endpoint(req: MigrateLegacyRequest):
    jp = Path(req.legacy_json_path)
    if not jp.exists():
        raise HTTPException(status_code=404, detail=f"Legacy project.json not found: {jp}")
    step_cand = jp.with_name(jp.name.replace(".project.json", ".STEP"))
    if not step_cand.exists():
        step_cand = jp.with_suffix(".STEP")
    out_p = Path(req.out_asmproj_path) if req.out_asmproj_path else (PROJECTS_DIR / f"{jp.stem.replace('.project', '')}.asmproj")
    saved = migrate_legacy_project_json(
        jp, out_p, step_source_path=step_cand if step_cand.exists() else None, embed_step=req.embed_step
    )
    return {"migrated_path": str(saved)}


@app.post("/api/asmproj/register-association")
def register_asmproj_association_endpoint():
    launch_cmd = f'"{sys.executable}" -m uvicorn app.main:app --app-dir "{ROOT_DIR / "backend"}"'
    return register_windows_asmproj_association(launch_cmd)


# --- W2: Projects Index API ---

@app.get("/api/projects")
def api_list_projects(
    state: Optional[str] = None,
    search: Optional[str] = None,
    sort_by: str = "modified_at",
    include_trashed: bool = False,
):
    return PROJECTS_INDEX.list_projects(
        include_trashed=include_trashed, state_filter=state, search=search, sort_by=sort_by
    )


@app.get("/api/projects/summary")
def api_projects_summary():
    return PROJECTS_INDEX.get_summary_and_activity()


@app.get("/api/projects/watch-folders")
def api_list_watch_folders():
    return PROJECTS_INDEX.list_watch_folders()


class WatchFolderRequest(BaseModel):
    folder_path: str


@app.post("/api/projects/watch-folders")
def api_add_watch_folder(req: WatchFolderRequest):
    PROJECTS_INDEX.add_watch_folder(Path(req.folder_path))
    return PROJECTS_INDEX.list_watch_folders()


class RescanRequest(BaseModel):
    extra_folders: list[str] = Field(default_factory=list)
    rebuild: bool = False


@app.post("/api/projects/rescan")
def api_rescan_projects(req: RescanRequest):
    if req.rebuild:
        return PROJECTS_INDEX.rebuild_from_disk()
    return PROJECTS_INDEX.rescan_folders([Path(f) for f in req.extra_folders])


@app.get("/api/projects/{project_id}")
def api_get_project(project_id: str):
    proj = PROJECTS_INDEX.get_project(project_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="Project not found in index")
    return proj


@app.get("/api/projects/{project_id}/thumbnail")
def api_get_project_thumbnail(project_id: str):
    proj = PROJECTS_INDEX.get_project(project_id)
    if proj and proj.get("thumbnail_path") and Path(proj["thumbnail_path"]).exists():
        return FileResponse(proj["thumbnail_path"], media_type="image/png")
    raise HTTPException(status_code=404, detail="Thumbnail not found")


class ProjectMetaPatch(BaseModel):
    name: Optional[str] = None
    tags: Optional[list[str]] = None
    notes: Optional[str] = None
    is_archived: Optional[bool] = None


@app.patch("/api/projects/{project_id}")
def api_patch_project(project_id: str, patch: ProjectMetaPatch):
    updated = PROJECTS_INDEX.update_metadata(
        project_id,
        name=patch.name,
        tags=patch.tags,
        notes=patch.notes,
        is_archived=patch.is_archived,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return updated


@app.post("/api/projects/{project_id}/trash")
def api_trash_project(project_id: str):
    res = PROJECTS_INDEX.move_to_trash(project_id, TRASH_DIR)
    if res is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return res


@app.post("/api/projects/{project_id}/restore")
def api_restore_project(project_id: str):
    res = PROJECTS_INDEX.restore_from_trash(project_id)
    if res is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return res


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str, delete_exports: bool = False):
    return PROJECTS_INDEX.delete_permanently(project_id, delete_exports=delete_exports)


@app.post("/api/projects/{project_id}/remove-from-list")
def api_remove_from_list(project_id: str):
    """Remove project from index & recent list without deleting its .asmproj file."""
    with PROJECTS_INDEX.SessionLocal() as db:
        from .projects_index import ProjectRow
        row = db.get(ProjectRow, project_id)
        if row:
            db.delete(row)
            db.commit()
    return {"removed": True}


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
            PROJECTS_INDEX.record_export(
                None,
                file_hash,
                "pdf",
                pdf_path,
                req.model_dump(),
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


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    _job_cancel_flags[job_id] = True
    if job_id in _jobs:
        _jobs[job_id].stage = "Cancelling..."
    return {"cancelled": True}


@app.get("/api/export/{file_hash}/check-collision")
def check_export_collision(file_hash: str, output_dir: Optional[str] = None, filename: str = ""):
    out_dir = Path(output_dir) if output_dir else OUTPUT_DIR
    target = out_dir / filename
    return {"exists": target.exists(), "path": str(target)}


@app.post("/api/export/{file_hash}/step-preview")
def preview_single_step(file_hash: str, req: StepPreviewRequest, request: Request):
    result = _load_cached_result(file_hash)
    base_url = str(request.base_url).rstrip("/")
    use_lock = result.settings.lock_camera if req.lock_camera is None else req.lock_camera
    try:
        return render_step_preview(
            result,
            base_url=base_url,
            cache_dir=CACHE_DIR,
            step_id=req.step_id,
            sequence_source=req.sequence_source,
            lock_camera=use_lock,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/export/{file_hash}/steps-job", response_model=JobStatus)
def start_steps_export_job(file_hash: str, req: StepsExportRequest, request: Request):
    import time

    result = _load_cached_result(file_hash)
    base_url = str(request.base_url).rstrip("/")
    out_dir = Path(req.output_dir) if req.output_dir else OUTPUT_DIR
    use_lock = result.settings.lock_camera if req.lock_camera is None else req.lock_camera
    job_id = f"steps_{str(uuid.uuid4())[:8]}"
    _job_cancel_flags[job_id] = False
    _jobs[job_id] = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued step export")

    def _run():
        t0 = time.perf_counter()

        def cb(pct: float, stage: str):
            if _job_cancel_flags.get(job_id):
                return
            _jobs[job_id].status = "checking" if pct < 100 else "done"
            _jobs[job_id].progress = round(pct, 1)
            _jobs[job_id].stage = stage

        try:
            res_dict = export_steps_advanced(
                result,
                base_url=base_url,
                cache_dir=CACHE_DIR,
                output_dir=out_dir,
                filename=req.filename,
                step_id=req.step_id,
                step_ids=req.step_ids,
                page_range=req.page_range,
                step_number=req.step_number,
                separate_files=req.separate_files,
                collision_mode=req.collision_mode,
                export_png=req.export_png,
                export_svg=req.export_svg,
                export_csv=req.export_csv,
                lock_camera=use_lock,
                sequence_source=req.sequence_source,
                progress_cb=cb,
                cancel_check=lambda: bool(_job_cancel_flags.get(job_id, False)),
            )
            elapsed_ms = int((time.perf_counter() - t0) * 1000)
            res_dict["elapsed_ms"] = elapsed_ms

            if _job_cancel_flags.get(job_id):
                _jobs[job_id].status = "cancelled"
                _jobs[job_id].stage = "Export cancelled"
                _jobs[job_id].export_info = res_dict
                return

            if res_dict.get("pdf_path"):
                PROJECTS_INDEX.record_export(
                    req.project_id,
                    file_hash,
                    "pdf",
                    Path(res_dict["pdf_path"]),
                    {
                        **req.model_dump(),
                        "step_results": res_dict.get("step_results", []),
                    },
                )
            _jobs[job_id].status = "done"
            _jobs[job_id].progress = 100.0
            _jobs[job_id].stage = f"Saved: {res_dict.get('pdf_path') or 'export'}"
            _jobs[job_id].export_info = res_dict
        except Exception as exc:
            _jobs[job_id].status = "error"
            _jobs[job_id].error = str(exc)
            _jobs[job_id].stage = "Step export failed"

    _executor.submit(_run)
    return _jobs[job_id]


@app.get("/api/projects/{project_id}/export-status")
def get_project_export_status(project_id: str, file_hash: Optional[str] = None):
    """Return project export history with outdated flag if step content hash changed."""
    detail = PROJECTS_INDEX.get_project_detail(project_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Project not found")
    current_hashes: dict[str, str] = {}
    if file_hash and file_hash in _cache:
        res = _cache[file_hash]
        src = (
            res.recorded_sequence.steps
            if (res.recorded_sequence and res.recorded_sequence.steps)
            else res.steps
        )
        for st in src:
            if getattr(st, "step_id", None):
                current_hashes[st.step_id] = compute_step_content_hash(st)

    exports = detail.get("exports", [])
    for ex in exports:
        snap = ex.get("settings_snapshot") or {}
        outdated = False
        for sr in snap.get("step_results", []) or []:
            sid = sr.get("step_id")
            h = sr.get("content_hash")
            if sid and h and sid in current_hashes and current_hashes[sid] != h:
                outdated = True
                break
        ex["outdated"] = outdated
    return exports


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
            PROJECTS_INDEX.record_export(
                None,
                file_hash,
                "pdf3d",
                Path(meta["pdf_path"]),
                req.model_dump(),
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
