"""Sequencing submodule: core."""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import os
import re
import sys
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import trimesh

from ..cad.geometry_utils import (
    UP_AXIS_VECTORS as _UP_AXIS_VECTORS,
    bbox_corners as _bbox_corners,
    collect_leaves as _collect_leaves,
    orthonormal_basis as _cad_orthonormal_basis,
    resolve_up_vector as _up_vector,
)
from ..core.io_utils import atomic_write_text
from ..models import (
    AssemblyNode,
    AssemblyStep,
    UpAxisChoice,
)
from ..step_parser import PARSER_VERSION
from ..u3d_writer import decimate_mesh_to

_LOGGER = logging.getLogger(__name__)


def _facade_override(name: str, default):
    for mod_name in ("app.sequence_engine", "backend.app.sequence_engine"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return default


_RAW_DIRS = (
    [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]]
    + [[sx, sy, 0] for sx in (1, -1) for sy in (1, -1)]
    + [[0, sy, sz] for sy in (1, -1) for sz in (1, -1)]
    + [[sx, 0, sz] for sx in (1, -1) for sz in (1, -1)]
    + [[sx, sy, sz] for sx in (1, -1) for sy in (1, -1) for sz in (1, -1)]
)


CANDIDATE_DIRS = [np.array(d, dtype=np.float64) / np.linalg.norm(d) for d in _RAW_DIRS]


SEQUENCER_VERSION = 5


MAX_REPAIR_ITERS = 8


MAX_ADDED_AMBER_FINDINGS = 0


def _repair_quality_is_acceptable(
    old_red: int,
    old_amber: int,
    old_unresolved: int,
    new_red: int,
    new_amber: int,
    new_unresolved: int,
    max_added_amber: int = MAX_ADDED_AMBER_FINDINGS,
) -> bool:
    amber_delta = new_amber - old_amber
    return (
        new_red <= old_red
        and new_unresolved <= old_unresolved
        and amber_delta <= max_added_amber
    )


def _sequence_signature(steps: list[AssemblyStep]) -> str:
    rows: list[tuple] = []
    boundaries: list[int] = []
    for st in steps:
        boundaries.append(len(st.parts))
        for sp in st.parts:
            remove_dir = tuple(round(float(x), 3) for x in (sp.remove_dir or []))
            rows.append((sp.unit_id, remove_dir, bool(sp.manual_insertion)))
    payload = json.dumps([rows, boundaries], separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


TIER_BASE = 0


TIER_UPRIGHT = 1


TIER_DECK = 2


TIER_INNER = 3


TIER_PANEL = 4


TIER_DOOR = 5


_TIER_TITLES = {
    TIER_BASE: ("Base frame and foundation", "Position base foundation on level datum and secure lower structure."),
    TIER_UPRIGHT: ("Side frames and vertical supports", "Mount vertical frames and uprights onto the base; verify plumb and square."),
    TIER_DECK: ("Decks, plates, and shelves", "Install horizontal decks, shelves, and spanning plates onto their supports."),
    TIER_INNER: ("Internal components", "Install interior components and sub-elements inside the structural envelope."),
    TIER_PANEL: ("Outer panels and covers", "Mount exterior panels and covers working bottom-to-top around the enclosure."),
    TIER_DOOR: ("Exterior doors and final closures", "Mount outer doors, hatches, and final exterior closures; verify alignment."),
}


_TIER_ROLE_LABELS = {
    TIER_BASE: "Base Frame",
    TIER_UPRIGHT: "Side Frame / Upright",
    TIER_DECK: "Deck / Shelf / Plate",
    TIER_INNER: "Internal Component",
    TIER_PANEL: "Outer Panel / Cover",
    TIER_DOOR: "Outer Door / Closure",
}


_UP_AXIS_VECTORS: dict[str, np.ndarray] = {
    "+X": np.array([1.0, 0.0, 0.0], dtype=np.float64),
    "-X": np.array([-1.0, 0.0, 0.0], dtype=np.float64),
    "+Y": np.array([0.0, 1.0, 0.0], dtype=np.float64),
    "-Y": np.array([0.0, -1.0, 0.0], dtype=np.float64),
    "+Z": np.array([0.0, 0.0, 1.0], dtype=np.float64),
    "-Z": np.array([0.0, 0.0, -1.0], dtype=np.float64),
}


_PHASE_BY_TIER: dict[int, int] = {
    TIER_BASE: 0,
    TIER_UPRIGHT: 1,
    TIER_DECK: 1,
    TIER_INNER: 2,
    TIER_PANEL: 3,
    TIER_DOOR: 3,
}


_STRATEGY_LABELS: dict[str, str] = {
    "beam": "Beam Search",
    "outside_in": "Reverse Disassembly",
    "bottom_up": "Bottom-Up",
    "inside_out": "Inside-Out",
    "subassembly_first": "Sub-assembly First",
    "axial_stack": "Axial Stack",
    "exposure_peel": "Exposure Peel",
    "line_sweep": "Line Sweep",
    "mounting_tree_dfs": "Mounting Tree (DFS)",
    "mounting_tree_bfs": "Mounting Tree (BFS)",
}


ENABLED_STRATEGIES: dict[str, bool] = {
    "beam": True,
    "outside_in": True,
    "bottom_up": True,
    "inside_out": True,
    "subassembly_first": True,
    "axial_stack": True,
    "exposure_peel": True,
    "line_sweep": True,
    "mounting_tree_dfs": True,
    "mounting_tree_bfs": True,
}


_FASTENER_TOKEN_RE = re.compile(r"(?<![a-z0-9])(bolt|screw|nut|washer|rivet|pin|fastener|stud)(?![a-z0-9])")


_BLOCKING_GRAPH_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()


_SOLVER_CACHE_LOCK = threading.Lock()


_SOLVER_CTX_CACHE: OrderedDict[tuple, tuple[list[AssemblyNode], tuple]] = OrderedDict()


_SOLVER_CACHE_MAX = 64


_GEOMETRY_DIGEST_LOCK = threading.Lock()


_GEOMETRY_DIGEST_CACHE: OrderedDict[tuple, str] = OrderedDict()


_GEOMETRY_DIGEST_CACHE_MAX = 256


_EXPOSURE_CACHE: "OrderedDict[tuple, tuple[list[float], list[float]]]" = OrderedDict()


_EXPOSURE_CACHE_LOCK = threading.Lock()


_EXPOSURE_CACHE_MAX = 8


def _orthonormal_basis(up_vec: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return right-handed (h1, h2, up_vec) basis without hardcoding global X/Y/Z."""
    u = up_vec / max(1e-12, float(np.linalg.norm(up_vec)))
    h1, h2 = _cad_orthonormal_basis(u)
    return h1, h2, u


def _unit_bbox(node: AssemblyNode) -> tuple[np.ndarray, np.ndarray]:
    if node.bbox is not None:
        return np.array(node.bbox.min, dtype=np.float64), np.array(node.bbox.max, dtype=np.float64)
    if len(node.transform) == 16:
        m = np.array(node.transform, dtype=np.float64).reshape(4, 4)
        p = m[:3, 3]
    else:
        p = np.zeros(3, dtype=np.float64)
    return p - 1.0, p + 1.0


def _sample_unit_points(
    unit: AssemblyNode,
    mesh_cache: dict[str, trimesh.Trimesh],
    max_pts: int = 96,
) -> np.ndarray:
    """Deterministically sample world-space surface vertices and face centroids."""
    leaves = _collect_leaves(unit)
    pts_all: list[np.ndarray] = []
    per_leaf = max(12, max_pts // max(1, len(leaves)))
    for leaf in leaves:
        m = np.array(leaf.transform, dtype=np.float64).reshape(4, 4)
        mesh = mesh_cache.get(leaf.mesh_id or "")
        if mesh is not None and len(mesh.vertices) > 0:
            verts = np.asarray(mesh.vertices, dtype=np.float64)
            v_quota = max(6, per_leaf // 2)
            v_step = max(1, len(verts) // v_quota)
            sample_v = verts[::v_step][:v_quota]
            pts_local = sample_v
            if len(mesh.faces) > 0:
                c_quota = max(4, per_leaf - len(sample_v))
                f_step = max(1, len(mesh.faces) // c_quota)
                tri_verts = verts[mesh.faces[::f_step][:c_quota]]
                centroids = tri_verts.mean(axis=1)
                pts_local = np.vstack([sample_v, centroids])
            hom = np.hstack([pts_local, np.ones((len(pts_local), 1))])
            pts_all.append((m @ hom.T).T[:, :3])
        elif leaf.bbox is not None:
            bmin, bmax = np.array(leaf.bbox.min), np.array(leaf.bbox.max)
            pts_all.append(np.array([0.5 * (bmin + bmax)]))
    if not pts_all:
        bmin, bmax = _unit_bbox(unit)
        return np.array([0.5 * (bmin + bmax)])
    stacked = np.vstack(pts_all)
    if len(stacked) > max_pts:
        step = max(1, len(stacked) // max_pts)
        stacked = stacked[::step][:max_pts]
    return stacked


def _principal_axis(unit: AssemblyNode, pts: np.ndarray) -> Optional[np.ndarray]:
    """Return unit principal/long axis for elongated parts using PCA / span ratio."""
    if len(pts) >= 4:
        centered = pts - pts.mean(axis=0)
        cov = centered.T @ centered
        eigvals, eigvecs = np.linalg.eigh(cov)
        order = np.argsort(eigvals)[::-1]
        if eigvals[order[0]] > 4.0 * max(1e-6, eigvals[order[1]]):
            ax = eigvecs[:, order[0]]
            norm = float(np.linalg.norm(ax))
            if norm > 1e-6:
                return ax / norm
    bmin, bmax = _unit_bbox(unit)
    span = np.maximum(1e-3, bmax - bmin)
    s_idx = np.argsort(span)[::-1]
    if span[s_idx[0]] >= 2.5 * span[s_idx[1]]:
        ax = np.zeros(3, dtype=np.float64)
        ax[s_idx[0]] = 1.0
        return ax
    return None


def _swept_ray_hits_aabb(
    pts: np.ndarray,
    direction: np.ndarray,
    bmin: np.ndarray,
    bmax: np.ndarray,
    max_dist: float,
    margin: float = 2.0,
    contact_eps: float = 1.5,
) -> bool:
    """
    Check if any point in `pts` swept along `direction` (t in [contact_eps, max_dist]) enters
    per-axis shrunk AABB. Handles zero-component cardinal axes and thin sheet metal cleanly.
    """
    thickness = np.maximum(0.0, bmax - bmin)
    eff_margin = np.minimum(margin, 0.1 * thickness)
    lo = bmin + eff_margin
    hi = bmax - eff_margin

    n_pts = len(pts)
    tmin = np.full(n_pts, -np.inf, dtype=np.float64)
    tmax = np.full(n_pts, np.inf, dtype=np.float64)
    valid = np.ones(n_pts, dtype=bool)

    for k in range(3):
        dk = float(direction[k])
        if abs(dk) <= 1e-8:
            valid &= (pts[:, k] >= lo[k]) & (pts[:, k] <= hi[k])
            if not np.any(valid):
                return False
        else:
            inv_dk = 1.0 / dk
            t1 = (lo[k] - pts[:, k]) * inv_dk
            t2 = (hi[k] - pts[:, k]) * inv_dk
            tmin = np.maximum(tmin, np.minimum(t1, t2))
            tmax = np.minimum(tmax, np.maximum(t1, t2))

    hit = valid & (tmax >= np.maximum(tmin, contact_eps)) & (tmin <= max_dist)
    return bool(np.any(hit))


def _fast_ray_bundle_hits_mesh(
    tris: np.ndarray,
    t_min: np.ndarray,
    t_max: np.ndarray,
    origins: np.ndarray,
    direction: np.ndarray,
    contact_eps: float,
    max_dist: float,
) -> bool:
    """
    Exact vectorized ray-bundle vs triangle-mesh intersection.
    Pre-culls cached local triangle AABBs against the 3D swept ray-bundle AABB,
    then transforms surviving triangles into orthonormal (u, v, d) ray space.
    """
    if len(tris) == 0 or len(origins) == 0:
        return False

    p_start = origins + contact_eps * direction
    p_end = origins + max_dist * direction
    b_lo = np.minimum(p_start.min(axis=0), p_end.min(axis=0)) - 1e-4
    b_hi = np.maximum(p_start.max(axis=0), p_end.max(axis=0)) + 1e-4

    box_mask = (
        (t_max[:, 0] >= b_lo[0])
        & (t_min[:, 0] <= b_hi[0])
        & (t_max[:, 1] >= b_lo[1])
        & (t_min[:, 1] <= b_hi[1])
        & (t_max[:, 2] >= b_lo[2])
        & (t_min[:, 2] <= b_hi[2])
    )
    if not np.any(box_mask):
        return False

    sub_tris = tris[box_mask]
    ref = np.array([1.0, 0.0, 0.0]) if abs(float(direction[0])) < 0.9 else np.array([0.0, 1.0, 0.0])
    u_ax = np.cross(ref, direction)
    u_ax = u_ax / max(1e-12, float(np.linalg.norm(u_ax)))
    v_ax = np.cross(direction, u_ax)
    basis = np.column_stack((u_ax, v_ax, direction))

    ro = origins @ basis
    ru, rv, rd = ro[:, 0], ro[:, 1], ro[:, 2]

    tp = sub_tris @ basis
    pu, pv, pd = tp[:, :, 0], tp[:, :, 1], tp[:, :, 2]

    cand = (
        (pu.max(axis=1) >= ru.min() - 1e-6)
        & (pu.min(axis=1) <= ru.max() + 1e-6)
        & (pv.max(axis=1) >= rv.min() - 1e-6)
        & (pv.min(axis=1) <= rv.max() + 1e-6)
        & (pd.max(axis=1) >= rd.min() + contact_eps - 1e-6)
        & (pd.min(axis=1) <= rd.max() + max_dist + 1e-6)
    )
    if not np.any(cand):
        return False

    pu, pv, pd = pu[cand], pv[cand], pd[cand]
    u0, u1, u2 = pu[:, 0], pu[:, 1], pu[:, 2]
    v0, v1, v2 = pv[:, 0], pv[:, 1], pv[:, 2]

    area = (u1 - u0) * (v2 - v0) - (v1 - v0) * (u2 - u0)
    non_deg = np.abs(area) > 1e-9
    if not np.any(non_deg):
        return False
    pd = pd[non_deg]
    u0, u1, u2 = u0[non_deg], u1[non_deg], u2[non_deg]
    v0, v1, v2 = v0[non_deg], v1[non_deg], v2[non_deg]
    area = area[non_deg]

    t_u_lo = np.minimum(np.minimum(u0, u1), u2) - 1e-5
    t_u_hi = np.maximum(np.maximum(u0, u1), u2) + 1e-5
    t_v_lo = np.minimum(np.minimum(v0, v1), v2) - 1e-5
    t_v_hi = np.maximum(np.maximum(v0, v1), v2) + 1e-5
    t_d_lo = pd.min(axis=1) - 1e-5
    t_d_hi = pd.max(axis=1) + 1e-5

    uv_hit = (
        (t_u_lo[:, None] <= ru[None, :])
        & (t_u_hi[:, None] >= ru[None, :])
        & (t_v_lo[:, None] <= rv[None, :])
        & (t_v_hi[:, None] >= rv[None, :])
        & (t_d_hi[:, None] >= rd[None, :] + contact_eps)
        & (t_d_lo[:, None] <= rd[None, :] + max_dist)
    )
    ki, ri = np.where(uv_hit)
    if len(ki) == 0:
        return False

    ou = ru[ri]
    ov = rv[ri]
    od = rd[ri]
    u0k, u1k, u2k = u0[ki], u1[ki], u2[ki]
    v0k, v1k, v2k = v0[ki], v1[ki], v2[ki]
    ak = area[ki]
    sign = np.sign(ak)
    tol = -1e-6 * np.abs(ak)

    w0 = (u2k - u1k) * (ov - v1k) - (v2k - v1k) * (ou - u1k)
    w1 = (u0k - u2k) * (ov - v2k) - (v0k - v2k) * (ou - u2k)
    w2 = (u1k - u0k) * (ov - v0k) - (v1k - v0k) * (ou - u0k)

    inside = (w0 * sign >= tol) & (w1 * sign >= tol) & (w2 * sign >= tol)
    if not np.any(inside):
        return False

    iki = ki[inside]
    d_hit = (
        w0[inside] * pd[iki, 0] + w1[inside] * pd[iki, 1] + w2[inside] * pd[iki, 2]
    ) / ak[inside]
    t = d_hit - od[inside]
    return bool(np.any((t >= contact_eps) & (t <= max_dist)))


def _narrow_phase_hits_leaf(
    pts: np.ndarray,
    direction: np.ndarray,
    leaf_inv_mat: np.ndarray,
    mesh: trimesh.Trimesh,
    intersector,
    contact_eps: float,
    max_dist: float,
) -> bool:
    """Test swept rays against a leaf obstacle's triangle mesh in local prototype coordinates."""
    hom = np.hstack([pts, np.ones((len(pts), 1))])
    local_origins = (leaf_inv_mat @ hom.T).T[:, :3]
    local_dir = leaf_inv_mat[:3, :3] @ direction
    dir_norm = float(np.linalg.norm(local_dir))
    if dir_norm <= 1e-8:
        return False
    local_dir = local_dir / dir_norm
    local_max = max_dist * dir_norm
    local_eps = contact_eps * dir_norm

    if isinstance(intersector, tuple) and len(intersector) == 3:
        tris, t_min, t_max = intersector
    else:
        tris = np.asarray(mesh.vertices[mesh.faces], dtype=np.float64)
        t_min = tris.min(axis=1) if len(tris) else np.zeros((0, 3))
        t_max = tris.max(axis=1) if len(tris) else np.zeros((0, 3))
    return _fast_ray_bundle_hits_mesh(tris, t_min, t_max, local_origins, local_dir, local_eps, local_max)


def _build_intersector(mesh: trimesh.Trimesh):
    tris = np.asarray(mesh.vertices[mesh.faces], dtype=np.float64)
    if len(tris) == 0:
        return (tris, np.zeros((0, 3)), np.zeros((0, 3)))
    return (tris, tris.min(axis=1), tris.max(axis=1))


def _boxes_overlap(bmin_a: np.ndarray, bmax_a: np.ndarray, bmin_b: np.ndarray, bmax_b: np.ndarray, tol: float) -> bool:
    return bool(np.all(bmin_a - tol <= bmax_b) and np.all(bmax_a + tol >= bmin_b))


def build_contact_graph(
    units: list[AssemblyNode],
    tol_mm: float = 2.0,
) -> dict[int, list[int]]:
    """Build leaf-verified AABB contact/adjacency graph across assembly units."""
    n = len(units)
    adj: dict[int, list[int]] = {i: [] for i in range(n)}
    if n < 2:
        return adj
    boxes = [_unit_bbox(u) for u in units]
    leaf_boxes = [[_unit_bbox(lf) for lf in _collect_leaves(u)] for u in units]
    mins = np.array([b[0] for b in boxes]) - tol_mm
    maxs = np.array([b[1] for b in boxes]) + tol_mm
    for i in range(n):
        overlap = np.all(mins <= maxs[i], axis=1) & np.all(maxs >= mins[i], axis=1)
        overlap[i] = False
        cands = []
        for j in np.where(overlap)[0]:
            j_idx = int(j)
            if len(leaf_boxes[i]) == 1 and len(leaf_boxes[j_idx]) == 1:
                cands.append(j_idx)
            else:
                if any(
                    _boxes_overlap(ba0, ba1, bb0, bb1, tol_mm)
                    for ba0, ba1 in leaf_boxes[i]
                    for bb0, bb1 in leaf_boxes[j_idx]
                ):
                    cands.append(j_idx)
        adj[i] = cands
    return adj


def _triangles_touch_box(
    intersector,
    inv_mat: np.ndarray,
    other_bmin: np.ndarray,
    other_bmax: np.ndarray,
    tol_mm: float,
) -> bool:
    """Return True if any triangle in `intersector` touches `other_box ± tol_mm` in local space."""
    if not isinstance(intersector, tuple) or len(intersector) != 3:
        return True
    _, t_min, t_max = intersector
    if len(t_min) == 0:
        return True
    corners = _bbox_corners(other_bmin - tol_mm, other_bmax + tol_mm)
    hom = np.hstack([corners, np.ones((8, 1))])
    local_corners = (inv_mat @ hom.T).T[:, :3]
    l_lo = local_corners.min(axis=0)
    l_hi = local_corners.max(axis=0)
    hit = np.all(t_max >= l_lo, axis=1) & np.all(t_min <= l_hi, axis=1)
    return bool(np.any(hit))


def _refine_contact_graph_with_meshes(
    adj: dict[int, list[int]],
    unit_leaf_records: list[list[tuple[np.ndarray, np.ndarray, np.ndarray, Optional[str]]]],
    intersector_cache: dict[str, object],
    tol_mm: float,
) -> dict[int, list[int]]:
    """Verify candidate AABB contacts against triangle geometry so hollow frames don't trap cavities."""
    n = len(unit_leaf_records)
    refined_sets: dict[int, set[int]] = {i: set() for i in range(n)}
    for i in range(n):
        for j in adj.get(i, []):
            if j <= i:
                continue
            touched = False
            for ba0, ba1, inv_a, mid_a in unit_leaf_records[i]:
                inter_a = intersector_cache.get(mid_a or "")
                for bb0, bb1, inv_b, mid_b in unit_leaf_records[j]:
                    if not _boxes_overlap(ba0, ba1, bb0, bb1, tol_mm):
                        continue
                    inter_b = intersector_cache.get(mid_b or "")
                    ok_a = True if inter_a is None else _triangles_touch_box(inter_a, inv_a, bb0, bb1, tol_mm)
                    ok_b = True if inter_b is None else _triangles_touch_box(inter_b, inv_b, ba0, ba1, tol_mm)
                    if ok_a and ok_b:
                        touched = True
                        break
                if touched:
                    break
            if touched:
                refined_sets[i].add(j)
                refined_sets[j].add(i)
    return {i: sorted(refined_sets[i]) for i in range(n)}


@dataclass
class _UnitGeom:
    u_min: float
    u_max: float
    u_mid: float
    u_span: float
    h1_min: float
    h1_max: float
    h2_min: float
    h2_max: float
    h1_span: float
    h2_span: float
    horiz_span: float
    footprint: float
    dims_sorted: tuple[float, float, float]
    volume: float
    fill_ratio: float
    rel_bottom: float
    rel_top: float
    rel_footprint: float
    is_grounded: bool
    is_exterior_flush: bool
    is_interior_recessed: bool
    horiz_dist_center: float
    is_subassembly: bool
    leaf_count: int
    center: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass
class _AssemblyGeomSummary:
    h1: np.ndarray
    h2: np.ndarray
    up_vec: np.ndarray
    model_u_min: float
    model_u_max: float
    model_height: float
    model_h1_min: float
    model_h1_max: float
    model_h2_min: float
    model_h2_max: float
    model_footprint: float
    model_center: np.ndarray
    model_diag: float
    skin_tol: float
    median_vol: float
    median_d_min: float
    units: list[_UnitGeom]
    geom_digest: str = ""


def _extract_geometry(
    units: list[AssemblyNode],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    up_vec: np.ndarray,
    contact_tol_mm: float,
) -> _AssemblyGeomSummary:
    """Compute coordinate-frame-invariant geometric descriptors for every assembly unit."""
    h1, h2, u_ax = _orthonormal_basis(up_vec)
    n = len(units)
    proj = np.zeros((n, 6), dtype=np.float64)  # h1_min, h1_max, h2_min, h2_max, u_min, u_max
    dims_list: list[tuple[float, float, float]] = []
    fill_ratios: list[float] = []
    vols: list[float] = []

    for i, (bmin, bmax) in enumerate(boxes):
        corners = _bbox_corners(bmin, bmax)
        c_h1 = corners @ h1
        c_h2 = corners @ h2
        c_u = corners @ u_ax
        proj[i] = [c_h1.min(), c_h1.max(), c_h2.min(), c_h2.max(), c_u.min(), c_u.max()]
        span = np.maximum(1e-6, bmax - bmin)
        sd = tuple(sorted(float(x) for x in span))
        dims_list.append((sd[0], sd[1], sd[2]))
        bvol = max(1e-6, float(span[0] * span[1] * span[2]))
        vol = max(0.0, float(units[i].volume_mm3))
        vols.append(vol)
        fill_ratios.append(min(1.0, vol / bvol) if vol > 0 else 1.0)

    m_h1_min, m_h1_max = float(proj[:, 0].min()), float(proj[:, 1].max())
    m_h2_min, m_h2_max = float(proj[:, 2].min()), float(proj[:, 3].max())
    m_u_min, m_u_max = float(proj[:, 4].min()), float(proj[:, 5].max())

    m_h1_span = max(1e-3, m_h1_max - m_h1_min)
    m_h2_span = max(1e-3, m_h2_max - m_h2_min)
    m_height = max(1e-3, m_u_max - m_u_min)
    m_footprint = max(1e-3, m_h1_span * m_h2_span)

    raw_min = np.min([b[0] for b in boxes], axis=0)
    raw_max = np.max([b[1] for b in boxes], axis=0)
    model_center = 0.5 * (raw_min + raw_max)
    model_diag = max(1e-3, float(np.linalg.norm(raw_max - raw_min)))

    d_mins = [d[0] for d in dims_list]
    median_d_min = float(np.median(d_mins)) if d_mins else contact_tol_mm
    median_vol = float(np.median(vols)) if vols else 1.0
    skin_tol = max(contact_tol_mm, median_d_min + contact_tol_mm)
    m_h1_mid = 0.5 * (m_h1_min + m_h1_max)
    m_h2_mid = 0.5 * (m_h2_min + m_h2_max)

    unit_geoms: list[_UnitGeom] = []
    for i in range(n):
        h1_lo, h1_hi, h2_lo, h2_hi, u_lo, u_hi = [float(v) for v in proj[i]]
        h1_s = max(1e-6, h1_hi - h1_lo)
        h2_s = max(1e-6, h2_hi - h2_lo)
        u_s = max(1e-6, u_hi - u_lo)
        fp = h1_s * h2_s
        h_span = float(np.hypot(h1_s, h2_s))
        u_mid = 0.5 * (u_lo + u_hi)
        h1_c = 0.5 * (h1_lo + h1_hi)
        h2_c = 0.5 * (h2_lo + h2_hi)
        b_ctr = 0.5 * (boxes[i][0] + boxes[i][1])

        grounded = u_lo <= m_u_min + contact_tol_mm
        flush_h1 = (h1_lo <= m_h1_min + skin_tol) or (h1_hi >= m_h1_max - skin_tol)
        flush_h2 = (h2_lo <= m_h2_min + skin_tol) or (h2_hi >= m_h2_max - skin_tol)
        flush_top = u_hi >= m_u_max - skin_tol
        ext_flush = flush_h1 or flush_h2 or flush_top

        recessed = (
            (h1_lo > m_h1_min + skin_tol)
            and (h1_hi < m_h1_max - skin_tol)
            and (h2_lo > m_h2_min + skin_tol)
            and (h2_hi < m_h2_max - skin_tol)
        )
        h_dist = float(np.hypot(h1_c - m_h1_mid, h2_c - m_h2_mid))

        unit_geoms.append(
            _UnitGeom(
                u_min=u_lo,
                u_max=u_hi,
                u_mid=u_mid,
                u_span=u_s,
                h1_min=h1_lo,
                h1_max=h1_hi,
                h2_min=h2_lo,
                h2_max=h2_hi,
                h1_span=h1_s,
                h2_span=h2_s,
                horiz_span=h_span,
                footprint=fp,
                dims_sorted=dims_list[i],
                volume=vols[i],
                fill_ratio=fill_ratios[i],
                rel_bottom=(u_lo - m_u_min) / m_height,
                rel_top=(u_hi - m_u_min) / m_height,
                rel_footprint=fp / m_footprint,
                is_grounded=grounded,
                is_exterior_flush=ext_flush,
                is_interior_recessed=recessed,
                horiz_dist_center=h_dist,
                is_subassembly=(units[i].node_type == "subassembly"),
                leaf_count=len(_collect_leaves(units[i])),
                center=(float(b_ctr[0]), float(b_ctr[1]), float(b_ctr[2])),
            )
        )

    return _AssemblyGeomSummary(
        h1=h1,
        h2=h2,
        up_vec=u_ax,
        model_u_min=m_u_min,
        model_u_max=m_u_max,
        model_height=m_height,
        model_h1_min=m_h1_min,
        model_h1_max=m_h1_max,
        model_h2_min=m_h2_min,
        model_h2_max=m_h2_max,
        model_footprint=m_footprint,
        model_center=model_center,
        model_diag=model_diag,
        skin_tol=skin_tol,
        median_vol=median_vol,
        median_d_min=median_d_min,
        units=unit_geoms,
    )


def _compute_enclosure_sets(
    geom: _AssemblyGeomSummary,
    contact_tol_mm: float,
) -> tuple[list[set[int]], list[set[int]]]:
    """
    Fast vectorized enclosure analysis along horizontal & top directions:
    `enclosed_by[a]` contains units `b` that sit strictly outside `a` and overlap `a`'s projection.
    """
    n = len(geom.units)
    enclosed_by: list[set[int]] = [set() for _ in range(n)]
    encloses: list[set[int]] = [set() for _ in range(n)]
    if n < 2:
        return enclosed_by, encloses

    h1_lo = np.array([g.h1_min for g in geom.units])
    h1_hi = np.array([g.h1_max for g in geom.units])
    h2_lo = np.array([g.h2_min for g in geom.units])
    h2_hi = np.array([g.h2_max for g in geom.units])
    u_lo = np.array([g.u_min for g in geom.units])
    u_hi = np.array([g.u_max for g in geom.units])
    tol = contact_tol_mm

    for a in range(n):
        ov_h1 = (h1_lo <= h1_hi[a] - tol) & (h1_hi >= h1_lo[a] + tol)
        ov_h2 = (h2_lo <= h2_hi[a] - tol) & (h2_hi >= h2_lo[a] + tol)
        ov_u = (u_lo <= u_hi[a] - tol) & (u_hi >= u_lo[a] + tol)

        blk_mask = (
            ((h1_lo >= h1_hi[a] - tol) & ov_h2 & ov_u)
            | ((h1_hi <= h1_lo[a] + tol) & ov_h2 & ov_u)
            | ((h2_lo >= h2_hi[a] - tol) & ov_h1 & ov_u)
            | ((h2_hi <= h2_lo[a] + tol) & ov_h1 & ov_u)
            | ((u_lo >= u_hi[a] - tol) & ov_h1 & ov_h2)
        )
        blk_mask[a] = False
        for b in np.where(blk_mask)[0]:
            b_idx = int(b)
            enclosed_by[a].add(b_idx)
            encloses[b_idx].add(a)
    return enclosed_by, encloses


def _horizontal_overlap(ga: _UnitGeom, gb: _UnitGeom) -> float:
    ov1 = max(0.0, min(ga.h1_max, gb.h1_max) - max(ga.h1_min, gb.h1_min))
    ov2 = max(0.0, min(ga.h2_max, gb.h2_max) - max(ga.h2_min, gb.h2_min))
    return ov1 * ov2


def _settings_fingerprint(units, tolerance_mm: float, up_axis: str, granularity: str,
                          suppressed_ids, category_profile: str, fastener_order: str,
                          confirmed_joint_ids, fit_tolerance_mm: float = 0.3,
                          anchor_unit_id: Optional[str] = None,
                          anchor_instance_path: Optional[str] = None,
                          build_axis: Optional[list[float]] = None) -> dict:
    """Full settings fingerprint for test-only JSON caches (any change invalidates)."""
    geom_digest = _get_geometry_digest(
        units,
        up_axis,
        build_axis=build_axis,
        granularity=granularity,
        suppressed_ids=suppressed_ids,
    )
    return {
        "sequencer_version": SEQUENCER_VERSION,
        "up_axis": up_axis,
        "build_axis": [round(float(x), 4) for x in build_axis] if build_axis else None,
        "tolerance_mm": round(float(tolerance_mm), 4),
        "fit_tolerance_mm": round(float(fit_tolerance_mm), 4),
        "anchor_unit_id": anchor_unit_id,
        "anchor_instance_path": anchor_instance_path,
        "geometry_digest": geom_digest,
        "unit_count": len(units),
        "unit_ids": [u.id for u in units],
        "granularity": granularity,
        "suppressed_ids": sorted(suppressed_ids or []),
        "category_profile": category_profile,
        "fastener_order": fastener_order,
        "confirmed_joint_ids": sorted(confirmed_joint_ids or []),
    }


def _compute_kendall_tau_distance(order_a: list[str], order_b: list[str],
                                  reference_step_of: Optional[dict] = None) -> dict:
    """Kendall-tau distance between two unit orders over their intersection.

    Pairs sharing a step in the reference order are unordered and excluded.
    Returns {"distance": int, "pairs": int, "normalized": float in [0,1]}.
    """
    pos_a = {uid: i for i, uid in enumerate(order_a)}
    pos_b = {uid: i for i, uid in enumerate(order_b)}
    common = [uid for uid in order_a if uid in pos_b]
    distance = 0
    pairs = 0
    for i in range(len(common)):
        for j in range(i + 1, len(common)):
            x, y = common[i], common[j]
            if reference_step_of is not None:
                sx = reference_step_of.get(x)
                sy = reference_step_of.get(y)
                if sx is not None and sx == sy:
                    continue
            pairs += 1
            if (pos_a[x] - pos_a[y]) * (pos_b[x] - pos_b[y]) < 0:
                distance += 1
    return {
        "distance": int(distance),
        "pairs": int(pairs),
        "normalized": (distance / pairs) if pairs else 0.0,
    }


def _unit_phase(tier: int) -> int:
    return _PHASE_BY_TIER.get(int(tier), 2)


def _compute_effort_metrics(
    steps: list[dict],
    diagnostics: list[dict],
    tier_by_unit_id: Optional[dict[str, int]] = None,
) -> dict:
    """
    Compute build-effort score tuple from real observable metrics:
      - unresolved errors & warnings
      - phase_inversions: lower-phase structural/inner parts placed after outer panels/doors
      - fixture_flips: dominant approach-axis changes between consecutive steps
      - loose_rehandling: count of fit_loose -> torque/close transitions
      - tool_changes: distinct tools_required switches across steps
      - step_count: final tie-breaker only
    """
    unres_err = sum(1 for d in diagnostics if d.get("severity") == "error")
    unres_warn = sum(1 for d in diagnostics if d.get("severity") == "warning")
    phase_inversions = 0
    fixture_flips = 0
    loose_rehandling = 0
    tool_changes = 0
    max_phase_seen = -1
    prev_dir: Optional[np.ndarray] = None
    prev_tools: Optional[tuple[str, ...]] = None

    for st in steps:
        op = st.get("operation", "place")
        js = st.get("joint_state")
        if op == "fit_loose" or js == "loose":
            loose_rehandling += 1
        tools = tuple(sorted(st.get("tools_required") or []))
        if tools and prev_tools is not None and tools != prev_tools:
            tool_changes += 1
        if tools:
            prev_tools = tools
        parts = st.get("parts") or []
        if parts:
            if tier_by_unit_id:
                st_phases = [
                    _unit_phase(tier_by_unit_id[p["unit_id"]])
                    for p in parts
                    if p.get("unit_id") in tier_by_unit_id
                ]
                if st_phases:
                    min_p = min(st_phases)
                    if max_phase_seen >= 3 and min_p < 3:
                        phase_inversions += 1
                    elif max_phase_seen > min_p and min_p <= 1:
                        phase_inversions += 1
                    max_phase_seen = max(max_phase_seen, max(st_phases))
            dirs = np.array([p.get("remove_dir") or [0.0, 1.0, 0.0] for p in parts], dtype=np.float64)
            avg = dirs.mean(axis=0)
            nm = float(np.linalg.norm(avg))
            if nm > 1e-6:
                avg /= nm
                if prev_dir is not None and float(np.dot(avg, prev_dir)) < 0.5:
                    fixture_flips += 1
                prev_dir = avg

    effort_score = (
        unres_err * 100
        + unres_warn * 20
        + phase_inversions * 15
        + fixture_flips * 3
        + loose_rehandling * 2
        + tool_changes * 2
        + len(steps)
    )
    return {
        "unresolved_errors": unres_err,
        "unresolved_warnings": unres_warn,
        "phase_inversions": phase_inversions,
        "fixture_flips": fixture_flips,
        "loose_rehandling": loose_rehandling,
        "tool_changes": tool_changes,
        "step_count": len(steps),
        "effort_score": effort_score,
    }


def _compute_anchored_units(
    pool: set[int],
    holders: list[set[int]],
    holds: list[set[int]],
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
) -> set[int]:
    """
    Compute which units in `pool` have a physical load-bearing or host-mounted path to grounded base parts.
    Only propagates outward from grounded base units (`is_grounded`), supporting side-mounted doors,
    panels, and brackets attached to anchored structure while rejecting disconnected floating islands.
    """
    if not pool:
        return set()
    anchored: set[int] = {u for u in pool if geom.units[u].is_grounded}
    if not anchored:
        # When evaluating a sub-pool without global floor parts, root on the lowest heavy unit in `pool`
        root = min(pool, key=lambda u: (round(geom.units[u].u_min, 2), -geom.units[u].volume, u))
        anchored.add(root)
    q = deque(anchored)
    while q:
        cur = q.popleft()
        for dep in holds[cur]:
            if dep in pool and dep not in anchored:
                if (holders[dep] & pool).issubset(anchored):
                    anchored.add(dep)
                    q.append(dep)
        for nb in adj.get(cur, []):
            if nb in pool and nb not in anchored:
                if (holders[nb] & pool).issubset(anchored):
                    anchored.add(nb)
                    q.append(nb)
    return anchored


def _manual_insertion_fingerprint(
    unit_id: str,
    remove_dir: list[float],
    blocker_ids: list[str],
) -> str:
    """Stable fingerprint for an accepted manual insertion (step-number independent so shifts don't revoke it)."""
    r = [round(float(x), 3) for x in (remove_dir or [0.0, 1.0, 0.0])]
    return f"{unit_id}|{r[0]},{r[1]},{r[2]}|{','.join(sorted(blocker_ids))}"


def _prepare_solver_context(
    units: list[AssemblyNode],
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    contact_tol_mm: float,
    up_vec: np.ndarray,
    cache_cg: bool = True,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
):
    if cancel_check and cancel_check():
        raise RuntimeError("Cancelled by user.")
    mesh_cache: dict[str, trimesh.Trimesh] = {}
    intersector_cache: dict[str, object] = {}
    mesh_dir = cache_dir / file_hash / "meshes"

    needed_mids = {lf.mesh_id for u in units for lf in _collect_leaves(u) if lf.mesh_id}
    target_glbs = [mid for mid in glb_files if (not needed_mids or mid in needed_mids)]

    def _load_one_proxy(mesh_id: str) -> tuple[str, Optional[trimesh.Trimesh], Optional[object]]:
        if cancel_check and cancel_check():
            raise RuntimeError("Cancelled by user.")
        p = mesh_dir / f"{mesh_id}.glb"
        if not p.exists():
            return mesh_id, None, None
        proxy_cache_path = mesh_dir / f"{mesh_id}.proxy2500.npz"
        try:
            st = p.stat()
            if proxy_cache_path.exists():
                with np.load(proxy_cache_path) as data:
                    if (
                        int(data["src_mtime_ns"]) == st.st_mtime_ns
                        and int(data["src_size"]) == st.st_size
                    ):
                        proxy = trimesh.Trimesh(vertices=data["vertices"], faces=data["faces"], process=False)
                        return mesh_id, proxy, _build_intersector(proxy)
        except Exception:
            pass
        try:
            scene_or_mesh = trimesh.load(str(p), force="mesh")
            if isinstance(scene_or_mesh, trimesh.Trimesh):
                proxy = decimate_mesh_to(scene_or_mesh, 2500, max_reduction=0.995)
                try:
                    st = p.stat()
                    tmp_npz = mesh_dir / f"{mesh_id}.proxy2500.tmp.npz"
                    np.savez(
                        tmp_npz,
                        vertices=np.asarray(proxy.vertices, dtype=np.float32),
                        faces=np.asarray(proxy.faces, dtype=np.int32),
                        src_mtime_ns=np.int64(st.st_mtime_ns),
                        src_size=np.int64(st.st_size),
                    )
                    tmp_npz.replace(proxy_cache_path)
                except Exception:
                    pass
                return mesh_id, proxy, _build_intersector(proxy)
        except Exception as exc:
            _LOGGER.warning("Failed to load proxy GLB %s: %s", p, exc)
        return mesh_id, None, None

    total_glbs = max(1, len(target_glbs))
    loaded_count = 0
    if len(target_glbs) >= 4:
        workers = min(8, max(2, os.cpu_count() or 4), len(target_glbs))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for mid, proxy, inter in pool.map(_load_one_proxy, target_glbs):
                if cancel_check and cancel_check():
                    raise RuntimeError("Cancelled by user.")
                loaded_count += 1
                if progress_cb and (loaded_count % 4 == 0 or loaded_count == total_glbs):
                    pct = 5.0 + 5.0 * (loaded_count / total_glbs)
                    progress_cb(round(pct, 1), f"Loading proxy meshes ({loaded_count}/{total_glbs})")
                if proxy is not None and inter is not None:
                    mesh_cache[mid] = proxy
                    intersector_cache[mid] = inter
    else:
        for mesh_id in target_glbs:
            if cancel_check and cancel_check():
                raise RuntimeError("Cancelled by user.")
            mid, proxy, inter = _load_one_proxy(mesh_id)
            loaded_count += 1
            if progress_cb:
                pct = 5.0 + 5.0 * (loaded_count / total_glbs)
                progress_cb(round(pct, 1), f"Loading proxy meshes ({loaded_count}/{total_glbs})")
            if proxy is not None and inter is not None:
                mesh_cache[mid] = proxy
                intersector_cache[mid] = inter

    if cancel_check and cancel_check():
        raise RuntimeError("Cancelled by user.")
    boxes = [_unit_bbox(u) for u in units]
    centers = np.array([0.5 * (b[0] + b[1]) for b in boxes])
    pts_list = [_sample_unit_points(u, mesh_cache) for u in units]
    unit_leaf_records: list[list[tuple[np.ndarray, np.ndarray, np.ndarray, Optional[str]]]] = []
    principal_axes: list[Optional[np.ndarray]] = []

    for idx, u in enumerate(units):
        leaves = _collect_leaves(u)
        recs = []
        for lf in leaves:
            lbmin, lbmax = _unit_bbox(lf)
            mat = np.array(lf.transform, dtype=np.float64).reshape(4, 4)
            try:
                inv_mat = np.linalg.inv(mat)
            except np.linalg.LinAlgError:
                inv_mat = np.eye(4, dtype=np.float64)
            recs.append((lbmin, lbmax, inv_mat, lf.mesh_id))
        unit_leaf_records.append(recs)
        principal_axes.append(_principal_axis(u, pts_list[idx]))

    adj = None
    unit_ids_hash = hashlib.md5(",".join(u.id for u in units).encode("utf-8")).hexdigest()
    default_cg_path = cache_dir / file_hash / "contact_graph.json"
    scoped_cg_path = cache_dir / file_hash / f"contact_graph_{unit_ids_hash[:8]}_{round(contact_tol_mm, 3)}.json"
    cg_path = scoped_cg_path if scoped_cg_path.exists() else default_cg_path
    geom_sig_for_cg = hashlib.md5(
        json.dumps([[round(float(v), 2) for v in b[0]] + [round(float(v), 2) for v in b[1]] for b in boxes]).encode("utf-8")
    ).hexdigest()[:12]
    if cache_cg and cg_path.exists():
        try:
            raw_cg = json.loads(cg_path.read_text(encoding="utf-8"))
            if (
                isinstance(raw_cg, dict)
                and raw_cg.get("parser_version") == PARSER_VERSION
                and raw_cg.get("refined") is True
                and raw_cg.get("mesh_count") == len(intersector_cache)
                and abs(float(raw_cg.get("tol_mm", -1.0)) - contact_tol_mm) < 1e-6
                and raw_cg.get("unit_ids_hash") == unit_ids_hash
                and raw_cg.get("geom_sig") in (None, geom_sig_for_cg)
                and len(raw_cg.get("adj", {})) == len(units)
            ):
                adj = {int(k): v for k, v in raw_cg["adj"].items()}
        except Exception as exc:
            _LOGGER.warning("Ignoring unreadable contact graph cache %s: %s", cg_path, exc)
            adj = None

    if adj is None:
        if progress_cb:
            progress_cb(11.0, "Refining contact graph")
        raw_adj = build_contact_graph(units, tol_mm=contact_tol_mm)
        adj = _refine_contact_graph_with_meshes(raw_adj, unit_leaf_records, intersector_cache, contact_tol_mm)
        if cache_cg:
            cg_payload = json.dumps(
                {
                    "parser_version": PARSER_VERSION,
                    "refined": True,
                    "mesh_count": len(intersector_cache),
                    "tol_mm": contact_tol_mm,
                    "unit_ids_hash": unit_ids_hash,
                    "geom_sig": geom_sig_for_cg,
                    "adj": {str(k): v for k, v in adj.items()},
                }
            )
            atomic_write_text(scoped_cg_path, cg_payload)
            if not default_cg_path.exists():
                atomic_write_text(default_cg_path, cg_payload)

    geom = _extract_geometry(units, boxes, up_vec, contact_tol_mm)
    geom.geom_digest = _get_geometry_digest(units, up_axis="+Y", build_axis=up_vec.tolist())
    enclosed_by, encloses = _compute_enclosure_sets(geom, contact_tol_mm)

    return (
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
    )


def _get_geometry_digest(
    units: list[AssemblyNode],
    up_axis: str = "+Y",
    build_axis: Optional[list[float]] = None,
    granularity: str = "units",
    suppressed_ids: Optional[set[str] | list[str]] = None,
) -> str:
    """Compute and memoize one quantized geometry digest per tree version / orientation / granularity."""
    b_sig = tuple(round(float(x), 4) for x in build_axis) if build_axis else None
    sup_sig = tuple(sorted(suppressed_ids or ()))
    # Content-based key (no Python object id()) prevents GC address-reuse collisions.
    content_key = (
        tuple(
            (
                u.id,
                u.mesh_id or "",
                round(float(u.volume_mm3 or 0.0), 3),
                tuple(round(float(v), 3) for v in u.bbox.min) if u.bbox else None,
                tuple(round(float(v), 3) for v in u.bbox.max) if u.bbox else None,
                tuple(round(float(v), 4) for v in (u.transform or ())),
            )
            for u in units
        ),
        up_axis,
        b_sig,
        granularity,
        sup_sig,
    )
    with _GEOMETRY_DIGEST_LOCK:
        hit = _GEOMETRY_DIGEST_CACHE.get(content_key)
        if hit is not None:
            _GEOMETRY_DIGEST_CACHE.move_to_end(content_key)
            return hit

    rows = [
        [
            u.id,
            u.mesh_id or "",
            [round(float(v), 3) for v in u.bbox.min] if u.bbox else None,
            [round(float(v), 3) for v in u.bbox.max] if u.bbox else None,
            [round(float(v), 4) for v in (u.transform or [])],
            [
                [
                    l.id,
                    l.mesh_id or "",
                    [round(float(v), 3) for v in l.bbox.min] if l.bbox else None,
                    [round(float(v), 3) for v in l.bbox.max] if l.bbox else None,
                    [round(float(v), 4) for v in (l.transform or [])],
                ]
                for l in _collect_leaves(u)
            ]
            if u.node_type != "part"
            else [u.id],
        ]
        for u in units
    ]
    payload = json.dumps(
        {
            "up_axis": up_axis,
            "build_axis": list(b_sig) if b_sig else None,
            "granularity": granularity,
            "suppressed_ids": list(sup_sig),
            "units": rows,
        },
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()[:24]
    with _GEOMETRY_DIGEST_LOCK:
        _GEOMETRY_DIGEST_CACHE[content_key] = digest
        while len(_GEOMETRY_DIGEST_CACHE) > _GEOMETRY_DIGEST_CACHE_MAX:
            _GEOMETRY_DIGEST_CACHE.popitem(last=False)
    return digest


def _is_removal_supported(idx: int, active: set[int], adj: dict[int, list[int]], anchor_idx: int) -> bool:
    """Return True if removing `idx` does not split its contacted component in `active`."""
    if len(active) <= 2 or idx == anchor_idx:
        return True
    active_neighbors = [nb for nb in adj.get(idx, []) if nb in active and nb != idx]
    if len(active_neighbors) <= 1:
        return True
    if len(active) > 250:
        return True
    remaining = active - {idx}
    start = active_neighbors[0]
    visited = {start}
    q = deque([start])
    while q:
        cur = q.popleft()
        for nb in adj.get(cur, []):
            if nb in remaining and nb not in visited:
                visited.add(nb)
                q.append(nb)
    return all(nb in visited for nb in active_neighbors)


def _find_blocking_obstacles_for_dir(
    idx: int,
    d: np.ndarray,
    active_indices: set[int],
    pts_list: list[np.ndarray],
    unit_leaf_records: list[list[tuple[np.ndarray, np.ndarray, np.ndarray, Optional[str]]]],
    unit_boxes: Optional[list[tuple[np.ndarray, np.ndarray]]],
    model_diag: float,
    tolerance_mm: float,
    mesh_cache: dict[str, trimesh.Trimesh],
    intersector_cache: dict[str, object],
    stop_after: Optional[int] = None,
) -> list[int]:
    """Return unit indices in `active_indices` that block unit `idx` moving along unit vector `d`."""
    raw_pts = pts_list[idx]
    bmin_i, bmax_i = unit_boxes[idx] if unit_boxes is not None else (raw_pts.min(axis=0), raw_pts.max(axis=0))
    span_i = np.maximum(1e-3, bmax_i - bmin_i)
    min_thick = max(1e-3, float(np.min(span_i)))
    margin = min(max(0.25, tolerance_mm), max(0.25, 0.25 * min_thick))
    contact_eps = max(0.65, min(max(0.65, tolerance_mm * 1.25), max(0.65, 0.35 * min_thick)))
    max_dist = model_diag

    # Slightly inset ray origins from tight tangent CAD skins/holes (e.g. bolts/pins in holes, flush flanges)
    if len(raw_pts) > 0 and min_thick >= 1.2:
        c_i = 0.5 * (bmin_i + bmax_i)
        inset_per_axis = np.minimum(max(0.4, 0.45 * tolerance_mm), 0.12 * span_i)
        scale_i = np.maximum(0.72, 1.0 - (inset_per_axis / np.maximum(1e-3, 0.5 * span_i)))
        pts = c_i + (raw_pts - c_i) * scale_i
    else:
        pts = raw_pts

    # Quick coarse envelope pre-cull across `idx`'s swept AABB before calling per-unit ray-box tests
    p_lo = pts.min(axis=0)
    p_hi = pts.max(axis=0)
    env_pad = max(margin, contact_eps) + 1e-3
    env_lo = np.minimum(p_lo, p_lo + max_dist * d) - env_pad
    env_hi = np.maximum(p_hi, p_hi + max_dist * d) + env_pad

    blockers: list[int] = []
    for j in sorted(active_indices):
        if j == idx:
            continue
        if unit_boxes is not None:
            ub_min, ub_max = unit_boxes[j]
            if (
                ub_max[0] < env_lo[0]
                or ub_min[0] > env_hi[0]
                or ub_max[1] < env_lo[1]
                or ub_min[1] > env_hi[1]
                or ub_max[2] < env_lo[2]
                or ub_min[2] > env_hi[2]
            ):
                continue
            if not _swept_ray_hits_aabb(
                pts, d, ub_min, ub_max, max_dist, margin=margin, contact_eps=contact_eps
            ):
                continue
        unit_blocked = False
        leaf_recs = unit_leaf_records[j]
        skip_leaf_aabb = (unit_boxes is not None and len(leaf_recs) == 1)
        for bmin, bmax, inv_mat, mid in leaf_recs:
            if not skip_leaf_aabb and not _swept_ray_hits_aabb(pts, d, bmin, bmax, max_dist, margin=margin, contact_eps=contact_eps):
                continue
            mesh = mesh_cache.get(mid or "")
            if mesh is None:
                unit_blocked = True
                break
            if _narrow_phase_hits_leaf(
                pts,
                d,
                inv_mat,
                mesh,
                intersector_cache.get(mid or ""),
                contact_eps=contact_eps,
                max_dist=max_dist,
            ):
                unit_blocked = True
                break
        if unit_blocked:
            blockers.append(j)
            if stop_after is not None and len(blockers) >= max(1, stop_after):
                break
    return blockers


def _find_collision_free_dir(
    idx: int,
    active_indices: set[int],
    pts_list: list[np.ndarray],
    unit_leaf_records: list[list[tuple[np.ndarray, np.ndarray, np.ndarray, Optional[str]]]],
    centers: np.ndarray,
    model_center: np.ndarray,
    model_diag: float,
    up_vec: np.ndarray,
    tolerance_mm: float,
    mesh_cache: dict[str, trimesh.Trimesh],
    intersector_cache: dict[str, object],
    principal_ax: Optional[np.ndarray] = None,
    unit_boxes: Optional[list[tuple[np.ndarray, np.ndarray]]] = None,
    seen_blockers: Optional[set[int]] = None,
    include_diagonals: bool = True,
    diagonals_only_seed: Optional[tuple[np.ndarray, int]] = None,
) -> tuple[np.ndarray, bool, int]:
    """
    Test candidate directions (axial first if elongated, then 26 symmetric directions)
    using broad-phase leaf AABB + narrow-phase mesh ray-bundle intersection.
    """
    pts = pts_list[idx]
    outward = centers[idx] - model_center
    out_norm = float(np.linalg.norm(outward))
    if out_norm > 1e-3:
        outward = outward / out_norm

    dirs_to_test: list[tuple[np.ndarray, bool, bool]] = []
    if principal_ax is not None:
        dirs_to_test.append((principal_ax, False, True))
        dirs_to_test.append((-principal_ax, False, True))
    for d_idx, d in enumerate(CANDIDATE_DIRS):
        if not include_diagonals and d_idx >= 6:
            break
        dirs_to_test.append((d, d_idx < 6, False))

    best_dir = diagonals_only_seed[0] if diagonals_only_seed is not None else up_vec.copy()
    best_blockers = diagonals_only_seed[1] if diagonals_only_seed is not None else 10**9
    best_score = -1e9
    found_free = False
    primary_count = (2 if principal_ax is not None else 0) + 6

    for dir_pos, (d, is_cardinal, is_axial) in enumerate(dirs_to_test):
        if diagonals_only_seed is not None and dir_pos < primary_count:
            continue
        if dir_pos >= primary_count and found_free:
            break
        blk_list = _find_blocking_obstacles_for_dir(
            idx,
            d,
            active_indices,
            pts_list,
            unit_leaf_records,
            unit_boxes,
            model_diag,
            tolerance_mm,
            mesh_cache,
            intersector_cache,
            stop_after=0 if found_free else best_blockers,
        )
        blockers = len(blk_list)
        if seen_blockers is not None:
            seen_blockers.update(blk_list)

        axial_bonus = 0.35 if is_axial else 0.0
        cardinal_bonus = 0.25 if is_cardinal else 0.0
        out_align = float(np.dot(d, outward)) if out_norm > 1e-3 else 0.0
        up_align = 0.15 * float(np.dot(d, up_vec))
        score = axial_bonus + cardinal_bonus + out_align + up_align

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


def _find_two_segment_escape(
    idx: int,
    obstacles: set[int],
    pts_list: list[np.ndarray],
    unit_leaf_records: list[list[tuple[np.ndarray, np.ndarray, np.ndarray, Optional[str]]]],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    model_diag: float,
    tolerance_mm: float,
    mesh_cache: dict[str, trimesh.Trimesh],
    intersector_cache: dict[str, object],
) -> Optional[str]:
    """Detect if a short tangent shift followed by perpendicular escape clears surrounding obstacles."""
    if not obstacles:
        return None
    pts = pts_list[idx]
    if len(pts) == 0:
        return None
    shift_mag = max(15.0, min(0.12 * model_diag, 120.0))
    ortho = [
        ("+X", np.array([1.0, 0.0, 0.0])),
        ("-X", np.array([-1.0, 0.0, 0.0])),
        ("+Y", np.array([0.0, 1.0, 0.0])),
        ("-Y", np.array([0.0, -1.0, 0.0])),
        ("+Z", np.array([0.0, 0.0, 1.0])),
        ("-Z", np.array([0.0, 0.0, -1.0])),
    ]
    for l1, d1 in ortho:
        short_blks = _find_blocking_obstacles_for_dir(
            idx, d1, obstacles, pts_list, unit_leaf_records, boxes,
            shift_mag, tolerance_mm, mesh_cache, intersector_cache, stop_after=0,
        )
        if short_blks:
            continue
        shifted_pts = list(pts_list)
        shifted_pts[idx] = pts_list[idx] + d1 * shift_mag
        shifted_boxes = list(boxes)
        shifted_boxes[idx] = (boxes[idx][0] + d1 * shift_mag, boxes[idx][1] + d1 * shift_mag)
        for l2, d2 in ortho:
            if abs(float(np.dot(d1, d2))) > 0.9:
                continue
            rem_blks = _find_blocking_obstacles_for_dir(
                idx, d2, obstacles, shifted_pts, unit_leaf_records, shifted_boxes,
                model_diag, tolerance_mm, mesh_cache, intersector_cache, stop_after=0,
            )
            if not rem_blks:
                return f"Shift {l1} (~{int(round(shift_mag))}mm) then install along {l2}"
    return None


def _compute_unit_exposures(
    units,
    ctx,
    tolerance_mm: float,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> list[float]:
    """Spherical exposure per unit in [0,1]: fraction of CANDIDATE_DIRS with no blocker.

    0.0 = fully buried (every direction hits another unit), 1.0 = outer cover/door
    (every direction free). Uses the same 26-direction set and swept-ray primitive
    as the solver so exposure and collision logic agree on geometry. Computed
    against the full assembly (static snapshot); used only as a soft ranking signal.
    """
    n = len(units)
    if n < 2:
        return [1.0] * n
    try:
        (mesh_cache, intersector_cache, boxes, _centers, geom, _adj, _enclosed_by,
         _encloses, pts_list, unit_leaf_records, _principal_axes) = ctx
    except Exception:
        return [1.0] * n
    all_idx = set(range(n))
    dir_vecs = [np.asarray(d, dtype=np.float64) for d in CANDIDATE_DIRS]
    inv_total = 1.0 / float(len(dir_vecs))

    def _unit_exposure(bi: int) -> float:
        open_dirs = 0
        for d_vec in dir_vecs:
            if cancel_check and cancel_check():
                raise RuntimeError("Cancelled by user.")
            blockers = _find_blocking_obstacles_for_dir(
                bi, d_vec, all_idx, pts_list,
                unit_leaf_records, boxes, geom.model_diag, tolerance_mm,
                mesh_cache, intersector_cache, stop_after=1,
            )
            if not blockers:
                open_dirs += 1
        return open_dirs * inv_total

    if n >= 8:
        workers = min(6, max(2, os.cpu_count() or 4))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(_unit_exposure, range(n)))
    return [_unit_exposure(bi) for bi in range(n)]


def _get_unit_exposures(units, ctx, cache_dir: Path, file_hash: str, tolerance_mm: float,
                        up_axis: str) -> tuple[list[float], list[float]]:
    """Memoized exposures keyed like the solver context (never a ctx tuple element).

    Returns (exposures, effort_bias) where effort_bias is a small key component
    derived from per-unit effort metrics, kept separate so ctx arity is unchanged.
    """
    geom_digest = _get_geometry_digest(units, up_axis=up_axis)
    key = (str(cache_dir), file_hash, up_axis, round(float(tolerance_mm), 4),
           tuple(u.id for u in units), geom_digest)
    with _EXPOSURE_CACHE_LOCK:
        hit = _EXPOSURE_CACHE.get(key)
        if hit is not None:
            _EXPOSURE_CACHE.move_to_end(key)
            return hit
    exposures = _facade_override('_compute_unit_exposures', _compute_unit_exposures)(units, ctx, tolerance_mm)
    # Effort bias: larger-volume units slightly preferred among exposure ties.
    vols = [float(u.volume_mm3 or 0.0) for u in units]
    max_vol = max(vols) if vols and max(vols) > 0 else 1.0
    effort_bias = [1.0 - (v / max_vol) for v in vols]
    result = (exposures, effort_bias)
    with _EXPOSURE_CACHE_LOCK:
        _EXPOSURE_CACHE[key] = result
        while len(_EXPOSURE_CACHE) > _EXPOSURE_CACHE_MAX:
            _EXPOSURE_CACHE.popitem(last=False)
    return result


def _get_cached_solver_context(
    units: list[AssemblyNode],
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    eff_tol: float,
    eff_up: str,
    build_axis: Optional[list[float]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
):
    if cancel_check and cancel_check():
        raise RuntimeError("Cancelled by user.")
    geom_digest = _get_geometry_digest(units, up_axis=eff_up, build_axis=build_axis)
    b_sig = tuple(round(float(x), 4) for x in build_axis) if build_axis else None
    mesh_dir = cache_dir / file_hash / "meshes"
    glb_sig = tuple(
        sorted(
            (mid, (mesh_dir / f"{mid}.glb").stat().st_mtime_ns, (mesh_dir / f"{mid}.glb").stat().st_size)
            if (mesh_dir / f"{mid}.glb").exists()
            else (mid, 0, 0)
            for mid in (glb_files or {})
        )
    )
    key = (str(cache_dir), file_hash, eff_up, b_sig, round(eff_tol, 4), tuple(u.id for u in units), geom_digest, glb_sig)
    with _SOLVER_CACHE_LOCK:
        hit = _SOLVER_CTX_CACHE.get(key)
        if hit is not None:
            _SOLVER_CTX_CACHE.move_to_end(key)
            return hit[0], hit[1]
    prep_fn = _facade_override('_prepare_solver_context', _prepare_solver_context)
    prep_kwargs = {"cache_cg": True}
    if cancel_check is not None:
        prep_kwargs["cancel_check"] = cancel_check
    if progress_cb is not None and "progress_cb" in inspect.signature(prep_fn).parameters:
        prep_kwargs["progress_cb"] = progress_cb
    ctx = prep_fn(
        units,
        cache_dir,
        file_hash,
        glb_files,
        eff_tol,
        _up_vector(eff_up, build_axis),
        **prep_kwargs,
    )
    with _SOLVER_CACHE_LOCK:
        _SOLVER_CTX_CACHE[key] = (list(units), ctx)
        while len(_SOLVER_CTX_CACHE) > _SOLVER_CACHE_MAX:
            _SOLVER_CTX_CACHE.popitem(last=False)
    return list(units), ctx


def _resolve_units_for_steps(tree: AssemblyNode, steps: list[AssemblyStep], suppressed: set[str]):
    top_units = [u for u in tree.children if not ({l.id for l in _collect_leaves(u)}.issubset(suppressed))]
    top_ids = {u.id for u in top_units}
    uses_leaves = any(
        sp.unit_id not in top_ids and sp.node_type == "part"
        for st in steps
        for sp in st.parts
    )
    if uses_leaves:
        leaf_units = [l for l in _collect_leaves(tree) if l.id not in suppressed]
        if leaf_units:
            return leaf_units, True
    return top_units, False


def _sequence_coverage(
    units: list[AssemblyNode],
    steps: list[AssemblyStep],
) -> tuple[list[str], list[str], list[str], list[dict]]:
    active_ids = {unit.id for unit in units}
    leaf_to_unit = {
        leaf.id: unit.id
        for unit in units
        for leaf in _collect_leaves(unit)
    }
    counts: dict[str, int] = {}
    unresolved_rows: list[tuple[str, str, int]] = []
    for step_index, step in enumerate(steps, start=1):
        for part in step.parts:
            if part.unit_id in active_ids:
                targets = {part.unit_id}
            else:
                targets = {leaf_to_unit[lid] for lid in part.leaf_ids if lid in leaf_to_unit}
            if not targets:
                unresolved_rows.append((part.unit_id, part.part_no, step.step_number or step_index))
                continue
            for unit_id in targets:
                counts[unit_id] = counts.get(unit_id, 0) + 1

    omitted = sorted(active_ids - set(counts))
    duplicates = sorted(unit_id for unit_id, count in counts.items() if count > 1)
    unresolved = sorted({unit_id for unit_id, _part_no, _step_no in unresolved_rows})
    diagnostics: list[dict] = []
    for unit_id in omitted:
        unit = next(unit for unit in units if unit.id == unit_id)
        diagnostics.append({
            "severity": "error",
            "step_number": 1,
            "unit_id": unit_id,
            "part_no": unit.part_no,
            "issue_id": f"coverage:omitted:{unit_id}",
            "kind": "coverage",
            "confidence": "confirmed",
            "knock_on_count": 0,
            "instance_count": 1,
            "blocked_by": [],
            "blocked_by_ids": [],
            "message": f"{unit.part_no} is omitted from the sequence.",
            "suggestion": "Add the missing unit to a step or mark it suppressed.",
            "can_accept_manual": False,
        })
    for unit_id in duplicates:
        unit = next(unit for unit in units if unit.id == unit_id)
        diagnostics.append({
            "severity": "error",
            "step_number": 1,
            "unit_id": unit_id,
            "part_no": unit.part_no,
            "issue_id": f"coverage:duplicate:{unit_id}",
            "kind": "coverage",
            "confidence": "confirmed",
            "knock_on_count": 0,
            "instance_count": 1,
            "blocked_by": [],
            "blocked_by_ids": [],
            "message": f"{unit.part_no} appears more than once in the sequence.",
            "suggestion": "Keep each active assembly unit in exactly one step.",
            "can_accept_manual": False,
        })
    for unit_id, part_no, step_no in unresolved_rows:
        diagnostics.append({
            "severity": "error",
            "step_number": step_no,
            "unit_id": unit_id,
            "part_no": part_no,
            "issue_id": f"coverage:unresolved:{step_no}:{part_no}:{unit_id}",
            "kind": "coverage",
            "confidence": "confirmed",
            "knock_on_count": 0,
            "instance_count": 1,
            "blocked_by": [],
            "blocked_by_ids": [],
            "message": f"{part_no} references an unresolved assembly unit ({unit_id}).",
            "suggestion": "Refresh the sequence reference or remove the invalid part entry.",
            "can_accept_manual": False,
        })
    return omitted, duplicates, unresolved, diagnostics

