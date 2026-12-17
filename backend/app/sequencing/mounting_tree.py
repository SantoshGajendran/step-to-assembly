"""Sequencing submodule: mounting_tree."""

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

from .classifiers import _classify_all_units, _detect_assembly_patterns, _detect_joints_from_geometry, _identify_fastener_hosts
from .core import TIER_BASE, TIER_DOOR, TIER_INNER, TIER_PANEL, _find_collision_free_dir
from .step_builder import _materialize_steps_from_order


def build_mounting_tree(
    units: list[AssemblyNode],
    ctx,
    anchor_idx: int,
    holders: list[set[int]],
    joints: Optional[list[JointSpec]] = None,
    settings: Optional[ProjectSettings] = None,
) -> MountingTree:
    """Build a deterministic preferred-parent mounting tree over active units with contact evidence and role gating."""
    n = len(units)
    if n == 0:
        return MountingTree(root_unit_id="", nodes=[], warnings=["No active mounting units."])
    if anchor_idx < 0 or anchor_idx >= n:
        anchor_idx = 0

    unit_ids = [unit.id for unit in units]
    id_to_idx = {unit_id: idx for idx, unit_id in enumerate(unit_ids)}
    stable_key = lambda idx: (
        units[idx].instance_path or "",
        units[idx].id,
    )

    mt_adj: dict[int, set[int]] = {}
    mt_tiers: dict[int, int] = {}
    if ctx is not None and len(ctx) >= 8:
        _, _, _, _, mt_geom, mt_adj_raw, mt_enclosed_by, mt_encloses, *_ = ctx
        mt_adj = {int(k): set(v) for k, v in (mt_adj_raw or {}).items()}
        try:
            raw_tiers, _ = _classify_all_units(
                mt_geom,
                mt_adj_raw,
                mt_encloses,
                mt_enclosed_by,
                float(getattr(settings, "tolerance_mm", 2.0) or 2.0),
                anchor_idx,
                units=units,
                role_overrides=(getattr(settings, "role_overrides", None) if settings is not None else None),
            )
            mt_tiers = {i: int(raw_tiers[i]) for i in range(min(n, len(raw_tiers)))}
        except Exception:
            mt_tiers = {}

    confirmed_host_by_fastener: dict[int, int] = {}
    unconfirmed_host_by_fastener: dict[int, int] = {}
    cross_edges: list[PrecedenceEdge] = []
    cross_edge_keys: set[tuple[str, str, str, bool]] = set()

    for joint in joints or []:
        host_idx = id_to_idx.get(joint.host_unit_id)
        fastener_ids = list(dict.fromkeys(
            [joint.fastener_unit_id] + list(joint.fastener_unit_ids or [])
        ))
        for fastener_id in fastener_ids:
            fastener_idx = id_to_idx.get(fastener_id)
            if host_idx is None or fastener_idx is None:
                continue
            key = (unit_ids[host_idx], unit_ids[fastener_idx], "fastener", bool(joint.confirmed))
            if key not in cross_edge_keys:
                cross_edge_keys.add(key)
                cross_edges.append(PrecedenceEdge(
                    before_unit_id=key[0],
                    after_unit_id=key[1],
                    reason="fastener",
                    confirmed=bool(joint.confirmed),
                    edge_kind="cross_edge",
                ))
            if joint.confirmed:
                confirmed_host_by_fastener.setdefault(fastener_idx, host_idx)
            else:
                unconfirmed_host_by_fastener.setdefault(fastener_idx, host_idx)
            for mate_id in joint.mate_unit_ids or []:
                mate_idx = id_to_idx.get(mate_id)
                if mate_idx is not None:
                    key = (unit_ids[mate_idx], unit_ids[fastener_idx], "fastener", bool(joint.confirmed))
                    if key not in cross_edge_keys:
                        cross_edge_keys.add(key)
                        cross_edges.append(PrecedenceEdge(
                            before_unit_id=key[0],
                            after_unit_id=key[1],
                            reason="fastener",
                            confirmed=bool(joint.confirmed),
                            edge_kind="cross_edge",
                        ))

    parent_by_idx: dict[int, Optional[int]] = {anchor_idx: None}
    reason_by_idx: dict[int, str] = {anchor_idx: "joint"}
    confidence_by_idx: dict[int, float] = {anchor_idx: 1.0}
    unsupported: set[int] = set()
    warnings: list[str] = []

    def _creates_parent_cycle(child: int, candidate_parent: int) -> bool:
        cur: Optional[int] = candidate_parent
        seen_p: set[int] = set()
        while cur is not None:
            if cur == child:
                return True
            if cur in seen_p:
                return True
            seen_p.add(cur)
            cur = parent_by_idx.get(cur)
        return False

    for child_idx in range(n):
        if child_idx == anchor_idx:
            continue
        if child_idx in confirmed_host_by_fastener:
            parent_idx = confirmed_host_by_fastener[child_idx]
            if not _creates_parent_cycle(child_idx, parent_idx):
                parent_by_idx[child_idx] = parent_idx
                reason_by_idx[child_idx] = "joint"
                confidence_by_idx[child_idx] = 1.0
                continue
        parent_candidates = sorted(
            [p_idx for p_idx in holders[child_idx] if not _creates_parent_cycle(child_idx, p_idx)],
            key=lambda p_idx: (
                1 if (mt_tiers.get(child_idx, TIER_INNER) < TIER_PANEL and mt_tiers.get(p_idx, TIER_INNER) >= TIER_PANEL) else 0,
                0 if p_idx == anchor_idx else (1 if p_idx in mt_adj.get(child_idx, set()) else 2),
                mt_tiers.get(p_idx, TIER_INNER),
                stable_key(p_idx),
            ),
        )
        if parent_candidates:
            parent_idx = parent_candidates[0]
            parent_by_idx[child_idx] = parent_idx
            has_direct_contact = (parent_idx in mt_adj.get(child_idx, set())) or (parent_idx == anchor_idx)
            reason_by_idx[child_idx] = "support"
            confidence_by_idx[child_idx] = 0.9 if has_direct_contact else 0.75
            continue
        direct_contacts = sorted(
            [
                nb
                for nb in mt_adj.get(child_idx, set())
                if nb != child_idx and (nb == anchor_idx or holders[nb]) and not _creates_parent_cycle(child_idx, nb)
            ],
            key=lambda p_idx: (
                0 if p_idx == anchor_idx else 1,
                mt_tiers.get(p_idx, TIER_INNER),
                stable_key(p_idx),
            ),
        )
        if direct_contacts and child_idx not in unconfirmed_host_by_fastener:
            parent_idx = direct_contacts[0]
            parent_by_idx[child_idx] = parent_idx
            reason_by_idx[child_idx] = "contact"
            confidence_by_idx[child_idx] = 0.7
            continue
        if child_idx in unconfirmed_host_by_fastener:
            parent_idx = unconfirmed_host_by_fastener[child_idx]
            if not _creates_parent_cycle(child_idx, parent_idx):
                parent_by_idx[child_idx] = parent_idx
                reason_by_idx[child_idx] = "joint"
                confidence_by_idx[child_idx] = 0.5
                continue
        parent_by_idx[child_idx] = anchor_idx
        reason_by_idx[child_idx] = "fallback"
        confidence_by_idx[child_idx] = 0.0
        unsupported.add(child_idx)
        warnings.append(
            f"Unit {unit_ids[child_idx]} is disconnected from physical support; attached only for traversal."
        )

    children_by_parent: dict[int, list[int]] = {idx: [] for idx in range(n)}
    for child_idx, parent_idx in parent_by_idx.items():
        if parent_idx is not None:
            children_by_parent[parent_idx].append(child_idx)
    for child_indices in children_by_parent.values():
        child_indices.sort(key=stable_key)

    node_rows: list[MountingTreeNode] = []
    for idx in sorted(range(n), key=stable_key):
        parent_idx = parent_by_idx.get(idx)
        node_rows.append(MountingTreeNode(
            unit_id=unit_ids[idx],
            parent_unit_id=(unit_ids[parent_idx] if parent_idx is not None else None),
            parent_reason=reason_by_idx.get(idx, "fallback"),
            confidence=confidence_by_idx.get(idx, 0.0),
            unsupported=(idx in unsupported),
            child_unit_ids=[unit_ids[c] for c in children_by_parent.get(idx, [])],
        ))

    for child_idx, parent_indices in enumerate(holders):
        if child_idx == anchor_idx:
            continue
        primary_idx = parent_by_idx.get(child_idx)
        for support_idx in sorted(parent_indices, key=stable_key):
            if support_idx == primary_idx or support_idx == child_idx:
                continue
            key = (unit_ids[support_idx], unit_ids[child_idx], "support", True)
            if key not in cross_edge_keys:
                cross_edge_keys.add(key)
                cross_edges.append(PrecedenceEdge(
                    before_unit_id=key[0],
                    after_unit_id=key[1],
                    reason="support",
                    confirmed=True,
                    edge_kind="cross_edge",
                ))

    payload = json.dumps(
        {
            "root": unit_ids[anchor_idx],
            "units": [
                {
                    "id": unit.id,
                    "instance_path": unit.instance_path,
                    "transform": list(unit.transform or []),
                    "bbox": (
                        [list(unit.bbox.min), list(unit.bbox.max)]
                        if unit.bbox
                        else None
                    ),
                }
                for unit in units
            ],
            "settings": (
                {
                    "anchor_unit_id": settings.anchor_unit_id,
                    "anchor_instance_path": settings.anchor_instance_path,
                    "anchor_part_no": settings.anchor_part_no,
                    "up_axis": settings.up_axis,
                    "build_axis": settings.build_axis,
                    "tolerance_mm": settings.tolerance_mm,
                    "role_overrides": settings.role_overrides,
                    "joints": [joint.model_dump(mode="json") for joint in settings.joints],
                    "sequence_constraints": [
                        constraint.model_dump(mode="json")
                        for constraint in settings.sequence_constraints
                    ],
                    "fastener_order": settings.fastener_order,
                    "custom_subassembly_groups": [
                        group.model_dump(mode="json")
                        for group in settings.custom_subassembly_groups
                    ],
                }
                if settings is not None
                else {}
            ),
            "nodes": [node.model_dump(mode="json") for node in node_rows],
            "cross_edges": [edge.model_dump(mode="json") for edge in cross_edges],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    state_hash = hashlib.sha256(payload).hexdigest()[:16]
    return MountingTree(
        root_unit_id=unit_ids[anchor_idx],
        nodes=node_rows,
        cross_edges=cross_edges,
        warnings=sorted(set(warnings)),
        state_hash=state_hash,
    )


def extract_hierarchical_subassembly_plans(
    units: list[AssemblyNode],
    ctx,
    mounting_tree: MountingTree,
    tiers: list[int],
    joints: Optional[list[JointSpec]] = None,
    patterns: Optional[dict[str, list[dict]]] = None,
    tolerance_mm: float = 2.0,
) -> tuple[list[dict], dict[int, str]]:
    """
    Identify valid leaf-to-branch off-line subassemblies from `MountingTree`.
    A branch qualifies as an off-line subassembly only when it has >=2 parts,
    internal joint/pattern cohesion, and a collision-free insertion path against
    the main anchor. Returns `(plans, station_overrides_by_unit_idx)`.
    """
    if not units or not mounting_tree.nodes or ctx is None or len(ctx) < 11:
        return [], {}
    (
        mesh_cache,
        intersector_cache,
        boxes,
        centers,
        geom,
        _adj,
        _enclosed_by,
        _encloses,
        pts_list,
        unit_leaf_records,
        principal_axes,
    ) = ctx
    id_to_idx = {u.id: i for i, u in enumerate(units)}
    root_idx = id_to_idx.get(mounting_tree.root_unit_id)
    node_by_id = {nd.unit_id: nd for nd in mounting_tree.nodes}

    # Index joints & patterns for station inference
    joint_pairs: set[tuple[int, int]] = set()
    press_units: set[int] = set()
    for j in joints or []:
        fi = id_to_idx.get(j.fastener_unit_id)
        hi = id_to_idx.get(j.host_unit_id)
        if fi is not None and hi is not None:
            joint_pairs.add((hi, fi))
            if j.kind == "press":
                press_units.add(fi)
                press_units.add(hi)
    for bs in (patterns or {}).get("bearing_shaft", []):
        for k in ("bearing_idx", "shaft_idx"):
            if bs.get(k) is not None:
                press_units.add(int(bs[k]))
    weld_units = {
        int(uidx)
        for w in (patterns or {}).get("weldment", [])
        for uidx in w.get("unit_indices", [])
    }

    def _collect_branch(start_id: str) -> list[int]:
        out: list[int] = []
        stack = [start_id]
        seen: set[str] = set()
        while stack:
            uid = stack.pop()
            if uid in seen:
                continue
            seen.add(uid)
            idx = id_to_idx.get(uid)
            if idx is not None:
                out.append(idx)
            nd = node_by_id.get(uid)
            if nd is not None:
                for cid in nd.child_unit_ids:
                    if cid not in seen:
                        stack.append(cid)
        return out

    plans: list[dict] = []
    station_overrides: dict[int, str] = {}
    claimed: set[int] = set()
    if root_idx is not None:
        claimed.add(root_idx)

    # Walk direct children of root and deeper branch roots (shallowest non-root cohesive branches first)
    root_node = node_by_id.get(mounting_tree.root_unit_id)
    bfs_q = deque(list(root_node.child_unit_ids) if root_node else [])
    while bfs_q:
        branch_root_id = bfs_q.popleft()
        br_idx = id_to_idx.get(branch_root_id)
        if br_idx is None or br_idx in claimed:
            continue
        branch_indices = [i for i in _collect_branch(branch_root_id) if i not in claimed]
        if len(branch_indices) < 2:
            nd = node_by_id.get(branch_root_id)
            if nd:
                bfs_q.extend(nd.child_unit_ids)
            continue

        branch_set = set(branch_indices)
        has_internal_joint = any(
            (a in branch_set and b in branch_set) for a, b in joint_pairs
        ) or any(
            (node_by_id.get(units[i].id) is not None and node_by_id[units[i].id].parent_reason == "joint")
            for i in branch_indices
            if i != br_idx
        )
        has_pattern = any(i in press_units or i in weld_units for i in branch_indices)
        if not (has_internal_joint or has_pattern):
            nd = node_by_id.get(branch_root_id)
            if nd:
                bfs_q.extend(nd.child_unit_ids)
            continue

        # Rigid insertion check: can branch root insert against anchor without obstruction?
        anchor_obs = {root_idx} if root_idx is not None else set()
        if anchor_obs:
            _, is_free, _ = _find_collision_free_dir(
                br_idx,
                anchor_obs,
                pts_list,
                unit_leaf_records,
                centers,
                geom.model_center,
                geom.model_diag,
                geom.up_vec,
                tolerance_mm,
                mesh_cache,
                intersector_cache,
                principal_ax=principal_axes[br_idx],
                unit_boxes=boxes,
                include_diagonals=True,
            )
            if not is_free:
                nd = node_by_id.get(branch_root_id)
                if nd:
                    bfs_q.extend(nd.child_unit_ids)
                continue

        if any(i in press_units for i in branch_indices):
            station = "Press-fit station"
        elif any(i in weld_units for i in branch_indices):
            station = "Welding cell"
        else:
            station = "Subassembly bench"

        claimed.update(branch_set)
        for i in branch_indices:
            station_overrides[i] = station
        plans.append({
            "root_idx": br_idx,
            "root_id": units[br_idx].id,
            "unit_indices": sorted(branch_indices),
            "unit_ids": [units[i].id for i in sorted(branch_indices)],
            "station": station,
        })

    # Tag main-line anchor / closures when unassigned
    if root_idx is not None and root_idx not in station_overrides:
        station_overrides[root_idx] = "Frame jig"
    for i in range(len(units)):
        if i not in station_overrides and tiers[i] == TIER_DOOR:
            station_overrides[i] = "Final assembly"
    return plans, station_overrides


def solve_mounting_tree_sequence(
    strategy_id: Literal["mounting_tree_dfs", "mounting_tree_bfs"],
    units: list[AssemblyNode],
    ctx,
    mounting_tree: MountingTree,
    holders: list[set[int]],
    active_subset: Optional[set[int]] = None,
    fixed_obstacles: Optional[set[int]] = None,
    min_parts_per_step: int = 3,
    max_parts_per_step: int = 8,
    tolerance_mm: float = 2.0,
    sequence_constraints: Optional[list[SequenceConstraint]] = None,
    role_overrides: Optional[dict[str, str]] = None,
    start_step_num: int = 1,
    step_source: Literal["auto", "manual"] = "auto",
    cancel_check: Optional[Callable[[], bool]] = None,
    custom_subassembly_groups: Optional[list] = None,
    joints: Optional[list[JointSpec]] = None,
    patterns: Optional[dict[str, list[dict]]] = None,
    fastener_order: str = "after_host",
) -> list[dict]:
    """Linearize the mounting tree with parent/cross-edge hard prerequisites."""
    n = len(units)
    active = set(range(n)) if active_subset is None else set(active_subset)
    fixed = set() if fixed_obstacles is None else set(fixed_obstacles)
    if not active:
        return []

    id_to_idx = {unit.id: idx for idx, unit in enumerate(units)}
    root_idx = id_to_idx.get(mounting_tree.root_unit_id)
    if root_idx is None:
        return []

    geom, adj = ctx[4], ctx[5]
    fasteners, _ = _identify_fastener_hosts(units, geom, adj)

    def _child_sort_key(cid: str):
        idx = id_to_idx.get(cid)
        if idx is None:
            return (1, 0.0, 0.0, cid)
        g = geom.units[idx]
        f_flag = 1 if (fastener_order == "batch_end" and idx in fasteners) else 0
        return (f_flag, round(g.u_min / max(1.0, tolerance_mm), 2), -round(g.volume, 2), cid)

    node_by_id = {node.unit_id: node for node in mounting_tree.nodes}
    children_by_id: dict[str, list[str]] = {
        node.unit_id: sorted(node.child_unit_ids, key=_child_sort_key)
        for node in mounting_tree.nodes
    }

    if strategy_id == "mounting_tree_dfs":
        traversal: list[str] = []
        visited: set[str] = set()

        # Iterative DFS to avoid RecursionError on deep trees
        stack: list[str] = [mounting_tree.root_unit_id]
        while stack:
            unit_id = stack.pop()
            if unit_id in visited:
                continue
            visited.add(unit_id)
            traversal.append(unit_id)
            # Push children in reverse order to maintain original left-to-right traversal
            for child_id in reversed(children_by_id.get(unit_id, [])):
                if child_id not in visited:
                    stack.append(child_id)
    else:
        traversal = []
        queue = deque([mounting_tree.root_unit_id])
        seen = set(queue)
        while queue:
            unit_id = queue.popleft()
            traversal.append(unit_id)
            for child_id in children_by_id.get(unit_id, []):
                if child_id not in seen:
                    seen.add(child_id)
                    queue.append(child_id)

    traversal_set = set(traversal)
    for unit_id in sorted(node_by_id):
        if unit_id not in traversal_set:
            traversal.append(unit_id)

    hard_before: dict[int, set[int]] = {idx: set() for idx in range(n)}
    for child_idx, parent_indices in enumerate(holders):
        for parent_idx in parent_indices:
            if parent_idx != child_idx:
                hard_before[child_idx].add(parent_idx)
    for node in mounting_tree.nodes:
        child_idx = id_to_idx.get(node.unit_id)
        if child_idx is None or node.parent_unit_id is None:
            continue
        parent_idx = id_to_idx.get(node.parent_unit_id)
        if parent_idx is not None and parent_idx != child_idx:
            hard_before[child_idx].add(parent_idx)
    for edge in mounting_tree.cross_edges:
        if not edge.confirmed:
            continue
        before_idx = id_to_idx.get(edge.before_unit_id)
        after_idx = id_to_idx.get(edge.after_unit_id)
        if before_idx is not None and after_idx is not None:
            hard_before[after_idx].add(before_idx)

    resolver: dict[str, set[int]] = {}
    for idx, unit in enumerate(units):
        for ref in (unit.id, unit.instance_path, unit.part_no):
            if ref:
                resolver.setdefault(ref, set()).add(idx)

    for constraint in sequence_constraints or []:
        if constraint.kind == "before":
            before_idxs = resolver.get(constraint.a_part_or_unit or "", set())
            after_idxs = resolver.get(constraint.b_part_or_unit or "", set())
            for after_idx in after_idxs:
                for before_idx in before_idxs:
                    if before_idx != after_idx:
                        hard_before[after_idx].add(before_idx)
        elif constraint.kind == "last":
            last_indices: set[int] = set()
            for key in constraint.unit_or_part_nos:
                last_indices.update(resolver.get(key, set()))
            for idx in active:
                if idx not in last_indices:
                    for last_idx in last_indices:
                        hard_before[last_idx].add(idx)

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
    tiers, confs = _classify_all_units(
        geom,
        adj,
        encloses,
        enclosed_by,
        tolerance_mm,
        root_idx,
        units=units,
        role_overrides=role_overrides,
    )

    placed = set(fixed)
    solved_active = set(active)
    assembly_order: list[tuple[int, np.ndarray, bool]] = []
    rank_by_id = {unit_id: rank for rank, unit_id in enumerate(traversal)}
    while active:
        if cancel_check and cancel_check():
            raise RuntimeError("Mounting-tree sequence cancelled by user.")

        ready = [
            idx for idx in active
            if hard_before[idx].issubset(placed)
        ]
        if not ready:
            unresolved = sorted(
                (units[idx].id for idx in active),
                key=lambda unit_id: rank_by_id.get(unit_id, 10**9),
            )
            raise ValueError(
                "Mounting-tree strategy conflict: unresolved prerequisites prevent an order for "
                + ", ".join(unresolved)
            )

        # Base-first and closures-last coarse gate on ready mounting-tree frontier
        if not assembly_order:
            if root_idx in ready:
                ready = [root_idx]
            else:
                base_ready = [idx for idx in ready if tiers[idx] == TIER_BASE]
                if base_ready:
                    ready = base_ready
        else:
            non_cover_ready = [idx for idx in ready if tiers[idx] < TIER_PANEL]
            if non_cover_ready:
                ready = non_cover_ready

        ready.sort(
            key=lambda idx: (
                rank_by_id.get(units[idx].id, 10**9),
                units[idx].instance_path or "",
                units[idx].id,
            )
        )

        selected_idx: Optional[int] = None
        selected_dir: Optional[np.ndarray] = None
        selected_free = False
        selected_blockers = 10**9
        for idx in ready:
            rdir, is_free, blockers = _find_collision_free_dir(
                idx,
                placed,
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
                include_diagonals=True,
            )
            if is_free:
                selected_idx, selected_dir, selected_free = idx, rdir, True
                break
            if blockers < selected_blockers:
                selected_idx, selected_dir, selected_free, selected_blockers = idx, rdir, False, blockers

        if selected_idx is None or selected_dir is None:
            raise ValueError(
                "Mounting-tree strategy conflict: no ready unit has a collision-clear insertion path."
            )

        active.remove(selected_idx)
        placed.add(selected_idx)
        assembly_order.append((selected_idx, selected_dir, selected_free))

    eff_joints = list(joints) if joints is not None else _detect_joints_from_geometry(units, ctx)
    eff_patterns = (
        patterns
        if patterns is not None
        else _detect_assembly_patterns(units, ctx, joints=eff_joints, tiers=tiers, anchor_idx=root_idx)
    )
    subassy_plans, station_overrides = extract_hierarchical_subassembly_plans(
        units, ctx, mounting_tree, tiers, joints=eff_joints, patterns=eff_patterns, tolerance_mm=tolerance_mm
    )
    grouped_subassy = [
        set(p["unit_indices"])
        for p in subassy_plans
        if set(p["unit_indices"]).issubset(solved_active)
    ]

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
        grouped_subassy,
        start_step_num,
        step_source,
        patterns=eff_patterns,
        joints=eff_joints,
        station_overrides=station_overrides,
    )

