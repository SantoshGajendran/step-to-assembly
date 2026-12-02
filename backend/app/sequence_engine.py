"""Contact graph, 12-direction swept-volume collision solver, and assembly sequence generator."""

from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Optional

import numpy as np
import trimesh

from .models import AssemblyNode, BomLine

# 12 candidate removal directions: 6 cardinal + 6 diagonal
_RAW_DIRS = [
    [1, 0, 0], [-1, 0, 0],
    [0, 1, 0], [0, -1, 0],
    [0, 0, 1], [0, 0, -1],
    [1, 1, 0], [-1, 1, 0],
    [0, 1, 1], [0, 1, -1],
    [1, 0, 1], [-1, 0, 1],
]
CANDIDATE_DIRS = [np.array(d, dtype=np.float64) / np.linalg.norm(d) for d in _RAW_DIRS]


def _collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    for c in node.children:
        out.extend(_collect_leaves(c))
    return out


def _unit_bbox(node: AssemblyNode) -> tuple[np.ndarray, np.ndarray]:
    if node.bbox is not None:
        return np.array(node.bbox.min, dtype=np.float64), np.array(node.bbox.max, dtype=np.float64)
    m = np.array(node.transform, dtype=np.float64).reshape(4, 4)
    p = m[:3, 3]
    return p - 1.0, p + 1.0


def _sample_unit_points(
    unit: AssemblyNode,
    mesh_cache: dict[str, trimesh.Trimesh],
    max_pts: int = 48,
) -> np.ndarray:
    """Sample world-space surface points for a top-level unit (part or sub-assembly)."""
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
        bmin, bmax = _unit_bbox(unit)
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
    """Check if any point in `pts` swept along `direction` (t in [margin, max_dist]) enters shrunk AABB."""
    # Shrink target AABB slightly so flush/mating faces don't false-positive as blocking
    lo = bmin + margin
    hi = bmax - margin
    if np.any(lo >= hi):
        lo = 0.5 * (bmin + bmax) - 0.5
        hi = 0.5 * (bmin + bmax) + 0.5

    # Slab method vectorized over pts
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
    boxes = [_unit_bbox(u) for u in units]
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
) -> tuple[np.ndarray, bool, int]:
    """
    Test 12 directions for removing unit `idx` against `active_indices`.
    Returns (removal_dir, is_collision_free, min_blockers).
    """
    pts = pts_list[idx]
    outward = centers[idx] - model_center
    out_norm = float(np.linalg.norm(outward))
    if out_norm > 1e-3:
        outward = outward / out_norm

    best_dir = CANDIDATE_DIRS[0]
    best_blockers = 10**9
    best_score = -1e9
    found_free = False

    for d_idx, d in enumerate(CANDIDATE_DIRS):
        blockers = 0
        for j in active_indices:
            if j == idx:
                continue
            bmin, bmax = boxes[j]
            if _swept_ray_hits_aabb(pts, d, bmin, bmax, model_diag * 0.85, margin=3.0):
                blockers += 1
                if found_free:
                    break  # already have a 0-blocker direction

        # Prefer 0 blockers, then cardinal (d_idx < 6), then outward alignment, then +Y
        cardinal_bonus = 0.25 if d_idx < 6 else 0.0
        out_align = float(np.dot(d, outward)) if out_norm > 1e-3 else 0.0
        up_bonus = 0.1 * float(d[1])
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


def _part_family_priority(unit: AssemblyNode) -> tuple[int, str]:
    """Return (phase_priority, family_tag) from part name/type."""
    pn = (unit.part_no or unit.step_name).upper()
    sn = unit.step_name.upper()
    if pn.startswith("FR") or "FRAME" in sn:
        return 0, "frame"
    if pn.startswith(("PN1376", "BF2007", "APN1225")) or "BASE" in sn:
        return 1, "base"
    if unit.node_type == "subassembly" and ("APL1278" in pn or "APL1279" in pn or "DOOR" in sn):
        return 8, "door"
    if pn.startswith(("V02-", "RL2545", "RL40692")) or "HINGE" in sn or "LATCH" in sn:
        return 7, "hardware"
    if pn.startswith(("RL", "ARL")):
        return 3, "rail"
    if pn.startswith(("BF", "BX", "CP", "ACP", "V01")):
        return 4, "internal"
    if pn.startswith(("PN", "PL", "CV")):
        return 5, "panel"
    return 5, "general"


def _auto_step_name_and_notes(
    step_num: int,
    units: list[AssemblyNode],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    model_min_y: float,
    model_max_y: float,
) -> tuple[str, str]:
    families = [_part_family_priority(u)[1] for u in units]
    avg_y = float(np.mean([0.5 * (b[0][1] + b[1][1]) for b in boxes]))
    rel_y = (avg_y - model_min_y) / max(1.0, model_max_y - model_min_y)

    if step_num == 1 or "frame" in families:
        title = f"Step {step_num} - Base frame"
        pns = ", ".join(sorted({u.part_no for u in units})[:3])
        notes = f"PRELIMINARY: Set base frame ({pns}) on level surface and install lower base rails/panels."
    elif "door" in families:
        title = f"Step {step_num} - Doors"
        notes = "PRELIMINARY: Hang door sub-assemblies onto hinges and verify latch alignment."
    elif "hardware" in families:
        title = f"Step {step_num} - Hinges and latches"
        notes = "PRELIMINARY: Install hinges, latch brackets and door hardware; leave fasteners snug until doors align."
    elif rel_y > 0.72:
        title = f"Step {step_num} - Top frame and roof panels"
        notes = "PRELIMINARY: Install upper perimeter rails and top panels. Square cabinet before tightening."
    elif "panel" in families and rel_y > 0.3:
        title = f"Step {step_num} - Side and rear panels"
        notes = "PRELIMINARY: Mount side and rear enclosure panels working bottom-to-top."
    elif "rail" in families:
        title = f"Step {step_num} - Uprights and cross rails"
        notes = "PRELIMINARY: Position vertical posts and cross rails; check plumb and square."
    elif "internal" in families:
        title = f"Step {step_num} - Internal baffles and brackets"
        notes = "PRELIMINARY: Install internal baffles, brackets and mounting plates."
    else:
        title = f"Step {step_num} - Enclosure sub-components"
        notes = "PRELIMINARY: Install components along indicated arrow directions."
    return title, notes


def generate_assembly_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    max_parts_per_step: int = 8,
    contact_tol_mm: float = 2.0,
) -> list[dict]:
    """
    Compute collision-checked disassembly order -> reversed assembly sequence -> grouped steps.
    """
    units = tree.children
    n = len(units)
    if n == 0:
        return []

    # Load cached GLB meshes for surface point sampling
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

    boxes = [_unit_bbox(u) for u in units]
    centers = np.array([0.5 * (b[0] + b[1]) for b in boxes])
    model_min = np.min([b[0] for b in boxes], axis=0)
    model_max = np.max([b[1] for b in boxes], axis=0)
    model_center = 0.5 * (model_min + model_max)
    model_diag = max(100.0, float(np.linalg.norm(model_max - model_min)))

    # Cache contact graph
    cg_path = cache_dir / file_hash / "contact_graph.json"
    if cg_path.exists():
        raw_cg = json.loads(cg_path.read_text(encoding="utf-8"))
        adj = {int(k): v for k, v in raw_cg.items()}
    else:
        adj = build_contact_graph(units, tol_mm=contact_tol_mm)
        cg_path.write_text(json.dumps({str(k): v for k, v in adj.items()}), encoding="utf-8")

    pts_list = [_sample_unit_points(u, mesh_cache) for u in units]

    # Disassembly loop: peel off highest-priority-late parts that are collision-free
    active = set(range(n))
    disassembly_order: list[tuple[int, np.ndarray, bool]] = []

    while active:
        # Sort candidates so late-assembly items (doors, hardware, top/outer panels) are removed first
        candidates = sorted(
            active,
            key=lambda i: (
                -_part_family_priority(units[i])[0],
                -centers[i][1],  # top-down removal
                -float(np.linalg.norm(centers[i] - model_center)),
                i,
            ),
        )
        chosen = None
        for idx in candidates:
            rem_dir, is_free, _ = _find_collision_free_dir(
                idx, active, pts_list, boxes, centers, model_center, model_diag
            )
            if is_free:
                chosen = (idx, rem_dir, True)
                break
        if chosen is None:
            # Fallback: pick candidate with fewest blockers
            best_idx = candidates[0]
            rem_dir, is_free, _ = _find_collision_free_dir(
                best_idx, active, pts_list, boxes, centers, model_center, model_diag
            )
            chosen = (best_idx, rem_dir, is_free)

        active.remove(chosen[0])
        disassembly_order.append(chosen)

    # Assembly sequence = reverse of disassembly
    assembly_order = list(reversed(disassembly_order))

    # Group into steps (target 3..max_parts_per_step, keeping identical Part No. together when possible)
    # Sort within local window by (family_priority, height bucket) while respecting dependency
    steps_indices: list[list[tuple[int, np.ndarray, bool]]] = []
    cur_group: list[tuple[int, np.ndarray, bool]] = []
    cur_family: Optional[int] = None

    for item in assembly_order:
        idx = item[0]
        fam = _part_family_priority(units[idx])[0]
        should_split = (
            len(cur_group) >= max_parts_per_step
            or (cur_family is not None and fam != cur_family and len(cur_group) >= 3)
        )
        if should_split and cur_group:
            steps_indices.append(cur_group)
            cur_group = []
        cur_group.append(item)
        cur_family = fam
    if cur_group:
        steps_indices.append(cur_group)

    # Build StepSpec dicts with adaptive explode distance
    steps: list[dict] = []
    explode_base = round(model_diag * 0.28, 1)

    for s_idx, group in enumerate(steps_indices, start=1):
        step_units = [units[i] for i, _, _ in group]
        step_boxes = [boxes[i] for i, _, _ in group]
        title, notes = _auto_step_name_and_notes(
            s_idx, step_units, step_boxes, float(model_min[1]), float(model_max[1])
        )

        # BOM for this step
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
            # Slight adaptive stagger if multiple parts share the same direction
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
