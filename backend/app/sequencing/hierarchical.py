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


def _parent_group_key(instance_path: str) -> str:
    """Return the immediate parent subassembly path (empty string for top-level parts)."""
    s = (instance_path or "").strip()
    if "/" not in s:
        return ""
    return s.rsplit("/", 1)[0].strip()


def align_rigid_unit_motion(
    steps: list[dict],
    unit_instance_paths: dict[str, str],
    *,
    min_dir_dot: float = 0.85,
) -> list[dict]:
    """
    Group co-step parts that belong to the same subassembly (parent `instance_path`)
    and already share compatible motion axes (`dot >= min_dir_dot`), then align them
    to move together as one coherent rigid unit (single shared `remove_dir` and common
    `explode_dist` = max distance in the group so no member starts inside an obstacle).

    Safe by construction: never overrides parts with opposing/perpendicular directions,
    never changes step order, and never modifies locked steps.
    """
    aligned: list[dict] = []
    for st in steps:
        if not isinstance(st, dict) or st.get("locked"):
            aligned.append(st)
            continue
        parts = list(st.get("parts") or [])
        if len(parts) < 2:
            aligned.append(st)
            continue

        by_parent: dict[str, list[dict]] = {}
        for p in parts:
            uid = str(p.get("unit_id") or "")
            pkey = _parent_group_key(unit_instance_paths.get(uid, ""))
            if pkey:
                by_parent.setdefault(pkey, []).append(p)

        for pkey, grp in by_parent.items():
            if len(grp) < 2:
                continue
            dirs: list[np.ndarray] = []
            for p in grp:
                rd = np.asarray(p.get("remove_dir") or [0.0, 1.0, 0.0], dtype=np.float64)
                ln = float(np.linalg.norm(rd))
                if ln > 1e-8:
                    dirs.append(rd / ln)
            if len(dirs) != len(grp):
                continue
            # Require all members to agree on a compatible direction
            ref = dirs[0]
            if not all(float(np.dot(ref, d)) >= float(min_dir_dot) for d in dirs[1:]):
                continue
            mean_dir = np.mean(np.stack(dirs, axis=0), axis=0)
            mn = float(np.linalg.norm(mean_dir))
            if mn <= 1e-8:
                continue
            shared_dir = [round(float(x), 6) for x in (mean_dir / mn)]
            shared_dist = round(max(float(p.get("explode_dist") or 0.0) for p in grp), 3)
            for p in grp:
                p["remove_dir"] = list(shared_dir)
                p["explode_dist"] = shared_dist

        st_copy = dict(st)
        st_copy["parts"] = parts
        aligned.append(st_copy)
    return aligned
