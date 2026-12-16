"""Build variant CRUD and comparison endpoints."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Optional
import uuid

from fastapi import APIRouter, HTTPException

from ..core.config import CACHE_DIR
from ..core.runtime import main_attr
from ..project_migration import recompute_step_boms
from ..projects.store import (
    get_hash_lock,
    hydrate_project_result,
    load_raw_cached_result,
    validate_file_hash,
)
from ..projects.variants import (
    compute_variant_comparison,
    persist_project_variants,
    variant_effective_settings,
)
from ..schemas.project import BuildVariant
from ..schemas.requests import BuildVariantCreateRequest, BuildVariantUpdateRequest
from ..simulator import compute_simulation_badge, load_simulation_report

router = APIRouter()


@router.get("/api/project/{file_hash}/variants")
def list_build_variants(file_hash: str):
    """List build variants for a project alongside computed simulation badges."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
    current = main_attr("_hydrate_project_result", hydrate_project_result)(raw_result, proj_path)
    badges: dict[str, dict] = {}
    for bv in current.build_variants:
        rep = load_simulation_report(cache_dir, file_hash, variant_id=bv.variant_id)
        if rep is None and bv.is_baseline:
            rep = load_simulation_report(cache_dir, file_hash, variant_id=None)
        eff_settings = variant_effective_settings(current.settings, bv)
        badge = compute_simulation_badge(
            current.tree,
            bv.steps or current.steps,
            eff_settings,
            rep,
            variant_id=bv.variant_id,
        )
        badges[bv.variant_id] = badge.model_dump()
    return {
        "build_variants": [v.model_dump() for v in current.build_variants],
        "active_variant_id": current.active_variant_id,
        "badges": badges,
    }


@router.post("/api/project/{file_hash}/variants")
def create_build_variant(file_hash: str, req: BuildVariantCreateRequest):
    """Create a new build variant branched from baseline, duplicate, or empty."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    with get_hash_lock(validate_file_hash(file_hash)):
        raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
        current = main_attr("_hydrate_project_result", hydrate_project_result)(raw_result, proj_path)
        variants = list(current.build_variants)
        now_iso = datetime.now(timezone.utc).isoformat()
        vid = f"var_{uuid.uuid4().hex[:8]}"
        src_bv: Optional[BuildVariant] = None
        if req.source_mode == "baseline":
            src_bv = next((v for v in variants if v.is_baseline), None)
        elif req.source_mode == "duplicate":
            target_src_id = req.source_variant_id or current.active_variant_id
            src_bv = next((v for v in variants if v.variant_id == target_src_id), variants[0] if variants else None)

        clean_name = (req.name or "").strip() or f"Build {len(variants) + 1}"
        if req.source_mode == "empty" or src_bv is None:
            new_bv = BuildVariant(
                variant_id=vid,
                name=clean_name,
                description=req.description.strip(),
                is_baseline=False,
                steps=[],
                raw_steps=[],
                sequence_strategy=current.settings.sequence_strategy,
                category_profile=current.settings.category_profile,
                fastener_order=current.settings.fastener_order,
                line_axis=current.settings.line_axis,
                exposure_band_margin=current.settings.exposure_band_margin,
                include_subassemblies=current.settings.include_subassemblies,
                created_at=now_iso,
                updated_at=now_iso,
            )
        else:
            new_bv = src_bv.model_copy(
                update={
                    "variant_id": vid,
                    "name": clean_name,
                    "description": req.description.strip() or f"Branched from {src_bv.name}",
                    "is_baseline": False,
                    "steps": [s.model_copy(deep=True) for s in src_bv.steps],
                    "raw_steps": [s.model_copy(deep=True) for s in src_bv.raw_steps],
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )
        variants.append(new_bv)
        next_active = vid if req.set_active else (current.active_variant_id or vid)
        hydrated = persist_project_variants(raw_result, proj_path, current, variants, next_active)
        return {"variant": new_bv.model_dump(), "result": hydrated.model_dump()}


@router.get("/api/project/{file_hash}/variants/compare")
def compare_build_variants(file_hash: str, a: str, b: str):
    """Compare two build variants and return moved parts, direction diffs, and Kendall-tau metrics."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
    proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
    current = main_attr("_hydrate_project_result", hydrate_project_result)(raw_result, proj_path)
    return compute_variant_comparison(current, file_hash, a, b)


@router.patch("/api/project/{file_hash}/variants/{variant_id}")
def update_build_variant(file_hash: str, variant_id: str, req: BuildVariantUpdateRequest):
    """Update build variant metadata, solver overrides, or steps."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    with get_hash_lock(validate_file_hash(file_hash)):
        raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
        current = main_attr("_hydrate_project_result", hydrate_project_result)(raw_result, proj_path)
        variants = list(current.build_variants)
        idx = next((i for i, v in enumerate(variants) if v.variant_id == variant_id), None)
        if idx is None:
            raise HTTPException(status_code=404, detail=f"Variant '{variant_id}' not found")
        bv = variants[idx]
        updates: dict = {"updated_at": datetime.now(timezone.utc).isoformat()}
        for field in (
            "name",
            "description",
            "raw_steps",
            "provenance",
            "sequence_strategy",
            "category_profile",
            "fastener_order",
            "line_axis",
            "exposure_band_margin",
            "role_overrides",
            "sequence_constraints",
            "included_subassembly_ids",
            "include_subassemblies",
        ):
            val = getattr(req, field)
            if val is not None:
                updates[field] = val.strip() if isinstance(val, str) and field in {"name", "description"} else val
        if req.steps is not None:
            updates["steps"] = recompute_step_boms(req.steps, current.tree)
        variants[idx] = bv.model_copy(update=updates)
        next_active = variant_id if req.set_active else (current.active_variant_id or variant_id)
        hydrated = persist_project_variants(raw_result, proj_path, current, variants, next_active)
        return {"variant": variants[idx].model_dump(), "result": hydrated.model_dump()}


@router.delete("/api/project/{file_hash}/variants/{variant_id}")
def delete_build_variant(file_hash: str, variant_id: str):
    """Delete a build variant and its persisted simulation report."""
    cache_dir = main_attr("CACHE_DIR", CACHE_DIR)
    with get_hash_lock(validate_file_hash(file_hash)):
        raw_result = main_attr("_load_raw_cached_result", load_raw_cached_result)(file_hash)
        proj_path = Path(raw_result.project_file_path) if raw_result.project_file_path else (cache_dir / file_hash / "project.json")
        current = main_attr("_hydrate_project_result", hydrate_project_result)(raw_result, proj_path)
        variants = list(current.build_variants)
        if len(variants) <= 1:
            raise HTTPException(status_code=400, detail="Cannot delete the last remaining build variant.")
        remaining = [v for v in variants if v.variant_id != variant_id]
        if len(remaining) == len(variants):
            raise HTTPException(status_code=404, detail=f"Variant '{variant_id}' not found")
        sim_path = cache_dir / file_hash / f"sim_report_{re.sub(r'[^a-zA-Z0-9_-]', '_', variant_id)}.json"
        sim_path.unlink(missing_ok=True)
        next_active = (
            remaining[0].variant_id
            if current.active_variant_id == variant_id or not current.active_variant_id
            else current.active_variant_id
        )
        hydrated = persist_project_variants(raw_result, proj_path, current, remaining, next_active)
        return {"deleted": variant_id, "result": hydrated.model_dump()}
