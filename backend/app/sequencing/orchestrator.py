"""Sequencing submodule: orchestrator."""

from __future__ import annotations

import hashlib
import inspect
import itertools
import json
import logging
import math
import os
import re
import sys
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np
import trimesh

from ..models import (
    AssemblyNode,
    AssemblyStep,
    JointSpec,
    MountingTree,
    MountingTreeNode,
    ProjectSettings,
    PrecedenceDAG,
    PrecedenceEdge,
    SequenceConstraint,
    StepPart,
    UpAxisChoice,
    atomic_write_text,
)
from ..step_parser import PARSER_VERSION
from ..u3d_writer import decimate_mesh_to
from ..sequence_scorer import score_candidate

_LOGGER = logging.getLogger(__name__)


def _facade_override(name: str, default):
    for mod_name in ("app.sequence_engine", "backend.app.sequence_engine"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return default

from .classifiers import _classify_all_units, _detect_assembly_patterns, _detect_joints_from_geometry, _infer_category_profile, _select_base_anchor
from .core import ENABLED_STRATEGIES, _STRATEGY_LABELS, _collect_leaves, _compute_effort_metrics, _get_cached_solver_context, _prepare_solver_context, _sequence_coverage, _sequence_signature, _up_vector
from .dag import _apply_sequence_constraints, _build_support_dag, build_precedence_dag
from .mounting_tree import build_mounting_tree, extract_hierarchical_subassembly_plans, solve_mounting_tree_sequence
from .hierarchical import select_safe_hierarchical_groups
from .repair import diagnose_and_fix_sequence
from .replay import compute_manual_correction_diff, replay_strategy_conformance
from .strategies.beam import _solve_beam_sequence
from .strategies.disassembly import _solve_disassembly_sequence
from .strategies.forward import _solve_forward_strategy


def generate_assembly_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    max_parts_per_step: int = 8,
    min_parts_per_step: int = 3,
    contact_tol_mm: float = 2.0,
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> list[dict]:
    """Compute physically valid base-to-top assembly sequence from geometry, contact graph & settings."""
    suppressed = set(settings.suppressed_leaf_ids) if settings is not None else set()
    units = [u for u in tree.children if not (suppressed and {l.id for l in _collect_leaves(u)}.issubset(suppressed))]
    if not units:
        return []
    eff_tol = float(settings.tolerance_mm) if settings is not None else float(contact_tol_mm)
    eff_max = int(settings.max_parts_per_step) if settings is not None else int(max_parts_per_step)
    eff_min = int(settings.min_parts_per_step) if settings is not None else int(min_parts_per_step)
    eff_up = up_axis or (settings.up_axis if settings is not None else "+Y")
    up_vec = _up_vector(eff_up)

    if cancel_check and cancel_check():
        raise RuntimeError("STEP import cancelled by user.")
    ctx = _prepare_solver_context(
        units,
        cache_dir,
        file_hash,
        glb_files,
        eff_tol,
        up_vec,
        cache_cg=True,
        cancel_check=cancel_check,
    )
    steps = _solve_disassembly_sequence(
        units,
        ctx,
        min_parts_per_step=eff_min,
        max_parts_per_step=eff_max,
        tolerance_mm=eff_tol,
        sequence_constraints=(getattr(settings, "sequence_constraints", None) if settings is not None else None),
        role_overrides=(getattr(settings, "role_overrides", None) if settings is not None else None),
        anchor_unit_id=(getattr(settings, "anchor_unit_id", None) if settings is not None else None),
        anchor_instance_path=(getattr(settings, "anchor_instance_path", None) if settings is not None else None),
        anchor_part_no=(getattr(settings, "anchor_part_no", None) if settings is not None else None),
        start_step_num=1,
        step_source="auto",
        cancel_check=cancel_check,
    )
    if len(steps) == 1 and sum(len(step["parts"]) for step in steps) >= 6:
        source_step = steps[0]
        parts = list(source_step["parts"])
        split_count = 2
        base_size, remainder = divmod(len(parts), split_count)
        split_steps: list[dict] = []
        pos = 0
        for chunk_index in range(split_count):
            chunk_size = base_size + (1 if chunk_index < remainder else 0)
            chunk = parts[pos:pos + chunk_size]
            pos += chunk_size
            split_steps.append({
                **source_step,
                "step_number": chunk_index + 1,
                "title": f"Step {chunk_index + 1}",
                "parts": chunk,
                "bom": [],
                "source": "auto",
            })
        return split_steps
    return steps


def generate_auto_recorded_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    existing_steps: list[AssemblyStep],
    mode: Literal["full", "remaining", "selection"] = "remaining",
    granularity: Literal["units", "leaves"] = "units",
    max_parts_per_step: int = 8,
    min_parts_per_step: int = 3,
    contact_tol_mm: float = 2.0,
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    selected_step_numbers: Optional[list[int]] = None,
    strategy: Optional[Literal["auto", "beam", "outside_in", "bottom_up", "inside_out", "subassembly_first", "axial_stack", "exposure_peel", "line_sweep", "mounting_tree_dfs", "mounting_tree_bfs"]] = None,
    category_profile: Optional[Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"]] = None,
    fastener_order: Optional[Literal["after_host", "batch_end"]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    score_cb: Optional[Callable[[list[dict], Optional[str]], None]] = None,
    stop_use_best_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """
    Server-side dynamic Auto-Recorder for Record Mode & Unified Workbench.
    - `full`: regenerates full sequence (blocked if any step is locked). Supports multi-strategy `auto` scoreboard.
    - `remaining`: preserves existing steps and appends unsequenced units using selected strategy.
    - `selection`: regenerates unlocked contiguous `selected_step_numbers` with selected strategy and splices cleanly.
    """
    if mode == "full" and any(step.locked for step in existing_steps):
        raise ValueError("Full Auto-Record would overwrite locked steps; unlock them first.")

    selected_nums = set(selected_step_numbers or [])
    if mode == "selection":
        if not selected_nums:
            raise ValueError("Select at least one unlocked step to re-run.")
        matching_steps = [st for st in existing_steps if st.step_number in selected_nums]
        if not matching_steps:
            raise ValueError("No matching steps found for selection.")
        if all(st.locked for st in matching_steps):
            raise ValueError("Selected steps are all locked; unlock them before re-running Auto-Record.")
        sel_indices = [
            i
            for i, st in enumerate(existing_steps)
            if st.step_number in selected_nums and not st.locked
        ]
        if sel_indices and any(
            not (existing_steps[i].step_number in selected_nums and not existing_steps[i].locked)
            for i in range(sel_indices[0], sel_indices[-1] + 1)
        ):
            raise ValueError(
                "Please select a contiguous range of unlocked steps to re-run Auto-Record."
            )

    if progress_cb:
        progress_cb(5.0, "Preparing geometry & contact graph")

    suppressed = set(settings.suppressed_leaf_ids) if settings is not None else set()
    if granularity == "leaves":
        units = [l for l in _collect_leaves(tree) if l.id not in suppressed]
    else:
        units = [u for u in tree.children if not ({l.id for l in _collect_leaves(u)}.issubset(suppressed))]
    if not units:
        return {
            "steps": [],
            "support_warnings": [],
            "interlock_warnings": [],
            "diagnostics": [],
            "raw_warnings_count": 0,
            "accepted_manual_count": 0,
            "unresolved_count": 0,
            "selected_strategy": "outside_in",
            "strategy_scores": [],
            "rung_summary": [],
            "mounting_tree": None,
        }

    eff_tol = float(settings.tolerance_mm) if settings is not None else float(contact_tol_mm)
    eff_max = int(settings.max_parts_per_step) if settings is not None else int(max_parts_per_step)
    eff_min = int(settings.min_parts_per_step) if settings is not None else int(min_parts_per_step)
    eff_up = up_axis or (settings.up_axis if settings is not None else "+Y")
    eff_strategy = strategy or (settings.sequence_strategy if settings is not None else "auto")
    eff_profile = category_profile or (settings.category_profile if settings is not None else "generic")
    eff_fastener_order = fastener_order or (settings.fastener_order if settings is not None else "after_host")

    prefix_steps: list[AssemblyStep] = []
    suffix_steps: list[AssemblyStep] = []
    preserved_steps: list[AssemblyStep] = []
    prefix_leaf_ids: set[str] = set()
    suffix_leaf_ids: set[str] = set()
    target_leaf_ids: set[str] = set()
    sequenced_leaf_ids: set[str] = set()

    if mode == "selection" and existing_steps:
        seen_target_slot = False
        for st in existing_steps:
            if not st.parts:
                continue
            if st.step_number in selected_nums and not st.locked:
                seen_target_slot = True
                for sp in st.parts:
                    target_leaf_ids.update(sp.leaf_ids)
                continue
            kept = st.model_copy(update={"source": st.source or "manual"})
            lids = [lid for sp in kept.parts for lid in sp.leaf_ids]
            if not seen_target_slot:
                prefix_steps.append(kept)
                prefix_leaf_ids.update(lids)
            else:
                suffix_steps.append(kept)
                suffix_leaf_ids.update(lids)
        preserved_steps = [*prefix_steps, *suffix_steps]
        sequenced_leaf_ids = prefix_leaf_ids | suffix_leaf_ids
    elif mode == "remaining" and existing_steps:
        for st in existing_steps:
            if st.parts:
                preserved_steps.append(st.model_copy(update={"source": st.source or "manual"}))
                for sp in st.parts:
                    sequenced_leaf_ids.update(sp.leaf_ids)
        prefix_steps = preserved_steps
        prefix_leaf_ids = set(sequenced_leaf_ids)

    # Split partially-sequenced subassemblies so already-sequenced leaves are never duplicated in `remaining`
    if granularity != "leaves" and sequenced_leaf_ids:
        expanded_units: list[AssemblyNode] = []
        for u in units:
            u_leaves_list = _collect_leaves(u)
            u_lids = {l.id for l in u_leaves_list}
            overlap = u_lids & sequenced_leaf_ids
            if overlap and len(overlap) < len(u_lids):
                expanded_units.extend([l for l in u_leaves_list if l.id not in suppressed])
            else:
                expanded_units.append(u)
        units = expanded_units

    units, ctx = _get_cached_solver_context(
        units, cache_dir, file_hash, glb_files, eff_tol, eff_up,
        build_axis=(settings.build_axis if settings is not None else None),
        cancel_check=cancel_check,
        progress_cb=progress_cb,
    )

    mesh_cache, intersector_cache, boxes, centers, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, principal_axes = ctx
    if progress_cb:
        progress_cb(13.0, "Classifying parts & support graph")
    anchor_idx = _select_base_anchor(
        geom,
        adj,
        set(range(len(units))),
        units=units,
        anchor_unit_id=(settings.anchor_unit_id if settings is not None else None),
        anchor_instance_path=(settings.anchor_instance_path if settings is not None else None),
        anchor_part_no=(settings.anchor_part_no if settings is not None else None),
    )
    tiers, _ = _classify_all_units(
        geom,
        adj,
        encloses,
        enclosed_by,
        eff_tol,
        anchor_idx,
        units=units,
        role_overrides=(settings.role_overrides if settings is not None else None),
    )
    holders, holds = _build_support_dag(
        geom,
        adj,
        tiers,
        anchor_idx,
        eff_tol,
    )
    if progress_cb:
        progress_cb(15.0, "Detecting joints & assembly patterns")
    mounting_joints = _detect_joints_from_geometry(
        units,
        ctx,
        getattr(settings, "joints", None) if settings is not None else None,
    )
    detected_patterns = _detect_assembly_patterns(
        units,
        ctx,
        joints=mounting_joints,
        tiers=tiers,
        anchor_idx=anchor_idx,
    )
    if eff_profile == "generic":
        eff_profile = _infer_category_profile(units, geom, adj, tiers, detected_patterns)
    if progress_cb:
        progress_cb(18.0, "Building mounting tree")
    mounting_tree = build_mounting_tree(
        units,
        ctx,
        anchor_idx,
        holders,
        mounting_joints,
        settings,
    )

    fixed_obstacles: set[int] = set()
    active_subset: set[int] = set()
    unit_idx_by_leaf: dict[str, int] = {}
    for idx, u in enumerate(units):
        u_leaves = {l.id for l in _collect_leaves(u)}
        for lid in u_leaves:
            unit_idx_by_leaf[lid] = idx
        if mode == "selection":
            if u_leaves and (u_leaves & target_leaf_ids) and not (u_leaves.issubset(sequenced_leaf_ids)):
                active_subset.add(idx)
            elif u_leaves and u_leaves.issubset(prefix_leaf_ids):
                fixed_obstacles.add(idx)
        else:
            if u_leaves and u_leaves.issubset(sequenced_leaf_ids):
                fixed_obstacles.add(idx)
            else:
                active_subset.add(idx)

    if fixed_obstacles and settings is not None and settings.sequence_constraints:
        raise ValueError(
            "Sequence rules require Full Auto-Record while existing steps are preserved. "
            "Unlock or clear the current sequence, then run Full Auto-Record."
        )

    if settings is not None and settings.sequence_constraints:
        _apply_sequence_constraints(units, holders, holds, list(settings.sequence_constraints))

    eff_constraints = (
        list(settings.sequence_constraints) + list(getattr(settings, "learned_rules", []) or [])
        if settings is not None
        else []
    )
    start_step_num = (len(prefix_steps) + 1) if mode == "selection" else (len(preserved_steps) + 1)

    shared_strat_cache: dict = {}
    safe_hierarchical_groups: list[list[int]] = []
    fallback_hierarchical_groups: list[list[int]] = []
    if mounting_tree is not None and active_subset:
        try:
            mt_plans_res = extract_hierarchical_subassembly_plans(
                units,
                ctx,
                mounting_tree,
                tiers,
                joints=mounting_joints,
                patterns=detected_patterns,
                tolerance_mm=eff_tol,
            )
            shared_strat_cache["mt_plans"] = mt_plans_res
            cand_groups = [
                list(p.get("unit_indices") or [])
                for p in (mt_plans_res[0] if isinstance(mt_plans_res, tuple) else mt_plans_res)
                if isinstance(p, dict) and p.get("unit_indices")
            ]
            safe_hierarchical_groups, fallback_hierarchical_groups = select_safe_hierarchical_groups(
                cand_groups,
                len(units),
                ctx,
                tolerance_mm=eff_tol,
                min_units_for_hierarchy=24,
            )
            shared_strat_cache["safe_hierarchical_groups"] = safe_hierarchical_groups
        except Exception as exc:
            _LOGGER.warning("Failed to extract hierarchical subassembly plans: %s", exc)

    def _run_one_strategy(
        strat_id: str,
        prog_cb=None,
        time_budget_s: Optional[float] = None,
        local_cache: Optional[dict] = None,
        strat_cancel_check: Optional[Callable[[], bool]] = None,
    ) -> list[dict]:
        eff_cancel = strat_cancel_check if strat_cancel_check is not None else cancel_check
        if strat_id == "beam":
            return _solve_beam_sequence(
                units,
                ctx,
                active_subset=active_subset,
                fixed_obstacles=fixed_obstacles,
                beam_width=4,
                max_checks=6000,
                min_parts_per_step=eff_min,
                max_parts_per_step=eff_max,
                tolerance_mm=eff_tol,
                sequence_constraints=eff_constraints,
                category_profile=eff_profile,
                fastener_order=eff_fastener_order,
                role_overrides=(settings.role_overrides if settings is not None else None),
                anchor_unit_id=(settings.anchor_unit_id if settings is not None else None),
                anchor_instance_path=(settings.anchor_instance_path if settings is not None else None),
                anchor_part_no=(settings.anchor_part_no if settings is not None else None),
                start_step_num=start_step_num,
                step_source="auto",
                settings=settings,
                progress_cb=prog_cb,
                cancel_check=eff_cancel,
                scorer_cache_dir=cache_dir,
                use_mate_axes=bool(getattr(settings, "use_mate_axes", False)) if settings is not None else False,
            )
        if strat_id == "outside_in":
            return _solve_disassembly_sequence(
                units,
                ctx,
                active_subset=active_subset,
                fixed_obstacles=fixed_obstacles,
                min_parts_per_step=eff_min,
                max_parts_per_step=eff_max,
                tolerance_mm=eff_tol,
                sequence_constraints=eff_constraints,
                category_profile=eff_profile,
                fastener_order=eff_fastener_order,
                role_overrides=(settings.role_overrides if settings is not None else None),
                anchor_unit_id=(settings.anchor_unit_id if settings is not None else None),
                anchor_instance_path=(settings.anchor_instance_path if settings is not None else None),
                anchor_part_no=(settings.anchor_part_no if settings is not None else None),
                start_step_num=start_step_num,
                step_source="auto",
                progress_cb=prog_cb,
                cancel_check=eff_cancel,
                use_mate_axes=bool(getattr(settings, "use_mate_axes", False)) if settings is not None else False,
                mate_cache_dir=cache_dir,
            )
        if strat_id in ("mounting_tree_dfs", "mounting_tree_bfs"):
            return solve_mounting_tree_sequence(
                strat_id,
                units,
                ctx,
                mounting_tree,
                holders,
                active_subset=active_subset,
                fixed_obstacles=fixed_obstacles,
                min_parts_per_step=eff_min,
                max_parts_per_step=eff_max,
                tolerance_mm=eff_tol,
                sequence_constraints=eff_constraints,
                role_overrides=(settings.role_overrides if settings is not None else None),
                start_step_num=start_step_num,
                step_source="auto",
                cancel_check=eff_cancel,
                custom_subassembly_groups=(getattr(settings, "custom_subassembly_groups", None) if settings is not None else None),
                joints=mounting_joints,
                patterns=detected_patterns,
                fastener_order=eff_fastener_order,
            )
        return _solve_forward_strategy(
            strat_id,  # type: ignore[arg-type]
            units,
            ctx,
            active_subset=active_subset,
            fixed_obstacles=fixed_obstacles,
            min_parts_per_step=eff_min,
            max_parts_per_step=eff_max,
            tolerance_mm=eff_tol,
            sequence_constraints=eff_constraints,
            category_profile=eff_profile,
            fastener_order=eff_fastener_order,
            line_axis=(settings.line_axis if settings is not None else None),
            exposure_band_margin=(settings.exposure_band_margin if settings is not None else 0.25),
            role_overrides=(settings.role_overrides if settings is not None else None),
            anchor_unit_id=(settings.anchor_unit_id if settings is not None else None),
            anchor_instance_path=(settings.anchor_instance_path if settings is not None else None),
            anchor_part_no=(settings.anchor_part_no if settings is not None else None),
            start_step_num=start_step_num,
            step_source="auto",
            cancel_check=eff_cancel,
            custom_subassembly_groups=(getattr(settings, "custom_subassembly_groups", None) if settings is not None else None),
            patterns=detected_patterns,
            joints=mounting_joints,
            mounting_tree=mounting_tree,
            shared_cache=(local_cache if local_cache is not None else shared_strat_cache),
            time_budget_s=time_budget_s,
            scorer_cache_dir=cache_dir,
            use_mate_axes=bool(getattr(settings, "use_mate_axes", False)) if settings is not None else False,
        )

    strategy_scores: list[dict] = []
    race_ids = [
        "outside_in",
        "bottom_up",
        "exposure_peel",
        "line_sweep",
        "inside_out",
        "subassembly_first",
        "axial_stack",
        "mounting_tree_dfs",
        "mounting_tree_bfs",
    ]
    if len(active_subset) <= 36:
        race_ids.append("beam")
    candidate_strategies: list[str] = [s for s in race_ids if ENABLED_STRATEGIES.get(s, True)]
    eval_settings = (settings.model_copy(update={"sequence_strategy": eff_strategy, "category_profile": eff_profile, "fastener_order": eff_fastener_order}) if settings is not None else None)
    raw_sequence_steps: list[dict] = []

    if eff_strategy == "auto" and active_subset:
        best_rank = None
        best_out = None
        raw_winner_steps: list[dict] = []
        selected_strategy = "outside_in"
        orig_prefix_locks = [bool(s.locked) for s in prefix_steps]
        locked_prefix = [s.model_copy(update={"locked": True}) for s in prefix_steps] if mode == "remaining" else list(prefix_steps)
        tier_by_unit_id = {units[i].id: int(tiers[i]) for i in range(len(units))}
        race_t0 = time.time()
        deterministic_auto = bool(getattr(settings, "deterministic_auto_race", True)) if settings is not None else True
        race_budget_s = 120.0 if deterministic_auto else 18.0
        incomplete_race = False
        race_stop_event = threading.Event()

        def _race_cancel() -> bool:
            return race_stop_event.is_set() or bool(cancel_check and cancel_check())

        def _run_candidate_worker(s_id: str) -> tuple[str, float, list[dict]]:
            c_t0 = time.time()
            rem_b = None if deterministic_auto else max(1.5, race_budget_s - (time.time() - race_t0))
            steps_out = _run_one_strategy(
                s_id,
                time_budget_s=rem_b,
                local_cache=dict(shared_strat_cache),
                strat_cancel_check=_race_cancel,
            )
            return s_id, time.time() - c_t0, steps_out

        if progress_cb:
            progress_cb(20.0, f"Evaluating {len(candidate_strategies)} strategies in parallel")

        max_workers = min(len(candidate_strategies), max(2, os.cpu_count() or 4))
        completed_count = 0
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            fut_to_sid = {pool.submit(_run_candidate_worker, s_id): s_id for s_id in candidate_strategies}
            pending = set(fut_to_sid.keys())
            while pending:
                if cancel_check and cancel_check():
                    race_stop_event.set()
                    raise RuntimeError("Auto-record cancelled by user.")
                if stop_use_best_check and stop_use_best_check() and best_out is not None:
                    race_stop_event.set()
                    incomplete_race = True
                    for fut in pending:
                        skipped_id = fut_to_sid[fut]
                        fut.cancel()
                        strategy_scores.append({
                            "id": skipped_id,
                            "label": _STRATEGY_LABELS.get(skipped_id, skipped_id),
                            "status": "skipped",
                            "termination_reason": "user_stopped_use_best",
                            "elapsed_ms": 0,
                            "warnings": 0,
                            "unresolved_errors": None,
                            "unresolved_warnings": None,
                            "steps": None,
                        })
                    break
                elapsed_s = time.time() - race_t0
                if elapsed_s >= race_budget_s and best_out is not None:
                    race_stop_event.set()
                    incomplete_race = True
                    for fut in pending:
                        skipped_id = fut_to_sid[fut]
                        fut.cancel()
                        strategy_scores.append({
                            "id": skipped_id,
                            "label": _STRATEGY_LABELS.get(skipped_id, skipped_id),
                            "status": "skipped",
                            "termination_reason": "shared_auto_budget_exhausted",
                            "elapsed_ms": int(max(0.0, elapsed_s) * 1000),
                            "warnings": 0,
                            "unresolved_errors": None,
                            "unresolved_warnings": None,
                            "steps": None,
                        })
                    break

                done, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
                for fut in done:
                    s_id = fut_to_sid[fut]
                    completed_count += 1
                    try:
                        _, cand_dt, cand_steps_dicts = fut.result()
                        candidate_elapsed_ms = int(cand_dt * 1000)
                    except Exception as exc:
                        if cancel_check and cancel_check():
                            race_stop_event.set()
                            raise
                        strategy_scores.append({
                            "id": s_id,
                            "label": _STRATEGY_LABELS.get(s_id, s_id),
                            "status": "failed",
                            "termination_reason": str(exc),
                            "elapsed_ms": int((time.time() - race_t0) * 1000),
                            "warnings": 1,
                            "unresolved_errors": 1,
                            "unresolved_warnings": 0,
                            "steps": None,
                        })
                        if score_cb:
                            score_cb(list(strategy_scores), None)
                        continue

                    if progress_cb:
                        pct = 20.0 + (completed_count / max(1, len(candidate_strategies))) * 68.0
                        progress_cb(round(pct, 1), f"Evaluated {_STRATEGY_LABELS.get(s_id, s_id)} ({completed_count}/{len(candidate_strategies)})")

                    cand_combined_dicts = [s.model_dump() for s in locked_prefix] + cand_steps_dicts + [s.model_dump() for s in suffix_steps]
                    for idx_s, s_d in enumerate(cand_combined_dicts, start=1):
                        s_d["step_number"] = idx_s
                    cand_objs = [AssemblyStep(**s_d) for s_d in cand_combined_dicts]
                    omitted, duplicates, unresolved, coverage_diagnostics = _sequence_coverage(
                        units,
                        cand_objs,
                    )
                    coverage_fail = bool(omitted or duplicates or unresolved)
                    eff = _compute_effort_metrics(cand_combined_dicts, coverage_diagnostics, tier_by_unit_id=tier_by_unit_id)
                    unres_err = len([d for d in coverage_diagnostics if d.get("severity") == "error"])
                    unres_warn = sum(1 for st in cand_combined_dicts for sp in st.get("parts", []) if not sp.get("collision_free", True) and not sp.get("manual_insertion", False))
                    phase_invs = int(eff.get("phase_inversions", 0))
                    flips = int(eff.get("fixture_flips", 0))
                    rehand = int(eff.get("loose_rehandling", 0))
                    st_cnt = len(cand_objs)
                    cand_fp = _sequence_signature(cand_objs)
                    candidate_status = (
                        "timed_out"
                        if (time.time() - race_t0) >= race_budget_s and best_out is not None
                        else "completed"
                    )
                    if candidate_status != "completed":
                        incomplete_race = True
                    strategy_scores.append({
                        "id": s_id,
                        "label": _STRATEGY_LABELS[s_id],
                        "status": candidate_status,
                        "termination_reason": "completed" if candidate_status == "completed" else "candidate_exceeded_shared_budget",
                        "elapsed_ms": candidate_elapsed_ms,
                        "hard_valid": candidate_status == "completed" and not coverage_fail and unres_err == 0,
                        "warnings": unres_err + unres_warn,
                        "unresolved_errors": unres_err,
                        "unresolved_warnings": unres_warn,
                        "phase_inversions": phase_invs,
                        "support_warnings": 0,
                        "interlock_warnings": unres_warn,
                        "steps": st_cnt,
                        "effort_score": int(eff.get("effort_score", st_cnt)),
                        "fixture_flips": flips,
                        "loose_rehandling": rehand,
                    })
                    rank_key = (unres_err, unres_warn, flips, rehand, st_cnt, cand_fp, s_id)
                    if candidate_status == "completed" and not coverage_fail and unres_err == 0 and (best_rank is None or rank_key < best_rank):
                        best_rank = rank_key
                        best_out = {
                            "steps": [s.model_dump() for s in cand_objs],
                        }
                        raw_winner_steps = [s.model_dump() for s in cand_objs]
                        selected_strategy = s_id
                    if score_cb:
                        comp_cnt = sum(1 for row in strategy_scores if row.get("status") == "completed")
                        score_cb(list(strategy_scores), f"Best evaluated ({comp_cnt}/{len(candidate_strategies)})")
            race_stop_event.set()

        # Sort scoreboard deterministically so thread completion order never affects output ordering
        strategy_scores.sort(
            key=lambda row: (
                0 if row.get("status") == "completed" else 1,
                row.get("unresolved_errors") if row.get("unresolved_errors") is not None else 10**6,
                row.get("unresolved_warnings") if row.get("unresolved_warnings") is not None else 10**6,
                row.get("effort_score") if row.get("effort_score") is not None else 10**6,
                str(row.get("id") or ""),
            )
        )

        if best_out is None:
            raise RuntimeError(
                "Auto-record found no hard-valid candidate. "
                "All candidates completed with coverage/constraint failures or timed out."
            )
        completed_count = sum(1 for row in strategy_scores if row.get("status") == "completed")
        best_evaluated_label = (
            f"Best evaluated ({completed_count}/{len(candidate_strategies)})"
            if incomplete_race or completed_count < len(candidate_strategies)
            else f"Best overall ({completed_count}/{len(candidate_strategies)})"
        )
        # Finalize winning candidate with a single fast finalist simulation ONLY on small/medium assemblies
        # (<= 36 parts) so large assemblies (e.g., 150+ parts) don't block Auto-Record at 91%.
        # For large assemblies, full-resolution simulation runs in the Verify step (prefix-cached).
        win_objs = [AssemblyStep(**s_d) for s_d in best_out["steps"]]
        finalist_sim_report = None
        if mode == "full" and glb_files and len(active_subset) <= 36:
            try:
                from ..simulator import simulate_sequence
                if progress_cb:
                    progress_cb(91.0, "Simulating winning sequence")
                sim_settings = (eval_settings or ProjectSettings()).model_copy(update={"up_axis": eff_up})
                finalist_sim_report = simulate_sequence(
                    tree,
                    cache_dir,
                    file_hash,
                    glb_files,
                    win_objs,
                    settings=sim_settings,
                    state_source="live_request",
                    cancel_check=cancel_check,
                )
            except Exception as exc:
                if cancel_check and cancel_check():
                    raise
                _LOGGER.warning("Finalist simulation skipped due to error: %s", exc)
                finalist_sim_report = None
        if progress_cb:
            progress_cb(94.0, "Validating & repairing sequence")
        diag_fn = _facade_override("diagnose_and_fix_sequence", diagnose_and_fix_sequence)
        diag_kwargs = {
            "settings": eval_settings,
            "up_axis": eff_up,
            "include_two_segment": True,
            "cancel_check": cancel_check,
            "simulation_report": finalist_sim_report,
        }
        if "skip_simulation" in inspect.signature(diag_fn).parameters:
            diag_kwargs["skip_simulation"] = not bool(
                finalist_sim_report is not None
                and getattr(finalist_sim_report, "red_count", 0) > 0
                and len(active_subset) <= 36
            )
        best_out = diag_fn(
            tree,
            cache_dir,
            file_hash,
            glb_files,
            win_objs,
            **diag_kwargs,
        )
        combined = best_out["steps"]
        if mode == "remaining":
            for p_i, was_locked in enumerate(orig_prefix_locks):
                if p_i < len(combined):
                    combined[p_i]["locked"] = was_locked
        raw_sequence_steps = [dict(s) for s in raw_winner_steps]
        support_warnings = best_out["support_warnings"]
        interlock_warnings = best_out["interlock_warnings"]
        diagnostics = best_out.get("diagnostics", [])
        raw_warnings_count = best_out.get("raw_warnings_count", len(support_warnings) + len(interlock_warnings))
        accepted_manual_count = best_out.get("accepted_manual_count", 0)
        unresolved_count = best_out.get("unresolved_count", len([d for d in diagnostics if d.get("severity") != "info"]))
        rung_summary = best_out.get("rung_summary", [])
        joints_out = best_out.get("joints", [])
        joints_confirmed_out = best_out.get("joints_confirmed_count", 0)
        joints_total_out = best_out.get("joints_total_count", len(joints_out))
        forced_precedence_out = best_out.get("forced_precedence", [])
        deadlock_sccs_out = best_out.get("deadlock_sccs", [])
    else:
        selected_strategy = "outside_in" if eff_strategy == "auto" else eff_strategy
        new_steps_dicts = _run_one_strategy(selected_strategy, prog_cb=progress_cb)
        orig_prefix_locks = [bool(s.locked) for s in prefix_steps]
        locked_prefix = [s.model_copy(update={"locked": True}) for s in prefix_steps] if mode == "remaining" else list(prefix_steps)
        combined = [s.model_dump() for s in locked_prefix] + new_steps_dicts + [s.model_dump() for s in suffix_steps]
        for idx, s in enumerate(combined, start=1):
            s["step_number"] = idx
        raw_combined_steps = [dict(s) for s in combined]
        step_objs = [AssemblyStep(**s) for s in combined]
        if progress_cb:
            progress_cb(96.0, "Validating & repairing sequence")
        diag_fn = _facade_override("diagnose_and_fix_sequence", diagnose_and_fix_sequence)
        diag_kwargs = {
            "settings": eval_settings,
            "up_axis": eff_up,
            "cancel_check": cancel_check,
            "simulation_report": None,
        }
        if "skip_simulation" in inspect.signature(diag_fn).parameters:
            diag_kwargs["skip_simulation"] = True
        fix_out = diag_fn(
            tree,
            cache_dir,
            file_hash,
            glb_files,
            step_objs,
            **diag_kwargs,
        )
        combined = fix_out["steps"]
        raw_sequence_steps = [dict(s) for s in raw_combined_steps]
        if mode == "remaining":
            for p_i, was_locked in enumerate(orig_prefix_locks):
                if p_i < len(combined):
                    combined[p_i]["locked"] = was_locked
        support_warnings = fix_out["support_warnings"]
        interlock_warnings = fix_out["interlock_warnings"]
        diagnostics = fix_out.get("diagnostics", [])
        raw_warnings_count = fix_out.get("raw_warnings_count", len(support_warnings) + len(interlock_warnings))
        accepted_manual_count = fix_out.get("accepted_manual_count", 0)
        unresolved_count = fix_out.get("unresolved_count", len([d for d in diagnostics if d.get("severity") != "info"]))
        rung_summary = fix_out.get("rung_summary", [])
        joints_out = fix_out.get("joints", [])
        joints_confirmed_out = fix_out.get("joints_confirmed_count", 0)
        joints_total_out = fix_out.get("joints_total_count", len(joints_out))
        forced_precedence_out = fix_out.get("forced_precedence", [])
        deadlock_sccs_out = fix_out.get("deadlock_sccs", [])

    # Populate station, operation, joint_state, and gate_check cleanly on unlocked auto steps when unset
    floating_unit_ids: set[str] = set()
    if mode == "remaining" or eff_strategy != "auto":
        # Fast O(N) support check using already-computed holders/adj (deep swept-path simulation runs in Verify step)
        idx_by_uid = {u.id: idx for idx, u in enumerate(units)}
        placed_so_far: set[int] = set()
        for s_d in combined:
            step_idxs = [idx_by_uid[sp["unit_id"]] for sp in (s_d.get("parts") or []) if sp.get("unit_id") in idx_by_uid]
            avail_support = placed_so_far | set(step_idxs)
            for u_idx in step_idxs:
                if u_idx == anchor_idx or geom.units[u_idx].is_grounded:
                    continue
                sup_set = holders[u_idx] if holders[u_idx] else set(adj.get(u_idx, []))
                if not (sup_set & avail_support):
                    floating_unit_ids.add(units[u_idx].id)
            placed_so_far.update(step_idxs)
    for idx_s, s_d in enumerate(combined):
        if s_d.get("locked"):
            continue
        title_l = str(s_d.get("title") or "").lower()
        if not s_d.get("station"):
            if "base" in title_l or "side frame" in title_l or "upright" in title_l:
                s_d["station"] = "Frame jig"
            elif "door" in title_l or "panel" in title_l or "cover" in title_l:
                s_d["station"] = "Final assembly"
            else:
                s_d["station"] = "Assembly bench"
        step_uids = {sp.get("unit_id") for sp in (s_d.get("parts") or [])}
        if floating_unit_ids and (step_uids & floating_unit_ids) and not s_d.get("gate_check"):
            s_d["gate_check"] = "Temporary support / fixture required"
        elif idx_s == 0 and not s_d.get("gate_check"):
            s_d["gate_check"] = "Level check"
        if (s_d.get("operation") or "place") == "place" and ("door" in title_l or "closure" in title_l):
            s_d["operation"] = "close"
            s_d["joint_state"] = s_d.get("joint_state") or "final"
            s_d["gate_check"] = s_d.get("gate_check") or "Fit & gap check"
        gate_val = s_d.get("gate_check")
        notes_val = str(s_d.get("notes") or "")
        if gate_val and notes_val and f"Check: {gate_val}" not in notes_val:
            s_d["notes"] = f"{notes_val}\nCheck: {gate_val}."

    if progress_cb:
        progress_cb(100.0, f"Auto-recorded {len(combined)} steps ({_STRATEGY_LABELS.get(selected_strategy, selected_strategy)})")

    raw_steps_objs = [AssemblyStep(**s) for s in raw_sequence_steps]
    final_steps_objs = [AssemblyStep(**s) for s in combined]
    raw_sequence_fingerprint = _sequence_signature(raw_steps_objs)
    final_sequence_fingerprint = _sequence_signature(final_steps_objs)
    raw_steps_ref: Optional[str] = None
    if cache_dir and file_hash and raw_sequence_steps:
        try:
            raw_dir = Path(cache_dir) / file_hash / "raw_steps"
            raw_path = raw_dir / f"{raw_sequence_fingerprint}.json"
            if not raw_path.exists():
                atomic_write_text(raw_path, json.dumps(raw_sequence_steps, separators=(",", ":")))
            raw_steps_ref = f"raw_steps/{raw_sequence_fingerprint}.json"
        except Exception as exc:
            _LOGGER.warning("Failed to persist raw_steps snapshot: %s", exc)
    repair_diff: list[dict] = []
    if raw_sequence_fingerprint != final_sequence_fingerprint:
        repair_diff.append({
            "kind": "step_order_or_layout",
            "diff": compute_manual_correction_diff(raw_steps_objs, final_steps_objs),
        })
    dag_for_replay = build_precedence_dag(units, holders, holds, joints=mounting_joints, sequence_constraints=eff_constraints)
    strategy_conformance, replay_issues = replay_strategy_conformance(
        selected_strategy,
        raw_steps_objs,
        final_steps_objs,
        dag_for_replay,
        units=units,
        ctx=ctx,
        holders=holders,
        settings=eval_settings,
        is_manual_edit=False,
    )
    if replay_issues and strategy_conformance != "honored":
        repair_diff.extend(replay_issues)

    return {
        "steps": combined,
        "mounting_tree": mounting_tree.model_dump(mode="json"),
        "raw_steps": raw_sequence_steps,
        "raw_steps_ref": raw_steps_ref,
        "raw_sequence_fingerprint": raw_sequence_fingerprint,
        "final_sequence_fingerprint": final_sequence_fingerprint,
        "repair_diff": repair_diff,
        "strategy_conformance": strategy_conformance,
        "best_evaluated_label": locals().get("best_evaluated_label"),
        "support_warnings": support_warnings,
        "interlock_warnings": interlock_warnings,
        "diagnostics": diagnostics,
        "raw_warnings_count": raw_warnings_count,
        "accepted_manual_count": accepted_manual_count,
        "unresolved_count": unresolved_count,
        "selected_strategy": selected_strategy,
        "strategy_scores": strategy_scores,
        "rung_summary": rung_summary,
        "joints": joints_out,
        "joints_confirmed_count": joints_confirmed_out,
        "joints_total_count": joints_total_out,
        "forced_precedence": forced_precedence_out,
        "deadlock_sccs": deadlock_sccs_out,
        "precedence_dag": dag_for_replay,
        "hierarchical_groups_accepted": len(safe_hierarchical_groups),
        "hierarchical_groups_fallback": len(fallback_hierarchical_groups),
        "simulation_skipped": bool(locals().get("finalist_sim_report") is None),
    }

