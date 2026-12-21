"""Sequencing submodule: strategies.beam."""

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

from ..classifiers import _classify_all_units, _collect_unit_mate_axes, _select_base_anchor
from ..core import _find_blocking_obstacles_for_dir, _find_collision_free_dir, _is_removal_supported
from ..dag import _apply_sequence_constraints, _build_support_dag, cluster_tightly_coupled_units
from ..step_builder import _materialize_steps_from_order
from .disassembly import _solve_disassembly_sequence


def _solve_beam_sequence(
    units: list[AssemblyNode],
    ctx,
    active_subset: Optional[set[int]] = None,
    beam_width: int = 4,
    max_checks: int = 6000,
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
    settings: Optional[ProjectSettings] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    scorer_cache_dir: Optional[Path] = None,
    use_mate_axes: bool = False,
):
    """Bounded hybrid beam search over disassembly states.

    Candidate moves are checked with the existing 26-direction collision functions,
    pruned to the best four partial states, and capped by max_checks.
    """
    beam_width = max(1, min(int(beam_width), 4))
    max_checks = max(1, int(max_checks))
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
    remaining = set(range(n)) if active_subset is None else set(active_subset)
    fixed = set() if fixed_obstacles is None else set(fixed_obstacles)
    if not remaining:
        return []

    all_pool = remaining | fixed
    anchor_idx = _select_base_anchor(
        geom,
        adj,
        all_pool,
        units=units,
        anchor_unit_id=anchor_unit_id,
        anchor_instance_path=anchor_instance_path,
        anchor_part_no=anchor_part_no,
    )
    tiers, confs = _classify_all_units(
        geom,
        adj,
        encloses,
        enclosed_by,
        tolerance_mm,
        anchor_idx,
        units=units,
        role_overrides=role_overrides,
    )
    holders, holds = _build_support_dag(geom, adj, tiers, anchor_idx, tolerance_mm)
    grouped_units = _apply_sequence_constraints(units, holders, holds, sequence_constraints or [])
    cluster_groups = [c for c in cluster_tightly_coupled_units(units, adj, geom, tolerance_mm) if len(c) > 1]
    all_grouped_units = [*grouped_units, *cluster_groups]
    scorer_weights = get_weights_snapshot(scorer_cache_dir, category_profile)
    unit_mate_axes: dict[int, list[np.ndarray]] = (
        _collect_unit_mate_axes(units, adj, cache_dir=scorer_cache_dir, fit_tol_mm=max(0.1, min(1.0, tolerance_mm)))
        if use_mate_axes
        else {}
    )
    group_id_by_u: dict[int, int] = {}
    for g_idx, grp in enumerate(all_grouped_units):
        for m in grp:
            group_id_by_u.setdefault(m, g_idx)

    fastener_ids: set[str] = set()
    for joint in (settings.joints if settings is not None else []) or []:
        fastener_ids.add(joint.fastener_unit_id)
        fastener_ids.update(getattr(joint, "fastener_unit_ids", []) or [])
    fastener_indexes = {i for i, u in enumerate(units) if u.id in fastener_ids}

    beam: list[tuple[set[int], set[int], list[tuple[int, np.ndarray, bool]], float]] = [
        (set(remaining), set(fixed), [], 0.0)
    ]
    checks = 0
    dir_memo: dict[tuple[int, frozenset[int]], tuple] = {}
    joints_by_fastener: dict[str, list] = {}
    for joint in (settings.joints if settings is not None else []) or []:
        for fid in {joint.fastener_unit_id, *list(getattr(joint, "fastener_unit_ids", []) or [])}:
            if fid:
                joints_by_fastener.setdefault(fid, []).append(joint)

    while beam and beam[0][0]:
        if cancel_check and cancel_check():
            raise RuntimeError("Beam search cancelled by user.")
        next_states: list[tuple[set[int], set[int], list[tuple[int, np.ndarray, bool]], float]] = []
        for rem, placed, disassembly_order, cost in beam:
            held_count = {u: len(holds[u] & rem) for u in rem}
            eligible = [u for u in rem if held_count.get(u, 0) == 0]
            if not eligible:
                eligible = list(rem)
            # In reverse disassembly, fasteners must be removed first so they install after their hosts.
            fastener_eligible = [u for u in eligible if u in fastener_indexes]
            if fastener_eligible and fastener_order == "batch_end":
                eligible = fastener_eligible
            obstacles = rem | placed
            candidates = sorted(
                eligible,
                key=lambda u: (
                    0 if u in fastener_indexes else 1,
                    -tiers[u],
                    not _is_removal_supported(u, obstacles, adj, anchor_idx),
                    -round(geom.units[u].u_mid, 2),
                    units[u].instance_path or units[u].id,
                ),
            )[: max(4, max_parts_per_step)]

            for u in candidates:
                if checks >= max_checks:
                    break
                obs_key = (u, frozenset(obstacles))
                cached_dir = dir_memo.get(obs_key)
                if cached_dir is not None:
                    rem_dir, is_free, blockers = cached_dir
                else:
                    checks += 1
                    rem_dir, is_free, blockers = _find_collision_free_dir(
                        u,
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
                        principal_ax=principal_axes[u],
                        unit_boxes=boxes,
                        include_diagonals=True,
                        mate_axes=unit_mate_axes.get(u),
                    )
                    dir_memo[obs_key] = (rem_dir, is_free, blockers)

                # Reverse-disassembly tool check: a fastener must remain removable
                # when the unit that is currently on the fixture would block its cone.
                tool_blocked = False
                if u in fastener_indexes:
                    for joint in joints_by_fastener.get(units[u].id, []):
                        cone_dir = joint.tool_access_dir
                        if cone_dir:
                            d = np.asarray(cone_dir, dtype=np.float64)
                            dn = float(np.linalg.norm(d))
                            if dn > 1e-8:
                                blockers_reverse = _find_blocking_obstacles_for_dir(
                                    u,
                                    d / dn,
                                    rem,
                                    pts_list,
                                    unit_leaf_records,
                                    boxes,
                                    geom.model_diag,
                                    tolerance_mm,
                                    mesh_cache,
                                    intersector_cache,
                                    stop_after=1,
                                )
                                tool_blocked = bool(blockers_reverse)
                if tool_blocked:
                    continue

                new_rem = set(rem)
                new_rem.remove(u)
                new_placed = set(placed)
                new_placed.add(u)
                new_order = list(disassembly_order) + [(u, rem_dir, bool(is_free))]
                travel = 0.0 if is_free else float(blockers) / max(1.0, float(n))
                support_penalty = 0.0 if _is_removal_supported(u, obstacles, adj, anchor_idx) else 0.5
                tier_delta = abs(float(tiers[u] - (max((tiers[x] for x in new_rem), default=tiers[u])))) / 5.0
                prev_u, prev_dir = (
                    (disassembly_order[-1][0], disassembly_order[-1][1])
                    if disassembly_order
                    else (None, None)
                )
                if prev_dir is None:
                    reorient = 0.0
                else:
                    dot_prev = float(np.dot(rem_dir, prev_dir))
                    reorient = 0.0 if dot_prev > 0.85 else (0.35 if dot_prev > -0.5 else 1.0)
                top_down = 0.5 * (1.0 - float(np.dot(rem_dir, geom.up_vec)))
                same_grp = (
                    1.0
                    if (prev_u is not None and prev_u in group_id_by_u and group_id_by_u.get(prev_u) == group_id_by_u.get(u))
                    else 0.0
                )
                fastener_bias = -0.5 if (u in fastener_indexes and fastener_order == "batch_end") else (0.5 if u in fastener_indexes else 0.0)
                features = {
                    "reorient": reorient,
                    "travel": travel,
                    "top_down": top_down,
                    "unheld": support_penalty,
                    "exposure": float(blockers) / max(1.0, float(n)),
                    "fastener_bias": fastener_bias,
                    "same_pattern_group": same_grp,
                    "tool_clearance_margin": 0.0,
                    "role_tier_delta": tier_delta,
                }
                new_cost = cost + score_candidate(features, weights_override=scorer_weights)
                next_states.append((new_rem, new_placed, new_order, new_cost))

            if checks >= max_checks:
                break

        if not next_states:
            break
        next_states.sort(key=lambda s: (s[3], len(s[0]), tuple(units[u].id for u, _, _ in s[2])))
        beam = next_states[:beam_width]
        if progress_cb:
            pct = 15.0 + 80.0 * (1.0 - len(beam[0][0]) / max(1, n))
            progress_cb(pct, f"Beam clearance depth {n - len(beam[0][0])}/{n}")

    if not beam:
        return []
    best = min(beam, key=lambda s: (s[3], len(s[0])))
    if best[0]:
        inner_steps = _solve_disassembly_sequence(
            units,
            ctx,
            active_subset=best[0],
            fixed_obstacles=fixed,
            min_parts_per_step=min_parts_per_step,
            max_parts_per_step=max_parts_per_step,
            tolerance_mm=tolerance_mm,
            sequence_constraints=sequence_constraints,
            category_profile=category_profile,
            fastener_order=fastener_order,
            role_overrides=role_overrides,
            anchor_unit_id=anchor_unit_id,
            anchor_instance_path=anchor_instance_path,
            anchor_part_no=anchor_part_no,
            start_step_num=start_step_num,
            step_source=step_source,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )
        tail_order = list(reversed(best[2]))
        tail_steps = (
            _materialize_steps_from_order(
                tail_order,
                units,
                ctx,
                tiers,
                confs,
                fixed | best[0],
                min_parts_per_step,
                max_parts_per_step,
                tolerance_mm,
                all_grouped_units,
                start_step_num + len(inner_steps),
                step_source,
            )
            if tail_order
            else []
        )
        combined_beam = inner_steps + tail_steps
        for idx_s, st in enumerate(combined_beam, start=start_step_num):
            st["step_number"] = idx_s
        if combined_beam:
            note = str(combined_beam[0].get("notes") or "")
            trunc_tag = f"Beam search reached check budget ({max_checks} checks); inner core finished with outside_in."
            combined_beam[0]["notes"] = f"{note} {trunc_tag}".strip()
        return combined_beam
    assembly_order = list(reversed(best[2]))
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
        all_grouped_units,
        start_step_num,
        step_source,
    )

