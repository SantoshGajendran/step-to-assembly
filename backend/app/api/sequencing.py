"""Sequencing validation, auto-fix, auto-record, path-check, and mounting-tree routes."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Callable, Literal, Optional
import uuid

from fastapi import APIRouter, HTTPException

from ..cad.brep_features import compute_shape_fingerprint, get_cached_brep_features
from ..cad.geometry_utils import collect_leaves
from ..core.config import CACHE_DIR
from ..core.runtime import _job_manager, main_attr, submit_background_job
from ..part_classifier import classify_part_with_evidence, suggest_role_by_shape_similarity
from ..project_migration import apply_up_axis_to_result, recompute_step_boms, suggest_up_axis
from ..projects.store import (
    get_hash_lock,
    hydrate_project_result,
    load_cached_result,
    load_raw_cached_result,
)
from ..schemas.cad import AssemblyNode
from ..schemas.common import UpAxisChoice
from ..schemas.export import JobStatus
from ..schemas.project import BuildVariant, ImportResult, ProjectSettings
from ..schemas.requests import (
    AutoRecordRequest,
    AutofillRequest,
    CheckPathRequest,
    ValidateSequenceRequest,
)
from ..schemas.sequencing import (
    AssemblyStep,
    MountingTree,
    RecordedSequence,
    RunSpec,
    SequenceProvenance,
    StepPart,
)
from ..sequence_engine import (
    _build_support_dag,
    _classify_all_units,
    _detect_joints_from_geometry,
    _get_cached_solver_context,
    _select_base_anchor,
    build_mounting_tree,
    check_single_part_path,
    compute_manual_correction_diff,
    diagnose_and_fix_sequence,
    generate_assembly_sequence,
    generate_auto_recorded_sequence,
    replay_strategy_conformance,
    validate_manual_sequence,
)
from ..simulator import compute_step_state_hash, load_simulation_report

router = APIRouter()


def manual_sequence_fingerprint(steps: list[AssemblyStep]) -> str:
    """Compute a deterministic fingerprint over unit placement and explode vectors."""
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


def effective_solver_up_axis(settings: Optional[ProjectSettings]) -> str:
    """Return canonical solver up-axis: `+Y` when viewer already rotated the tree."""
    return "+Y"


def hydrate_for_live_settings(
    file_hash: str,
    req_settings: Optional[ProjectSettings],
) -> tuple[ImportResult, ProjectSettings]:
    """Load saved result and apply unsaved client up-axis / settings cleanly without double rotation."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
    saved_res = main_attr("_hydrate_project_result", hydrate_project_result)(raw_result, proj_path)
    if req_settings is None:
        return saved_res, saved_res.settings
    eff_settings = req_settings.model_copy(
        update={"up_axis_suggested": req_settings.up_axis_suggested or saved_res.settings.up_axis_suggested}
    )
    if eff_settings.up_axis == saved_res.settings.up_axis:
        return saved_res, eff_settings
    base_raw = raw_result.model_copy(update={"project_file_path": str(proj_path)})
    if base_raw.settings.up_axis_suggested is None:
        base_raw.settings = base_raw.settings.model_copy(update={"up_axis_suggested": saved_res.settings.up_axis_suggested})
    hydrated = apply_up_axis_to_result(base_raw, eff_settings.up_axis)
    hydrated.settings = eff_settings
    return hydrated, eff_settings


def evaluate_step_provenance(
    result: ImportResult,
    steps_objs: list[AssemblyStep],
    eff_settings: ProjectSettings,
    val_out: dict,
    run_spec: Optional[RunSpec] = None,
    is_manual_edit: bool = False,
) -> Optional[dict]:
    """Evaluate strategy conformance and physical validity provenance for edited/repaired steps."""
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
    raw_fp = manual_sequence_fingerprint(raw_steps)
    final_fp = manual_sequence_fingerprint(steps_objs)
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


@router.post("/api/project/{file_hash}/validate-sequence")
def api_validate_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Validate manual steps against support DAG and cached BVH without reordering steps."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    validate_fn = main_attr("validate_manual_sequence", validate_manual_sequence)
    result, eff_settings = hydrate_for_live_settings(file_hash, req.settings)
    out = validate_fn(
        result.tree,
        cache_dir,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        up_axis=effective_solver_up_axis(eff_settings),
    )
    steps_objs = recompute_step_boms([AssemblyStep(**st) for st in out["steps"]], result.tree)
    out["steps"] = [s.model_dump() for s in steps_objs]
    prov = evaluate_step_provenance(
        result, steps_objs, eff_settings, out,
        run_spec=req.run_spec, is_manual_edit=req.is_manual_edit,
    )
    if prov is not None:
        out["provenance"] = prov
    return out


@router.post("/api/project/{file_hash}/approve-sequence")
def api_approve_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Acknowledge manual approval without synthesizing or modifying global scorer weights."""
    from ..projects.store import validate_file_hash

    validate_file_hash(file_hash)
    return {
        "approved": False,
        "updates_count": 0,
        "reason": "synthetic_learning_disabled",
        "detail": "Sequence approval does not synthesize or persist learned strategy weights.",
    }


def _run_auto_fix_core(
    file_hash: str,
    req: ValidateSequenceRequest,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    result, eff_settings = hydrate_for_live_settings(file_hash, req.settings)
    expected_hash = compute_step_state_hash(
        result.tree,
        req.steps,
        eff_settings,
        variant_id=req.variant_id,
        sequence_source=req.sequence_source,
    )
    saved_report = None
    if req.simulation_job_id:
        in_mem_report = job_mgr.get_simulation_report(req.simulation_job_id)
        if in_mem_report is not None and in_mem_report.step_state_hash == expected_hash:
            saved_report = in_mem_report
    if saved_report is None and req.variant_id:
        rep_v = load_simulation_report(cache_dir, result.file_hash, variant_id=req.variant_id)
        if rep_v is not None and rep_v.step_state_hash == expected_hash:
            saved_report = rep_v
    if saved_report is None:
        rep_default = load_simulation_report(cache_dir, result.file_hash)
        if rep_default is not None and rep_default.step_state_hash == expected_hash:
            saved_report = rep_default
    out = diagnose_and_fix_sequence(
        result.tree,
        cache_dir,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        up_axis=effective_solver_up_axis(eff_settings),
        cancel_check=cancel_check,
        simulation_report=saved_report,
    )
    steps_objs = recompute_step_boms([AssemblyStep(**st) for st in out["steps"]], result.tree)
    out["steps"] = [s.model_dump() for s in steps_objs]
    prov = evaluate_step_provenance(
        result, steps_objs, eff_settings, out,
        run_spec=req.run_spec, is_manual_edit=False,
    )
    if prov is not None:
        out["provenance"] = prov
    return out


@router.post("/api/project/{file_hash}/auto-fix")
def api_auto_fix_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Dynamically diagnose & auto-fix collision/support warnings across unlocked steps."""
    return _run_auto_fix_core(file_hash, req)


@router.post("/api/project/{file_hash}/auto-fix-job", response_model=JobStatus)
def start_auto_fix_job(file_hash: str, req: ValidateSequenceRequest):
    """Run Auto-Fix as a cancellable background job."""
    main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
    job_mgr = main_attr("_job_manager", _job_manager)
    job_id = f"fix_{str(uuid.uuid4())[:8]}"
    initial = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued Auto-Fix")

    def _run(cancel_check: Callable[[], bool]) -> dict:
        job_mgr.update_job(job_id, status="checking", progress=15.0, stage="Diagnosing & repairing sequence")
        out = _run_auto_fix_core(file_hash, req, cancel_check=cancel_check)
        job_mgr.cache_auto_fix_result(job_id, out)
        unres = int(out.get("unresolved_count", 0))
        return {"stage": f"Auto-Fix complete ({unres} issue(s) remaining)"}

    return submit_background_job(job_id, initial, _run, fail_stage="Auto-Fix failed")


@router.post("/api/project/{file_hash}/check-path")
def api_check_single_path(file_hash: str, req: CheckPathRequest):
    """Real-time clearance check for a single unit vector used by the 3D Explode Arrow Gizmo."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    result, eff_settings = hydrate_for_live_settings(file_hash, req.settings)
    return check_single_part_path(
        result.tree,
        cache_dir,
        result.file_hash,
        result.glb_files,
        req.unit_id,
        req.remove_dir,
        req.obstacle_unit_ids,
        settings=eff_settings,
        up_axis=effective_solver_up_axis(eff_settings),
        allow_empty_obstacles=req.allow_empty_obstacles,
    )


@router.get("/api/project/{file_hash}/base-suggestion")
def get_base_suggestion(file_hash: str):
    """Suggest the lowest, largest-volume top-level unit as the base plate."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    units = result.tree.children
    if not units:
        return {"unit_id": None}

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


@router.get("/api/project/{file_hash}/part-classifications")
def get_part_classifications(file_hash: str):
    """Return explainable per-part classifications and non-authoritative shape-similarity suggestions."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    leaves = collect_leaves(result.tree)

    override_rows: list[dict] = []
    ov_path = Path(cache_dir) / "classifier_overrides.jsonl"
    if ov_path.exists():
        for line in ov_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                override_rows.append(json.loads(line))
            except Exception:
                continue

    rep_by_part: dict[str, AssemblyNode] = {}
    count_by_part: dict[str, int] = {}
    for leaf in leaves:
        if leaf.part_no:
            count_by_part[leaf.part_no] = count_by_part.get(leaf.part_no, 0) + 1
            if leaf.part_no not in rep_by_part:
                rep_by_part[leaf.part_no] = leaf

    # Classify each part once (using B-Rep form + instance count + metadata) and build confirmed-only ref pool
    classifications: dict[str, dict] = {}
    confirmed_refs: list[dict] = []
    fp_by_part: dict[str, dict] = {}

    for b in result.top_level_bom:
        pn = b.part_no
        rep = rep_by_part.get(pn)
        feat = get_cached_brep_features(rep.mesh_id, cache_dir=cache_dir) if (rep and rep.mesh_id) else None
        local_bbox = (rep.bbox.min, rep.bbox.max) if (rep and rep.bbox is not None) else None
        bbox_dims = (
            (
                abs(float(local_bbox[1][0]) - float(local_bbox[0][0])),
                abs(float(local_bbox[1][1]) - float(local_bbox[0][1])),
                abs(float(local_bbox[1][2]) - float(local_bbox[0][2])),
            )
            if local_bbox is not None
            else None
        )
        cls_res = classify_part_with_evidence(
            pn,
            b.step_name,
            role_overrides=result.settings.role_overrides,
            override_rows=override_rows,
            extracted_metadata=rep.extracted_metadata if rep else None,
            part_type_overrides=getattr(result.settings, "part_type_overrides", None),
            brep_features=feat,
            bbox_dims=bbox_dims,
            volume_mm3=float(rep.volume_mm3 or 0.0) if rep else 0.0,
            instance_count=max(int(b.qty or 1), int(count_by_part.get(pn, 1))),
        )
        classifications[pn] = cls_res
        if rep and rep.mesh_id and feat is not None:
            fp = compute_shape_fingerprint(feat, local_bbox=local_bbox)
            fp_by_part[pn] = fp
            if cls_res.get("confirmed") is True:
                confirmed_refs.append({
                    "part_no": pn,
                    "mesh_id": rep.mesh_id,
                    "part_type": cls_res["part_type"],
                    "assembly_role": cls_res["assembly_role"],
                    "confirmed": True,
                    "fingerprint": fp,
                })

    items: list[dict] = []
    for b in result.top_level_bom:
        pn = b.part_no
        cls_res = classifications[pn]
        sim_suggestion = None
        if not cls_res.get("confirmed") and pn in fp_by_part and confirmed_refs:
            sim_suggestion = suggest_role_by_shape_similarity(fp_by_part[pn], confirmed_refs)
        items.append({
            "part_no": pn,
            "step_name": b.step_name,
            "instance_count": max(int(b.qty or 1), int(count_by_part.get(pn, 1))),
            **cls_res,
            "similarity_suggestion": sim_suggestion,
        })
    return {"parts": items}


@router.get("/api/project/{file_hash}/auto-baseline")
def get_auto_baseline_steps(file_hash: str, up_axis: Optional[UpAxisChoice] = None):
    """Return immutable baseline auto-solved steps rotated to current up-axis without erasing settings."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
    current = main_attr("_hydrate_project_result", hydrate_project_result)(raw_result, proj_path)
    target_up = up_axis or current.settings.up_axis
    rotated = apply_up_axis_to_result(raw_result, target_up)
    return {
        "up_axis": target_up,
        "steps": [s.model_dump() for s in recompute_step_boms(rotated.steps, rotated.tree)],
    }


@router.get("/api/project/{file_hash}/mounting-tree")
def get_mounting_tree(file_hash: str):
    """Build geometric mounting tree for the saved assembly state."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    settings = result.settings
    suppressed = set(settings.suppressed_leaf_ids or [])
    units = [
        unit
        for unit in result.tree.children
        if not ({leaf.id for leaf in collect_leaves(unit)}.issubset(suppressed))
    ]
    if not units:
        return MountingTree(root_unit_id="", nodes=[], warnings=["No active mounting units."])

    units, ctx = _get_cached_solver_context(
        units,
        cache_dir,
        result.file_hash,
        result.glb_files,
        settings.tolerance_mm,
        effective_solver_up_axis(settings),
        build_axis=settings.build_axis,
    )
    _, _, _, _, geom, adj, enclosed_by, encloses, _, _, _ = ctx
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


@router.post("/api/project/{file_hash}/auto-record", response_model=JobStatus)
def start_auto_record_job(file_hash: str, req: AutoRecordRequest):
    """Run dynamic collision+contact Auto-Recorder as a cancellable background job."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
    raw_result = raw_fn(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
    result = hydrate_fn(raw_result, proj_path)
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
    initial = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued auto-record")

    def _run(cancel_check: Callable[[], bool]) -> dict:
        def cb(pct: float, stage: str):
            job_mgr.update_job(
                job_id,
                status="checking",
                progress=min(99.0, round(pct, 1)),
                stage=stage,
            )

        def score_cb(scores: list[dict], best_label: Optional[str]):
            with job_mgr.jobs_lock:
                meta = job_mgr.auto_record_meta.setdefault(job_id, {"support_warnings": [], "interlock_warnings": []})
                meta["strategy_scores"] = scores
                if best_label:
                    meta["best_evaluated_label"] = best_label

        out = generate_auto_recorded_sequence(
            result.tree,
            cache_dir,
            result.file_hash,
            result.glb_files,
            existing_steps=req.existing_steps,
            mode=req.mode,
            granularity=req.granularity,
            max_parts_per_step=effective_settings.max_parts_per_step,
            contact_tol_mm=effective_settings.tolerance_mm,
            settings=effective_settings,
            up_axis=effective_solver_up_axis(effective_settings),
            selected_step_numbers=req.selected_step_numbers,
            strategy=req.strategy,
            category_profile=req.category_profile,
            fastener_order=req.fastener_order,
            progress_cb=cb,
            cancel_check=cancel_check,
            score_cb=score_cb,
            stop_use_best_check=lambda: job_mgr.is_job_stop_use_best(job_id),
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
                variant_id=req.variant_id,
                sequence_source=("recorded" if req.existing_steps else "automatic"),
            ),
        )
        provenance = SequenceProvenance(
            run_spec=run_spec,
            raw_sequence_fingerprint=out.get("raw_sequence_fingerprint", ""),
            final_sequence_fingerprint=out.get("final_sequence_fingerprint", ""),
            strategy_conformance=out.get("strategy_conformance", "legacy_unknown"),
            physical_status=("clean" if out.get("unresolved_count", 1) == 0 else "unresolved"),
            repair_diff=out.get("repair_diff", []),
            generation_state=(
                "invalid"
                if out.get("unresolved_count", 0) > 0
                else ("needs_review" if out.get("diagnostics") else "valid")
            ),
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        with get_hash_lock(file_hash):
            latest_raw = raw_fn(file_hash)
            latest_proj = Path(latest_raw.project_file_path) if latest_raw.project_file_path else (cache_dir / file_hash / "project.json")
            latest_res = hydrate_fn(latest_raw, latest_proj)
            variants = list(latest_res.build_variants)
            strat_used = out.get("selected_strategy") or req.strategy or effective_settings.sequence_strategy
            prof_used = req.category_profile or effective_settings.category_profile
            fast_used = req.fastener_order or effective_settings.fastener_order
            target_vid = req.variant_id or latest_res.active_variant_id
            if req.target_mode == "new_variant" or not variants:
                new_vid = f"var_{uuid.uuid4().hex[:8]}"
                new_vname = (req.variant_name or "").strip() or f"Auto ({strat_used})"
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
                        raw_steps_ref=out.get("raw_steps_ref"),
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
        with job_mgr.jobs_lock:
            job_mgr.auto_record_meta[job_id] = {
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
                "raw_steps_ref": out.get("raw_steps_ref"),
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
                "precedence_dag": out.get("precedence_dag"),
                "simulation_skipped": bool(out.get("simulation_skipped", False)),
            }
        return {"result": updated_res, "stage": f"Auto-recorded {len(steps_objs)} steps"}

    return submit_background_job(job_id, initial, _run, fail_stage="Auto-record failed")


@router.post("/api/project/{file_hash}/autofill", response_model=list[StepPart])
def autofill_remaining_sequence(file_hash: str, req: AutofillRequest):
    """Return remaining unsequenced units in collision-checked order, marked suggested=True."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    already = set(req.sequenced_unit_ids)
    remaining: list[StepPart] = []
    for st in result.steps:
        for sp in st.parts:
            if sp.unit_id not in already:
                remaining.append(sp.model_copy(update={"suggested": True}))
    return remaining
