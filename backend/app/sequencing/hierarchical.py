"""Phase 4 helper: hierarchical subassembly decomposition with rigid-body path check and flat fallback."""

from __future__ import annotations

from typing import Optional

import numpy as np

from .core import _find_collision_free_dir


def check_subassembly_rigid_path(
    group_indices: list[int],
    all_indices: set[int],
    ctx,
    tolerance_mm: float = 2.0,
) -> tuple[bool, Optional[np.ndarray]]:
    """
    Verify that a candidate subassembly group has a collision-free rigid-body
    removal path against the remaining assembly outside the group.
    Returns (is_clear, chosen_direction).
    """
    group_set = {int(i) for i in group_indices}
    outside = all_indices - group_set
    if not group_set or not outside:
        return True, None

    mesh_cache, intersector_cache, boxes, centers, geom, _adj, _eb, _en, pts_list, unit_leaf_records, principal_axes = ctx
    # Representative check: every member in the group must have at least one clear axis
    # that agrees on a common direction against `outside` obstacles.
    if len(group_set) == 1:
        idx = next(iter(group_set))
        rdir, is_free, _ = _find_collision_free_dir(
            idx,
            outside,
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
            include_diagonals=False,
        )
        return bool(is_free), (rdir if is_free else None)

    cand_dirs = [
        geom.up_vec,
        -geom.up_vec,
        geom.h1,
        -geom.h1,
        geom.h2,
        -geom.h2,
    ]
    from .core import _find_blocking_obstacles_for_dir

    for d in cand_dirs:
        blocked = False
        for idx in sorted(group_set):
            blks = _find_blocking_obstacles_for_dir(
                idx,
                d,
                outside,
                pts_list,
                unit_leaf_records,
                boxes,
                geom.model_diag,
                tolerance_mm,
                mesh_cache,
                intersector_cache,
                stop_after=1,
            )
            if blks:
                blocked = True
                break
        if not blocked:
            return True, np.asarray(d, dtype=np.float64)
    return False, None


def select_safe_hierarchical_groups(
    candidate_groups: list[list[int]],
    total_units: int,
    ctx,
    *,
    tolerance_mm: float = 2.0,
    min_units_for_hierarchy: int = 24,
) -> tuple[list[list[int]], list[list[int]]]:
    """
    Filter candidate subassembly groups for hierarchical solving:
      - Below `min_units_for_hierarchy`, returns ([], candidate_groups) to use flat solving.
      - For each group of size >= 2, checks rigid-body escape against the rest of the assembly.
      - Groups that fail the rigid-body check are returned in `fallback_flat_groups`.
    Returns `(accepted_groups, fallback_flat_groups)`.
    """
    if total_units <= min_units_for_hierarchy or not candidate_groups:
        return [], list(candidate_groups)

    all_idx = set(range(total_units))
    accepted: list[list[int]] = []
    fallback: list[list[int]] = []
    seen_units: set[int] = set()

    for raw_grp in candidate_groups:
        grp = sorted({int(i) for i in raw_grp if 0 <= int(i) < total_units})
        if len(grp) < 2 or any(i in seen_units for i in grp):
            fallback.append(grp)
            continue
        is_clear, _dir = check_subassembly_rigid_path(grp, all_idx, ctx, tolerance_mm=tolerance_mm)
        if is_clear:
            accepted.append(grp)
            seen_units.update(grp)
        else:
            fallback.append(grp)

    return accepted, fallback
