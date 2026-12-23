"""Multi-rung automated sequence diagnosis and repair (Rungs 1-6)."""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from ..models import (
    AssemblyNode,
    AssemblyStep,
    BomLine as _BomLine,
    ProjectSettings,
    StepPart,
    UpAxisChoice,
)
from ..sequence_scorer import score_candidate
from .classifiers import _classify_all_units, _select_base_anchor
from .core import (
    MAX_ADDED_AMBER_FINDINGS,
    MAX_REPAIR_ITERS,
    TIER_DECK,
    TIER_INNER,
    _TIER_TITLES,
    _collect_leaves,
    _compute_anchored_units,
    _find_blocking_obstacles_for_dir,
    _find_collision_free_dir,
    _find_two_segment_escape,
    _get_cached_solver_context,
    _repair_quality_is_acceptable,
    _resolve_units_for_steps,
    _sequence_signature,
    _up_vector,
)
from .dag import _apply_constraints_safe, _apply_sequence_constraints, _build_support_dag
from .step_builder import _compute_step_explode_distances
from .validation import (  # noqa: F401 (re-exported for compatibility)
    _check_part_feasibility,
    _compute_root_cause_triage,
    _is_part_supported_in_pool,
    check_single_part_path,
    validate_manual_sequence,
)

def diagnose_and_fix_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    steps: list[AssemblyStep],
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    include_two_segment: bool = True,
    cancel_check: Optional[Callable[[], bool]] = None,
    simulation_report: Optional[object] = None,
    skip_simulation: bool = False,
) -> dict:
    """
    6-rung escalation auto-fixer across unlocked steps:
      Rung 1: Vector healing across axial + diagonal directions (checking prior steps + prior intra-step siblings).
      Rung 2: Hard-constraint repair (move unsupported/precedence-violating unlocked parts into valid slots).
      Rung 3: Minimal closing-blocker deferral (defer smallest unlocked earlier blocker set B while keeping B supported).
      Rung 4: Intra-step sibling conflict resolution (reorder within step or split into consecutive step).
      Rung 5: 2-segment / angled escape route proposal (`manual_reason`).
      Rung 6: Explicit manual-acceptance boundary + transparent `rung_summary`.
    Never alters locked steps, never breaks user precedence constraints, and never sets `collision_free=True` for manual fits.
    """
    suppressed = set(settings.suppressed_leaf_ids) if settings else set()
    units, _uses_leaves = _resolve_units_for_steps(tree, steps, suppressed)
    if not units or not steps:
        return {
            "steps": [s.model_dump() for s in steps],
            "fixed_directions": 0,
            "reordered_parts": 0,
            "support_warnings": [],
            "interlock_warnings": [],
            "reachable_next_unit_ids": [],
            "diagnostics": [],
            "raw_warnings_count": 0,
            "accepted_manual_count": 0,
            "unresolved_count": 0,
            "rung_summary": ["No steps or geometry to diagnose."],
        }

    eff_tol = float(settings.tolerance_mm) if settings else 2.0
    eff_up = up_axis or (settings.up_axis if settings else "+Y")
    units_ordered, ctx = _get_cached_solver_context(
        units, cache_dir, file_hash, glb_files, eff_tol, eff_up,
        build_axis=(settings.build_axis if settings else None),
        cancel_check=cancel_check,
    )
    mesh_cache, intersector_cache, boxes, centers, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, principal_axes = ctx

    idx_by_unit_id = {u.id: i for i, u in enumerate(units_ordered)}
    idx_by_leaf: dict[str, int] = {}
    for i, u in enumerate(units_ordered):
        for l in _collect_leaves(u):
            idx_by_leaf[l.id] = i

    def _u_idx_for_part(sp: StepPart) -> Optional[int]:
        if sp.unit_id in idx_by_unit_id:
            return idx_by_unit_id[sp.unit_id]
        for lid in sp.leaf_ids:
            if lid in idx_by_leaf:
                return idx_by_leaf[lid]
        return None

    anchor_idx = _select_base_anchor(
        geom, adj, set(range(len(units_ordered))),
        units=units_ordered,
        anchor_unit_id=(settings.anchor_unit_id if settings else None),
        anchor_instance_path=(settings.anchor_instance_path if settings else None),
        anchor_part_no=(settings.anchor_part_no if settings else None),
    )
    tiers, _ = _classify_all_units(
        geom, adj, encloses, enclosed_by, eff_tol, anchor_idx,
        units=units_ordered,
        role_overrides=(settings.role_overrides if settings else None),
    )
    holders, holds = _build_support_dag(geom, adj, tiers, anchor_idx, eff_tol)
    grouped_units: list[set[int]] = []
    all_constraints = list(getattr(settings, "sequence_constraints", []) or []) + list(
        getattr(settings, "learned_rules", []) or []
    )
    if settings and all_constraints:
        try:
            grouped_units = _apply_sequence_constraints(units_ordered, holders, holds, all_constraints)
        except ValueError:
            grouped_units = []
    grouped_members = {m for g in grouped_units for m in g}

    work_steps = [st.model_copy(deep=True) for st in steps]
    visited_hashes = {_sequence_signature(work_steps)}
    repair_iterations = 0
    fixed_directions = 0
    reordered_parts = 0
    rung2_moved = 0
    rung2_skips: list[str] = []
    rung3_deferred = 0
    rung3_skips: list[str] = []
    rung4_resolved = 0
    rung4_skips: list[str] = []
    rung5_proposed = 0
    scorer_profile = str(getattr(settings, "category_profile", "generic") or "generic")
    scorer_intra_moved = 0
    scorer_cross_moved = 0
    scorer_new_steps = 0
    rejected_amber_repairs: list[str] = []
    iteration_cap_hit = False
    blocked_locked_steps: set[str] = set()
    locked_step_snapshot = [
        json.dumps(st.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        for st in steps
        if st.locked
    ]

    cur_repair_report = simulation_report
    # Collect any blocking (red) unit IDs reported by the latest simulation report
    sim_red_unit_ids: set[str] = set()
    if simulation_report is not None:
        for sr in getattr(simulation_report, "steps", []) or []:
            for pr in getattr(sr, "parts", []) or []:
                if getattr(pr, "verdict", None) == "red":
                    uid = getattr(pr, "unit_id", None)
                    if uid:
                        sim_red_unit_ids.add(str(uid))
    cur_validation_cache: dict[str, dict] = {}

    def _get_val(cand_steps: list[AssemblyStep]) -> dict:
        meta_key = tuple((bool(st.requires_loose_fit), st.gate_check or "") for st in cand_steps)
        sig = f"{_sequence_signature(cand_steps)}|{json.dumps(meta_key, separators=(',', ':'))}"
        cached_v = cur_validation_cache.get(sig)
        if cached_v is not None:
            return cached_v
        v = validate_manual_sequence(
            tree,
            cache_dir,
            file_hash,
            glb_files,
            cand_steps,
            settings=settings,
            up_axis=eff_up,
            cancel_check=cancel_check,
            include_blocking_graph=False,
        )
        cur_validation_cache[sig] = v
        return v

    def _commit_simulated_repair(candidate: list[AssemblyStep], rung: str) -> bool:
        nonlocal cur_repair_report, iteration_cap_hit
        if cancel_check and cancel_check():
            raise RuntimeError("Auto-fix cancelled by user.")
        if repair_iterations >= MAX_REPAIR_ITERS:
            iteration_cap_hit = True
            rung3_skips.append(f"{rung}: repair iteration limit reached")
            return False
        candidate_sig = _sequence_signature(candidate)
        if candidate_sig in visited_hashes:
            rung3_skips.append(f"{rung}: oscillation guard rejected repeated sequence")
            return False
        try:
            from ..simulator import compute_step_state_hash, simulate_sequence
            effective_settings = (settings or ProjectSettings()).model_copy(update={"up_axis": eff_up})
            candidate_locked_snapshot = [
                json.dumps(st.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
                for st in candidate
                if st.locked
            ]
            if candidate_locked_snapshot != locked_step_snapshot:
                locked_titles = [
                    st.title or f"Step {st.step_number}"
                    for st in candidate
                    if st.locked
                ]
                blocked_locked_steps.update(locked_titles)
                rung3_skips.append(
                    f"{rung}: locked step {', '.join(locked_titles[:2]) or '(unnamed)'} prevents repair"
                )
                return False

            if skip_simulation:
                old_validation = _get_val(work_steps)
                new_validation = _get_val(candidate)
                old_unresolved = int(old_validation.get("unresolved_count", 0))
                new_unresolved = int(new_validation.get("unresolved_count", 0))
                if not _repair_quality_is_acceptable(0, 0, old_unresolved, 0, 0, new_unresolved):
                    msg = f"{rung}: regression rollback unresolved {old_unresolved}->{new_unresolved}"
                    rung3_skips.append(msg)
                    return False
                visited_hashes.add(candidate_sig)
                return True

            expected_current_hash = compute_step_state_hash(tree, work_steps, effective_settings)
            if (
                cur_repair_report is None
                or getattr(cur_repair_report, "step_state_hash", None) != expected_current_hash
            ):
                cur_repair_report = simulate_sequence(
                    tree,
                    cache_dir,
                    file_hash,
                    glb_files,
                    work_steps,
                    settings=effective_settings,
                    state_source="live_request",
                    cancel_check=cancel_check,
                )
                if cur_repair_report.step_state_hash != expected_current_hash:
                    rung3_skips.append(f"{rung}: current-state simulation hash did not match; repair rejected")
                    return False

            new_report = simulate_sequence(
                tree,
                cache_dir,
                file_hash,
                glb_files,
                candidate,
                settings=effective_settings,
                state_source="live_request",
                cancel_check=cancel_check,
            )
            expected_candidate_hash = compute_step_state_hash(tree, candidate, effective_settings)
            if new_report.step_state_hash != expected_candidate_hash:
                rung3_skips.append(f"{rung}: candidate simulation hash did not match; repair rejected")
                return False
            old_validation = _get_val(work_steps)
            new_validation = _get_val(candidate)
        except Exception as exc:
            if cancel_check and cancel_check():
                raise
            rung3_skips.append(f"{rung}: re-simulation or validation failed; repair rejected: {exc}")
            return False
        old_red = int(getattr(cur_repair_report, "red_count", 0))
        old_amber = int(getattr(cur_repair_report, "amber_count", 0))
        new_red = int(getattr(new_report, "red_count", 0))
        new_amber = int(getattr(new_report, "amber_count", 0))
        old_unresolved = int(old_validation.get("unresolved_count", 0))
        new_unresolved = int(new_validation.get("unresolved_count", 0))
        if not _repair_quality_is_acceptable(
            old_red,
            old_amber,
            old_unresolved,
            new_red,
            new_amber,
            new_unresolved,
        ):
            msg = (
                f"{rung}: regression rollback red {old_red}->{new_red}, "
                f"amber {old_amber}->{new_amber}, unresolved {old_unresolved}->{new_unresolved}"
            )
            rung3_skips.append(msg)
            if new_amber > old_amber:
                rejected_amber_repairs.append(msg)
            return False
        cur_repair_report = new_report
        visited_hashes.add(candidate_sig)
        return True

    def _joint_hosts_for_unit(unit_id: str) -> list[str]:
        out_h: list[str] = []
        for j in (settings.joints if settings else []) or []:
            f_ids = [j.fastener_unit_id] + list(getattr(j, "fastener_unit_ids", []) or [])
            if unit_id in f_ids:
                for cand_h in [j.host_unit_id] + list(j.mate_unit_ids or []):
                    if cand_h and cand_h != unit_id and cand_h not in out_h:
                        out_h.append(cand_h)
        return out_h

    # Route obvious process failures before entering the generic rung ladder.
    # Run fastener/tool-cone pre-routing before gravity/loose-fit passes so obstructed fasteners
    # are placed ahead of caps/covers before any loose-fit fallback consumes the pre-pass budget.
    if cur_repair_report is not None:
        sim_preroute_iters = 0
        for _pre_pass in range(3):
            if repair_iterations >= MAX_REPAIR_ITERS or sim_preroute_iters >= 3:
                if repair_iterations >= MAX_REPAIR_ITERS:
                    iteration_cap_hit = True
                    rung3_skips.append(f"Repair iteration limit ({MAX_REPAIR_ITERS}) reached; remaining candidates were not attempted.")
                break
            committed_this_pass = False
            fastener_candidates = [
                pr
                for step_report in getattr(cur_repair_report, "steps", []) or []
                for pr in getattr(step_report, "parts", []) or []
                if getattr(pr, "verdict", "green") in {"red", "amber"}
                and (getattr(pr, "fastener_after_host_ok", True) is False or getattr(pr, "tool_access_ok", True) is False)
            ]
            other_candidates = [
                pr
                for step_report in getattr(cur_repair_report, "steps", []) or []
                for pr in getattr(step_report, "parts", []) or []
                if getattr(pr, "verdict", "green") in {"red", "amber"}
                and getattr(pr, "fastener_after_host_ok", True) is True
                and getattr(pr, "tool_access_ok", True) is not False
            ]
            for pr in [*fastener_candidates, *other_candidates]:
                if repair_iterations >= MAX_REPAIR_ITERS or sim_preroute_iters >= 3 or committed_this_pass:
                    break
                ui = getattr(pr, "unit_id", "")

                if getattr(pr, "fastener_after_host_ok", True) is False or getattr(pr, "tool_access_ok", True) is False:
                    source_i = next(
                        (s_i for s_i, st in enumerate(work_steps) if any(sp.unit_id == ui for sp in st.parts)),
                        None,
                    )
                    if source_i is not None and not work_steps[source_i].locked:
                        joint_hosts = _joint_hosts_for_unit(ui)
                        preroute_committed = False
                        if getattr(pr, "fastener_after_host_ok", True) is False:
                            cand_hosts = list(joint_hosts)
                            if not cand_hosts and ui in idx_by_unit_id:
                                cand_hosts = [units_ordered[h].id for h in holders[idx_by_unit_id[ui]] if 0 <= h < len(units_ordered)]
                            host_steps = [
                                s_i for s_i, st in enumerate(work_steps)
                                if any(sp.unit_id in cand_hosts for sp in st.parts)
                            ]
                            if host_steps:
                                max_host_i = max(host_steps)
                                candidates_fast: list[list[AssemblyStep]] = []
                                if max_host_i + 1 < len(work_steps) and not work_steps[max_host_i + 1].locked and max_host_i + 1 != source_i:
                                    rep1 = [st.model_copy(deep=True) for st in work_steps]
                                    r_src = rep1[source_i]
                                    r_pt = next((sp for sp in r_src.parts if sp.unit_id == ui), None)
                                    if r_pt is not None:
                                        r_src.parts.remove(r_pt)
                                        rep1[max_host_i + 1].parts.insert(0, r_pt)
                                        candidates_fast.append([st for st in rep1 if st.parts or st.locked])
                                if not work_steps[max_host_i].locked:
                                    rep2 = [st.model_copy(deep=True) for st in work_steps]
                                    r_src = rep2[source_i]
                                    r_pt = next((sp for sp in r_src.parts if sp.unit_id == ui), None)
                                    if r_pt is not None:
                                        r_src.parts.remove(r_pt)
                                        rep2[max_host_i].parts.append(r_pt)
                                        candidates_fast.append([st for st in rep2 if st.parts or st.locked])
                                for cand in candidates_fast:
                                    if _commit_simulated_repair(cand, "Rung 2/3 fastener-after-host repair"):
                                        work_steps = cand
                                        repair_iterations += 1
                                        sim_preroute_iters += 1
                                        rung2_moved += 1
                                        preroute_committed = True
                                        committed_this_pass = True
                                        break
                        if not preroute_committed and getattr(pr, "tool_access_ok", True) is False:
                            blk_ids = list(getattr(pr, "tool_cone_blockers", []) or [])
                            blk_steps = [
                                s_i for s_i, st in enumerate(work_steps)
                                if any(sp.unit_id in blk_ids for sp in st.parts)
                            ]
                            host_steps = [
                                s_i for s_i, st in enumerate(work_steps)
                                if any(sp.unit_id in joint_hosts for sp in st.parts)
                            ]
                            min_blk_i = min(blk_steps, default=None)
                            max_host_i = max(host_steps, default=-1)
                            candidates_tool: list[list[AssemblyStep]] = []
                            if min_blk_i is not None and max_host_i < min_blk_i and source_i >= min_blk_i:
                                target_before = max(max_host_i, min_blk_i - 1)
                                if 0 <= target_before < source_i and not work_steps[target_before].locked:
                                    rep_t = [st.model_copy(deep=True) for st in work_steps]
                                    r_src = rep_t[source_i]
                                    r_pt = next((sp for sp in r_src.parts if sp.unit_id == ui), None)
                                    if r_pt is not None:
                                        r_src.parts.remove(r_pt)
                                        rep_t[target_before].parts.append(r_pt)
                                        candidates_tool.append([st for st in rep_t if st.parts or st.locked])
                            if blk_ids and min_blk_i is not None and min_blk_i < source_i and not work_steps[min_blk_i].locked:
                                rep_d = [st.model_copy(deep=True) for st in work_steps]
                                blk_st = rep_d[min_blk_i]
                                mv_blks = [sp for sp in blk_st.parts if sp.unit_id in blk_ids]
                                if mv_blks:
                                    for bsp in mv_blks:
                                        blk_st.parts.remove(bsp)
                                    if source_i + 1 < len(rep_d) and not rep_d[source_i + 1].locked:
                                        for bsp in reversed(mv_blks):
                                            rep_d[source_i + 1].parts.insert(0, bsp)
                                    else:
                                        rep_d[source_i].parts.extend(mv_blks)
                                    candidates_tool.append([st for st in rep_d if st.parts or st.locked])
                            for cand in candidates_tool:
                                if _commit_simulated_repair(cand, "Rung 2/3 tool-cone clearance repair"):
                                    work_steps = cand
                                    repair_iterations += 1
                                    sim_preroute_iters += 1
                                    rung2_moved += 1
                                    committed_this_pass = True
                                    break
                if not committed_this_pass and getattr(pr, "supported", True) is False:
                    source_i = next(
                        (s_i for s_i, st in enumerate(work_steps) if any(sp.unit_id == ui for sp in st.parts)),
                        None,
                    )
                    if source_i is not None and not work_steps[source_i].locked:
                        u_idx = idx_by_unit_id.get(ui)
                        support_neighbors = (
                            (set(holders[u_idx]) | set(adj.get(u_idx, [])))
                            if u_idx is not None
                            else set()
                        )
                        support_ids = {units_ordered[nb].id for nb in support_neighbors if 0 <= nb < len(units_ordered)}
                        later_support_i = max(
                            (
                                s_i
                                for s_i, st in enumerate(work_steps)
                                if s_i > source_i and any(sp.unit_id in support_ids for sp in st.parts)
                            ),
                            default=None,
                        )
                        candidate_targets = []
                        if later_support_i is not None:
                            candidate_targets.append(min(len(work_steps) - 1, later_support_i + 1))
                        candidate_targets.append(min(len(work_steps) - 1, source_i + 1))
                        moved_ok = False
                        for target in dict.fromkeys(candidate_targets):
                            if target == source_i or work_steps[target].locked:
                                continue
                            repaired = [st.model_copy(deep=True) for st in work_steps]
                            repaired_source = repaired[source_i]
                            repaired_part = next((sp for sp in repaired_source.parts if sp.unit_id == ui), None)
                            if repaired_part is not None:
                                repaired_source.parts.remove(repaired_part)
                                repaired[target].parts.insert(0, repaired_part)
                                cleaned = [st for st in repaired if st.parts or st.locked]
                                if _commit_simulated_repair(cleaned, "Rung 2 floating-part move"):
                                    work_steps = cleaned
                                    repair_iterations += 1
                                    sim_preroute_iters += 1
                                    rung2_moved += 1
                                    moved_ok = True
                                    committed_this_pass = True
                                    break
                        if not moved_ok:
                            cand_loose = [st.model_copy(deep=True) for st in work_steps]
                            cand_loose[source_i] = cand_loose[source_i].model_copy(
                                update={
                                    "requires_loose_fit": True,
                                    "gate_check": cand_loose[source_i].gate_check or "Temporary support / fixture required",
                                }
                            )
                            if _commit_simulated_repair(cand_loose, "Rung 2 loose-fit fallback"):
                                work_steps = cand_loose
                                repair_iterations += 1
                                sim_preroute_iters += 1
                                committed_this_pass = True
                if getattr(pr, "local_interference_mm", 0.0) > eff_tol:
                    rung3_skips.append(
                        f"{getattr(pr, 'part_no', ui)}: True physical interlock — group as subassembly or accept manual fit"
                    )
            if not committed_this_pass:
                break

    safe_steps_before_generic = [st.model_copy(deep=True) for st in work_steps]
    fixed_directions_before_generic = fixed_directions

    def _step_index_map(cur_steps: list[AssemblyStep]) -> dict[int, int]:
        m: dict[int, int] = {}
        for s_i, st in enumerate(cur_steps):
            for sp in st.parts:
                ui = _u_idx_for_part(sp)
                if ui is not None:
                    m[ui] = s_i
        return m

    def _make_extra_step(part_objs: list[StepPart], tier_hint: int) -> AssemblyStep:
        short_title, base_note = _TIER_TITLES.get(tier_hint, _TIER_TITLES[TIER_INNER])
        norm_parts = [
            p if isinstance(p, StepPart) else StepPart(**p.model_dump())
            for p in part_objs
        ]
        return AssemblyStep(
            step_number=len(work_steps) + 1,
            title=f"Step {len(work_steps) + 1} - {short_title}",
            notes=f"PRELIMINARY: {base_note}",
            bom=[],
            parts=norm_parts,
            source="auto",
            locked=False,
        )

    def _heal_directions(cur_steps: list[AssemblyStep]) -> tuple[int, int]:
        healed = 0
        locked_blocked = 0
        placed: set[int] = set()
        for st in cur_steps:
            if cancel_check and cancel_check():
                raise RuntimeError("Auto-fix cancelled by user.")
            prior_in_step: set[int] = set()
            st_indices: set[int] = set()
            for p_i, sp in enumerate(st.parts):
                if cancel_check and cancel_check():
                    raise RuntimeError("Auto-fix cancelled by user.")
                ui = _u_idx_for_part(sp)
                if ui is None:
                    continue
                st_indices.add(ui)
                obs = placed | prior_in_step
                cur_dir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                cn = float(np.linalg.norm(cur_dir))
                cur_dir = (cur_dir / cn) if cn > 1e-8 else geom.up_vec.copy()
                cur_blks = _find_blocking_obstacles_for_dir(
                    ui, cur_dir, obs, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=6,
                )
                if st.locked:
                    if len(cur_blks) > 0:
                        locked_blocked += 1
                    prior_in_step.add(ui)
                    continue
                if sp.manual_insertion or sp.explode_override:
                    prior_in_step.add(ui)
                    continue
                if len(cur_blks) > 0:
                    best_dir, is_free, best_cnt = _find_collision_free_dir(
                        ui, obs, pts_list, unit_leaf_records, centers,
                        geom.model_center, geom.model_diag, geom.up_vec, eff_tol,
                        mesh_cache, intersector_cache, principal_ax=principal_axes[ui],
                        unit_boxes=boxes, include_diagonals=True,
                    )
                    if is_free or best_cnt < len(cur_blks):
                        healed += 1
                        st.parts[p_i] = sp.model_copy(
                            update={
                                "remove_dir": [round(float(v), 4) for v in best_dir],
                                "collision_checked": True,
                                "collision_free": is_free,
                            }
                        )
                    else:
                        st.parts[p_i] = sp.model_copy(
                            update={"collision_checked": True, "collision_free": False}
                        )
                else:
                    st.parts[p_i] = sp.model_copy(
                        update={"collision_checked": True, "collision_free": True}
                    )
                prior_in_step.add(ui)
            placed.update(st_indices)
        return healed, locked_blocked

    # Pre-pass: ensure unlocked steps order parts internally so intra-step holders precede dependents
    intra_holder_sorted = 0
    for st in work_steps:
        if st.locked or len(st.parts) < 2:
            continue
        p_u_list = [(p_idx, sp, _u_idx_for_part(sp)) for p_idx, sp in enumerate(st.parts)]
        uid_in_step = {ui for _, _, ui in p_u_list if ui is not None}
        if not uid_in_step:
            continue
        # Only re-order if at least one part precedes its same-step holder
        seen_so_far: set[int] = set()
        needs_topo = False
        for _, _, ui in p_u_list:
            if ui is not None:
                later_holders = (holders[ui] & uid_in_step) - seen_so_far - {ui}
                if later_holders:
                    needs_topo = True
                    break
                seen_so_far.add(ui)
        if needs_topo:
            rem_items = list(p_u_list)
            placed_topo: set[int] = set()
            sorted_parts: list[StepPart] = []
            while rem_items:
                picked_i = next(
                    (
                        k
                        for k, (_, _, ui) in enumerate(rem_items)
                        if ui is None or not ((holders[ui] & uid_in_step) - placed_topo - {ui})
                    ),
                    0,
                )
                _, sp_pick, ui_pick = rem_items.pop(picked_i)
                sorted_parts.append(sp_pick)
                if ui_pick is not None:
                    placed_topo.add(ui_pick)
            if sorted_parts != st.parts:
                st.parts = sorted_parts
                intra_holder_sorted += 1

    # Rung 1: Vector heal
    h1, locked_blk_cnt = _heal_directions(work_steps)
    fixed_directions += h1

    # Rung 2: Hard-constraint repair (true gravity holders, load-bearing reachability, user precedence)
    rung2_moved_units: set[int] = set()
    rung2_bounces = 0
    for _pass in range(2):
        step_of_unit = _step_index_map(work_steps)
        moved_this_pass = False
        placed: set[int] = set()
        for s_i in range(len(work_steps)):
            st = work_steps[s_i]
            step_indices = {
                ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None
            }
            if st.locked:
                anchored_locked = _compute_anchored_units(placed | step_indices, holders, holds, geom, adj)
                for sp in st.parts:
                    ui = _u_idx_for_part(sp)
                    if ui is not None:
                        miss_lk = holders[ui] - placed - step_indices
                        if miss_lk or (placed and not geom.units[ui].is_grounded and ui not in anchored_locked):
                            rung2_skips.append(f"{sp.part_no} is in locked Step {s_i + 1}")
                placed.update(step_indices)
                continue

            anchored_avail = _compute_anchored_units(placed | step_indices, holders, holds, geom, adj)
            for p_i in range(len(st.parts) - 1, -1, -1):
                sp = st.parts[p_i]
                ui = _u_idx_for_part(sp)
                if ui is None:
                    continue
                if ui in grouped_members:
                    continue

                req_holders = holders[ui]
                is_sup_pool, missing, is_floating = _is_part_supported_in_pool(
                    ui, placed, step_indices - {ui}, anchored_avail, holders, geom, adj
                )
                if is_sup_pool:
                    continue

                latest_holder_step = max((step_of_unit.get(h, -1) for h in req_holders), default=-1)
                min_dep_step = min((step_of_unit[d] for d in holds[ui] if d in step_of_unit), default=len(work_steps))
                lower_bound = max(s_i + 1, latest_holder_step + 1) if missing else (s_i + 1)

                # Pick the earliest unlocked slot in [lower_bound, min_dep_step] where `ui` actually
                # gains support or anchoring (never blindly kick floating parts forward 1 step at a time).
                target_slot = None
                cum_pool = placed | (step_indices - {ui})
                for k in range(s_i + 1, min(len(work_steps), min_dep_step + 1)):
                    k_uids = {u2 for sp2 in work_steps[k].parts for u2 in [_u_idx_for_part(sp2)] if u2 is not None}
                    cum_pool = cum_pool | k_uids
                    if k < lower_bound or work_steps[k].locked:
                        continue
                    if not (holders[ui] - cum_pool):
                        if geom.units[ui].is_grounded or ui in _compute_anchored_units(cum_pool | {ui}, holders, holds, geom, adj):
                            target_slot = k
                            break
                if target_slot is not None and target_slot != s_i:
                    part_obj = st.parts.pop(p_i)
                    work_steps[target_slot].parts.append(part_obj)
                    step_indices.discard(ui)
                    step_of_unit[ui] = target_slot
                    anchored_avail = _compute_anchored_units(placed | step_indices, holders, holds, geom, adj)
                    rung2_bounces += 1
                    if ui not in rung2_moved_units:
                        rung2_moved_units.add(ui)
                        reordered_parts += 1
                        rung2_moved += 1
                    moved_this_pass = True
                elif missing and any(
                    h in step_of_unit and work_steps[step_of_unit[h]].locked and step_of_unit[h] > s_i
                    for h in missing
                ):
                    rung2_skips.append(f"{sp.part_no}: holder sits inside a later locked step")
                elif min_dep_step < lower_bound:
                    rung2_skips.append(f"{sp.part_no}: hard holder/dependent constraint window is empty")

            for sp in st.parts:
                ui = _u_idx_for_part(sp)
                if ui is not None:
                    placed.add(ui)

        work_steps = [st for st in work_steps if len(st.parts) > 0]
        if not moved_this_pass:
            break
        h_extra, _ = _heal_directions(work_steps)
        fixed_directions += h_extra

    def _count_phys_issues(cand_steps: list[AssemblyStep]) -> tuple[int, int]:
        err_cnt = 0
        warn_cnt = 0
        pl_idx: set[int] = set()
        for cs in cand_steps:
            st_uids = {ui for sp in cs.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
            anc = _compute_anchored_units(pl_idx | st_uids, holders, holds, geom, adj)
            pr_step: set[int] = set()
            for sp in cs.parts:
                ui = _u_idx_for_part(sp)
                if ui is None:
                    continue
                rd = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                rn = float(np.linalg.norm(rd))
                rd = (rd / rn) if rn > 1e-8 else geom.up_vec.copy()
                is_sup, _mh, _flt, p_blks, i_blks = _check_part_feasibility(
                    ui, rd, pl_idx, pr_step, anc, holders, geom, pts_list, unit_leaf_records,
                    boxes, eff_tol, mesh_cache, intersector_cache, stop_after=1, adj=adj,
                )
                if not is_sup:
                    err_cnt += 1
                if (p_blks or i_blks) and not sp.manual_insertion:
                    warn_cnt += 1
                pr_step.add(ui)
            pl_idx.update(st_uids)
        return err_cnt, warn_cnt

    if cancel_check and cancel_check():
        raise RuntimeError("Auto-fix cancelled by user.")

    # Rung 3: Minimal closing-blocker deferral (search |B|=1 then |B|=2)
    r3_snapshot = [s.model_copy(deep=True) for s in work_steps]
    r3_before = _count_phys_issues(work_steps)
    step_of_unit = _step_index_map(work_steps)
    placed_prefix: set[int] = set()
    s_i = 0
    max_rung3_deferrals = 16
    while s_i < len(work_steps) and rung3_deferred < max_rung3_deferrals:
        if cancel_check and cancel_check():
            raise RuntimeError("Auto-fix cancelled by user.")
        st = work_steps[s_i]
        step_indices = {ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
        if st.locked:
            placed_prefix.update(step_indices)
            s_i += 1
            continue

        deferred_here = False
        for p_i, sp in enumerate(st.parts):
            ui = _u_idx_for_part(sp)
            if ui is None or sp.collision_free or sp.manual_insertion or ui in grouped_members:
                continue

            cur_dir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
            cn = float(np.linalg.norm(cur_dir))
            cur_dir = (cur_dir / cn) if cn > 1e-8 else geom.up_vec.copy()
            blks = _find_blocking_obstacles_for_dir(
                ui, cur_dir, placed_prefix, pts_list, unit_leaf_records, boxes,
                geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=6,
            )
            early_blks = [b for b in blks if b in step_of_unit and step_of_unit[b] < s_i]
            if not early_blks:
                continue

            locked_blks = [units_ordered[b].part_no for b in early_blks if work_steps[step_of_unit[b]].locked]
            if locked_blks:
                rung3_skips.append(f"{sp.part_no} blocked by locked {', '.join(locked_blks[:2])}")

            unlocked_blks = [
                b for b in early_blks
                if not work_steps[step_of_unit[b]].locked and b not in grouped_members
            ]
            if not unlocked_blks:
                continue

            chosen_subset: Optional[tuple[int, ...]] = None
            chosen_ui_dir: Optional[np.ndarray] = None
            chosen_target_slot: Optional[int] = None
            chosen_insert_new = False
            chosen_blk_dirs: dict[int, np.ndarray] = {}

            for r_size in (1, 2, 3):
                if len(unlocked_blks) < r_size or chosen_subset is not None:
                    break
                max_combos = 10 if r_size == 3 else 15
                for cand_b in itertools.islice(itertools.combinations(unlocked_blks[:6], r_size), max_combos):
                    b_set = set(cand_b)
                    # Check ui stays free AND anchored without b_set
                    prior_without_b = placed_prefix - b_set
                    ui_anchored_pool = prior_without_b | step_indices
                    ui_anchored = _compute_anchored_units(ui_anchored_pool, holders, holds, geom, adj)
                    if geom.units[ui].is_grounded or (not (holders[ui] - ui_anchored_pool) and (not placed_prefix or ui in ui_anchored)):
                        pass
                    else:
                        continue

                    new_ui_dir, ui_now_free, _ = _find_collision_free_dir(
                        ui, prior_without_b, pts_list, unit_leaf_records, centers,
                        geom.model_center, geom.model_diag, geom.up_vec, eff_tol,
                        mesh_cache, intersector_cache, principal_ax=principal_axes[ui],
                        unit_boxes=boxes, include_diagonals=True,
                    )
                    if not ui_now_free:
                        continue

                    # Verify every b in b_set has no dependent in [s_b .. s_i] that blocks deferral past s_i
                    dep_min_step = len(work_steps)
                    bad_dep = False
                    for b in cand_b:
                        for d in holds[b]:
                            if d == ui:
                                bad_dep = True
                                break
                            ds = step_of_unit.get(d)
                            if ds is not None and ds <= s_i:
                                bad_dep = True
                                break
                            if ds is not None and ds < dep_min_step:
                                dep_min_step = ds
                        if bad_dep:
                            break
                    if bad_dep:
                        continue

                    # Candidate destination after s_i: unlocked step in (s_i+1 .. dep_min_step-1), or insert right after s_i
                    slot_options: list[tuple[int, bool]] = [
                        (k, False)
                        for k in range(s_i + 1, min(len(work_steps), dep_min_step))
                        if not work_steps[k].locked
                    ]
                    slot_options.append((s_i + 1, True))

                    for tgt_slot, is_insert in slot_options:
                        # Build virtual placed before tgt_slot (excluding b_set moved to tgt_slot)
                        virt_prior = set()
                        for kk in range(tgt_slot):
                            for pp in work_steps[kk].parts:
                                p_idx = _u_idx_for_part(pp)
                                if p_idx is not None and p_idx not in b_set:
                                    virt_prior.add(p_idx)
                        virt_pool = virt_prior | b_set
                        virt_anchored = _compute_anchored_units(virt_pool, holders, holds, geom, adj)

                        # Gap 2: Verify intermediate steps between earliest `b` and `tgt_slot` stay grounded-anchored without `b_set`
                        earliest_bs = min(step_of_unit[b] for b in cand_b)
                        inter_ok = True
                        run_mid = {
                            _u_idx_for_part(pp)
                            for prev_k in range(earliest_bs)
                            for pp in work_steps[prev_k].parts
                            if _u_idx_for_part(pp) is not None and _u_idx_for_part(pp) not in b_set
                        }
                        for mid_k in range(earliest_bs, tgt_slot):
                            mid_uids = {
                                _u_idx_for_part(pp)
                                for pp in work_steps[mid_k].parts
                                if _u_idx_for_part(pp) is not None and _u_idx_for_part(pp) not in b_set
                            }
                            run_mid.update(mid_uids)
                            if mid_uids:
                                mid_anch = _compute_anchored_units(run_mid, holders, holds, geom, adj)
                                if not mid_uids.issubset(mid_anch):
                                    inter_ok = False
                                    break
                        if not inter_ok:
                            continue

                        all_b_valid = True
                        b_dirs_tmp: dict[int, np.ndarray] = {}
                        obs_running = set(virt_prior)
                        for b in cand_b:
                            missing_bh = holders[b] - virt_pool
                            b_float = bool(virt_prior and not geom.units[b].is_grounded and b not in virt_anchored)
                            if missing_bh or b_float:
                                all_b_valid = False
                                break
                            bd, b_free, _ = _find_collision_free_dir(
                                b, obs_running, pts_list, unit_leaf_records, centers,
                                geom.model_center, geom.model_diag, geom.up_vec, eff_tol,
                                mesh_cache, intersector_cache, principal_ax=principal_axes[b],
                                unit_boxes=boxes, include_diagonals=True,
                            )
                            if not b_free:
                                all_b_valid = False
                                break
                            b_dirs_tmp[b] = bd
                            obs_running.add(b)
                        if all_b_valid:
                            chosen_subset = cand_b
                            chosen_ui_dir = new_ui_dir
                            chosen_target_slot = tgt_slot
                            chosen_insert_new = is_insert
                            chosen_blk_dirs = b_dirs_tmp
                            break
                    if chosen_subset is not None:
                        break

            if chosen_subset is not None and chosen_ui_dir is not None and chosen_target_slot is not None:
                # Extract chosen blockers from their earlier steps
                moved_objs: list[StepPart] = []
                b_set = set(chosen_subset)
                for b in chosen_subset:
                    bs = step_of_unit[b]
                    for idx_p in range(len(work_steps[bs].parts) - 1, -1, -1):
                        cand_sp = work_steps[bs].parts[idx_p]
                        if _u_idx_for_part(cand_sp) == b:
                            popped = work_steps[bs].parts.pop(idx_p)
                            moved_objs.append(
                                popped.model_copy(
                                    update={
                                        "remove_dir": [round(float(v), 4) for v in chosen_blk_dirs[b]],
                                        "collision_checked": True,
                                        "collision_free": True,
                                    }
                                )
                            )
                            break

                st.parts[p_i] = sp.model_copy(
                    update={
                        "remove_dir": [round(float(v), 4) for v in chosen_ui_dir],
                        "collision_checked": True,
                        "collision_free": True,
                    }
                )
                if chosen_insert_new:
                    new_step = _make_extra_step(moved_objs, tiers[chosen_subset[0]]).model_copy(
                        update={
                            "operation": "close",
                            "sub_operations": ["close", "torque"],
                            "station": "Frame jig" if tiers[chosen_subset[0]] <= TIER_DECK else "Final assembly",
                            "joint_state": "final",
                            "gate_check": "Squareness",
                            "reason": f"Closing part deferred so {sp.part_no} can enter",
                        }
                    )
                    work_steps.insert(chosen_target_slot, new_step)
                else:
                    work_steps[chosen_target_slot].parts.extend(moved_objs)
                    work_steps[chosen_target_slot].operation = "close"
                    work_steps[chosen_target_slot].sub_operations = ["close", "torque"]
                    work_steps[chosen_target_slot].joint_state = "final"
                    work_steps[chosen_target_slot].gate_check = work_steps[chosen_target_slot].gate_check or "Squareness"
                    work_steps[chosen_target_slot].reason = f"Closing part deferred so {sp.part_no} can enter"

                # Mark unlocked intermediate frame/trapped steps as fit_loose until the deferred closure
                for lf_idx in range(1, min(s_i + 1, chosen_target_slot)):
                    ws_lf = work_steps[lf_idx]
                    if not ws_lf.locked and ws_lf.operation == "place":
                        ws_lf.operation = "fit_loose"
                        ws_lf.joint_state = "loose"
                        ws_lf.reason = ws_lf.reason or f"Keep loose until {units_ordered[chosen_subset[0]].part_no} closes"

                work_steps = [ws for ws in work_steps if len(ws.parts) > 0]
                step_of_unit = _step_index_map(work_steps)
                rung3_deferred += len(moved_objs)
                reordered_parts += len(moved_objs)
                deferred_here = True
                break
            elif not locked_blks:
                rung3_skips.append(
                    f"{sp.part_no}: deferring {'/'.join(units_ordered[b].part_no for b in unlocked_blks[:2])} broke support or did not clear path"
                )

        if deferred_here:
            # Recompute prefix cleanly after structural shift
            placed_prefix = set()
            s_i = 0
            continue
        placed_prefix.update(step_indices)
        s_i += 1

    if rung3_deferred > 0:
        r3_after = _count_phys_issues(work_steps)
        if r3_after >= r3_before:
            work_steps = r3_snapshot
            rung3_skips.append(f"Rolled back {rung3_deferred} deferral(s) because physical issues did not decrease ({r3_before} -> {r3_after})")
            rung3_deferred = 0

    if cancel_check and cancel_check():
        raise RuntimeError("Auto-fix cancelled by user.")

    # Rung 4: Intra-step sibling conflict resolution (reorder within step or split to consecutive unlocked step)
    def _count_intra_issues(cur_steps: list[AssemblyStep]) -> int:
        cnt = 0
        for wst in cur_steps:
            prior_s: set[int] = set()
            for wsp in wst.parts:
                wui = _u_idx_for_part(wsp)
                if wui is None:
                    continue
                if not wsp.manual_insertion and prior_s:
                    wd = np.array(wsp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                    wn = float(np.linalg.norm(wd))
                    wd = (wd / wn) if wn > 1e-8 else geom.up_vec.copy()
                    if _find_blocking_obstacles_for_dir(
                        wui, wd, prior_s, pts_list, unit_leaf_records, boxes,
                        geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                    ):
                        cnt += 1
                prior_s.add(wui)
        return cnt

    r4_snapshot = [s.model_copy(deep=True) for s in work_steps]
    r4_before = _count_phys_issues(work_steps)
    r4_intra_before = _count_intra_issues(work_steps)
    placed_r4: set[int] = set()
    s_i = 0
    while s_i < len(work_steps):
        if cancel_check and cancel_check():
            raise RuntimeError("Auto-fix cancelled by user.")
        st = work_steps[s_i]
        step_indices = {ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
        if st.locked:
            placed_r4.update(step_indices)
            s_i += 1
            continue

        prior_in_step: list[int] = []
        split_out: list[StepPart] = []
        changed_step = False
        new_order: list[StepPart] = []

        for sp in st.parts:
            ui = _u_idx_for_part(sp)
            if ui is None or sp.manual_insertion:
                new_order.append(sp)
                if ui is not None:
                    prior_in_step.append(ui)
                continue
            cur_dir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
            cn = float(np.linalg.norm(cur_dir))
            cur_dir = (cur_dir / cn) if cn > 1e-8 else geom.up_vec.copy()
            intra_blks = _find_blocking_obstacles_for_dir(
                ui, cur_dir, set(prior_in_step), pts_list, unit_leaf_records, boxes,
                geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=3,
            )
            if not intra_blks and (sp.unit_id not in sim_red_unit_ids or len(st.parts) <= 1):
                new_order.append(sp)
                prior_in_step.append(ui)
                continue

            # Try placing `sp` *before* earliest hitting sibling inside `new_order` if holders allow and reverse is clear
            hit_pos = next((k for k, prev_sp in enumerate(new_order) if _u_idx_for_part(prev_sp) in intra_blks), None)
            swapped_clean = False
            if hit_pos is not None:
                displaced_uids = {_u_idx_for_part(x) for x in new_order[hit_pos:] if _u_idx_for_part(x) is not None}
                if not (holders[ui] & displaced_uids):
                    # Verify ui is clear before hit_pos AND displaced siblings don't hit ui
                    obs_before_hit = placed_r4 | {_u_idx_for_part(x) for x in new_order[:hit_pos] if _u_idx_for_part(x) is not None}
                    ui_blks_early = _find_blocking_obstacles_for_dir(
                        ui, cur_dir, obs_before_hit, pts_list, unit_leaf_records, boxes,
                        geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                    )
                    if not ui_blks_early:
                        disp_ok = True
                        for x in new_order[hit_pos:]:
                            xu = _u_idx_for_part(x)
                            if xu is None:
                                continue
                            xd_raw = np.array(x.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                            xd_norm = float(np.linalg.norm(xd_raw))
                            xd = (xd_raw / xd_norm) if xd_norm > 1e-8 else geom.up_vec.copy()
                            if _find_blocking_obstacles_for_dir(
                                xu, xd, {ui}, pts_list, unit_leaf_records, boxes,
                                geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                            ):
                                disp_ok = False
                                break
                        if disp_ok:
                            new_order.insert(hit_pos, sp)
                            prior_in_step.append(ui)
                            rung4_resolved += 1
                            changed_step = True
                            swapped_clean = True
            if not swapped_clean:
                if ui in grouped_members:
                    new_order.append(sp)
                    prior_in_step.append(ui)
                    rung4_skips.append(f"{sp.part_no}: keep-together constraint prevents splitting sibling conflict")
                else:
                    # Prefer deferring conflicting earlier sibling(s) after `sp` when none holds `ui`
                    blk_siblings = [x for x in new_order if _u_idx_for_part(x) in intra_blks]
                    blk_uids = {_u_idx_for_part(x) for x in blk_siblings if _u_idx_for_part(x) is not None}
                    can_defer_blks = (
                        bool(blk_siblings)
                        and not (holders[ui] & blk_uids)
                        and not any((holds[bu] & step_indices) or (bu in grouped_members) for bu in blk_uids)
                    )
                    if can_defer_blks:
                        new_order = [x for x in new_order if x not in blk_siblings]
                        prior_in_step = [x_ui for x_ui in prior_in_step if x_ui not in blk_uids]
                        new_order.append(sp)
                        prior_in_step.append(ui)
                        split_out.extend(blk_siblings)
                        rung4_resolved += 1
                        changed_step = True
                    elif not (holds[ui] & step_indices):
                        split_out.append(sp)
                        rung4_resolved += 1
                        changed_step = True
                    else:
                        new_order.append(sp)
                        prior_in_step.append(ui)
                        rung4_skips.append(f"{sp.part_no}: sibling support prevented automatic step split")

        st.parts = new_order
        if split_out and len(new_order) > 0:
            # Verify no remaining part in `new_order` loses anchoring when `split_out` moves to `s_i + 1`.
            # Restore only the specific part(s) whose removal orphans a sibling instead of discarding all splits.
            new_uids = {u_x for x in new_order if (u_x := _u_idx_for_part(x)) is not None}
            anc_before_split = _compute_anchored_units(placed_r4 | step_indices, holders, holds, geom, adj)
            anc_after_split = _compute_anchored_units(placed_r4 | new_uids, holders, holds, geom, adj)
            orphaned_in_stay = (new_uids & anc_before_split) - anc_after_split
            if orphaned_in_stay:
                keep_back: list[StepPart] = []
                truly_split: list[StepPart] = []
                for sx in split_out:
                    su = _u_idx_for_part(sx)
                    test_uids = new_uids | ({su} if su is not None else set())
                    if su is not None and (orphaned_in_stay & _compute_anchored_units(placed_r4 | test_uids, holders, holds, geom, adj)):
                        keep_back.append(sx)
                        new_uids.add(su)
                        rung4_skips.append(f"{sx.part_no}: kept in Step {s_i + 1} to preserve sibling anchoring")
                    else:
                        truly_split.append(sx)
                st.parts = new_order + keep_back
                split_out = truly_split
            if split_out:
                first_ui = _u_idx_for_part(split_out[0])
                work_steps.insert(
                    s_i + 1,
                    _make_extra_step(split_out, tiers[first_ui] if first_ui is not None else TIER_INNER),
                )
        elif split_out:
            st.parts = new_order + split_out
        if changed_step:
            work_steps = [ws for ws in work_steps if len(ws.parts) > 0]
        for sp in st.parts:
            ui = _u_idx_for_part(sp)
            if ui is not None:
                placed_r4.add(ui)
        s_i += 1

    if rung4_resolved > 0:
        r4_after = _count_phys_issues(work_steps)
        r4_intra_after = _count_intra_issues(work_steps)
        if r4_after > r4_before or (r4_after == r4_before and r4_intra_after >= r4_intra_before):
            work_steps = r4_snapshot
            rung4_skips.append(f"Rolled back {rung4_resolved} intra-step change(s) because issues did not decrease ({r4_before} -> {r4_after}, intra {r4_intra_before} -> {r4_intra_after})")
            rung4_resolved = 0

    # Re-run fast vector heal after Rungs 3-4 before checking Rung 5
    h_post, _ = _heal_directions(work_steps)
    fixed_directions += h_post

    # Fast second pass: if Rung 4 split crowded steps and issues remain, run one more quick
    # intra-step heal & split pass so newly separated parts can take clean straight-line paths.
    if rung4_resolved > 0 and sum(_count_phys_issues(work_steps)) > 0:
        if cancel_check and cancel_check():
            raise RuntimeError("Auto-fix cancelled by user.")
        p2_before = _count_phys_issues(work_steps)
        p2_snap = [s.model_copy(deep=True) for s in work_steps]
        p2_fixed = 0
        s_j = 0
        placed_p2: set[int] = set()
        while s_j < len(work_steps):
            st2 = work_steps[s_j]
            st2_indices = {ui for sp in st2.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
            if st2.locked or len(st2.parts) <= 1:
                placed_p2.update(st2_indices)
                s_j += 1
                continue
            prior2: list[int] = []
            keep2: list[StepPart] = []
            split2: list[StepPart] = []
            for sp in st2.parts:
                ui = _u_idx_for_part(sp)
                if ui is None or sp.manual_insertion:
                    keep2.append(sp)
                    if ui is not None:
                        prior2.append(ui)
                    continue
                cd = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                cn = float(np.linalg.norm(cd))
                cd = (cd / cn) if cn > 1e-8 else geom.up_vec.copy()
                blks2 = _find_blocking_obstacles_for_dir(
                    ui, cd, set(prior2), pts_list, unit_leaf_records, boxes,
                    geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                )
                if blks2 and ui not in grouped_members and not (holds[ui] & st2_indices):
                    split2.append(sp)
                    p2_fixed += 1
                else:
                    keep2.append(sp)
                    prior2.append(ui)
            if split2 and keep2:
                st2.parts = keep2
                first_ui2 = _u_idx_for_part(split2[0])
                work_steps.insert(
                    s_j + 1,
                    _make_extra_step(split2, tiers[first_ui2] if first_ui2 is not None else TIER_INNER),
                )
                placed_p2.update(_u_idx_for_part(x) for x in keep2 if _u_idx_for_part(x) is not None)
                s_j += 1
            else:
                placed_p2.update(st2_indices)
            s_j += 1
        if p2_fixed > 0:
            h_p2, _ = _heal_directions(work_steps)
            p2_after = _count_phys_issues(work_steps)
            if p2_after < p2_before:
                fixed_directions += h_p2
                rung4_resolved += p2_fixed
            else:
                work_steps = p2_snap

    # Scorer-guided intelligent rearrangement (ML local weights from `sequence_scorer.py`):
    # For remaining blocked or unsupported unlocked parts, evaluate moving:
    #   1) inside the same step (before or after siblings),
    #   2) into another existing unlocked step, or
    #   3) into a newly created dedicated step,
    # and pick the lowest-cost valid collision-free & supported placement.
    sg_initial = _count_phys_issues(work_steps)
    if sum(sg_initial) > 0:
        if cancel_check and cancel_check():
            raise RuntimeError("Auto-fix cancelled by user.")
        sg_before = sg_initial
        sg_snap = [s.model_copy(deep=True) for s in work_steps]
        sg_moved_ids: set[int] = set()
        sg_changes = 0
        sg_limit = min(16, max(4, sum(sg_before) * 2))

        for _sg_round in range(sg_limit):
            if cancel_check and cancel_check():
                raise RuntimeError("Auto-fix cancelled by user.")
            # Locate first unresolved unlocked part that hasn't already been moved this pass
            target_info: Optional[tuple[int, int, StepPart, int, set[int]]] = None
            prefix_pool: set[int] = set()
            for st_idx, st_cur in enumerate(work_steps):
                st_ids = {u for p_x in st_cur.parts for u in [_u_idx_for_part(p_x)] if u is not None}
                if not st_cur.locked:
                    prior_cur: set[int] = set()
                    for p_idx, sp_cur in enumerate(st_cur.parts):
                        u_cur = _u_idx_for_part(sp_cur)
                        if u_cur is None:
                            continue
                        if not sp_cur.manual_insertion and u_cur not in sg_moved_ids and u_cur not in grouped_members:
                            cd_cur = np.array(sp_cur.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                            cn_cur = float(np.linalg.norm(cd_cur))
                            cd_cur = (cd_cur / cn_cur) if cn_cur > 1e-8 else geom.up_vec.copy()
                            obs_cur = prefix_pool | prior_cur
                            is_blocked = bool(
                                obs_cur
                                and _find_blocking_obstacles_for_dir(
                                    u_cur, cd_cur, obs_cur, pts_list, unit_leaf_records, boxes,
                                    geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                                )
                            )
                            is_unsup = bool(holders[u_cur] - (prefix_pool | st_ids))
                            if is_blocked or is_unsup:
                                target_info = (st_idx, p_idx, sp_cur, u_cur, set(st_ids))
                                break
                        prior_cur.add(u_cur)
                if target_info is not None:
                    break
                prefix_pool.update(st_ids)

            if target_info is None:
                break

            src_s, src_p, src_sp, ui, src_ids = target_info
            sg_moved_ids.add(ui)

            # Skip if moving this part out would leave parts resting directly on it unsupported in src_s
            held_in_src = holds[ui] & (src_ids - {ui})
            # Temporarily compute pools without `ui`
            best_score: Optional[float] = None
            best_action: Optional[tuple[str, int, int, np.ndarray]] = None  # (kind, target_step, insert_pos, dir)
            src_step_obj = work_steps[src_s]
            src_center = centers[ui]

            # Build step index sets without ui
            step_sets: list[set[int]] = []
            for st_i, st_o in enumerate(work_steps):
                s_set = {u for x in st_o.parts for u in [_u_idx_for_part(x)] if u is not None and u != ui}
                step_sets.append(s_set)

            def _score_slot(kind: str, tgt_s: int, pool_before: set[int], pool_step: set[int], cand_dir: np.ndarray) -> float:
                step_dist = abs(tgt_s - src_s)
                same_part_bonus = 1.0 if any(
                    x.part_no == src_sp.part_no and x.unit_id != src_sp.unit_id
                    for x in (work_steps[tgt_s].parts if 0 <= tgt_s < len(work_steps) else [])
                ) else 0.0
                top_down = float(np.dot(cand_dir, geom.up_vec))
                raw_prev_dir = np.array(src_sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                prev_norm = float(np.linalg.norm(raw_prev_dir))
                prev_dir = (raw_prev_dir / prev_norm) if prev_norm > 1e-8 else geom.up_vec
                reorient = 1.0 if float(np.dot(cand_dir, prev_dir)) < 0.95 else 0.0
                unheld_pen = 0.0 if (geom.units[ui].is_grounded or not (holders[ui] - (pool_before | pool_step))) else 1.0
                new_step_pen = 0.35 if kind == "new_step" else 0.0
                return score_candidate(
                    {
                        "travel": float(step_dist) / max(1.0, float(len(work_steps))) + float(np.linalg.norm(src_center - geom.model_center)) / max(1.0, geom.model_diag) * 0.1,
                        "top_down": -top_down,
                        "reorient": reorient,
                        "unheld": unheld_pen,
                        "same_pattern_group": same_part_bonus,
                        "role_tier_delta": float(abs(tgt_s - src_s)) * 0.1 + new_step_pen,
                    },
                    profile=scorer_profile,
                    cache_dir=cache_dir,
                )

            def _try_candidate(kind: str, tgt_s: int, ins_pos: int, obs_before: set[int], pool_step: set[int]) -> None:
                nonlocal best_score, best_action
                # Support & user-precedence check: never violate holders (A before B) or holds (B after A)
                if not geom.units[ui].is_grounded and (holders[ui] - (obs_before | pool_step)):
                    return
                if holds[ui] & obs_before:
                    return
                c_dir, is_free, _ = _find_collision_free_dir(
                    ui, obs_before, pts_list, unit_leaf_records, centers,
                    geom.model_center, geom.model_diag, geom.up_vec, eff_tol,
                    mesh_cache, intersector_cache, principal_ax=principal_axes[ui],
                    unit_boxes=boxes, include_diagonals=True,
                )
                if not is_free:
                    return
                sc = _score_slot(kind, tgt_s, obs_before, pool_step, c_dir)
                if best_score is None or sc < best_score:
                    best_score = sc
                    best_action = (kind, tgt_s, ins_pos, c_dir)

            # 1) Try moving earlier/later inside the same step (if unlocked)
            if len(src_step_obj.parts) > 1:
                prefix_src: set[int] = set().union(*step_sets[:src_s]) if src_s > 0 else set()
                _try_candidate("intra", src_s, 0, prefix_src, step_sets[src_s])
                if not held_in_src:
                    _try_candidate("intra", src_s, len(src_step_obj.parts) - 1, prefix_src | step_sets[src_s], step_sets[src_s])

            # 2) Try moving to another existing unlocked step (only if not breaking held parts in src_s)
            if not held_in_src:
                cum_before: set[int] = set()
                for tgt_s, tgt_obj in enumerate(work_steps):
                    if tgt_s != src_s and not tgt_obj.locked:
                        _try_candidate("cross", tgt_s, len(tgt_obj.parts), set(cum_before), step_sets[tgt_s])
                    cum_before.update(step_sets[tgt_s])

            # 3) Try creating a new dedicated step right before or after src_s (if src_s has >1 part)
            if len(src_step_obj.parts) > 1:
                prefix_src = set().union(*step_sets[:src_s]) if src_s > 0 else set()
                _try_candidate("new_step", src_s, 0, prefix_src, set())
                if not held_in_src:
                    _try_candidate("new_step", src_s + 1, 0, prefix_src | step_sets[src_s], set())

            if best_action is None:
                continue

            kind, tgt_s, ins_pos, best_dir = best_action
            move_snap = [s.model_copy(deep=True) for s in work_steps]
            move_before = _count_phys_issues(work_steps)
            moved_part = src_sp.model_copy(
                update={
                    "remove_dir": [float(best_dir[0]), float(best_dir[1]), float(best_dir[2])],
                    "collision_free": False,
                    "collision_checked": False,
                    "suggested": True,
                }
            )
            # Remove from source step
            src_step_obj.parts = [p for idx_p, p in enumerate(src_step_obj.parts) if idx_p != src_p]
            if kind == "intra":
                clamped_pos = max(0, min(ins_pos, len(src_step_obj.parts)))
                src_step_obj.parts.insert(clamped_pos, moved_part)
            elif kind == "cross":
                work_steps[tgt_s].parts.append(moved_part)
            else:
                new_st = _make_extra_step([moved_part], tiers[ui] if ui < len(tiers) else TIER_INNER)
                insert_at = max(0, min(tgt_s, len(work_steps)))
                work_steps.insert(insert_at, new_st)
            work_steps = [ws for ws in work_steps if len(ws.parts) > 0]
            move_after = _count_phys_issues(work_steps)
            if move_after < move_before:
                if kind == "intra":
                    scorer_intra_moved += 1
                elif kind == "cross":
                    scorer_cross_moved += 1
                else:
                    scorer_new_steps += 1
                sg_changes += 1
            else:
                work_steps = move_snap

        if sg_changes > 0:
            sg_after = _count_phys_issues(work_steps)
            if sg_after < sg_before:
                reordered_parts += sg_changes
            else:
                work_steps = sg_snap
                scorer_intra_moved = 0
                scorer_cross_moved = 0
                scorer_new_steps = 0

    # Rung 7: 2-segment / angled escape route hints (`manual_reason`) for remaining blocked parts
    if include_two_segment:
        placed_r5: set[int] = set()
        for st in work_steps:
            prior_in_step: set[int] = set()
            step_indices = {ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
            if not st.locked:
                for p_i, sp in enumerate(st.parts):
                    if cancel_check and cancel_check():
                        raise RuntimeError("Auto-fix cancelled by user.")
                    ui = _u_idx_for_part(sp)
                    if ui is None:
                        continue
                    if not sp.collision_free and not sp.manual_insertion:
                        hint = _find_two_segment_escape(
                            ui,
                            placed_r5 | prior_in_step,
                            pts_list,
                            unit_leaf_records,
                            boxes,
                            geom.model_diag,
                            eff_tol,
                            mesh_cache,
                            intersector_cache,
                        )
                        if hint and hint != sp.manual_reason:
                            st.parts[p_i] = sp.model_copy(update={"manual_reason": hint})
                            rung5_proposed += 1
                    prior_in_step.add(ui)
            placed_r5.update(step_indices)

    # Refresh step numbers, titles (if unlocked auto-inserted), BOM counts, and safe explode distances
    placed_boxes_all: list[tuple[np.ndarray, np.ndarray]] = []
    for idx_st, st in enumerate(work_steps, start=1):
        st.step_number = idx_st
        if not st.locked and st.title and " - " in st.title and st.title.startswith("Step "):
            suffix_t = st.title.split(" - ", 1)[1]
            st.title = f"Step {idx_st} - {suffix_t}"

        bom_map: dict[tuple[str, str], dict] = {}
        group = []
        for sp in st.parts:
            ui = _u_idx_for_part(sp)
            u_node = units_ordered[ui] if ui is not None else None
            key = (sp.part_no or sp.step_name, sp.step_name)
            if key not in bom_map:
                bom_map[key] = {
                    "part_no": sp.part_no or sp.step_name,
                    "qty": 0,
                    "step_name": sp.step_name,
                    "node_type": "subassembly" if (sp.node_type == "subassembly") else "part",
                    "volume_mm3": round(float(u_node.volume_mm3), 3) if u_node is not None else 0.0,
                }
            bom_map[key]["qty"] += 1
            if ui is not None:
                group.append((ui, np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64), bool(sp.collision_free)))

        if not st.locked:
            from ..models import BomLine as _BomLine
            st.bom = [_BomLine(**v) for v in bom_map.values()]
        if not st.locked and len(group) == len(st.parts) and len(group) > 0:
            new_dists = _compute_step_explode_distances(group, boxes, placed_boxes_all, geom.model_diag, eff_tol)
            for p_i, dist in enumerate(new_dists):
                if not st.parts[p_i].explode_override:
                    st.parts[p_i].explode_dist = dist
        for sp in st.parts:
            ui = _u_idx_for_part(sp)
            if ui is not None:
                placed_boxes_all.append(boxes[ui])

    val = _get_val(work_steps)
    if _sequence_signature(work_steps) != _sequence_signature(safe_steps_before_generic):
        if repair_iterations >= MAX_REPAIR_ITERS:
            iteration_cap_hit = True
            rung3_skips.append(
                f"Repair iteration limit ({MAX_REPAIR_ITERS}) reached; final candidate was not committed."
            )
            work_steps = safe_steps_before_generic
            fixed_directions = fixed_directions_before_generic
            val = _get_val(work_steps)
        else:
            try:
                from ..simulator import compute_step_state_hash, simulate_sequence

                effective_settings = (settings or ProjectSettings()).model_copy(update={"up_axis": eff_up})
                candidate_locked_snapshot = [
                    json.dumps(st.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
                    for st in work_steps
                    if st.locked
                ]
                if candidate_locked_snapshot != locked_step_snapshot:
                    locked_titles = [
                        st.title or f"Step {st.step_number}"
                        for st in work_steps
                        if st.locked
                    ]
                    blocked_locked_steps.update(locked_titles)
                    rung3_skips.append(
                        f"Final repair blocked because locked step {', '.join(locked_titles[:2]) or '(unnamed)'} changed."
                    )
                    work_steps = safe_steps_before_generic
                    fixed_directions = fixed_directions_before_generic
                    val = _get_val(work_steps)
                else:
                    if skip_simulation:
                        baseline_validation = _get_val(safe_steps_before_generic)
                        if int(val.get("unresolved_count", 0)) > int(baseline_validation.get("unresolved_count", 0)):
                            rung3_skips.append("Final repair rolled back: unresolved root issues increased.")
                            work_steps = safe_steps_before_generic
                            fixed_directions = fixed_directions_before_generic
                            val = _get_val(work_steps)
                        else:
                            repair_iterations += 1
                    else:
                        baseline_hash = compute_step_state_hash(tree, safe_steps_before_generic, effective_settings)
                        baseline_report = cur_repair_report
                        if baseline_report is None or baseline_report.step_state_hash != baseline_hash:
                            baseline_report = simulate_sequence(
                                tree,
                                cache_dir,
                                file_hash,
                                glb_files,
                                safe_steps_before_generic,
                                settings=effective_settings,
                                state_source="live_request",
                                cancel_check=cancel_check,
                            )
                        candidate_report = simulate_sequence(
                            tree,
                            cache_dir,
                            file_hash,
                            glb_files,
                            work_steps,
                            settings=effective_settings,
                            state_source="live_request",
                            cancel_check=cancel_check,
                        )
                        baseline_validation = _get_val(safe_steps_before_generic)
                        if (
                            baseline_report.step_state_hash != baseline_hash
                            or candidate_report.step_state_hash
                            != compute_step_state_hash(tree, work_steps, effective_settings)
                            or not _repair_quality_is_acceptable(
                                int(baseline_report.red_count),
                                int(baseline_report.amber_count),
                                int(baseline_validation.get("unresolved_count", 0)),
                                int(candidate_report.red_count),
                                int(candidate_report.amber_count),
                                int(val.get("unresolved_count", 0)),
                            )
                        ):
                            msg = (
                                "Final repair rolled back after simulation: Red, Amber, or unresolved root issues did not meet the safe-improvement rule."
                            )
                            rung3_skips.append(msg)
                            if int(candidate_report.amber_count) > int(baseline_report.amber_count):
                                rejected_amber_repairs.append(
                                    f"final_repair: amber {int(baseline_report.amber_count)}->{int(candidate_report.amber_count)}"
                                )
                            work_steps = safe_steps_before_generic
                            fixed_directions = fixed_directions_before_generic
                            val = _get_val(work_steps)
                        else:
                            cur_repair_report = candidate_report
                            repair_iterations += 1
            except Exception as exc:
                if cancel_check and cancel_check():
                    raise
                rung3_skips.append(f"Final repair rolled back because simulation could not verify it: {exc}")
                work_steps = safe_steps_before_generic
                fixed_directions = fixed_directions_before_generic
                val = _get_val(work_steps)

    # Rung 6: Build transparent escalation summary covering every rung that ran
    rung_summary: list[str] = [
        f"Rung 1 (Vector heal): updated {fixed_directions} vector(s)"
        + (f" ({locked_blk_cnt} in locked steps skipped)" if locked_blk_cnt else "."),
        f"Rung 2 (Support repair): moved {rung2_moved} part(s)"
        + (f" — {'; '.join(dict.fromkeys(rung2_skips[:2]))}" if rung2_skips else "."),
        f"Rung 3 (Defer blockers): deferred {rung3_deferred} closing blocker(s)"
        + (f" — {'; '.join(dict.fromkeys(rung3_skips[:2]))}" if rung3_skips else "."),
        f"Rung 4 (Intra-step split): resolved {rung4_resolved} same-step conflict(s)"
        + (f" — {'; '.join(dict.fromkeys(rung4_skips[:2]))}" if rung4_skips else "."),
        f"ML Scorer ({scorer_profile}): moved {scorer_intra_moved} in-step, {scorer_cross_moved} cross-step, created {scorer_new_steps} new step(s).",
        f"Rung 5 (2-segment paths): proposed {rung5_proposed} angled fit route(s).",
    ]
    rem_unres = int(val.get("unresolved_count", 0))
    acc_manual = int(val.get("accepted_manual_count", 0))
    if rem_unres == 0:
        rung_summary.append(
            f"Rung 6 (Complete): 0 unresolved root issues"
            + (f" ({acc_manual} manual insertion(s) accepted)." if acc_manual else ".")
        )
    else:
        rung_summary.append(
            f"Rung 6 (Review needed): {rem_unres} unresolved root issue(s) remain — inspect in 3D, edit order, or click Accept Manual."
        )
    if iteration_cap_hit:
        rung_summary.append(
            f"Auto-Fix stopped at the {MAX_REPAIR_ITERS}-repair verification cap; remaining candidates need review."
        )
    if blocked_locked_steps:
        rung_summary.append(
            f"Repairs blocked by locked step(s): {', '.join(sorted(blocked_locked_steps))}."
        )
    if rung3_skips:
        rung_summary.append("Review: " + "; ".join(dict.fromkeys(rung3_skips[:3])))
    if rejected_amber_repairs:
        rung_summary.append(
            f"Rejected {len(rejected_amber_repairs)} repair(s) under Amber budget (cap={MAX_ADDED_AMBER_FINDINGS}): "
            + "; ".join(dict.fromkeys(rejected_amber_repairs[:3]))
        )

    return {
        "steps": val["steps"],
        "fixed_directions": fixed_directions,
        "reordered_parts": reordered_parts,
        "support_warnings": val["support_warnings"],
        "interlock_warnings": val["interlock_warnings"],
        "reachable_next_unit_ids": val["reachable_next_unit_ids"],
        "diagnostics": val["diagnostics"],
        "raw_warnings_count": val["raw_warnings_count"],
        "accepted_manual_count": val["accepted_manual_count"],
        "unresolved_count": val["unresolved_count"],
        "repair_iterations": repair_iterations,
        "iteration_cap_hit": iteration_cap_hit,
        "rejected_amber_repairs": rejected_amber_repairs,
        "blocked_locked_steps": sorted(blocked_locked_steps),
        "rung_summary": rung_summary,
        "joints": val.get("joints", []),
        "joints_confirmed_count": val.get("joints_confirmed_count", 0),
        "joints_total_count": val.get("joints_total_count", 0),
        "effort_metrics": val.get("effort_metrics", {}),
    }


