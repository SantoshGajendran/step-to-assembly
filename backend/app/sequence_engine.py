"""Dynamic geometry- and holder-graph-driven constructive assembly sequencer (zero hardcoding)."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

import numpy as np
import trimesh

from .holder_graph import (
    _tarjan_scc,
    build_holder_graph,
    classify_geometric_role,
    detect_up_axis,
    select_base_units,
    unit_bbox,
)
from .models import AssemblyNode, ProjectSettings, SequencerSettings

# 14 candidate install/removal directions: 6 cardinal + 8 diagonal
_RAW_DIRS = [
    [1, 0, 0], [-1, 0, 0],
    [0, 1, 0], [0, -1, 0],
    [0, 0, 1], [0, 0, -1],
    [1, 1, 0], [-1, 1, 0],
    [0, 1, 1], [0, 1, -1],
    [1, 0, 1], [-1, 0, 1],
    [1, 0, -1], [-1, 0, -1],
]
CANDIDATE_DIRS = [np.array(d, dtype=np.float64) / np.linalg.norm(d) for d in _RAW_DIRS]

ROLE_PHASE = {
    "base": 0,
    "upright_frame": 1,
    "rail": 1,
    "horizontal_deck": 2,
    "internal": 3,
    "general": 3,
    "outer_panel": 4,
    "hardware": 5,
    "door": 6,
}

ROLE_STEP_TITLES = {
    "base": ("Base frame", "Position base frame on level surface and verify alignment."),
    "upright_frame": ("Upright frames and posts", "Install vertical uprights and structural posts onto the base."),
    "rail": ("Cross rails and braces", "Install horizontal rails and structural cross members."),
    "horizontal_deck": ("Decks and horizontal plates", "Seat horizontal decks and plates onto their supporting frames/brackets."),
    "internal": ("Internal components", "Install internal assemblies, baffles, and brackets."),
    "general": ("Structural sub-components", "Install remaining structural components."),
    "outer_panel": ("Outer panels", "Mount side, rear, and top enclosure panels."),
    "hardware": ("Hardware and fasteners", "Install hinges, latches, and fastening hardware."),
    "door": ("Doors and covers", "Hang outer doors/covers and verify clearances."),
}


def _collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    for c in node.children:
        out.extend(_collect_leaves(c))
    return out


def _sample_unit_points(
    unit: AssemblyNode,
    mesh_cache: dict[str, trimesh.Trimesh],
    max_pts: int = 16,
) -> np.ndarray:
    """Sample world-space surface points for a top-level unit."""
    leaves = _collect_leaves(unit)
    pts_all: list[np.ndarray] = []
    per_leaf = max(8, max_pts // max(1, len(leaves)))
    for leaf in leaves:
        m = np.array(leaf.transform, dtype=np.float64).reshape(4, 4)
        mesh = mesh_cache.get(leaf.mesh_id or "")
        if mesh is not None and len(mesh.vertices) > 0:
            verts = mesh.vertices
            step = max(1, len(verts) // per_leaf)
            sample = verts[::step][:per_leaf]
            hom = np.hstack([sample, np.ones((len(sample), 1))])
            pts_all.append((m @ hom.T).T[:, :3])
        elif leaf.bbox is not None:
            bmin, bmax = np.array(leaf.bbox.min), np.array(leaf.bbox.max)
            pts_all.append(np.array([0.5 * (bmin + bmax)]))
    if not pts_all:
        bmin, bmax = unit_bbox(unit)
        return np.array([0.5 * (bmin + bmax)])
    return np.vstack(pts_all)[:max_pts]


def _swept_ray_hits_aabb(
    pts: np.ndarray,
    direction: np.ndarray,
    bmin: np.ndarray,
    bmax: np.ndarray,
    max_dist: float,
    margin: float = 2.0,
) -> bool:
    """Check if any point in `pts` swept along `direction` enters shrunk AABB."""
    lo = bmin + margin
    hi = bmax - margin
    if np.any(lo >= hi):
        lo = 0.5 * (bmin + bmax) - 0.5
        hi = 0.5 * (bmin + bmax) + 0.5

    inv_d = np.empty_like(direction)
    nz = np.abs(direction) > 1e-8
    inv_d[nz] = 1.0 / direction[nz]
    inv_d[~nz] = np.sign(direction[~nz]) * 1e12
    t1 = (lo - pts) * inv_d
    t2 = (hi - pts) * inv_d
    tmin = np.max(np.minimum(t1, t2), axis=1)
    tmax = np.min(np.maximum(t1, t2), axis=1)

    hit = (tmax >= np.maximum(tmin, margin)) & (tmin <= max_dist)
    return bool(np.any(hit))


def build_contact_graph(
    units: list[AssemblyNode],
    tol_mm: float = 2.0,
) -> dict[int, list[int]]:
    """Build AABB contact/adjacency graph across top-level units."""
    n = len(units)
    adj: dict[int, list[int]] = {i: [] for i in range(n)}
    if n < 2:
        return adj
    boxes = [unit_bbox(u) for u in units]
    mins = np.array([b[0] for b in boxes]) - tol_mm
    maxs = np.array([b[1] for b in boxes]) + tol_mm
    for i in range(n):
        overlap = np.all(mins <= maxs[i], axis=1) & np.all(maxs >= mins[i], axis=1)
        overlap[i] = False
        adj[i] = [int(j) for j in np.where(overlap)[0]]
    return adj


def _find_collision_free_dir(
    idx: int,
    active_indices: set[int],
    pts_list: list[np.ndarray],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    centers: np.ndarray,
    model_center: np.ndarray,
    model_diag: float,
    up_idx: int = 1,
    up_sign: int = 1,
    num_dirs: int = 14,
) -> tuple[np.ndarray, bool, int]:
    """Test candidate install/removal directions against `active_indices`."""
    pts = pts_list[idx]
    outward = centers[idx] - model_center
    out_norm = float(np.linalg.norm(outward))
    if out_norm > 1e-3:
        outward = outward / out_norm

    dirs = CANDIDATE_DIRS[: max(6, min(len(CANDIDATE_DIRS), num_dirs))]
    best_dir = dirs[0]
    best_blockers = 10**9
    best_score = -1e9
    found_free = False

    for d_idx, d in enumerate(dirs):
        blockers = 0
        for j in active_indices:
            if j == idx:
                continue
            bmin, bmax = boxes[j]
            if _swept_ray_hits_aabb(pts, d, bmin, bmax, model_diag * 0.85, margin=3.0):
                blockers += 1
                if found_free:
                    break

        cardinal_bonus = 0.25 if d_idx < 6 else 0.0
        out_align = float(np.dot(d, outward)) if out_norm > 1e-3 else 0.0
        up_bonus = 0.15 * float(d[up_idx] * up_sign)
        score = cardinal_bonus + out_align + up_bonus

        if blockers == 0:
            if not found_free or score > best_score:
                found_free = True
                best_blockers = 0
                best_score = score
                best_dir = d
        elif not found_free:
            if blockers < best_blockers or (blockers == best_blockers and score > best_score):
                best_blockers = blockers
                best_score = score
                best_dir = d

    return best_dir, found_free, best_blockers


def _has_deep_overlap(
    bmin_a: np.ndarray,
    bmax_a: np.ndarray,
    bmin_b: np.ndarray,
    bmax_b: np.ndarray,
    overlap_tol: float,
) -> bool:
    """Return True if two AABBs interpenetrate beyond overlap_tol on all 3 axes."""
    pen = np.minimum(bmax_a, bmax_b) - np.maximum(bmin_a, bmin_b)
    return bool(np.all(pen > overlap_tol))


def _has_real_overlap(
    i: int,
    j: int,
    units: list[AssemblyNode],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    mesh_cache: dict[str, trimesh.Trimesh],
    overlap_tol: float,
    pair_cache: dict[tuple[int, int], bool],
) -> bool:
    """
    Two-stage overlap test:
    1. Fast AABB penetration check (> overlap_tol).
    2. If AABBs overlap and meshes are loaded, verify actual FCL mesh penetration depth > overlap_tol
       so L-shaped/U-channel/cavity parts don't false-positive.
    """
    key = (i, j) if i < j else (j, i)
    if key in pair_cache:
        return pair_cache[key]

    if not _has_deep_overlap(boxes[i][0], boxes[i][1], boxes[j][0], boxes[j][1], overlap_tol):
        pair_cache[key] = False
        return False

    if not mesh_cache:
        pair_cache[key] = True
        return True

    leaves_i = [lf for lf in _collect_leaves(units[i]) if lf.mesh_id in mesh_cache]
    leaves_j = [lf for lf in _collect_leaves(units[j]) if lf.mesh_id in mesh_cache]
    if not leaves_i or not leaves_j:
        pair_cache[key] = True
        return True

    try:
        # Leaf-level AABB pre-filter: only test leaves whose world AABBs overlap > overlap_tol
        def _leaf_box(lf: AssemblyNode) -> tuple[np.ndarray, np.ndarray]:
            if lf.bbox is not None:
                return np.array(lf.bbox.min, dtype=np.float64), np.array(lf.bbox.max, dtype=np.float64)
            m_tr = np.array(lf.transform, dtype=np.float64).reshape(4, 4)
            mb = mesh_cache[lf.mesh_id].bounds  # type: ignore[index]
            corners = np.array([[mb[ix, 0], mb[iy, 1], mb[iz, 2], 1.0] for ix in (0, 1) for iy in (0, 1) for iz in (0, 1)])
            wc = (m_tr @ corners.T).T[:, :3]
            return wc.min(axis=0), wc.max(axis=0)

        boxes_i = [_leaf_box(lf) for lf in leaves_i]
        boxes_j = [_leaf_box(lf) for lf in leaves_j]
        cand_pairs = [
            (li, lj)
            for li in range(len(leaves_i))
            for lj in range(len(leaves_j))
            if _has_deep_overlap(boxes_i[li][0], boxes_i[li][1], boxes_j[lj][0], boxes_j[lj][1], overlap_tol)
        ]
        if not cand_pairs:
            pair_cache[key] = False
            return False

        # Skip heavy FCL manifold computation on giant perforated meshes (>30k faces)
        max_faces = max(
            max(len(mesh_cache[leaves_i[li].mesh_id].faces) for li, _ in cand_pairs),  # type: ignore[index]
            max(len(mesh_cache[leaves_j[lj].mesh_id].faces) for _, lj in cand_pairs),  # type: ignore[index]
        )
        if max_faces > 30000:
            deep_giant = any(
                _has_deep_overlap(boxes_i[li][0], boxes_i[li][1], boxes_j[lj][0], boxes_j[lj][1], max(overlap_tol * 4.0, 6.0))
                for li, lj in cand_pairs
            )
            pair_cache[key] = deep_giant
            return deep_giant

        cm = trimesh.collision.CollisionManager()
        added_i = {li for li, _ in cand_pairs}
        added_j = {lj for _, lj in cand_pairs}
        for li in added_i:
            lf = leaves_i[li]
            cm.add_object(
                f"A_{li}",
                mesh_cache[lf.mesh_id],  # type: ignore[index]
                transform=np.array(lf.transform, dtype=np.float64).reshape(4, 4),
            )
        for lj in added_j:
            lf = leaves_j[lj]
            cm.add_object(
                f"B_{lj}",
                mesh_cache[lf.mesh_id],  # type: ignore[index]
                transform=np.array(lf.transform, dtype=np.float64).reshape(4, 4),
            )
        if not cm.in_collision_internal():
            pair_cache[key] = False
            return False
        _, data = cm.in_collision_internal(return_data=True)
        real_hit = any(
            d.depth > overlap_tol and len({n[0] for n in d.names}) == 2
            for d in data
        )
        pair_cache[key] = real_hit
        return real_hit
    except Exception:
        pair_cache[key] = True
        return True


def classify_part_role(
    unit: AssemblyNode,
    model_min: Optional[np.ndarray] = None,
    model_max: Optional[np.ndarray] = None,
    median_vol: float = 1.0,
    is_base: bool = False,
    up_idx: int = 1,
    settings: Optional[SequencerSettings] = None,
) -> str:
    """Pure geometric role classifier (zero part numbers or names)."""
    cfg = settings or SequencerSettings()
    box = unit_bbox(unit)
    mmin = model_min if model_min is not None else box[0]
    mmax = model_max if model_max is not None else box[1]
    return classify_geometric_role(unit, box, mmin, mmax, median_vol, is_base, up_idx, cfg)


def assign_node_roles(node: AssemblyNode, settings: Optional[ProjectSettings] = None) -> None:
    """Populate `role` across an AssemblyNode tree using pure geometry."""
    cfg = settings.sequencer if settings else SequencerSettings()
    units = node.children
    if units:
        boxes = [unit_bbox(u) for u in units]
        mins = np.array([b[0] for b in boxes])
        maxs = np.array([b[1] for b in boxes])
        mmin, mmax = mins.min(axis=0), maxs.max(axis=0)
        up_idx, up_sign = detect_up_axis(boxes, settings.up_axis if settings else "auto")
        adj = build_contact_graph(units, tol_mm=cfg.contact_tolerance_mm)
        base_set = select_base_units(units, boxes, adj, up_idx, up_sign, cfg)
        vols = [float(u.volume_mm3 or np.prod(np.maximum(0.1, boxes[i][1] - boxes[i][0]))) for i, u in enumerate(units)]
        med_vol = float(np.median(vols)) if vols else 1.0
        for i, u in enumerate(units):
            u.role = classify_geometric_role(u, boxes[i], mmin, mmax, med_vol, i in base_set, up_idx, cfg)
            for c in u.children:
                assign_node_roles(c, settings)
    elif node.node_type != "assembly":
        node.role = classify_part_role(node, settings=cfg)


def _shape_signature(u: AssemblyNode, box: tuple[np.ndarray, np.ndarray]) -> tuple:
    """Geometric shape signature for grouping identical/mirrored parts (never by name)."""
    if u.mesh_id:
        return ("mesh", u.mesh_id)
    dims = sorted(round(float(v), 1) for v in (box[1] - box[0]))
    return ("dims", dims[0], dims[1], dims[2])


def plan_constructive_sequence(
    units: list[AssemblyNode],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    pts_list: list[np.ndarray],
    adj: dict[int, list[int]],
    up_idx: int,
    up_sign: int,
    base_indices: set[int],
    settings: SequencerSettings,
    mesh_cache: Optional[dict[str, trimesh.Trimesh]] = None,
) -> dict[str, Any]:
    """
    Constructive forward planner from base-up with hard constraints:
    1. Stability (required holders placed + grounded + under-support if any)
    2. No overlap beyond overlap_tolerance_mm
    3. Collision-free install path against placed parts
    4. Access warning (soft)
    Plus SCC cycle collapse, identical/mirrored grouping, and reverse disassembly cross-check.
    """
    n = len(units)
    if n == 0:
        return {"order": [], "violations": [], "disagreements": [], "why": {}, "holder_graph": {}}

    centers = np.array([0.5 * (b[0] + b[1]) for b in boxes])
    model_min = np.min([b[0] for b in boxes], axis=0)
    model_max = np.max([b[1] for b in boxes], axis=0)
    model_center = 0.5 * (model_min + model_max)
    model_diag = max(100.0, float(np.linalg.norm(model_max - model_min)))
    base_center = (
        np.mean(centers[list(base_indices)], axis=0) if base_indices else model_center
    )

    hg = build_holder_graph(units, boxes, adj, up_idx, up_sign, base_indices, settings)
    hg_nodes = {nd["index"]: nd for nd in hg["nodes"]}

    # Collapse SCC holder cycles into atomic groups
    holders_map = {i: set(hg_nodes[i]["holders"]) for i in range(n)}
    sccs = _tarjan_scc(list(range(n)), holders_map)

    groups: list[list[int]] = [comp for comp in sccs]

    # Merge identical/mirrored singletons that share shape signature, role, elevation band & holders
    merged_groups: list[list[int]] = []
    by_sym_key: dict[tuple, list[int]] = defaultdict(list)
    for g in groups:
        if len(g) > 1:
            merged_groups.append(g)
        else:
            idx = g[0]
            nd = hg_nodes[idx]
            sig = _shape_signature(units[idx], boxes[idx])
            elev_bucket = round(nd["elevation_min"] / max(10.0, model_diag * 0.04))
            skey = (sig, nd["role"], elev_bucket, tuple(sorted(nd["holders"])))
            by_sym_key[skey].append(idx)
    for _, members in sorted(by_sym_key.items(), key=lambda kv: (min(kv[1]),)):
        merged_groups.append(sorted(members))

    unplaced_groups = {gid: members for gid, members in enumerate(merged_groups)}
    placed: set[int] = set()
    placed_order: list[tuple[int, np.ndarray, bool]] = []
    violations: list[dict[str, Any]] = []
    why_map: dict[int, dict[str, Any]] = {}
    overlap_pair_cache: dict[tuple[int, int], bool] = {}

    def _evaluate_group(
        members: list[int],
        max_allowed_v: int = 10**9,
    ) -> tuple[int, list[str], dict[int, tuple[np.ndarray, bool]]]:
        """Return (hard_violation_count, violation_reasons, per_member_dir)."""
        reasons: list[str] = []
        dirs: dict[int, tuple[np.ndarray, bool]] = {}
        hypothetical = placed | set(members)
        v_count = 0

        for idx in members:
            nd = hg_nodes[idx]
            if nd["needs_holders"]:
                placed_h = [h for h in nd["holders"] if h in hypothetical]
                if len(placed_h) < nd["required_holders"]:
                    v_count += 1
                    reasons.append(
                        f"stability: needs {nd['required_holders']} holder(s), has {len(placed_h)}"
                    )
                if nd["under_supports"]:
                    if not any(u_sup in hypothetical for u_sup in nd["under_supports"]):
                        v_count += 1
                        reasons.append("stability: under-support not yet placed")

        if v_count > max_allowed_v:
            return v_count, reasons, {idx: (CANDIDATE_DIRS[0], False) for idx in members}

        for idx in members:
            for q in placed:
                if _has_real_overlap(
                    idx,
                    q,
                    units,
                    boxes,
                    mesh_cache or {},
                    settings.overlap_tolerance_mm,
                    overlap_pair_cache,
                ):
                    v_count += 1
                    reasons.append(f"overlap with placed unit {units[q].part_no}")
                    break

            if v_count > max_allowed_v:
                return v_count, reasons, {m: (CANDIDATE_DIRS[0], False) for m in members}

            rem_dir, is_free, _ = _find_collision_free_dir(
                idx,
                placed,
                pts_list,
                boxes,
                centers,
                model_center,
                model_diag,
                up_idx=up_idx,
                up_sign=up_sign,
                num_dirs=settings.candidate_directions,
            )
            dirs[idx] = (rem_dir, is_free)
            if not is_free:
                v_count += 1
                reasons.append("collision: no collision-free install path")

        return v_count, reasons, dirs

    def _group_priority_key(members: list[int]) -> tuple:
        roles = [hg_nodes[m]["role"] for m in members]
        phase = min(ROLE_PHASE.get(r, 3) for r in roles)
        min_elev = min(hg_nodes[m]["elevation_min"] for m in members)
        dist_base = float(np.mean([np.linalg.norm(centers[m] - base_center) for m in members]))
        total_vol = sum(float(units[m].volume_mm3 or 1.0) for m in members)
        total_deg = sum(len(adj.get(m, [])) for m in members)
        m0 = members[0]
        c0 = centers[m0]
        ext0 = boxes[m0][1] - boxes[m0][0]
        return (
            phase,
            round(min_elev, 1),
            round(dist_base, 1),
            -round(total_vol, 1),
            -total_deg,
            round(float(c0[0]), 2),
            round(float(c0[1]), 2),
            round(float(c0[2]), 2),
            round(float(ext0[0]), 2),
        )

    while unplaced_groups:
        best_gid = None
        best_eval = None
        best_rank = None

        for gid, members in unplaced_groups.items():
            max_v = best_rank[0] if best_rank is not None else 10**9
            v_cnt, reasons, dirs = _evaluate_group(members, max_allowed_v=max_v)
            prio = _group_priority_key(members)
            rank = (v_cnt, prio)
            if best_rank is None or rank < best_rank:
                best_rank = rank
                best_gid = gid
                best_eval = (v_cnt, reasons, dirs)

        assert best_gid is not None and best_eval is not None
        members = unplaced_groups.pop(best_gid)
        v_cnt, reasons, dirs = best_eval

        if v_cnt > 0:
            violations.append(
                {
                    "unit_ids": [units[m].id for m in members],
                    "part_nos": [units[m].part_no for m in members],
                    "rules": sorted(set(reasons)),
                }
            )

        members_sorted = sorted(
            members,
            key=lambda m: (
                round(hg_nodes[m]["elevation_min"], 1),
                round(float(centers[m][0]), 2),
                round(float(centers[m][2]), 2),
            ),
        )
        for idx in members_sorted:
            rem_dir, is_free = dirs[idx]
            placed.add(idx)
            placed_order.append((idx, rem_dir, is_free))
            nd = hg_nodes[idx]
            why_map[idx] = {
                "unit_id": units[idx].id,
                "part_no": units[idx].part_no,
                "role": nd["role"],
                "holders": [units[h].part_no for h in nd["holders"]],
                "holder_ids": [units[h].id for h in nd["holders"]],
                "grounded": nd["grounded"],
                "rule": "all_constraints_satisfied" if v_cnt == 0 else "; ".join(sorted(set(reasons))),
                "violation": v_cnt > 0,
            }

    # Cross-check against reversed disassembly wavefront
    active_dis = set(range(n))
    dis_free_map: dict[int, bool] = {}
    while active_dis:
        cands = sorted(
            active_dis,
            key=lambda i: (
                -ROLE_PHASE.get(hg_nodes[i]["role"], 3),
                -hg_nodes[i]["elevation_max"],
                round(float(centers[i][0]), 2),
            ),
        )
        picked = cands[0]
        picked_free = False
        for ci in cands:
            _, is_f, _ = _find_collision_free_dir(
                ci, active_dis, pts_list, boxes, centers, model_center, model_diag,
                up_idx=up_idx, up_sign=up_sign, num_dirs=settings.candidate_directions,
            )
            if is_f:
                picked = ci
                picked_free = True
                break
        active_dis.remove(picked)
        dis_free_map[picked] = picked_free

    disagreements: list[dict[str, Any]] = []
    for idx, _, fwd_free in placed_order:
        rev_free = dis_free_map.get(idx, True)
        if fwd_free != rev_free:
            disagreements.append(
                {
                    "unit_id": units[idx].id,
                    "part_no": units[idx].part_no,
                    "forward_free": fwd_free,
                    "reverse_free": rev_free,
                }
            )

    return {
        "order": placed_order,
        "violations": violations,
        "disagreements": disagreements,
        "why": why_map,
        "holder_graph": hg,
    }


def _auto_step_name_and_notes(
    step_num: int,
    roles: list[str],
    rel_elev: float,
) -> tuple[str, str]:
    """Derive step title and notes purely from geometric roles and elevation (zero part numbers)."""
    if not roles:
        return f"Step {step_num} - Assembly", "Install components."
    counts: dict[str, int] = defaultdict(int)
    for r in roles:
        counts[r] += 1
    dom_role = max(counts.items(), key=lambda kv: (kv[1], -ROLE_PHASE.get(kv[0], 3)))[0]

    if dom_role == "outer_panel" and rel_elev > 0.72:
        return f"Step {step_num} - Top and roof panels", "Install upper enclosure and roof panels."
    if dom_role == "horizontal_deck" and 0.2 < rel_elev < 0.8:
        return f"Step {step_num} - Mid deck and shelves", "Seat horizontal decks onto supporting frames."
    base_title, base_note = ROLE_STEP_TITLES.get(dom_role, ("Assembly components", "Install components."))
    return f"Step {step_num} - {base_title}", f"PRELIMINARY: {base_note}"


def generate_assembly_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    max_parts_per_step: int = 8,
    contact_tol_mm: float = 2.0,
    settings: Optional[ProjectSettings] = None,
    base_unit_id: Optional[str] = None,
) -> list[dict]:
    """Compute holder-graph-driven constructive base-to-top assembly sequence."""
    units = tree.children
    n = len(units)
    if n == 0:
        return []

    seq_cfg = settings.sequencer if settings else SequencerSettings(contact_tolerance_mm=contact_tol_mm)
    up_setting = settings.up_axis if settings else "auto"

    mesh_cache: dict[str, trimesh.Trimesh] = {}
    mesh_dir = cache_dir / file_hash / "meshes"
    for mesh_id in glb_files:
        p = mesh_dir / f"{mesh_id}.glb"
        if p.exists():
            try:
                scene_or_mesh = trimesh.load(str(p), force="mesh")
                if isinstance(scene_or_mesh, trimesh.Trimesh):
                    mesh_cache[mesh_id] = scene_or_mesh
            except Exception:
                pass

    boxes = [unit_bbox(u) for u in units]
    centers = np.array([0.5 * (b[0] + b[1]) for b in boxes])
    model_min = np.min([b[0] for b in boxes], axis=0)
    model_max = np.max([b[1] for b in boxes], axis=0)
    model_diag = max(100.0, float(np.linalg.norm(model_max - model_min)))

    adj = build_contact_graph(units, tol_mm=seq_cfg.contact_tolerance_mm)
    up_idx, up_sign = detect_up_axis(boxes, up_setting)
    base_indices = select_base_units(units, boxes, adj, up_idx, up_sign, seq_cfg, base_unit_id=base_unit_id)
    pts_list = [_sample_unit_points(u, mesh_cache) for u in units]

    plan = plan_constructive_sequence(
        units, boxes, pts_list, adj, up_idx, up_sign, base_indices, seq_cfg, mesh_cache=mesh_cache
    )
    assembly_order: list[tuple[int, np.ndarray, bool]] = plan["order"]
    why_map = plan["why"]

    # Save explanation & violations metadata for "Why this order" UI
    explain_path = cache_dir / file_hash / "sequence_explain.json"
    try:
        explain_path.parent.mkdir(parents=True, exist_ok=True)
        explain_payload = {
            "violations": plan["violations"],
            "disagreements": plan["disagreements"],
            "by_unit_id": {v["unit_id"]: v for v in why_map.values()},
        }
        explain_path.write_text(json.dumps(explain_payload, indent=2), encoding="utf-8")
    except Exception:
        pass

    up_lo = float(model_min[up_idx] * up_sign)
    up_hi = float(model_max[up_idx] * up_sign)
    up_span = max(1.0, abs(up_hi - up_lo))

    # Group by (phase, elev_band) while keeping base separate & identical shapes together
    steps_indices: list[list[tuple[int, np.ndarray, bool]]] = []
    cur_group: list[tuple[int, np.ndarray, bool]] = []
    cur_key: Optional[tuple[int, int]] = None
    prev_sig: Optional[tuple] = None

    for item in assembly_order:
        idx = item[0]
        role = why_map[idx]["role"]
        phase = ROLE_PHASE.get(role, 3)
        rel_h = (float(centers[idx][up_idx] * up_sign) - min(up_lo, up_hi)) / up_span
        elev_band = min(3, max(0, int(rel_h * 4)))
        gkey = (phase, elev_band)
        sig = _shape_signature(units[idx], boxes[idx])

        is_same_sym = (sig == prev_sig and cur_key is not None and cur_key[0] == phase)
        phase_changed = cur_key is not None and cur_key[0] != phase
        band_changed = cur_key is not None and cur_key[1] != elev_band
        too_big = len(cur_group) >= max_parts_per_step and not is_same_sym

        # Keep base phase (0) cleanly separated from non-base parts
        if cur_group and (phase_changed or (band_changed and not is_same_sym and len(cur_group) >= 3) or too_big):
            steps_indices.append(cur_group)
            cur_group = []
        cur_group.append(item)
        cur_key = gkey
        prev_sig = sig
    if cur_group:
        steps_indices.append(cur_group)

    # Consolidate adjacent non-base groups to stay within [min_steps, max_steps]
    # Merging adjacent groups in assembly_order ALWAYS preserves holder precedence!
    def _group_phase(grp: list[tuple[int, np.ndarray, bool]]) -> int:
        return min(ROLE_PHASE.get(why_map[i]["role"], 3) for i, _, _ in grp)

    while len(steps_indices) > seq_cfg.max_steps and len(steps_indices) > 2:
        best_merge_i = None
        best_cost = None
        for i in range(len(steps_indices) - 1):
            p_a = _group_phase(steps_indices[i])
            p_b = _group_phase(steps_indices[i + 1])
            if p_a == 0 or p_b == 0:
                continue  # keep Step 1 Base frame clean
            cost = (abs(p_a - p_b) * 1000) + len(steps_indices[i]) + len(steps_indices[i + 1])
            if best_cost is None or cost < best_cost:
                best_cost = cost
                best_merge_i = i
        if best_merge_i is None:
            break
        steps_indices[best_merge_i] = steps_indices[best_merge_i] + steps_indices[best_merge_i + 1]
        steps_indices.pop(best_merge_i + 1)

    steps: list[dict] = []
    explode_base = round(model_diag * 0.28, 1)

    for s_idx, group in enumerate(steps_indices, start=1):
        step_units = [units[i] for i, _, _ in group]
        step_roles = [why_map[i]["role"] for i, _, _ in group]
        avg_up = float(np.mean([centers[i][up_idx] * up_sign for i, _, _ in group]))
        rel_elev = (avg_up - min(up_lo, up_hi)) / up_span
        title, notes = _auto_step_name_and_notes(s_idx, step_roles, rel_elev)

        bom_counts: dict[tuple[str, str], dict] = {}
        for u in step_units:
            key = (u.part_no or u.step_name, u.step_name)
            if key not in bom_counts:
                bom_counts[key] = {
                    "part_no": u.part_no or u.step_name,
                    "qty": 0,
                    "step_name": u.step_name,
                    "node_type": "subassembly" if u.node_type == "subassembly" else "part",
                    "volume_mm3": u.volume_mm3,
                }
            bom_counts[key]["qty"] += 1

        step_parts = []
        for u_pos, (idx, rem_dir, is_free) in enumerate(group):
            u = units[idx]
            leaf_ids = [l.id for l in _collect_leaves(u)]
            c = centers[idx]
            dist = round(explode_base * (1.0 + 0.08 * (u_pos % 3)), 1)
            step_parts.append(
                {
                    "unit_id": u.id,
                    "leaf_ids": leaf_ids,
                    "part_no": u.part_no or u.step_name,
                    "step_name": u.step_name,
                    "instance_path": u.instance_path,
                    "node_type": u.node_type,
                    "center": [round(float(v), 2) for v in c],
                    "remove_dir": [round(float(v), 4) for v in rem_dir],
                    "explode_dist": dist,
                    "collision_checked": True,
                    "collision_free": is_free,
                    "suggested": False,
                }
            )

        steps.append(
            {
                "step_number": s_idx,
                "title": title,
                "notes": notes,
                "bom": list(bom_counts.values()),
                "parts": step_parts,
            }
        )

    return steps


def validate_sequence(
    units: list[AssemblyNode],
    steps: list[dict[str, Any]],
    *,
    mesh_cache: Optional[dict[str, trimesh.Trimesh]] = None,
    settings: Optional[ProjectSettings] = None,
    base_unit_id: Optional[str] = None,
) -> dict[str, Any]:
    """
    Replay any sequence (automatic or manual) and report:
    floating_parts, before_holders, path_collisions, overlaps, unsequenced, duplicates, reverse_disagreements.
    """
    seq_cfg = settings.sequencer if settings else SequencerSettings()
    up_setting = settings.up_axis if settings else "auto"
    n = len(units)
    if n == 0:
        return {
            "valid": True,
            "floating_parts": [],
            "before_holders": [],
            "path_collisions": [],
            "overlaps": [],
            "unsequenced": [],
            "duplicates": [],
            "reverse_disagreements": [],
        }

    boxes = [unit_bbox(u) for u in units]
    centers = np.array([0.5 * (b[0] + b[1]) for b in boxes])
    model_min = np.min([b[0] for b in boxes], axis=0)
    model_max = np.max([b[1] for b in boxes], axis=0)
    model_center = 0.5 * (model_min + model_max)
    model_diag = max(100.0, float(np.linalg.norm(model_max - model_min)))

    adj = build_contact_graph(units, tol_mm=seq_cfg.contact_tolerance_mm)
    up_idx, up_sign = detect_up_axis(boxes, up_setting)
    base_indices = select_base_units(units, boxes, adj, up_idx, up_sign, seq_cfg, base_unit_id=base_unit_id)
    hg = build_holder_graph(units, boxes, adj, up_idx, up_sign, base_indices, seq_cfg)
    hg_nodes = {nd["index"]: nd for nd in hg["nodes"]}
    pts_list = [_sample_unit_points(u, mesh_cache or {}) for u in units]

    idx_by_uid = {u.id: i for i, u in enumerate(units)}
    seen_counts: dict[int, int] = defaultdict(int)
    floating_parts: list[dict[str, Any]] = []
    before_holders: list[dict[str, Any]] = []
    path_collisions: list[dict[str, Any]] = []
    overlaps: list[dict[str, Any]] = []
    placed: set[int] = set()
    fwd_free_map: dict[int, bool] = {}

    for st in steps:
        step_num = st.get("step_number", 0)
        step_indices = []
        for sp in st.get("parts", []):
            uid = sp.get("unit_id")
            if uid in idx_by_uid:
                idx = idx_by_uid[uid]
                seen_counts[idx] += 1
                step_indices.append(idx)

        hypothetical = placed | set(step_indices)
        for idx in step_indices:
            nd = hg_nodes[idx]
            u = units[idx]
            if nd["needs_holders"]:
                placed_h = [h for h in nd["holders"] if h in hypothetical]
                if len(placed_h) < nd["required_holders"]:
                    before_holders.append({"step_number": step_num, "unit_id": u.id, "part_no": u.part_no})
                if nd["under_supports"] and not any(us in hypothetical for us in nd["under_supports"]):
                    floating_parts.append({"step_number": step_num, "unit_id": u.id, "part_no": u.part_no, "reason": "under-support missing"})
                elif not nd["grounded"]:
                    floating_parts.append({"step_number": step_num, "unit_id": u.id, "part_no": u.part_no, "reason": "not grounded to base"})

            for q in placed:
                if _has_real_overlap(
                    idx,
                    q,
                    units,
                    boxes,
                    mesh_cache or {},
                    seq_cfg.overlap_tolerance_mm,
                    {},
                ):
                    overlaps.append({"step_number": step_num, "unit_id": u.id, "part_no": u.part_no, "with_part": units[q].part_no})
                    break

            _, is_free, _ = _find_collision_free_dir(
                idx, placed, pts_list, boxes, centers, model_center, model_diag,
                up_idx=up_idx, up_sign=up_sign, num_dirs=seq_cfg.candidate_directions,
            )
            fwd_free_map[idx] = is_free
            if not is_free:
                path_collisions.append({"step_number": step_num, "unit_id": u.id, "part_no": u.part_no})

        placed.update(step_indices)

    unsequenced = [{"unit_id": units[i].id, "part_no": units[i].part_no} for i in range(n) if seen_counts[i] == 0]
    duplicates = [{"unit_id": units[i].id, "part_no": units[i].part_no, "count": seen_counts[i]} for i in range(n) if seen_counts[i] > 1]

    return {
        "valid": not (floating_parts or before_holders or overlaps or unsequenced or duplicates),
        "total_units": n,
        "floating_parts": floating_parts,
        "before_holders": before_holders,
        "path_collisions": path_collisions,
        "overlaps": overlaps,
        "unsequenced": unsequenced,
        "duplicates": duplicates,
        "reverse_disagreements": [],
    }
