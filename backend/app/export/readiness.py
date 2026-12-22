"""Export readiness, state-hash validation, and live request state materialization."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import HTTPException

from ..core.runtime import main_attr
from ..project_migration import apply_up_axis_to_result, recompute_step_boms, suggest_up_axis
from ..projects.store import load_cached_result, load_raw_cached_result, resolve_proj_path
from ..projects.variants import resolve_variant_context, variant_effective_settings
from ..schemas.export import ExportReadinessReport
from ..schemas.project import ImportResult, ProjectSettings
from ..schemas.requests import LiveExportStateRequest
from ..schemas.sequencing import AssemblyStep, RecordedSequence
from ..simulator import compute_step_state_hash
from .sheet_planner import _collect_leaves


def apply_variant_for_export(
    result: ImportResult,
    variant_id: Optional[str] = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
) -> tuple[ImportResult, Literal["automatic", "recorded"]]:
    """Return an export copy of ImportResult with variant settings and steps applied."""
    if not variant_id:
        return result, sequence_source
    bv, v_steps, v_settings, _ = resolve_variant_context(result, variant_id=variant_id, sequence_source=sequence_source)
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


def compute_export_readiness(
    result: ImportResult,
    sequence_source: Literal["automatic", "recorded"],
    override_steps: Optional[list[AssemblyStep]] = None,
    variant_id: Optional[str] = None,
) -> ExportReadinessReport:
    """Compute pre-export sequence integrity, collision, duplicate, and coverage readiness."""
    eff_res, eff_src = apply_variant_for_export(result, variant_id=variant_id, sequence_source=sequence_source)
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


def saved_export_state_hash(result: ImportResult) -> str:
    """Compute canonical saved-state fingerprint matching frontend/simulation badge checks."""
    active_bv = next(
        (v for v in (result.build_variants or []) if v.variant_id == result.active_variant_id),
        None,
    )
    if active_bv is not None and active_bv.is_baseline:
        active_steps = active_bv.steps or result.steps
        seq_source = "automatic"
    elif result.recorded_sequence and result.recorded_sequence.steps:
        active_steps = result.recorded_sequence.steps
        seq_source = "recorded"
    else:
        active_steps = result.steps
        seq_source = "automatic"
    return compute_step_state_hash(
        result.tree,
        active_steps,
        result.settings,
        variant_id=result.active_variant_id,
        sequence_source=seq_source,
    )


def require_export_state_hash(file_hash: str, state_hash: Optional[str]) -> ImportResult:
    """Load saved project and verify optimistic concurrency `state_hash` when provided."""
    load_fn = main_attr("_load_cached_result", load_cached_result)
    result = load_fn(file_hash)
    if state_hash is not None:
        expected = result.state_hash or saved_export_state_hash(result)
        if state_hash != expected:
            raise HTTPException(
                status_code=409,
                detail="Saved project state is out of date with your editor. Please save again before exporting.",
            )
    return result


def build_live_export_result(file_hash: str, req: LiveExportStateRequest) -> ImportResult:
    """Apply unsaved client settings/steps onto cached STEP geometry for live preview."""
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    hydrate_fn = main_attr("_hydrate_project_result", None)
    raw_result = raw_fn(file_hash)
    proj_path = resolve_proj_path(raw_result, file_hash)
    if callable(hydrate_fn):
        saved = hydrate_fn(raw_result, proj_path)
    else:
        from ..projects.store import hydrate_project_result
        saved = hydrate_project_result(raw_result, proj_path)
    eff_settings = req.settings or saved.settings
    if req.variant_id and req.settings is None:
        bv = next((v for v in (saved.build_variants or []) if v.variant_id == req.variant_id), None)
        if bv is not None:
            eff_settings = variant_effective_settings(eff_settings, bv)
    hydrated = apply_up_axis_to_result(
        raw_result.model_copy(update={"project_file_path": saved.project_file_path}),
        eff_settings.up_axis,
    )
    eff_settings = eff_settings.model_copy(
        update={
            "up_axis_suggested": raw_result.settings.up_axis_suggested or suggest_up_axis(raw_result.tree)
        }
    )
    hydrated.settings = eff_settings
    hydrated.units = eff_settings.units
    hydrated.assembly_name = eff_settings.assembly_name_override or raw_result.raw_assembly_name or raw_result.assembly_name
    hydrated.steps = recompute_step_boms(req.steps, hydrated.tree) if req.steps else saved.steps
    if req.clear_recorded_sequence:
        hydrated.recorded_sequence = None
    elif req.recorded_sequence is not None:
        hydrated.recorded_sequence = RecordedSequence(
            steps=recompute_step_boms(req.recorded_sequence.steps, hydrated.tree),
            base_unit_id=req.recorded_sequence.base_unit_id,
            base_instance_path=req.recorded_sequence.base_instance_path,
            updated_at=req.recorded_sequence.updated_at or (saved.recorded_sequence.updated_at if saved.recorded_sequence else None),
            raw_steps=(
                recompute_step_boms(req.recorded_sequence.raw_steps, hydrated.tree)
                if req.recorded_sequence.raw_steps
                else (saved.recorded_sequence.raw_steps if saved.recorded_sequence else [])
            ),
            raw_steps_ref=req.recorded_sequence.raw_steps_ref or (saved.recorded_sequence.raw_steps_ref if saved.recorded_sequence else None),
            provenance=req.recorded_sequence.provenance or (saved.recorded_sequence.provenance if saved.recorded_sequence else None),
        )
    elif req.sequence_source == "recorded":
        hydrated.recorded_sequence = (
            saved.recorded_sequence
            if (saved.recorded_sequence and saved.recorded_sequence.steps)
            else RecordedSequence(
                steps=hydrated.steps,
                updated_at=saved.recorded_sequence.updated_at if saved.recorded_sequence else None,
                raw_steps=saved.recorded_sequence.raw_steps if saved.recorded_sequence else [],
                provenance=saved.recorded_sequence.provenance if saved.recorded_sequence else None,
            )
        )
    else:
        hydrated.recorded_sequence = saved.recorded_sequence
    hydrated.state_hash = compute_step_state_hash(
        hydrated.tree,
        (
            hydrated.recorded_sequence.steps
            if req.sequence_source == "recorded" and hydrated.recorded_sequence and hydrated.recorded_sequence.steps
            else hydrated.steps
        ),
        hydrated.settings,
        variant_id=req.variant_id or saved.active_variant_id,
        sequence_source=req.sequence_source,
    )
    return hydrated
