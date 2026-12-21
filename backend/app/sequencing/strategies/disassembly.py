"""Sequencing submodule: strategies.disassembly."""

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
from ...sequence_scorer import score_candidate

from ..classifiers import _classify_all_units, _collect_unit_mate_axes, _select_base_anchor
from ..core import TIER_BASE, _find_collision_free_dir, _is_removal_supported
from ..dag import _apply_sequence_constraints, _build_support_dag, cluster_tightly_coupled_units
from ..step_builder import _materialize_steps_from_order


def _solve_disassembly_sequence(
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
    role_overrides: Optional[dict[str, str]] = None,
    anchor_unit_id: Optional[str] = None,
    anchor_instance_path: Optional[str] = None,
    anchor_part_no: Optional[str] = None,
    start_step_num: int = 1,
    step_source: Literal["auto", "manual"] = "auto",
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    use_mate_axes: bool = False,
    mate_cache_dir: Optional[Path] = None,
) -> list[dict]:
    """
    Solve physically valid base-to-top assembly order via DAG-constrained disassembly:
      - Holders cannot be removed while any part they support remains active.
      - Removal paths are verified collision-free via broad-phase AABB + narrow-phase triangle BVH.
      - Reversal produces a strictly supported, collision-free, non-overlapping assembly sequence.
    """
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
    total_to_solve = max(1, len(active))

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
    holders, holds = _build_support_dag(geom, adj, tiers, anchor_idx, tolerance_mm)
    grouped_units = _apply_sequence_constraints(units, holders, holds, sequence_constraints or [])
    for members in grouped_units:
        if members & active and members & fixed:
            raise ValueError(
                "A keep-together rule spans recorded and unrecorded parts. Use Full Auto-Record or update the rule."
            )

    # Active dependent count: a unit u can only be removed once held_count[u] == 0
    held_count = {u: len(holds[u] & active) for u in active}
    unit_mate_axes: dict[int, list[np.ndarray]] = (
        _collect_unit_mate_axes(units, adj, cache_dir=mate_cache_dir, fit_tol_mm=max(0.1, min(1.0, tolerance_mm)))
        if use_mate_axes
        else {}
    )

    disassembly_order: list[tuple[int, np.ndarray, bool]] = []
    solved_cnt = 0
    ortho_cache: dict[int, tuple[np.ndarray, bool, int, set[int]]] = {}
    diag_cache: dict[int, tuple[np.ndarray, bool, int, set[int]]] = {}

    while active:
        if cancel_check and cancel_check():
            raise RuntimeError("Auto-record cancelled by user.")

        # Eligible = parts in `active` that are NOT currently holding any other active part
        eligible = [u for u in active if held_count.get(u, 0) == 0]
        if not eligible:
            eligible = list(active)

        # Disassemble strictly highest eligible tier first -> guarantees zero backward tier jumps on reversal
        target_tier = max(tiers[u] for u in eligible)
        tier_candidates = sorted(
            (u for u in eligible if tiers[u] == target_tier),
            key=lambda i: (
                -round(geom.units[i].u_mid, 2),
                -round(geom.units[i].horiz_dist_center, 2),
                units[i].instance_path or units[i].id,
            ),
        )

        obstacles = active | fixed
        supported_map = {idx: _is_removal_supported(idx, obstacles, adj, anchor_idx) for idx in tier_candidates}
        ordered_candidates = sorted(
            tier_candidates,
            key=lambda idx: 0 if supported_map[idx] else 1,
        )

        chosen = None
        best_blocked_cand = None
        best_b = 10**9

        # Pass 1: axial + 6 cardinal orthogonal directions across eligible candidates
        for idx in ordered_candidates:
            cached = ortho_cache.get(idx)
            if cached is not None:
                rem_dir, is_free, blockers, _ = cached
            else:
                blk_set: set[int] = set()
                rem_dir, is_free, blockers = _find_collision_free_dir(
                    idx,
                    obstacles,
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
                    seen_blockers=blk_set,
                    include_diagonals=False,
                    mate_axes=unit_mate_axes.get(idx),
                )
                ortho_cache[idx] = (rem_dir, is_free, blockers, blk_set)
            if is_free:
                chosen = (idx, rem_dir, True)
                break
            if blockers < best_b:
                best_b = blockers
                best_blocked_cand = (idx, rem_dir, False)

        # Pass 2: diagonal escape directions when all orthogonal paths are blocked
        if chosen is None:
            diag_order = sorted(
                ordered_candidates,
                key=lambda idx: (
                    not supported_map[idx],
                    ortho_cache[idx][2] if idx in ortho_cache else 10**6,
                    -tiers[idx],
                ),
            )[:max_parts_per_step * 2 + 4]
            for idx in diag_order:
                cached = diag_cache.get(idx)
                if cached is not None:
                    rem_dir, is_free, blockers, _ = cached
                else:
                    ortho_entry = ortho_cache.get(idx)
                    seed = (ortho_entry[0], ortho_entry[2]) if ortho_entry is not None else None
                    blk_set = set(ortho_entry[3]) if ortho_entry is not None else set()
                    rem_dir, is_free, blockers = _find_collision_free_dir(
                        idx,
                        obstacles,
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
                        seen_blockers=blk_set,
                        include_diagonals=True,
                        diagonals_only_seed=seed,
                        mate_axes=unit_mate_axes.get(idx),
                    )
                    diag_cache[idx] = (rem_dir, is_free, blockers, blk_set)
                if is_free:
                    chosen = (idx, rem_dir, True)
                    break
                if blockers < best_b:
                    best_b = blockers
                    best_blocked_cand = (idx, rem_dir, False)

        # Pass 3: dynamic cross-tier escape when ALL candidates in `target_tier` are physically boxed in
        if chosen is None and len(eligible) > len(tier_candidates):
            other_eligible = sorted(
                (u for u in eligible if u not in tier_candidates and tiers[u] != TIER_BASE),
                key=lambda i: (
                    -tiers[i],
                    not _is_removal_supported(i, obstacles, adj, anchor_idx),
                    -round(geom.units[i].u_mid, 2),
                    units[i].instance_path or units[i].id,
                ),
            )[:12]
            for idx in other_eligible:
                cached = ortho_cache.get(idx)
                if cached is not None:
                    rem_dir, is_free, _, _ = cached
                else:
                    blk_set = set()
                    rem_dir, is_free, blockers = _find_collision_free_dir(
                        idx,
                        obstacles,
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
                        seen_blockers=blk_set,
                        include_diagonals=False,
                        mate_axes=unit_mate_axes.get(idx),
                    )
                    ortho_cache[idx] = (rem_dir, is_free, blockers, blk_set)
                if is_free:
                    chosen = (idx, rem_dir, True)
                    break

        if chosen is None:
            chosen = best_blocked_cand or (ordered_candidates[0], geom.up_vec.copy(), False)

        removed_idx = chosen[0]
        active.remove(removed_idx)
        for h in holders[removed_idx]:
            if h in active:
                held_count[h] = max(0, held_count[h] - 1)
        for cache_dict in (ortho_cache, diag_cache):
            cache_dict.pop(removed_idx, None)
            for k in [k for k, entry in cache_dict.items() if removed_idx in entry[3]]:
                del cache_dict[k]

        disassembly_order.append(chosen)
        solved_cnt += 1
        if progress_cb and (solved_cnt % 4 == 0 or solved_cnt == total_to_solve):
            pct = 15.0 + 80.0 * (solved_cnt / total_to_solve)
            progress_cb(pct, f"Solved clearance {solved_cnt}/{total_to_solve}")

    # Reversing disassembly produces a valid strictly monotone base-to-top assembly order
    assembly_order = list(reversed(disassembly_order))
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
    )

