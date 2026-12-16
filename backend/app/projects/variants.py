"""Build variant context resolution, persistence, and comparison helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from fastapi import HTTPException

from ..core.config import CACHE_DIR
from ..core.io_utils import atomic_write_text
from ..core.runtime import main_attr
from ..project_migration import CURRENT_PROJECT_SCHEMA_VERSION, recompute_step_boms
from ..schemas.project import BuildVariant, ImportResult, ProjectFile, ProjectSettings
from ..schemas.sequencing import AssemblyStep, RecordedSequence, StepPart
from ..sequence_engine import _compute_kendall_tau_distance
from ..simulator import compute_simulation_badge, load_simulation_report


def variant_effective_settings(
    base_settings: ProjectSettings,
    variant: Optional[BuildVariant],
) -> ProjectSettings:
    """Overlay build-variant solver settings onto base project settings."""
    if variant is None:
        return base_settings
    updates: dict = {
        "sequence_strategy": variant.sequence_strategy,
        "category_profile": variant.category_profile,
        "fastener_order": variant.fastener_order,
        "line_axis": variant.line_axis,
        "exposure_band_margin": variant.exposure_band_margin,
        "include_subassemblies": variant.include_subassemblies,
    }
    if variant.role_overrides is not None:
        updates["role_overrides"] = dict(variant.role_overrides)
    if variant.sequence_constraints is not None:
        updates["sequence_constraints"] = list(variant.sequence_constraints)
    if variant.included_subassembly_ids is not None:
        updates["included_subassembly_ids"] = list(variant.included_subassembly_ids)
    return base_settings.model_copy(update=updates)


def resolve_variant_context(
    result: ImportResult,
    variant_id: Optional[str] = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
) -> tuple[Optional[BuildVariant], list[AssemblyStep], ProjectSettings, Literal["automatic", "recorded"]]:
    """Resolve the active variant, its steps, effective settings, and canonical sequence source."""
    variants = list(getattr(result, "build_variants", []) or [])
    chosen: Optional[BuildVariant] = None
    if variant_id:
        chosen = next((v for v in variants if v.variant_id == variant_id), None)
    if chosen is not None:
        eff_settings = variant_effective_settings(result.settings, chosen)
        if chosen.is_baseline:
            return chosen, list(chosen.steps or result.steps), eff_settings, "automatic"
        return chosen, list(chosen.steps), eff_settings, "recorded"
    if sequence_source == "recorded" and result.recorded_sequence and result.recorded_sequence.steps:
        active_bv = next((v for v in variants if v.variant_id == result.active_variant_id and not v.is_baseline), None)
        return active_bv, list(result.recorded_sequence.steps), variant_effective_settings(result.settings, active_bv), "recorded"
    baseline_bv = next((v for v in variants if v.is_baseline), None)
    return baseline_bv, list(result.steps), result.settings, "automatic"


def persist_project_variants(
    raw_result: ImportResult,
    proj_path: Path,
    current: ImportResult,
    variants: list[BuildVariant],
    active_variant_id: str,
) -> ImportResult:
    """Persist build variants onto project.json, update summary sidecar, and return hydrated result."""
    now_iso = datetime.now(timezone.utc).isoformat()
    active_bv = next((v for v in variants if v.variant_id == active_variant_id), variants[0] if variants else None)
    baseline_bv = next((v for v in variants if v.is_baseline), None)
    rec_seq = current.recorded_sequence
    if active_bv is not None and not active_bv.is_baseline:
        rec_seq = RecordedSequence(
            steps=recompute_step_boms(active_bv.steps, current.tree),
            base_unit_id=rec_seq.base_unit_id if rec_seq else None,
            base_instance_path=rec_seq.base_instance_path if rec_seq else None,
            updated_at=active_bv.updated_at or now_iso,
            raw_steps=recompute_step_boms(active_bv.raw_steps, current.tree) if active_bv.raw_steps else [],
            provenance=active_bv.provenance,
        )
    pf = ProjectFile(
        schema_version=CURRENT_PROJECT_SCHEMA_VERSION,
        file_hash=raw_result.file_hash,
        filename=raw_result.filename,
        steps=baseline_bv.steps if baseline_bv else current.steps,
        recorded_sequence=rec_seq,
        build_variants=variants,
        active_variant_id=active_variant_id,
        settings=variant_effective_settings(current.settings, active_bv),
        up_axis_at_save=current.settings.up_axis,
        updated_at=now_iso,
    )
    proj_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(proj_path, pf.model_dump_json(indent=2))
    write_summary_fn = main_attr("_write_project_summary", None)
    if callable(write_summary_fn):
        write_summary_fn(raw_result.file_hash)
    hydrate_fn = main_attr("_hydrate_project_result", None)
    if callable(hydrate_fn):
        return hydrate_fn(raw_result, proj_path)
    from .store import hydrate_project_result
    return hydrate_project_result(raw_result, proj_path)


def compute_variant_comparison(current: ImportResult, file_hash: str, a: str, b: str) -> dict:
    """Compute Kendall-tau rank delta, moved parts, and install direction diffs between two variants."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    var_a = next((v for v in current.build_variants if v.variant_id == a), None)
    var_b = next((v for v in current.build_variants if v.variant_id == b), None)
    if var_a is None or var_b is None:
        raise HTTPException(status_code=404, detail="One or both comparison variants not found")

    def _unit_positions(steps_list: list[AssemblyStep]) -> tuple[list[str], dict[str, tuple[int, StepPart]], set[str]]:
        order: list[str] = []
        pos_map: dict[str, tuple[int, StepPart]] = {}
        leaves: set[str] = set()
        for st in steps_list:
            for sp in st.parts:
                order.append(sp.unit_id)
                pos_map[sp.unit_id] = (st.step_number, sp)
                leaves.update(sp.leaf_ids)
        return order, pos_map, leaves

    order_a, pos_a, leaves_a = _unit_positions(var_a.steps)
    order_b, pos_b, leaves_b = _unit_positions(var_b.steps)
    kt = _compute_kendall_tau_distance(order_a, order_b)

    moved_parts: list[dict] = []
    direction_diffs: list[dict] = []
    for uid in sorted(set(pos_a.keys()) | set(pos_b.keys())):
        pa = pos_a.get(uid)
        pb = pos_b.get(uid)
        if pa is not None and pb is not None:
            sa, spa = pa
            sb, spb = pb
            if sa != sb:
                moved_parts.append({
                    "unit_id": uid,
                    "part_no": spa.part_no,
                    "from_step": sa,
                    "to_step": sb,
                })
            da = [round(float(x), 3) for x in (spa.remove_dir or [0.0, 1.0, 0.0])]
            db = [round(float(x), 3) for x in (spb.remove_dir or [0.0, 1.0, 0.0])]
            if any(abs(da[k] - db[k]) > 0.05 for k in range(3)):
                direction_diffs.append({
                    "unit_id": uid,
                    "part_no": spa.part_no,
                    "dir_a": da,
                    "dir_b": db,
                })
        elif pa is not None:
            moved_parts.append({
                "unit_id": uid,
                "part_no": pa[1].part_no,
                "from_step": pa[0],
                "to_step": None,
            })
        elif pb is not None:
            moved_parts.append({
                "unit_id": uid,
                "part_no": pb[1].part_no,
                "from_step": None,
                "to_step": pb[0],
            })

    def _variant_meta(bv: BuildVariant, leaf_set: set[str]) -> dict:
        rep = load_simulation_report(cache_dir, file_hash, variant_id=bv.variant_id)
        if rep is None and bv.is_baseline:
            rep = load_simulation_report(cache_dir, file_hash, variant_id=None)
        eff_s = variant_effective_settings(current.settings, bv)
        badge = compute_simulation_badge(current.tree, bv.steps, eff_s, rep, variant_id=bv.variant_id)
        prov = bv.provenance
        return {
            "variant_id": bv.variant_id,
            "name": bv.name,
            "is_baseline": bv.is_baseline,
            "strategy_used": (prov.run_spec.resolved_strategy or prov.run_spec.requested_strategy) if prov else bv.sequence_strategy,
            "strategy_conformance": prov.strategy_conformance if prov else ("baseline" if bv.is_baseline else "legacy_unknown"),
            "step_count": len(bv.steps),
            "covered_leaves": len(leaf_set),
            "unresolved_count": sum(1 for st in bv.steps for p in st.parts if not p.collision_free),
            "sim_badge": badge.model_dump(),
        }

    return {
        "variant_a": _variant_meta(var_a, leaves_a),
        "variant_b": _variant_meta(var_b, leaves_b),
        "kendall_tau_distance": kt["distance"],
        "kendall_tau_pairs": kt["pairs"],
        "kendall_tau_normalized": round(float(kt["normalized"]), 4),
        "step_count_delta": len(var_b.steps) - len(var_a.steps),
        "moved_parts": moved_parts,
        "direction_diffs": direction_diffs,
    }
