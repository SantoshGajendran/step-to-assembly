"""Sequencing submodule: strategies.forward."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
import sys
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np
import trimesh

from ...models import (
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
from ...step_parser import PARSER_VERSION
from ...u3d_writer import decimate_mesh_to
from ...sequence_scorer import get_weights_snapshot, score_candidate

from ..classifiers import (
    _classify_all_units,
    _classify_category_phases,
    _collect_unit_mate_axes,
    _detect_assembly_patterns,
    _detect_joints_from_geometry,
    _identify_fastener_hosts,
    _infer_category_profile,
    _patterns_to_constraints,
    _select_base_anchor,
)
from ..core import TIER_BASE, TIER_DECK, TIER_DOOR, TIER_INNER, TIER_UPRIGHT, _AssemblyGeomSummary, _collect_leaves, _compute_anchored_units, _compute_unit_exposures, _find_blocking_obstacles_for_dir, _find_collision_free_dir
from ..dag import _apply_constraints_safe, _build_blocking_graph, _build_support_dag, _build_trap_graph
from ..mounting_tree import extract_hierarchical_subassembly_plans
from ..step_builder import _materialize_steps_from_order


def _build_spatial_pattern_groups(
    units: list[AssemblyNode],
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
    fasteners: set[int],
    fastener_hosts: dict[int, set[int]],
    active: set[int],
) -> list[set[int]]:
    """Group identical units sharing the same host (e.g. hub bolt circle vs housing bolts) into spatial macro-units."""
    buckets: dict[tuple, list[int]] = {}
    for i in active:
        u = units[i]
        # Only group identical single parts or fasteners, never heterogeneous subassemblies
        if u.node_type == "subassembly" and i not in fasteners:
            continue
        leaves = _collect_leaves(u)
        mesh_sig = tuple(sorted(l.mesh_id or "" for l in leaves))
        # Determine primary host: largest contacted neighbor (or fastener host)
        host_pool = fastener_hosts.get(i) or set(adj.get(i, []))
        host_pool = {h for h in host_pool if h not in fasteners}
        if not host_pool:
            continue
        primary_host = max(host_pool, key=lambda h: (geom.units[h].volume, -h))
        b = geom.units[i]
        vol_q = round(float(b.volume), 1)
        key = (mesh_sig, primary_host, vol_q, i in fasteners)
        buckets.setdefault(key, []).append(i)
    return [set(idxs) for idxs in buckets.values() if len(idxs) >= 2]


def _solve_forward_strategy(
    strategy_id: Literal["bottom_up", "inside_out", "subassembly_first", "axial_stack", "exposure_peel", "line_sweep"],
    units: list[AssemblyNode],
    ctx,
    active_subset: Optional[set[int]] = None,
    fixed_obstacles: Optional[set[int]] = None,
    min_parts_per_step: int = 3,
    max_parts_per_step: int = 8,
    tolerance_mm: float = 2.0,
    sequence_constraints: Optional[list[SequenceConstraint]] = None,
    category_profile: str = "generic",
    fastener_order: str = "after_host",
    line_axis: Optional[str] = None,
    exposure_band_margin: float = 0.25,
    role_overrides: Optional[dict[str, str]] = None,
    anchor_unit_id: Optional[str] = None,
    anchor_instance_path: Optional[str] = None,
    anchor_part_no: Optional[str] = None,
    start_step_num: int = 1,
    step_source: Literal["auto", "manual"] = "auto",
    cancel_check: Optional[Callable[[], bool]] = None,
    custom_subassembly_groups: Optional[list] = None,
    patterns: Optional[dict[str, list[dict]]] = None,
    joints: Optional[list[JointSpec]] = None,
    mounting_tree: Optional[MountingTree] = None,
    shared_cache: Optional[dict] = None,
    time_budget_s: Optional[float] = None,
    scorer_cache_dir: Optional[Path] = None,
    use_mate_axes: bool = False,
) -> list[dict]:
    """Forward base-to-top greedy assembly solver parameterized by pluggable `SequenceStrategy` soft costs."""
    (
        mesh_cache,
        intersector_cache,
        boxes,
        centers,
        geom,
        adj,
        enclosed_by,
        encloses,
        pts_list,
        unit_leaf_records,
        principal_axes,
    ) = ctx
    n = len(units)
    active = set(range(n)) if active_subset is None else set(active_subset)
    fixed = set() if fixed_obstacles is None else set(fixed_obstacles)
    if not active:
        return []

    all_pool = active | fixed
    anchor_idx = _select_base_anchor(
        geom, adj, all_pool,
        units=units,
        anchor_unit_id=anchor_unit_id,
        anchor_instance_path=anchor_instance_path,
        anchor_part_no=anchor_part_no,
    )
    tiers, confs = _classify_all_units(
        geom, adj, encloses, enclosed_by, tolerance_mm, anchor_idx,
        units=units,
        role_overrides=role_overrides,
    )
    eff_joints = list(joints) if joints is not None else _detect_joints_from_geometry(units, ctx)
    eff_patterns = (
        patterns
        if patterns is not None
        else _detect_assembly_patterns(units, ctx, joints=eff_joints, tiers=tiers, anchor_idx=anchor_idx)
    )
    eff_profile = (
        _infer_category_profile(units, geom, adj, tiers, eff_patterns)
        if (not category_profile or category_profile == "generic")
        else category_profile
    )
    scorer_weights = get_weights_snapshot(scorer_cache_dir, eff_profile)
    phases = _classify_category_phases(units, tiers, eff_profile, role_overrides=role_overrides, patterns=eff_patterns)
    holders, holds = _build_support_dag(geom, adj, tiers, anchor_idx, tolerance_mm)
    pattern_constraints = _patterns_to_constraints(units, eff_patterns, tiers, anchor_idx)
    merged_constraints = list(sequence_constraints or [])
    if pattern_constraints:
        active_ids = {units[i].id for i in active}
        fixed_ids = {units[i].id for i in fixed}
        for pc in pattern_constraints:
            if pc.kind == "before":
                if (pc.a_part_or_unit in active_ids or pc.a_part_or_unit in fixed_ids) and (pc.b_part_or_unit in active_ids):
                    merged_constraints.append(pc)
            elif pc.kind == "group":
                refs = set(pc.unit_or_part_nos or [])
                if refs and refs.issubset(active_ids):
                    merged_constraints.append(pc)
    grouped_units, _constraint_warns = _apply_constraints_safe(
        units, holders, holds, merged_constraints
    )
    fasteners, fastener_hosts = _identify_fastener_hosts(units, geom, adj)
    unit_mate_axes: dict[int, list[np.ndarray]] = (
        _collect_unit_mate_axes(units, adj, cache_dir=scorer_cache_dir, fit_tol_mm=max(0.1, min(1.0, tolerance_mm)))
        if use_mate_axes
        else {}
    )

    sub_group_by_u: dict[int, Optional[str]] = {}
    station_overrides: dict[int, str] = {}
    if mounting_tree is not None:
        if shared_cache is not None and "mt_plans" in shared_cache:
            mt_plans, station_overrides = shared_cache["mt_plans"]
        else:
            mt_plans, station_overrides = extract_hierarchical_subassembly_plans(
                units,
                ctx,
                mounting_tree,
                tiers,
                joints=eff_joints,
                patterns=eff_patterns,
                tolerance_mm=tolerance_mm,
            )
            if shared_cache is not None:
                shared_cache["mt_plans"] = (mt_plans, station_overrides)
        for p_idx, plan in enumerate(mt_plans):
            g_key = f"mt:{plan.get('root_id', p_idx)}"
            for u_idx in plan.get("unit_indices", []):
                sub_group_by_u.setdefault(u_idx, g_key)
    if custom_subassembly_groups:
        uid_map = {units[i].id: i for i in range(n)}
        lid_map: dict[str, int] = {}
        for i, u in enumerate(units):
            for lf in _collect_leaves(u):
                lid_map[lf.id] = i
        for g_idx, grp in enumerate(custom_subassembly_groups):
            g_key = f"custom:{getattr(grp, 'group_id', None) or getattr(grp, 'id', None) or getattr(grp, 'title', None) or getattr(grp, 'name', None) or g_idx}"
            for uid in getattr(grp, "unit_ids", None) or []:
                if uid in uid_map:
                    sub_group_by_u.setdefault(uid_map[uid], g_key)
            for lid in getattr(grp, "leaf_ids", None) or []:
                if lid in lid_map:
                    sub_group_by_u.setdefault(lid_map[lid], g_key)
    path_prefixes: dict[int, str] = {}
    for i, u in enumerate(units):
        if i in sub_group_by_u:
            continue
        if u.node_type == "subassembly":
            sub_group_by_u[i] = f"sub:{u.id}"
            continue
        ip = str(u.instance_path or "")
        if "/" in ip:
            path_prefixes[i] = ip.rsplit("/", 1)[0]
    if path_prefixes:
        counts_by_pref: dict[str, int] = {}
        for pref in path_prefixes.values():
            counts_by_pref[pref] = counts_by_pref.get(pref, 0) + 1
        distinct_multi = {p for p, cnt in counts_by_pref.items() if cnt >= 2}
        if len(distinct_multi) >= 1 and len(set(path_prefixes.values())) > 1:
            for i, pref in path_prefixes.items():
                if pref in distinct_multi:
                    sub_group_by_u[i] = f"path:{pref}"
    pattern_groups = _build_spatial_pattern_groups(units, geom, adj, fasteners, fastener_hosts, active)
    # Merge non-conflicting spatial pattern groups into grouped_units so they stay in one step
    existing_grouped = {m for g in grouped_units for m in g}
    for pg in pattern_groups:
        if not (pg & existing_grouped):
            grouped_units.append(pg)
            existing_grouped.update(pg)
    if len(active) > 3:
        traps, _trapped_by, _closing = _build_trap_graph(
            units, ctx, tiers, tolerance_mm, time_budget_s=2.5, cancel_check=cancel_check
        )
    else:
        traps = {}
    closing_uprights: set[int] = {
        u
        for u in active
        if tiers[u] == TIER_UPRIGHT
        and len([x for x in traps.get(u, set()) if x in active and tiers[x] in (TIER_DECK, TIER_INNER)]) >= 2
    }

    # Exposure peeling (Idea #1): static spherical exposure + acyclic forced edges
    # from the 26-direction blocking graph (Idea #3). Forced edges merge into
    # holders only when cycle-free; conflicts are skipped, never silently dropped.
    _exposures: list[float] = [1.0] * len(units)
    _effort_bias: list[float] = [0.0] * len(units)
    _unit_layer: dict[str, int] = {}
    if strategy_id in ("exposure_peel", "line_sweep"):
        _vols = [float(u.volume_mm3 or 0.0) for u in units]
        _max_vol = max(_vols) if _vols and max(_vols) > 0 else 1.0
        _effort_bias = [1.0 - (v / _max_vol) for v in _vols]
        _bg_exposures = None
        try:
            _bg = _build_blocking_graph(
                units, ctx, holders, tolerance_mm,
                cancel_check=cancel_check,
                time_budget_s=time_budget_s,
            )
            if _bg.get("complete") and "unit_exposures" in _bg:
                _bg_exposures = list(_bg["unit_exposures"])
            _unit_layer = dict(_bg.get("unit_layer") or {})
            _idx_by_id = {units[i].id: i for i in range(len(units))}
            def _would_cycle(before: int, after: int) -> bool:
                seen: set[int] = set()
                stack2 = [after]
                while stack2:
                    cur = stack2.pop()
                    if cur == before:
                        return True
                    if cur in seen:
                        continue
                    seen.add(cur)
                    stack2.extend(holders[cur] or ())
                return False

            for _edge in (_bg.get("forced_precedence") or []):
                if len(_edge) < 2:
                    continue
                _b_id, _a_id = _edge[0], _edge[1]
                if _b_id not in _idx_by_id or _a_id not in _idx_by_id:
                    continue
                _bi, _ai = _idx_by_id[_b_id], _idx_by_id[_a_id]
                if _ai in holders[_bi]:
                    continue
                if _would_cycle(_bi, _ai):
                    continue
                holders[_bi].add(_ai)
                holds.setdefault(_ai, set()).add(_bi)
        except Exception:
            if cancel_check and cancel_check():
                raise
        if _bg_exposures is not None and len(_bg_exposures) == len(units):
            _exposures = _bg_exposures
        else:
            _exposures = _compute_unit_exposures(units, ctx, tolerance_mm, cancel_check=cancel_check)

    placed = set(fixed)
    anchored_placed = _compute_anchored_units(placed, holders, holds, geom, adj)
    rem_holders = {u: len(holders[u] & active) for u in active}
    assembly_order: list[tuple[int, np.ndarray, bool]] = []
    dir_cache: dict[int, tuple[np.ndarray, bool, int, set[int]]] = {}

    def _fastener_bias(u: int, act_set: Optional[set[int]] = None, plc_set: Optional[set[int]] = None) -> int:
        if u not in fasteners:
            return 0
        a_s = active if act_set is None else act_set
        p_s = placed if plc_set is None else plc_set
        if fastener_order == "batch_end":
            return 2 if any(x not in fasteners for x in a_s) else 0
        f_hosts = fastener_hosts.get(u) or set()
        if f_hosts & p_s:
            return -1
        return 1

    def _physical_cost(
        u: int,
        prev_u: Optional[int],
        prev_dir: Optional[np.ndarray],
        placed_set: set[int],
        anchored_set: set[int],
    ) -> float:
        g = geom.units[u]
        # 1. Support / unheld penalty
        has_sup = (
            not placed_set
            or g.is_grounded
            or (holders[u].issubset(anchored_set) if holders[u] else any(nb in anchored_set for nb in adj.get(u, [])))
        )
        unheld = 0.0 if has_sup else 1.0
        # 2. Local contact-graph / spatial travel from previous step
        if prev_u is None:
            travel = 0.0
        elif u in adj.get(prev_u, []):
            travel = 0.0
        else:
            dist = float(np.linalg.norm(centers[u] - centers[prev_u]))
            travel = 0.35 + 0.65 * min(1.0, dist / max(1.0, geom.model_diag))
        # 3. Reorientation & top-down alignment estimate using cached or expected approach vector
        cached_d = dir_cache.get(u)
        r_hint = cached_d[0] if cached_d is not None else geom.up_vec
        if prev_dir is None:
            reorient = 0.0
        else:
            dot_prev = float(np.dot(r_hint, prev_dir))
            reorient = 0.0 if dot_prev > 0.85 else (0.35 if dot_prev > -0.5 else 1.0)
        top_down = 0.5 * (1.0 - float(np.dot(r_hint, geom.up_vec)))
        # 4. Freedom / exposure
        exp_term = float(_exposures[u])
        fbias = float(_fastener_bias(u, active, placed_set))
        same_grp = (
            1.0
            if (prev_u is not None and sub_group_by_u.get(prev_u) is not None and sub_group_by_u.get(prev_u) == sub_group_by_u.get(u))
            else 0.0
        )
        tier_delta = abs(float(tiers[u] - tiers[prev_u])) / 5.0 if prev_u is not None else 0.0
        features = {
            "reorient": reorient,
            "travel": travel,
            "top_down": top_down,
            "unheld": unheld,
            "exposure": exp_term,
            "fastener_bias": fbias,
            "same_pattern_group": same_grp,
            "tool_clearance_margin": 0.0,
            "role_tier_delta": tier_delta,
        }
        return score_candidate(features, weights_override=scorer_weights)

    def _soft_cost(
        u: int,
        prev_u: Optional[int] = None,
        prev_dir: Optional[np.ndarray] = None,
        placed_set: Optional[set[int]] = None,
        anchored_set: Optional[set[int]] = None,
        active_set: Optional[set[int]] = None,
    ) -> tuple:
        g = geom.units[u]
        p_set = placed if placed_set is None else placed_set
        a_set = anchored_placed if anchored_set is None else anchored_set
        has_sup = (
            not p_set
            or g.is_grounded
            or (holders[u].issubset(a_set) if holders[u] else any(nb in a_set for nb in adj.get(u, [])))
        )
        needs_anchor = 0 if has_sup else 1
        fbias = _fastener_bias(u)
        phys_c = round(_physical_cost(u, prev_u, prev_dir, p_set, a_set), 4)
        tol_s = max(1.0, tolerance_mm)
        if strategy_id == "bottom_up":
            return (needs_anchor, fbias if fastener_order == "batch_end" else 0, phases[u], round(g.u_min / tol_s, 2), phys_c, fbias, units[u].id)
        if strategy_id == "inside_out":
            return (needs_anchor, fbias if fastener_order == "batch_end" else 0, -len(enclosed_by[u]), phases[u], round(_exposures[u], 3), phys_c, fbias, round(g.u_mid, 2), units[u].id)
        if strategy_id == "subassembly_first":
            cur_grp = sub_group_by_u.get(prev_u) if prev_u is not None else None
            u_grp = sub_group_by_u.get(u)
            act_ref = active if active_set is None else active_set
            cur_grp_has_rem = bool(cur_grp and any(sub_group_by_u.get(x) == cur_grp for x in act_ref))
            in_active_sub = 0 if (cur_grp_has_rem and u_grp == cur_grp) else 1
            is_sub = 0 if (u_grp is not None or units[u].node_type == "subassembly" or g.is_grounded) else 1
            return (needs_anchor, in_active_sub, fbias if fastener_order == "batch_end" else 0, is_sub, u_grp or "", phases[u], phys_c, -g.volume, fbias, units[u].id)
        if strategy_id == "exposure_peel":
            return (
                needs_anchor,
                fbias if fastener_order == "batch_end" else 0,
                round(_exposures[u], 3),
                -_unit_layer.get(units[u].id, 0),
                phases[u],
                phys_c,
                round(g.u_min / tol_s, 2),
                0 if g.is_grounded else 1,
                round(_effort_bias[u], 4),
                fbias,
                units[u].id,
            )
        if strategy_id == "line_sweep":
            axis_sign = -1 if line_axis and line_axis.startswith("-") else 1
            default_ax = int(np.argmax(np.ptp(centers, axis=0))) if len(centers) > 1 else 2
            axis_index = {"X": 0, "Y": 1, "Z": 2}.get(line_axis[-1:] if line_axis else "", default_ax)
            line_coord = float(centers[u][axis_index]) * axis_sign
            return (
                needs_anchor,
                fbias if fastener_order == "batch_end" else 0,
                round(line_coord / tol_s, 2),
                phases[u],
                phys_c,
                units[u].id,
            )
        # axial_stack
        return (needs_anchor, fbias if fastener_order == "batch_end" else 0, round(g.u_min / tol_s, 2), phases[u], phys_c, fbias, units[u].id)

    def _select_pool(
        act_set: set[int],
        rem_h: dict[int, int],
        is_first_pick: bool,
        placed_set: Optional[set[int]] = None,
        prev_u_idx: Optional[int] = None,
    ) -> list[int]:
        eligible = [u for u in act_set if rem_h.get(u, 0) == 0]
        if not eligible:
            eligible = list(act_set)

        # Base-first gate: force the geometric anchor (or TIER_BASE) on the first pick
        if is_first_pick:
            if anchor_idx in eligible:
                return [anchor_idx]
            base_elig = [u for u in eligible if tiers[u] == TIER_BASE]
            if base_elig:
                return base_elig

        # Host-before-fastener gate: never install a fastener before at least one of its hosts
        p_set = placed if placed_set is None else placed_set
        hosted_or_structural = [
            u for u in eligible
            if u not in fasteners or not fastener_hosts.get(u) or (fastener_hosts[u] & p_set)
        ]
        if hosted_or_structural:
            eligible = hosted_or_structural

        # Subassembly-first continuation: finish active subassembly before applying outer-closure / unrelated switches
        if strategy_id == "subassembly_first" and len(eligible) > 1:
            prev_grp = sub_group_by_u.get(prev_u_idx) if prev_u_idx is not None else None
            if prev_grp:
                same_grp_pool = [
                    u for u in eligible
                    if sub_group_by_u.get(u) == prev_grp and tiers[u] < TIER_DOOR
                ]
                if same_grp_pool:
                    return same_grp_pool

        # Coarse outer-closure gate: defer outer panels/doors (phases >= 4) until core/internals are placed
        non_outer = [u for u in eligible if phases[u] < 4]
        if non_outer:
            eligible = non_outer

        # Exposure band applies ONLY to exposure_peel (not line_sweep!)
        if strategy_id == "exposure_peel" and len(eligible) > 1:
            _min_exp = min(_exposures[u] for u in eligible)
            _band = [u for u in eligible if _exposures[u] <= _min_exp + exposure_band_margin]
            if _band:
                eligible = _band

        # Subassembly-first strategy gate: start grouped subassemblies before loose parts
        if strategy_id == "subassembly_first" and len(eligible) > 1:
            grouped_pool = [u for u in eligible if sub_group_by_u.get(u) is not None or units[u].node_type == "subassembly"]
            if grouped_pool:
                eligible = grouped_pool

        # Strict phase frontier only for bottom_up; other strategies vary freely across middle tiers
        if strategy_id == "bottom_up":
            min_phase = min(phases[u] for u in eligible)
            phase_pool = [u for u in eligible if phases[u] == min_phase]
            if min_phase == 1:
                non_closing_pool = [u for u in phase_pool if u not in closing_uprights]
                if non_closing_pool:
                    phase_pool = non_closing_pool
            return phase_pool

        # Defer closing uprights when non-closing structural/internal options exist
        non_closing = [u for u in eligible if u not in closing_uprights]
        return non_closing if non_closing else eligible

    def _pick_candidates(
        ordered: list[int],
        placed_set: set[int],
        max_picks: int,
        use_cache: bool,
    ) -> list[tuple[int, np.ndarray, bool, int]]:
        free_picks: list[tuple[int, np.ndarray, bool, int]] = []
        best_fallback: Optional[tuple[int, np.ndarray, bool, int]] = None
        best_b = 10**9

        def _eval_cand(idx: int, include_diags: bool) -> tuple[np.ndarray, bool, int]:
            if cancel_check and cancel_check():
                raise RuntimeError("Auto-record cancelled by user.")
            if use_cache and not include_diags:
                cached = dir_cache.get(idx)
                if cached is not None:
                    return cached[0], cached[1], cached[2]
            bset: set[int] = set()
            rdir, is_free, blks = _find_collision_free_dir(
                idx,
                placed_set,
                pts_list,
                unit_leaf_records,
                centers,
                geom.model_center,
                geom.model_diag,
                geom.up_vec,
                tolerance_mm,
                mesh_cache,
                intersector_cache,
                principal_ax=principal_axes[idx],
                unit_boxes=boxes,
                seen_blockers=bset,
                include_diagonals=include_diags,
                mate_axes=unit_mate_axes.get(idx),
            )
            if use_cache and not include_diags:
                dir_cache[idx] = (rdir, is_free, blks, bset)
            return rdir, is_free, blks

        # Pass 1 & 2: orthogonal directions
        for idx in ordered[: min(len(ordered), 48)]:
            rdir, is_free, blks = _eval_cand(idx, False)
            if is_free:
                free_picks.append((idx, rdir, True, 0))
                if len(free_picks) >= max_picks:
                    return free_picks
            elif blks < best_b:
                best_b = blks
                best_fallback = (idx, rdir, False, blks)

        # Pass 3: diagonal escape directions on top-6 fewest-blocker candidates
        if not free_picks:
            for idx in ordered[: min(len(ordered), 6)]:
                rdir, is_free, blks = _eval_cand(idx, True)
                if is_free:
                    free_picks.append((idx, rdir, True, 0))
                    if len(free_picks) >= max_picks:
                        return free_picks
                elif blks < best_b:
                    best_b = blks
                    best_fallback = (idx, rdir, False, blks)

        if free_picks:
            return free_picks
        if best_fallback is not None:
            return [best_fallback]
        return [(ordered[0], geom.up_vec.copy(), False, 1)]

    # Beam search (width=4) on small/medium assemblies (<=36 active units); fast single-beam on larger ones
    beam_width = 4 if len(active) <= 36 else 1
    if beam_width == 1:
        prev_u: Optional[int] = None
        prev_dir: Optional[np.ndarray] = None
        while active:
            if cancel_check and cancel_check():
                raise RuntimeError("Auto-record cancelled by user.")
            pool = _select_pool(active, rem_holders, is_first_pick=(len(assembly_order) == 0), placed_set=placed, prev_u_idx=prev_u)
            ordered = sorted(pool, key=lambda u: _soft_cost(u, prev_u, prev_dir, placed, anchored_placed))
            picks = _pick_candidates(ordered, placed, max_picks=1, use_cache=True)
            u_pick, rdir, is_free, _ = picks[0]
            active.remove(u_pick)
            placed.add(u_pick)
            anchored_placed = _compute_anchored_units(placed, holders, holds, geom, adj)
            for dep in holds[u_pick]:
                if dep in active:
                    rem_holders[dep] = max(0, rem_holders[dep] - 1)
            dir_cache.pop(u_pick, None)
            for k in list(dir_cache.keys()):
                if _find_blocking_obstacles_for_dir(
                    k, dir_cache[k][0], {u_pick}, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, tolerance_mm, mesh_cache, intersector_cache, stop_after=0
                ):
                    dir_cache.pop(k, None)
            assembly_order.append((u_pick, rdir, is_free))
            prev_u = u_pick
            prev_dir = rdir
    else:
        # Beam state: (cost_tuple, active_set, placed_set, anchored_set, rem_h, order_list, prev_u, prev_dir)
        beams = [(
            (0, 0.0),
            set(active),
            set(placed),
            set(anchored_placed),
            dict(rem_holders),
            [],
            None,
            None,
        )]
        total_steps = len(active)
        for step_i in range(total_steps):
            if cancel_check and cancel_check():
                raise RuntimeError("Auto-record cancelled by user.")
            next_beams_by_placed: dict[frozenset[int], tuple] = {}
            for (b_blk, b_cost), b_act, b_plc, b_anc, b_rem, b_ord, b_prev_u, b_prev_dir in beams:
                pool = _select_pool(b_act, b_rem, is_first_pick=(step_i == 0), placed_set=b_plc, prev_u_idx=b_prev_u)
                ordered = sorted(pool, key=lambda u: _soft_cost(u, b_prev_u, b_prev_dir, b_plc, b_anc, b_act))
                picks = _pick_candidates(ordered, b_plc, max_picks=min(beam_width, len(ordered)), use_cache=False)
                for u_pick, rdir, is_free, blks in picks:
                    step_cost = _physical_cost(u_pick, b_prev_u, b_prev_dir, b_plc, b_anc)
                    new_blk = b_blk + (0 if is_free else max(1, blks))
                    new_cost = b_cost + step_cost
                    new_act = set(b_act)
                    new_act.remove(u_pick)
                    new_plc = set(b_plc)
                    new_plc.add(u_pick)
                    new_anc = _compute_anchored_units(new_plc, holders, holds, geom, adj)
                    new_rem = dict(b_rem)
                    for dep in holds[u_pick]:
                        if dep in new_act:
                            new_rem[dep] = max(0, new_rem[dep] - 1)
                    new_ord = [*b_ord, (u_pick, rdir, is_free)]
                    key = frozenset(new_plc)
                    cand_tuple = ((new_blk, new_cost), new_act, new_plc, new_anc, new_rem, new_ord, u_pick, rdir)
                    existing = next_beams_by_placed.get(key)
                    if existing is None or cand_tuple[0] < existing[0]:
                        next_beams_by_placed[key] = cand_tuple
            beams = sorted(next_beams_by_placed.values(), key=lambda b: b[0])[:beam_width]
        assembly_order = beams[0][5]

    return _materialize_steps_from_order(
        assembly_order,
        units,
        ctx,
        tiers,
        confs,
        fixed,
        min_parts_per_step,
        max_parts_per_step,
        tolerance_mm,
        grouped_units,
        start_step_num,
        step_source,
        patterns=eff_patterns,
        joints=eff_joints,
        station_overrides=station_overrides,
    )

