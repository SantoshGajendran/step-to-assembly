"""Full-resolution kinematic simulation routes and saved badge computation."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Literal, Optional
import uuid

from fastapi import APIRouter, HTTPException

from ..core.config import CACHE_DIR
from ..core.runtime import _job_manager, main_attr, submit_background_job
from ..projects.store import get_hash_lock, hydrate_project_result, load_raw_cached_result
from ..projects.variants import resolve_variant_context
from ..schemas.export import JobStatus
from ..schemas.requests import SimulateJobRequest, ValidateSequenceRequest
from ..schemas.simulation import SimulationBadge, SimulationReport
from ..sequence_engine import validate_manual_sequence
from ..simulator import (
    compute_simulation_badge,
    compute_step_state_hash,
    load_simulation_report,
    save_simulation_report,
    simulate_sequence,
)
from .sequencing import effective_solver_up_axis, hydrate_for_live_settings

router = APIRouter()


@router.post("/api/project/{file_hash}/simulate", response_model=SimulationReport)
def api_simulate_sequence(file_hash: str, req: ValidateSequenceRequest):
    """Run independent full-resolution kinematic simulation and validator disagreement audit."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    validate_fn = main_attr("validate_manual_sequence", validate_manual_sequence)
    simulate_fn = main_attr("simulate_sequence", simulate_sequence)
    result, eff_settings = hydrate_for_live_settings(file_hash, req.settings)
    solver_up = effective_solver_up_axis(eff_settings)
    val_out = validate_fn(
        result.tree,
        cache_dir,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        up_axis=solver_up,
        include_blocking_graph=False,
    )
    return simulate_fn(
        result.tree,
        cache_dir,
        result.file_hash,
        result.glb_files,
        req.steps,
        settings=eff_settings,
        state_source="live_request",
        validator_out=val_out,
        up_axis=solver_up,
    )


@router.post("/api/project/{file_hash}/simulate-job", response_model=JobStatus)
def start_simulate_job(file_hash: str, req: SimulateJobRequest):
    """Run independent full-resolution kinematic simulation as a cancellable background job."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    job_mgr = main_attr("_job_manager", _job_manager)
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
    validate_fn = main_attr("validate_manual_sequence", validate_manual_sequence)
    simulate_fn = main_attr("simulate_sequence", simulate_sequence)

    raw_result = raw_fn(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
    saved_res = hydrate_fn(raw_result, proj_path)

    target_vid = req.variant_id
    eff_source: Optional[str] = req.sequence_source
    if req.use_saved:
        if target_vid:
            _, eff_steps, eff_settings, _ = resolve_variant_context(saved_res, variant_id=target_vid)
        else:
            eff_settings = saved_res.settings
            if req.sequence_source == "recorded" and saved_res.recorded_sequence and saved_res.recorded_sequence.steps:
                eff_steps = saved_res.recorded_sequence.steps
                eff_source = "recorded"
            else:
                eff_steps = saved_res.steps
                eff_source = req.sequence_source or "automatic"
        state_src: Literal["live_request", "saved_project"] = "saved_project"
    else:
        saved_res, eff_settings = hydrate_for_live_settings(file_hash, req.settings)
        eff_steps = req.steps
        eff_source = req.sequence_source
        state_src = "live_request"

    solver_up = effective_solver_up_axis(eff_settings)
    expected_state_hash = compute_step_state_hash(
        saved_res.tree,
        eff_steps,
        eff_settings,
        variant_id=target_vid,
        sequence_source=eff_source,
    )
    job_id = f"sim_{str(uuid.uuid4())[:8]}"
    initial = JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued simulation")

    def _run(cancel_check: Callable[[], bool]) -> dict:
        def cb(pct: float, stage: str):
            job_mgr.update_job(job_id, status="checking", progress=min(99.0, round(pct, 1)), stage=stage)

        val_out = validate_fn(
            saved_res.tree,
            cache_dir,
            saved_res.file_hash,
            saved_res.glb_files,
            eff_steps,
            settings=eff_settings,
            up_axis=solver_up,
            include_blocking_graph=False,
        )
        rep = simulate_fn(
            saved_res.tree,
            cache_dir,
            saved_res.file_hash,
            saved_res.glb_files,
            eff_steps,
            settings=eff_settings,
            state_source="live_request",
            validator_out=val_out,
            progress_cb=cb,
            cancel_check=cancel_check,
            variant_id=target_vid,
            up_axis=solver_up,
            sequence_source=eff_source,
        )
        rep = rep.model_copy(update={"state_source": state_src})
        if req.use_saved:
            with get_hash_lock(file_hash):
                cur_raw = raw_fn(file_hash)
                cur_proj = Path(cur_raw.project_file_path) if cur_raw.project_file_path else (cache_dir / file_hash / "project.json")
                cur_saved = hydrate_fn(cur_raw, cur_proj)
                if target_vid:
                    _, cur_steps, cur_settings, _ = resolve_variant_context(cur_saved, variant_id=target_vid)
                else:
                    cur_settings = cur_saved.settings
                    cur_steps = (
                        cur_saved.recorded_sequence.steps
                        if (req.sequence_source == "recorded" and cur_saved.recorded_sequence and cur_saved.recorded_sequence.steps)
                        else cur_saved.steps
                    )
                cur_state_hash = compute_step_state_hash(
                    cur_saved.tree,
                    cur_steps,
                    cur_settings,
                    variant_id=target_vid,
                    sequence_source=eff_source,
                )
                if cur_state_hash == expected_state_hash:
                    save_simulation_report(cache_dir, saved_res.file_hash, rep, variant_id=target_vid)
        job_mgr.cache_simulation_report(job_id, rep)
        return {"stage": f"Simulated {len(rep.steps)} steps ({rep.verdict})"}

    return submit_background_job(job_id, initial, _run, fail_stage="Simulation failed")


@router.get("/api/project/{file_hash}/simulation-badge", response_model=SimulationBadge)
def get_simulation_badge(
    file_hash: str,
    variant_id: Optional[str] = None,
    sequence_source: Optional[str] = None,
):
    """Compute Phase 5 export badge strictly from the saved project state on disk."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
    saved_res = main_attr("_hydrate_project_result", hydrate_project_result)(raw_result, proj_path)
    if variant_id:
        _, v_steps, v_settings, _ = resolve_variant_context(saved_res, variant_id=variant_id)
        eff_source = sequence_source
        saved_rep = load_simulation_report(cache_dir, file_hash, variant_id=variant_id)
        return compute_simulation_badge(
            saved_res.tree,
            v_steps,
            v_settings,
            saved_rep,
            variant_id=variant_id,
            sequence_source=eff_source,
        )
    if sequence_source == "recorded" and saved_res.recorded_sequence and saved_res.recorded_sequence.steps:
        eff_steps = saved_res.recorded_sequence.steps
        eff_source = "recorded"
    else:
        eff_steps = saved_res.steps
        eff_source = sequence_source
    saved_rep = load_simulation_report(cache_dir, file_hash)
    return compute_simulation_badge(
        saved_res.tree,
        eff_steps,
        saved_res.settings,
        saved_rep,
        variant_id=None,
        sequence_source=eff_source,
    )


@router.get("/api/project/{file_hash}/simulation-report", response_model=SimulationReport)
def get_saved_simulation_report(file_hash: str, variant_id: Optional[str] = None):
    """Return the last persisted saved-project simulation report."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    rep = load_simulation_report(cache_dir, file_hash, variant_id=variant_id)
    if rep is None:
        raise HTTPException(status_code=404, detail="No saved simulation report found")
    return rep
