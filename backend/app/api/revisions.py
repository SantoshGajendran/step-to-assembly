"""CAD revision diff preview and recorded-sequence carry-over routes."""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from fastapi import APIRouter

from ..cad.geometry_utils import collect_leaves
from ..core.config import CACHE_DIR
from ..core.io_utils import atomic_write_text
from ..core.runtime import main_attr
from ..project_migration import (
    CURRENT_PROJECT_SCHEMA_VERSION,
    apply_up_axis_to_result,
    ensure_build_variants,
    match_recorded_sequence,
    recompute_step_boms,
    rotate_cameras_dict,
    rotate_project_state,
    rotate_steps_by_matrix,
    rotation_matrix_for_up_axis,
)
from ..projects.store import (
    get_hash_lock,
    hydrate_project_result,
    load_cached_result,
    load_raw_cached_result,
    resolve_proj_path,
    rotate_draft_backup,
    validate_file_hash,
    write_project_summary,
)
from ..schemas.project import BuildVariant, ProjectFile
from ..schemas.requests import RevisionCarryoverRequest
from ..schemas.sequencing import RecordedSequence

router = APIRouter()


def _prepare_revision_carryover(file_hash: str, source_hash: str):
    raw_fn = main_attr("_load_raw_cached_result", load_raw_cached_result)
    cached_fn = main_attr("_load_cached_result", load_cached_result)
    target_raw = raw_fn(file_hash)
    source = cached_fn(source_hash)
    src_rec = source.recorded_sequence or RecordedSequence(steps=source.steps)
    target_for_src_axis = apply_up_axis_to_result(target_raw, source.settings.up_axis)
    matched_rec, report = match_recorded_sequence(target_for_src_axis.tree, src_rec)

    valid_keys: set[str] = set()
    for leaf in collect_leaves(target_for_src_axis.tree):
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


@router.post("/api/project/{file_hash}/revision-diff")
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


@router.post("/api/project/{file_hash}/revision-carryover")
def carryover_from_revision(file_hash: str, req: RevisionCarryoverRequest):
    """Carry over recorded steps, metadata, roles, cameras, and branding from an older STEP revision."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    hydrate_fn = main_attr("_hydrate_project_result", hydrate_project_result)
    with get_hash_lock(validate_file_hash(file_hash)):
        target_raw, source, matched_rec, report, carried_item_numbers, affected_steps = _prepare_revision_carryover(
            file_hash, req.source_hash
        )
        proj_path = resolve_proj_path(target_raw, file_hash)
        existing = hydrate_fn(target_raw, proj_path)
        target_for_carried_axis = apply_up_axis_to_result(target_raw, source.settings.up_axis)
        # `source` is already hydrated into `source.settings.up_axis` — never double-rotate its cameras.
        carried_settings = source.settings.model_copy(
            update={
                "up_axis_suggested": existing.settings.up_axis_suggested,
                "item_numbers": carried_item_numbers,
            }
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        aligned_baseline_steps, _, _, _ = rotate_project_state(
            from_up=target_raw.settings.up_axis,
            to_up=source.settings.up_axis,
            tree=target_for_carried_axis.tree,
            steps=target_raw.steps,
            rotate_cameras=False,
        )
        raw_variants, _ = ensure_build_variants(
            steps=aligned_baseline_steps,
            recorded_sequence=matched_rec,
            settings=carried_settings,
            build_variants=list(existing.build_variants),
            active_variant_id=existing.active_variant_id,
        )
        _, _, rotated_variants, _ = rotate_project_state(
            from_up=existing.settings.up_axis,
            to_up=source.settings.up_axis,
            tree=target_for_carried_axis.tree,
            build_variants=raw_variants,
            rotate_cameras=False,
        )
        variants: list[BuildVariant] = [
            bv.model_copy(update={"updated_at": now_iso})
            if source.settings.up_axis != existing.settings.up_axis
            else bv
            for bv in rotated_variants
        ]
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
            steps=aligned_baseline_steps,
            recorded_sequence=matched_rec,
            build_variants=variants,
            active_variant_id=active_vid,
            settings=carried_settings,
            up_axis_at_save=carried_settings.up_axis,
            updated_at=now_iso,
        )
        atomic_write_text(proj_path, pf.model_dump_json(indent=2))
        rotate_draft_backup(cache_dir / file_hash, remove_active=True)
        main_attr("_write_project_summary", write_project_summary)(file_hash)
        hydrated = hydrate_fn(target_raw, proj_path)
    return {
        "result": hydrated.model_dump(),
        "report": report.model_dump(),
        "affected_steps": affected_steps,
    }
