"""Dynamic geometry- and contact-graph-driven assembly sequence & collision solver."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np
import trimesh

from .models import (
    AssemblyNode,
    AssemblyStep,
    JointSpec,
    ProjectSettings,
    SequenceConstraint,
    StepPart,
    UpAxisChoice,
    atomic_write_text,
)
from .step_parser import PARSER_VERSION
from .u3d_writer import decimate_mesh_to
from .sequence_scorer import score_candidate

# 26 symmetric candidate directions: 6 cardinal + 12 edge + 8 corner
_RAW_DIRS = (
    [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]]
    + [[sx, sy, 0] for sx in (1, -1) for sy in (1, -1)]
    + [[0, sy, sz] for sy in (1, -1) for sz in (1, -1)]
    + [[sx, 0, sz] for sx in (1, -1) for sz in (1, -1)]
    + [[sx, sy, sz] for sx in (1, -1) for sy in (1, -1) for sz in (1, -1)]
)
CANDIDATE_DIRS = [np.array(d, dtype=np.float64) / np.linalg.norm(d) for d in _RAW_DIRS]
SEQUENCER_VERSION = 3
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
        and (amber_delta <= 0 or new_red < old_red)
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

# Structural tier indices (assembly order: 0 -> 5)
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


def _up_vector(up_axis: Optional[str], build_axis: Optional[list[float]] = None) -> np.ndarray:
    if build_axis is not None and len(build_axis) == 3:
        v = np.array([float(x) for x in build_axis], dtype=np.float64)
        n = float(np.linalg.norm(v))
        if n > 1e-8:
            return v / n
    return _UP_AXIS_VECTORS.get(up_axis or "+Y", _UP_AXIS_VECTORS["+Y"]).copy()


def _orthonormal_basis(up_vec: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return right-handed (h1, h2, up_vec) basis without hardcoding global X/Y/Z."""
    u = up_vec / max(1e-12, float(np.linalg.norm(up_vec)))
    ref = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    if abs(float(np.dot(ref, u))) > 0.9:
        ref = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    h1 = np.cross(u, ref)
    h1 = h1 / max(1e-12, float(np.linalg.norm(h1)))
    h2 = np.cross(u, h1)
    h2 = h2 / max(1e-12, float(np.linalg.norm(h2)))
    return h1, h2, u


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


def _bbox_corners(bmin: np.ndarray, bmax: np.ndarray) -> np.ndarray:
    return np.array(
        [
            [x, y, z]
            for x in (bmin[0], bmax[0])
            for y in (bmin[1], bmax[1])
            for z in (bmin[2], bmax[2])
        ],
        dtype=np.float64,
    )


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


def _select_base_anchor(
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
    pool: set[int],
    units: Optional[list[AssemblyNode]] = None,
    anchor_unit_id: Optional[str] = None,
    anchor_instance_path: Optional[str] = None,
    anchor_part_no: Optional[str] = None,
) -> int:
    """Select the primary physical foundation unit (honoring confirmed anchor id -> instance_path -> part_no first)."""
    if units is not None:
        if anchor_unit_id:
            for i in pool:
                if units[i].id == anchor_unit_id:
                    return i
        if anchor_instance_path:
            for i in pool:
                if units[i].instance_path == anchor_instance_path:
                    return i
        if anchor_part_no:
            for i in pool:
                if units[i].part_no == anchor_part_no:
                    return i
    max_deg = max((len(adj.get(i, [])) for i in pool), default=1) or 1
    max_vol = max((geom.units[i].volume for i in pool), default=1.0) or 1.0
    min_u = min(geom.units[i].u_min for i in pool)
    floor_tol = geom.skin_tol
    grounded_pool = [i for i in pool if geom.units[i].u_min <= min_u + floor_tol] or list(pool)

    # Radial / hub-and-spoke assemblies (e.g. fans, impellers, rotors):
    # If grounded parts are only low-degree extremities (blades/tips) while a central
    # structural hub has >= 2x the contacts, promote the hub into the anchor pool.
    best_grounded_deg = max((len(adj.get(i, [])) for i in grounded_pool), default=0)
    hub_pool = [
        i for i in pool
        if len(adj.get(i, [])) >= max(6, int(0.65 * max_deg))
        and geom.units[i].volume >= 0.25 * max_vol
    ]
    is_radial_hub = bool(hub_pool) and best_grounded_deg < max(4, int(0.45 * max_deg))
    cand_pool = hub_pool if is_radial_hub else grounded_pool

    def _above_contacts(i: int) -> int:
        gi = geom.units[i]
        return sum(
            1
            for nb in adj.get(i, [])
            if nb in pool
            and geom.units[nb].u_mid > gi.u_mid + 0.5 * floor_tol
            and geom.units[nb].u_min >= gi.u_min - floor_tol
        )

    def _foundation_key(i: int):
        g = geom.units[i]
        if is_radial_hub:
            return (-len(adj.get(i, [])), -round(g.volume, 2), round(g.u_min, 2), i)
        above = _above_contacts(i)
        has_above = 1 if above > 0 else 0
        # Prefer horizontally broad or hollow-frame base foundations over tall thin side walls
        is_horiz_dominant = 1 if (g.horiz_span >= g.u_span or g.fill_ratio < 0.5) else 0
        score = (
            g.rel_footprint
            * (1.0 + len(adj.get(i, [])) / max_deg)
            * (1.0 + above / max_deg)
            * (1.0 + g.volume / max_vol)
        )
        return (-has_above, -is_horiz_dominant, -round(score, 6), round(g.u_min, 2), -g.volume, i)

    return min(cand_pool, key=_foundation_key)


def _classify_all_units(
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
    encloses: list[set[int]],
    enclosed_by: list[set[int]],
    contact_tol_mm: float,
    anchor_idx: int,
    units: Optional[list[AssemblyNode]] = None,
    role_overrides: Optional[dict[str, str]] = None,
) -> tuple[list[int], list[float]]:
    """
    Assign every unit a physically meaningful structural tier (0..5) & confidence purely from geometry
    and the contact graph (zero part numbers, names, or prefixes):
      0: Base frame / foundation
      1: Side frames & uprights
      2: Held decks, plates, and shelves
      3: Internal components
      4: Outer panels and covers
      5: Outer doors and final exterior closures
    """
    n = len(geom.units)
    tiers = [TIER_INNER] * n
    confs = [0.70] * n
    g_anchor = geom.units[anchor_idx]

    footprints = [g.footprint for g in geom.units]
    med_fp = float(np.median(footprints)) if footprints else 1.0
    heights = [g.u_span for g in geom.units]
    med_h = float(np.median(heights)) if heights else 1.0
    d_maxs = [g.dims_sorted[2] for g in geom.units]
    med_d_max = float(np.median(d_maxs)) if d_maxs else 1.0
    d_mids = [g.dims_sorted[1] for g in geom.units]
    med_d_mid = float(np.median(d_mids)) if d_mids else 1.0
    planar_ratios = [g.dims_sorted[0] / max(1e-6, g.dims_sorted[1]) for g in geom.units]
    med_planar = float(np.median(planar_ratios)) if planar_ratios else 0.5
    horiz_model_span = max(
        1e-3,
        float(np.hypot(geom.model_h1_max - geom.model_h1_min, geom.model_h2_max - geom.model_h2_min)),
    )

    # Helper: does `i` truly bear vertical weight from `nb` sitting on top of `i`?
    def _bears_load_on_top(i: int) -> bool:
        gi = geom.units[i]
        for nb in adj.get(i, []):
            gn = geom.units[nb]
            if gn.u_min >= gi.u_max - contact_tol_mm and gn.u_mid > gi.u_max:
                if _horizontal_overlap(gi, gn) > 0.0:
                    return True
        return False

    def _is_wide_planar_sheet(g: _UnitGeom) -> bool:
        # 2D sheet/panel/door: thinner than assembly median aspect ratio and laterally wider than median width
        thin_vs_mid = (g.dims_sorted[0] / max(1e-6, g.dims_sorted[1])) <= med_planar
        wide_face = g.dims_sorted[1] >= med_d_mid and g.dims_sorted[1] > g.dims_sorted[0]
        return thin_vs_mid and wide_face

    def _is_major_closure(g: _UnitGeom) -> bool:
        # Major exterior closure (door/cover/lid) vs small peripheral hardware (hinges/clips)
        return g.dims_sorted[2] >= med_d_max and g.dims_sorted[1] >= med_d_mid

    # Pass 1: Tier 0 (Base frame / grounded foundation)
    tiers[anchor_idx] = TIER_BASE
    confs[anchor_idx] = 0.95
    for i, g in enumerate(geom.units):
        if i == anchor_idx:
            continue
        if g.is_grounded and g.u_max <= g_anchor.u_max + contact_tol_mm and (
            g.horiz_span >= g.u_span or g.footprint >= med_fp
        ):
            tiers[i] = TIER_BASE
            confs[i] = 0.88

    tier0_set = {i for i, t in enumerate(tiers) if t == TIER_BASE}

    # Pass 2: Tier 1 (Side frames & uprights resting on base frame/deck and rising vertically)
    for i, g in enumerate(geom.units):
        if tiers[i] == TIER_BASE:
            continue
        touches_base = any(nb in tier0_set for nb in adj.get(i, []))
        rests_at_base_deck = touches_base or (g.u_min <= g_anchor.u_max + contact_tol_mm * 2.0)
        rises_above_base = g.u_max > g_anchor.u_max + contact_tol_mm
        is_vertical = g.u_span > min(g.h1_span, g.h2_span) and g.u_span >= med_h
        max_h_span = max(g.h1_span, g.h2_span)
        is_beam_upright = (g.u_span > 2.0 * max_h_span) or (
            g.u_span > max_h_span and max_h_span <= med_d_mid
        )
        wide_sheet = _is_wide_planar_sheet(g)
        bears_top = _bears_load_on_top(i)
        is_multi_door = g.is_subassembly and g.leaf_count >= 2 and wide_sheet and g.is_exterior_flush

        if (g.is_grounded or rests_at_base_deck) and rises_above_base and is_vertical and not is_multi_door:
            # 1D vertical beams/posts or load-bearing walls that carry upper shelves/decks
            if is_beam_upright or bears_top or not (g.is_exterior_flush and wide_sheet):
                tiers[i] = TIER_UPRIGHT
                confs[i] = 0.90 if (is_beam_upright or bears_top) else 0.78

    # Pass 3: Tier 5 (Outer doors / exterior closures) and Tier 4 (Outer panels / covers)
    top_trim_band = max(2.0 * geom.skin_tol, 0.05 * geom.model_height)
    for i, g in enumerate(geom.units):
        if tiers[i] in (TIER_BASE, TIER_UPRIGHT):
            continue
        is_flat_or_thin = g.dims_sorted[0] < g.dims_sorted[1]
        major_closure = _is_major_closure(g)
        wide_sheet = _is_wide_planar_sheet(g)
        is_horizontal_plate = g.u_span < g.h1_span and g.u_span < g.h2_span
        at_outer_top = g.u_max >= geom.model_u_max - geom.skin_tol and (
            is_horizontal_plate or g.u_min >= geom.model_u_max - top_trim_band
        )
        at_outer_vertical = g.is_exterior_flush and not is_horizontal_plate and is_flat_or_thin
        nothing_above = not any(
            geom.units[nb].u_min >= g.u_max - contact_tol_mm and _horizontal_overlap(g, geom.units[nb]) > 0.0
            for nb in adj.get(i, [])
        )
        # Multi-part exterior door/lid closures (vertical outer doors or top-most closure assembly)
        if g.is_subassembly and g.leaf_count >= 2 and major_closure and nothing_above and (at_outer_vertical or at_outer_top):
            tiers[i] = TIER_DOOR
            confs[i] = 0.90
            continue
        if at_outer_top and nothing_above and (major_closure or g.u_min >= geom.model_u_max - top_trim_band or wide_sheet):
            tiers[i] = TIER_DOOR if (g.is_subassembly and g.leaf_count >= 2) else TIER_PANEL
            confs[i] = 0.86
            continue
        if at_outer_vertical and major_closure and not g.is_interior_recessed and nothing_above and (wide_sheet or len(encloses[i]) > 0):
            if not _bears_load_on_top(i):
                tiers[i] = TIER_PANEL
                confs[i] = 0.84

    # Pass 4: Tier 2 (Held decks, horizontal plates, and shelves inside structural frame)
    tier01_set = {i for i, t in enumerate(tiers) if t in (TIER_BASE, TIER_UPRIGHT)}
    for i, g in enumerate(geom.units):
        if tiers[i] in (TIER_BASE, TIER_UPRIGHT, TIER_PANEL, TIER_DOOR):
            continue
        # Horizontal plate/deck strictly inside upper skin (or carrying upper parts above it)
        nothing_above = not any(
            geom.units[nb].u_min >= g.u_max - contact_tol_mm and _horizontal_overlap(g, geom.units[nb]) > 0.0
            for nb in adj.get(i, [])
        )
        is_flat_horiz = g.u_span < g.h1_span and g.u_span < g.h2_span and g.footprint >= med_fp
        supported_by_frame = any(
            nb in tier01_set and geom.units[nb].u_min <= g.u_min + contact_tol_mm
            for nb in adj.get(i, [])
        )
        not_outer_roof_cap = (g.u_max < geom.model_u_max - geom.skin_tol) or (not nothing_above)
        if not g.is_grounded and not_outer_roof_cap and is_flat_horiz and (supported_by_frame or g.u_span < 0.75 * min(g.h1_span, g.h2_span)):
            tiers[i] = TIER_DECK
            confs[i] = 0.84 if supported_by_frame else 0.75

    # Pass 5: Everything remaining stays Tier 3 (Internal components / shafts / brackets / fasteners)
    for i, g in enumerate(geom.units):
        if tiers[i] == TIER_INNER:
            confs[i] = 0.82 if (g.is_interior_recessed or len(enclosed_by[i]) > 0) else 0.72

    # Persistent user role overrides are authoritative. Exact part-number matches
    # win; prefixes are used only as a fallback, longest prefix first.
    if units is not None and role_overrides:
        override_to_tier = {
            "base": TIER_BASE,
            "upright": TIER_UPRIGHT,
            "deck": TIER_DECK,
            "inner": TIER_INNER,
            "panel": TIER_PANEL,
            "door": TIER_DOOR,
        }
        for i, u in enumerate(units):
            override = role_overrides.get(u.id) or role_overrides.get(u.part_no)
            if override is None:
                candidates = [
                    (key, value)
                    for key, value in role_overrides.items()
                    if u.id.startswith(key) or u.part_no.startswith(key) or u.step_name.startswith(key)
                ]
                if candidates:
                    override = sorted(candidates, key=lambda pair: len(pair[0]), reverse=True)[0][1]
            if override in override_to_tier:
                tiers[i] = override_to_tier[override]
                confs[i] = 1.0

    return tiers, confs


def _build_support_dag(
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
    tiers: list[int],
    anchor_idx: int,
    contact_tol_mm: float,
    out_heuristic_holders: Optional[list[set[int]]] = None,
) -> tuple[list[set[int]], list[set[int]]]:
    """
    Build acyclic physical support graph:
      `holders[v]` = set of units `u` that hold `v` (so `u` must be installed before `v`).
      `holds[u]`   = set of units `v` held by `u`.
    """
    n = len(geom.units)
    holders: list[set[int]] = [set() for _ in range(n)]
    holds: list[set[int]] = [set() for _ in range(n)]

    # Compute shortest hop distance from base anchor(s) across the contact graph
    base_hops = [n + 1] * n
    q: deque[int] = deque()
    for i in range(n):
        if i == anchor_idx or tiers[i] == TIER_BASE:
            base_hops[i] = 0
            q.append(i)
    while q:
        cur = q.popleft()
        for nb in adj.get(cur, []):
            if base_hops[nb] > base_hops[cur] + 1:
                base_hops[nb] = base_hops[cur] + 1
                q.append(nb)

    # Strict acyclic topological rank ensures zero support cycles:
    # smaller/narrower fasteners never outrank larger structural hosts they pierce into.
    def _rank_key(i: int):
        g = geom.units[i]
        return (
            0 if i == anchor_idx else 1,
            tiers[i],
            base_hops[i],
            round(g.u_min / max(1e-3, contact_tol_mm), 2),
            -g.footprint,
            -g.volume,
            i,
        )

    ranks = [_rank_key(i) for i in range(n)]
    half_tol = 0.5 * contact_tol_mm

    for i in range(n):
        for j in adj.get(i, []):
            if j <= i:
                continue
            # Strictly respect tier hierarchy: higher tiers never support lower tiers; anchor is root
            u, v = (i, j) if ranks[i] < ranks[j] else (j, i)
            if v == anchor_idx or tiers[u] > tiers[v]:
                continue

            gu, gv = geom.units[u], geom.units[v]
            h_ov = _horizontal_overlap(gu, gv)
            sits_underneath = gu.u_max <= gv.u_min + contact_tol_mm
            larger_bearing_below = (
                gu.u_min < gv.u_min - half_tol
                and gu.u_mid < gv.u_mid
                and h_ov > 0.0
                and (sits_underneath or (gu.footprint >= gv.footprint and gu.volume >= gv.volume))
            )
            # Hard edges keep ONLY true physical gravity bearing support; tier/attachment heuristics stay soft.
            if larger_bearing_below:
                holders[v].add(u)
                holds[u].add(v)

    # Gravity-support fallback for non-grounded units with small CAD modeling gaps > contact_tol_mm
    gap_limit = max(contact_tol_mm * 3.0, 0.05 * geom.model_height)
    for v in range(n):
        gv = geom.units[v]
        if v == anchor_idx or gv.is_grounded or holders[v]:
            continue
        best_u = None
        best_gap = gap_limit
        for u in range(n):
            if u == v or ranks[u] >= ranks[v]:
                continue
            gu = geom.units[u]
            gap = gv.u_min - gu.u_max
            if -contact_tol_mm <= gap <= best_gap and _horizontal_overlap(gu, gv) > 0.0:
                best_gap = gap
                best_u = u
        if best_u is not None:
            holders[v].add(best_u)
            holds[best_u].add(v)
            if out_heuristic_holders is not None:
                out_heuristic_holders[v].add(best_u)

    return holders, holds


_FASTENER_TOKEN_RE = re.compile(r"(?<![a-z0-9])(bolt|screw|nut|washer|rivet|pin|fastener|stud)(?![a-z0-9])")


def _identify_fastener_hosts(
    units: list[AssemblyNode],
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
) -> tuple[set[int], dict[int, set[int]]]:
    """Identify lightweight fastener/hardware candidates and their contacted larger hosts."""
    n = len(units)
    if n == 0:
        return set(), {}
    vols = sorted(max(1e-6, g.volume) for g in geom.units)
    # Use 80th-percentile structural volume so bolt-heavy assemblies (>50% fasteners)
    # do not collapse the reference threshold down to a bolt's own volume.
    ref_vol = vols[min(len(vols) - 1, int(len(vols) * 0.80))]
    fasteners: set[int] = set()
    hosts_of: dict[int, set[int]] = {}
    for i, u in enumerate(units):
        gi = geom.units[i]
        name = f"{u.part_no} {u.step_name}".lower()
        name_hit = bool(_FASTENER_TOKEN_RE.search(name))
        nbs = adj.get(i, [])
        larger_hosts = {
            nb for nb in nbs
            if geom.units[nb].volume > 4.0 * max(1e-6, gi.volume)
        }
        if (name_hit and gi.volume <= ref_vol * 0.5) or (larger_hosts and gi.volume < ref_vol * 0.12):
            fasteners.add(i)
            hosts_of[i] = larger_hosts or set(nbs)
    return fasteners, hosts_of


def _detect_joints_from_geometry(
    units: list[AssemblyNode],
    ctx,
    existing_joints: Optional[list[JointSpec]] = None,
) -> list[JointSpec]:
    """
    Detect heuristic joint candidates and tool-access vectors from fastener-host pairs.
    Preserves user-confirmed flags from `existing_joints`.
    """
    centers, geom, adj, principal_axes = ctx[3], ctx[4], ctx[5], ctx[10]
    fasteners, hosts_of = _identify_fastener_hosts(units, geom, adj)
    existing_by_id = {j.joint_id: j for j in (existing_joints or [])}
    confirmed_groups = {j.group_key for j in (existing_joints or []) if j.confirmed and j.group_key}

    joints: list[JointSpec] = []
    for f_idx in sorted(fasteners):
        fu = units[f_idx]
        host_cands = sorted(
            hosts_of.get(f_idx) or set(),
            key=lambda h: (-geom.units[h].volume, h),
        )
        if not host_cands:
            continue
        h_idx = host_cands[0]
        hu = units[h_idx]
        jid = f"jnt:{fu.id}:{hu.id}"
        gkey = f"{fu.part_no}::{hu.part_no}"

        prev = existing_by_id.get(jid)
        if prev is not None:
            joints.append(prev)
            continue

        # Tool approach direction: test both ±principal axis signs and pick freer approach away from host
        out_vec = centers[f_idx] - centers[h_idx]
        pax = principal_axes[f_idx]
        if pax is not None and float(np.linalg.norm(pax)) > 1e-6:
            tdir = pax / float(np.linalg.norm(pax))
            if float(np.dot(tdir, out_vec)) < 0.0:
                tdir = -tdir
        elif float(np.linalg.norm(out_vec)) > 1e-6:
            tdir = out_vec / float(np.linalg.norm(out_vec))
        else:
            tdir = geom.up_vec.copy()
        obs_pool = {h_idx} | set(adj.get(f_idx, [])) - {f_idx}
        if obs_pool:
            blk_pos = _find_blocking_obstacles_for_dir(
                f_idx, tdir, obs_pool, ctx[8], ctx[9], ctx[2],
                min(0.3 * geom.model_diag, 220.0), 2.0, ctx[0], ctx[1], stop_after=2,
            )
            blk_neg = _find_blocking_obstacles_for_dir(
                f_idx, -tdir, obs_pool, ctx[8], ctx[9], ctx[2],
                min(0.3 * geom.model_diag, 220.0), 2.0, ctx[0], ctx[1], stop_after=2,
            )
            if len(blk_neg) < len(blk_pos):
                tdir = -tdir

        name_l = f"{fu.part_no} {fu.step_name}".lower()
        kind: Literal["bolt", "clip", "weld", "press", "friction", "heuristic"] = (
            "bolt"
            if any(k in name_l for k in ("bolt", "screw", "nut", "stud", "washer"))
            else "clip"
            if any(k in name_l for k in ("clip", "snap", "latch"))
            else "press"
            if any(k in name_l for k in ("pin", "dowel", "rivet"))
            else "heuristic"
        )
        joints.append(
            JointSpec(
                joint_id=jid,
                kind=kind,
                fastener_unit_id=fu.id,
                part_no=fu.part_no,
                host_unit_id=hu.id,
                host_part_no=hu.part_no,
                mate_unit_ids=[units[m].id for m in host_cands[1:3]],
                count=1,
                tool_access_dir=[round(float(v), 4) for v in tdir],
                confirmed=(gkey in confirmed_groups),
                group_key=gkey,
            )
        )
    return joints


def _build_trap_graph(
    units: list[AssemblyNode],
    ctx,
    tiers: list[int],
    tolerance_mm: float,
    time_budget_s: float = 3.5,
) -> tuple[dict[int, set[int]], dict[int, set[int]], dict[int, int]]:
    """
    Build bbox-pruned directed trap graph: A -> B when placing A blocks B on open cardinal paths.
    Excludes TIER_BASE parts from closing-part candidacy so floor frames don't masquerade as closures.
    Returns `(traps, trapped_by, closing_part_by_tier)`.
    """
    mesh_cache, intersector_cache, boxes, _c, geom, _adj, _eb, _en, pts_list, unit_leaf_records, _pax = ctx
    n = len(units)
    traps: dict[int, set[int]] = {i: set() for i in range(n)}
    trapped_by: dict[int, set[int]] = {i: set() for i in range(n)}
    if n <= 1:
        return traps, trapped_by, {}

    t0 = time.time()
    axes_6 = [
        np.array([0.0, 1.0, 0.0]),
        np.array([1.0, 0.0, 0.0]),
        np.array([-1.0, 0.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        np.array([0.0, 0.0, -1.0]),
        np.array([0.0, -1.0, 0.0]),
    ]
    pad = max(5.0, tolerance_mm * 2.5)
    for b_idx in range(n):
        if time.time() - t0 > time_budget_s:
            break
        b0, b1 = boxes[b_idx]
        cand_obs: set[int] = set()
        for a_idx in range(n):
            if a_idx == b_idx:
                continue
            a0, a1 = boxes[a_idx]
            ov_xy = (a1[0] >= b0[0] - pad and a0[0] <= b1[0] + pad) and (a1[1] >= b0[1] - pad and a0[1] <= b1[1] + pad)
            ov_xz = (a1[0] >= b0[0] - pad and a0[0] <= b1[0] + pad) and (a1[2] >= b0[2] - pad and a0[2] <= b1[2] + pad)
            ov_yz = (a1[1] >= b0[1] - pad and a0[1] <= b1[1] + pad) and (a1[2] >= b0[2] - pad and a0[2] <= b1[2] + pad)
            if ov_xy or ov_xz or ov_yz:
                cand_obs.add(a_idx)
        for d in axes_6:
            blks = _find_blocking_obstacles_for_dir(
                b_idx, d, cand_obs, pts_list, unit_leaf_records, boxes,
                geom.model_diag, tolerance_mm, mesh_cache, intersector_cache, stop_after=6,
            )
            for a_idx in blks:
                # Only count traps where A is non-base or traps an inner/deck/same-phase sibling
                if tiers[a_idx] == TIER_BASE:
                    continue
                traps[a_idx].add(b_idx)
                trapped_by[b_idx].add(a_idx)

    closing_by_tier: dict[int, int] = {}
    by_tier: dict[int, list[int]] = {}
    for i, t in enumerate(tiers):
        if t != TIER_BASE:
            by_tier.setdefault(t, []).append(i)
    for t, cands in by_tier.items():
        best = max(cands, key=lambda i: (len(traps[i]), geom.units[i].volume, -i))
        if len(traps[best]) >= 2:
            closing_by_tier[t] = best

    return traps, trapped_by, closing_by_tier


_PHASE_BY_TIER: dict[int, int] = {
    TIER_BASE: 0,
    TIER_UPRIGHT: 1,
    TIER_DECK: 1,
    TIER_INNER: 2,
    TIER_PANEL: 3,
    TIER_DOOR: 3,
}


_BLOCKING_GRAPH_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()


def _build_blocking_graph(units, ctx, holders, tolerance_mm: float, max_units: int = 160) -> dict:
    """26-direction blocking graph over top-level units (report-only; no solver effect).

    Reuses CANDIDATE_DIRS (the same 26 directions the solver tests) via
    _find_blocking_obstacles_for_dir against the full assembly. For each unit b we
    record, per direction, which other units block b's straight-line approach.

    Forced precedence (disjunctive minimum-blocker rule): for each b, take the
    direction(s) with the fewest distinct blockers. If that minimum is 1-2 parts
    and none of them is a gravity holder of b, emit soft edges "b before blocker".
    This captures the closing-upright case (different parts block different axes)
    that a strict all-directions intersection rule would miss.

    Deadlock SCCs are computed (iterative Tarjan) ONLY over these necessary
    forced edges: a cycle among necessary edges cannot be ordered by straight
    moves. Scope guard: above `max_units` the build is skipped and flagged
    incomplete rather than silently truncated.
    """
    n = len(units)
    if n < 2 or n > max_units:
        return {"complete": False, "reason": f"skipped (n={n}, max={max_units})",
                "forced_precedence": [], "deadlock_sccs": [], "blocking": {},
                "onion_layers": [], "unit_layer": {}, "non_separable_groups": []}
    try:
        (mesh_cache, intersector_cache, boxes, _centers, geom, _adj, _enclosed_by,
         _encloses, pts_list, unit_leaf_records, _principal_axes) = ctx
    except Exception:
        return {"complete": False, "reason": "unsupported solver context",
                "forced_precedence": [], "deadlock_sccs": [], "blocking": {},
                "onion_layers": [], "unit_layer": {}, "non_separable_groups": []}

    holders_sig = tuple(tuple(sorted(h or ())) for h in holders) if holders is not None else ()
    bg_key = (id(geom), round(float(tolerance_mm), 4), tuple(u.id for u in units), holders_sig, max_units)
    with _EXPOSURE_CACHE_LOCK:
        cached_bg = _BLOCKING_GRAPH_CACHE.get(bg_key)
        if cached_bg is not None:
            _BLOCKING_GRAPH_CACHE.move_to_end(bg_key)
            return cached_bg

    dir_labels = ["+X", "-X", "+Y", "-Y", "+Z", "-Z"] + [f"d{i}" for i in range(6, len(CANDIDATE_DIRS))]
    blocking: dict[str, dict[str, list[str]]] = {lab: {} for lab in dir_labels}
    forced: list[list] = []
    forced_adj: dict[int, set[int]] = {i: set() for i in range(n)}
    all_idx = set(range(n))

    for bi, b in enumerate(units):
        holders_b = set(holders[bi] or set()) if holders is not None and bi < len(holders) else set()
        best_count: Optional[int] = None
        best_blockers: set[int] = set()
        for di, d in enumerate(CANDIDATE_DIRS):
            blockers = _find_blocking_obstacles_for_dir(
                bi, np.asarray(d, dtype=np.float64), all_idx, pts_list,
                unit_leaf_records, boxes, geom.model_diag, tolerance_mm,
                mesh_cache, intersector_cache, stop_after=6,
            )
            bset = {int(x) for x in blockers}
            blocking[dir_labels[di]][b.id] = sorted(units[j].id for j in bset)
            if best_count is None or len(bset) < best_count:
                best_count = len(bset)
                best_blockers = set(bset)
        # Minimum-blocker forced edges (1-2 blockers, none a gravity holder of b).
        if best_count in (1, 2) and not (best_blockers & holders_b):
            for aj in sorted(best_blockers):
                if aj == bi:
                    continue
                forced.append([b.id, units[aj].id, "min_blocker"])
                forced_adj[bi].add(aj)

    # Iterative Tarjan SCC over necessary forced edges only.
    index_counter = [0]
    indices_t: dict[int, int] = {}
    lowlink: dict[int, int] = {}
    onstack: set[int] = set()
    stack: list[int] = []
    sccs: list[list[int]] = []

    def _strongconnect(root: int) -> None:
        work = [(root, iter(sorted(forced_adj.get(root, ()))))]
        indices_t[root] = lowlink[root] = index_counter[0]
        index_counter[0] += 1
        stack.append(root)
        onstack.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in indices_t:
                    indices_t[w] = lowlink[w] = index_counter[0]
                    index_counter[0] += 1
                    stack.append(w)
                    onstack.add(w)
                    work.append((w, iter(sorted(forced_adj.get(w, ())))))
                    advanced = True
                    break
                elif w in onstack:
                    lowlink[v] = min(lowlink[v], indices_t[w])
            if advanced:
                continue
            work.pop()
            if work:
                p = work[-1][0]
                lowlink[p] = min(lowlink[p], lowlink[v])
            if lowlink[v] == indices_t[v]:
                comp: list[int] = []
                while True:
                    w = stack.pop()
                    onstack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) >= 2:
                    sccs.append(sorted(comp))

    for start in range(n):
        if start not in indices_t:
            _strongconnect(start)

    deadlock_sccs = [[units[i].id for i in comp] for comp in sorted(sccs, key=lambda c: units[c[0]].id if c else "")]

    # NDBG Onion-Peeling Layers (STAAT / Archimedes / US6725184):
    # Iteratively peel units that have at least one straight-line collision-free
    # direction against the remaining assembly. Stalled remainder = non-separable core.
    remaining_ids: set[str] = {u.id for u in units}
    onion_layers: list[list[str]] = []
    unit_layer: dict[str, int] = {}
    layer_idx = 0
    while remaining_ids:
        peeled = [
            uid for uid in sorted(remaining_ids)
            if any(len(set(blocking[dl].get(uid, ())) & remaining_ids) == 0 for dl in dir_labels)
        ]
        if not peeled:
            break
        onion_layers.append(peeled)
        for uid in peeled:
            unit_layer[uid] = layer_idx
        remaining_ids -= set(peeled)
        layer_idx += 1

    non_separable_groups: list[list[str]] = []
    if remaining_ids:
        # Partition stalled core into connected blocking components and merge into deadlock_sccs
        undir: dict[str, set[str]] = {uid: set() for uid in remaining_ids}
        for uid in remaining_ids:
            unit_layer[uid] = layer_idx
            for dl in dir_labels:
                for blk_id in blocking[dl].get(uid, ()):
                    if blk_id in remaining_ids and blk_id != uid:
                        undir[uid].add(blk_id)
                        undir[blk_id].add(uid)
        seen_core: set[str] = set()
        for uid in sorted(remaining_ids):
            if uid in seen_core:
                continue
            comp_ids: list[str] = []
            q_core = [uid]
            seen_core.add(uid)
            while q_core:
                cur_id = q_core.pop()
                comp_ids.append(cur_id)
                for nb_id in sorted(undir.get(cur_id, ())):
                    if nb_id not in seen_core:
                        seen_core.add(nb_id)
                        q_core.append(nb_id)
            comp_ids.sort()
            non_separable_groups.append(comp_ids)
            if len(comp_ids) >= 2 and comp_ids not in deadlock_sccs:
                deadlock_sccs.append(comp_ids)

    bg_out = {
        "complete": True,
        "reason": "",
        "forced_precedence": forced,
        "deadlock_sccs": deadlock_sccs,
        "blocking": blocking,
        "onion_layers": onion_layers,
        "unit_layer": unit_layer,
        "non_separable_groups": non_separable_groups,
    }
    with _EXPOSURE_CACHE_LOCK:
        _BLOCKING_GRAPH_CACHE[bg_key] = bg_out
        if len(_BLOCKING_GRAPH_CACHE) > 16:
            _BLOCKING_GRAPH_CACHE.popitem(last=False)
    return bg_out


def _settings_fingerprint(units, tolerance_mm: float, up_axis: str, granularity: str,
                          suppressed_ids, category_profile: str, fastener_order: str,
                          confirmed_joint_ids, fit_tolerance_mm: float = 0.3,
                          anchor_unit_id: Optional[str] = None,
                          anchor_instance_path: Optional[str] = None,
                          build_axis: Optional[list[float]] = None) -> dict:
    """Full settings fingerprint for test-only JSON caches (any change invalidates)."""
    bbox_sig = tuple(
        (u.id,
         tuple(round(float(v), 3) for v in (u.bbox.min if u.bbox else [0.0, 0.0, 0.0])),
         tuple(round(float(v), 3) for v in (u.bbox.max if u.bbox else [0.0, 0.0, 0.0])))
        for u in units[:48]
    )
    return {
        "sequencer_version": SEQUENCER_VERSION,
        "up_axis": up_axis,
        "build_axis": [round(float(x), 4) for x in build_axis] if build_axis else None,
        "tolerance_mm": round(float(tolerance_mm), 4),
        "fit_tolerance_mm": round(float(fit_tolerance_mm), 4),
        "anchor_unit_id": anchor_unit_id,
        "anchor_instance_path": anchor_instance_path,
        "bbox_sig": [list(x) for x in bbox_sig],
        "unit_count": len(units),
        "unit_ids": [u.id for u in units],
        "granularity": granularity,
        "suppressed_ids": sorted(suppressed_ids or []),
        "category_profile": category_profile,
        "fastener_order": fastener_order,
        "confirmed_joint_ids": sorted(confirmed_joint_ids or []),
    }


def _load_or_build_model_analysis(units, ctx, holders, cache_dir: Path, file_hash: str,
                                  tolerance_mm: float = 2.0, up_axis: str = "+Y",
                                  granularity: str = "units", suppressed_ids=None,
                                  category_profile: str = "generic",
                                  fastener_order: str = "after_host",
                                  confirmed_joint_ids=None,
                                  force_refresh: bool = False) -> dict:
    """Test-only loader for cache/<hash>/model_analysis.json (never used by production).

    On fingerprint match the JSON is returned as-is (no ray-casting); otherwise the
    blocking graph + exposures are rebuilt and persisted via atomic_write_text.
    """
    fingerprint = _settings_fingerprint(units, tolerance_mm, up_axis, granularity,
                                         suppressed_ids, category_profile, fastener_order,
                                         confirmed_joint_ids)
    target = Path(cache_dir) / file_hash / "model_analysis.json"
    if not force_refresh and target.exists():
        try:
            cached = json.loads(target.read_text(encoding="utf-8"))
            if cached.get("cache_key") == fingerprint:
                return cached
        except Exception:
            pass
    bg = _build_blocking_graph(units, ctx, holders, tolerance_mm)
    exposures = _compute_unit_exposures(units, ctx, tolerance_mm)
    payload = {
        "cache_key": fingerprint,
        "complete": bool(bg.get("complete")),
        "forced_precedence": bg.get("forced_precedence") or [],
        "deadlock_sccs": bg.get("deadlock_sccs") or [],
        "blocking_6dir": bg.get("blocking") or {},
        "exposures": {units[i].id: round(float(exposures[i]), 4) for i in range(len(units))},
    }
    try:
        atomic_write_text(target, json.dumps(payload))
    except Exception:
        pass
    return payload


def _load_or_build_routes_benchmark(cache_dir: Path, file_hash: str, strategy_id: str,
                                    fingerprint: dict, builder: Callable[[], dict],
                                    force_refresh: bool = False) -> dict:
    """Test-only per-strategy route cache: one file per strategy (atomic writes).

    Concurrent runs therefore cannot lose another strategy's entry. The builder
    callback produces the route payload; production endpoints never read these files.
    """
    target = Path(cache_dir) / file_hash / f"routes_{strategy_id}.json"
    if not force_refresh and target.exists():
        try:
            cached = json.loads(target.read_text(encoding="utf-8"))
            if cached.get("cache_key") == fingerprint and cached.get("strategy_id") == strategy_id:
                return cached
        except Exception:
            pass
    payload = dict(builder() or {})
    payload["cache_key"] = fingerprint
    payload["strategy_id"] = strategy_id
    try:
        atomic_write_text(target, json.dumps(payload))
    except Exception:
        pass
    return payload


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


def _is_part_supported_in_pool(
    u_idx: int,
    placed_prior: set[int],
    prior_in_step: set[int],
    anchored_avail: set[int],
    holders: list[set[int]],
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
) -> tuple[bool, set[int], bool]:
    """
    Shared physical support predicate used identically by solver, Rung 2, and `validate_manual_sequence`.
    Returns `(is_supported, missing_holders, is_floating)`.
    """
    avail = placed_prior | prior_in_step
    missing_holders = holders[u_idx] - avail
    is_floating = bool(placed_prior and not geom.units[u_idx].is_grounded and u_idx not in anchored_avail)
    is_supported = (len(missing_holders) == 0) and (not is_floating)
    if is_supported and placed_prior and not geom.units[u_idx].is_grounded and not holders[u_idx]:
        placed_anchored = anchored_avail & avail
        if placed_anchored and not (set(adj.get(u_idx, [])) & placed_anchored):
            is_supported = False
            is_floating = True
    return is_supported, missing_holders, is_floating


def _check_part_feasibility(
    u_idx: int,
    rdir: np.ndarray,
    placed_prior: set[int],
    prior_in_step: set[int],
    anchored_avail: set[int],
    holders: list[set[int]],
    geom: _AssemblyGeomSummary,
    pts_list: list[np.ndarray],
    unit_leaf_records: list[list[tuple[np.ndarray, np.ndarray, np.ndarray, Optional[str]]]],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    tolerance_mm: float,
    mesh_cache: dict[str, trimesh.Trimesh],
    intersector_cache: dict[str, object],
    stop_after: Optional[int] = None,
    adj: Optional[dict[int, list[int]]] = None,
) -> tuple[bool, set[int], bool, list[int], list[int]]:
    """
    Shared physical feasibility check called by both strategy solvers and `validate_manual_sequence`.
    Returns: `(is_supported, missing_holders, is_floating, prior_blockers, intra_blockers)`.
    """
    if adj is not None:
        is_supported, missing_holders, is_floating = _is_part_supported_in_pool(
            u_idx, placed_prior, prior_in_step, anchored_avail, holders, geom, adj
        )
    else:
        avail = placed_prior | prior_in_step
        missing_holders = holders[u_idx] - avail
        is_floating = bool(placed_prior and not geom.units[u_idx].is_grounded and u_idx not in anchored_avail)
        is_supported = (len(missing_holders) == 0) and (not is_floating)

    prior_blockers = _find_blocking_obstacles_for_dir(
        u_idx,
        rdir,
        placed_prior,
        pts_list,
        unit_leaf_records,
        boxes,
        geom.model_diag,
        tolerance_mm,
        mesh_cache,
        intersector_cache,
        stop_after=stop_after,
    )
    intra_blockers = (
        _find_blocking_obstacles_for_dir(
            u_idx,
            rdir,
            prior_in_step,
            pts_list,
            unit_leaf_records,
            boxes,
            geom.model_diag,
            tolerance_mm,
            mesh_cache,
            intersector_cache,
            stop_after=stop_after,
        )
        if prior_in_step
        else []
    )
    return is_supported, missing_holders, is_floating, prior_blockers, intra_blockers


def _compute_root_cause_triage(
    raw_diags: list[dict],
    knock_on_override: Optional[dict[str, int]] = None,
) -> list[dict]:
    """
    Group raw step diagnostics into deduplicated root-cause issues with severity,
    named blockers, knock-on counts, and actionable remediation hints.
    """
    if not raw_diags:
        return []

    grouped: dict[tuple[str, str, tuple[str, ...]], dict] = {}
    blocked_part_nos_all: list[str] = []
    for d in raw_diags:
        if d.get("severity") != "info":
            blocked_part_nos_all.extend(d.get("blocked_by") or [])

    for d in raw_diags:
        kind = d.get("kind", "interlock")
        pno = d.get("part_no", "")
        bnames = tuple(d.get("blocked_by") or [])
        bids = list(d.get("blocked_by_ids") or [])
        confidence = d.get("confidence")
        if confidence not in {"confirmed", "heuristic", "guessed"}:
            confidence = (
                "confirmed"
                if kind in {"coverage", "process"}
                else "heuristic"
                if kind in {"support", "interlock", "intra_step"}
                else "guessed"
            )
        key = (pno, kind, bnames)
        if key not in grouped:
            sev = d.get("severity")
            if not sev:
                sev = "error" if kind == "support" else "warning"
            grouped[key] = {
                "issue_id": f"{kind}:{pno}:{','.join(bnames) or 'none'}",
                "severity": sev,
                "kind": kind,
                "confidence": confidence,
                "step_number": int(d.get("step_number", 1)),
                "unit_id": d.get("unit_id", ""),
                "part_no": pno,
                "blocked_by": list(bnames),
                "blocked_by_ids": bids,
                "knock_on_count": 0,
                "instance_count": 1,
                "message": d.get("message", ""),
                "suggestion": d.get("suggestion", ""),
                "can_accept_manual": bool(d.get("can_accept_manual", kind == "interlock" and sev != "info")),
                "manual_reason": d.get("manual_reason"),
            }
        else:
            grouped[key]["instance_count"] += 1
            confidence_rank = {"confirmed": 0, "heuristic": 1, "guessed": 2}
            if confidence_rank[confidence] > confidence_rank[grouped[key]["confidence"]]:
                grouped[key]["confidence"] = confidence
            if int(d.get("step_number", 9999)) < grouped[key]["step_number"]:
                grouped[key]["step_number"] = int(d["step_number"])

    issues = list(grouped.values())
    for item in issues:
        pno = item["part_no"]
        if item["severity"] != "info" and pno:
            if knock_on_override is not None:
                item["knock_on_count"] = int(knock_on_override.get(pno, 0))
            else:
                item["knock_on_count"] = sum(
                    1
                    for other in issues
                    if other is not item
                    and other["severity"] != "info"
                    and pno in (other.get("blocked_by") or [])
                )

    sev_rank = {"error": 0, "warning": 1, "info": 2}
    issues.sort(
        key=lambda x: (
            sev_rank.get(x["severity"], 1),
            -x["knock_on_count"],
            x["step_number"],
            x["part_no"],
        )
    )
    return issues


def _apply_sequence_constraints(
    units: list[AssemblyNode],
    holders: list[set[int]],
    holds: list[set[int]],
    constraints: list[SequenceConstraint],
) -> list[set[int]]:
    """Apply user ordering rules to the physical support DAG and return co-batch groups."""
    def resolve(reference: str) -> set[int]:
        matches: set[int] = set()
        for idx, unit in enumerate(units):
            candidates = {unit.id, unit.part_no, unit.step_name, unit.instance_path or ""}
            candidates.update(
                value
                for leaf in _collect_leaves(unit)
                for value in (leaf.id, leaf.part_no, leaf.step_name, leaf.instance_path or "")
            )
            if reference in candidates:
                matches.add(idx)
        if not matches:
            raise ValueError(f"Sequence constraint reference '{reference}' does not match any assembly unit.")
        return matches

    work_holders = [set(s) for s in holders]
    work_holds = [set(s) for s in holds]
    grouped_units: list[set[int]] = []
    for constraint in constraints:
        if constraint.kind == "before":
            earlier = resolve(constraint.a_part_or_unit or "")
            later = resolve(constraint.b_part_or_unit or "")
            if earlier & later:
                raise ValueError("A 'before' rule cannot refer to overlapping parts or units.")
            for earlier_idx in earlier:
                for later_idx in later:
                    work_holds[earlier_idx].add(later_idx)
                    work_holders[later_idx].add(earlier_idx)
        elif constraint.kind == "last":
            last_units = set().union(*(resolve(reference) for reference in constraint.unit_or_part_nos))
            for earlier_idx in range(len(units)):
                if earlier_idx in last_units:
                    continue
                for last_idx in last_units:
                    work_holds[earlier_idx].add(last_idx)
                    work_holders[last_idx].add(earlier_idx)
        else:
            group_units = set().union(*(resolve(reference) for reference in constraint.unit_or_part_nos))
            if len(group_units) < 2:
                raise ValueError("A 'keep together' rule must match at least two distinct assembly units.")
            grouped_units.append(group_units)

    indegree = [len(edges) for edges in work_holders]
    ready = deque(idx for idx, degree in enumerate(indegree) if degree == 0)
    visited = 0
    while ready:
        current = ready.popleft()
        visited += 1
        for dependent in work_holds[current]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
    if visited != len(units):
        raise ValueError("Sequence constraints conflict with physical support requirements (cycle detected).")

    for i in range(len(units)):
        holders[i] = work_holders[i]
        holds[i] = work_holds[i]
    return grouped_units


def _apply_constraints_safe(
    units: list[AssemblyNode],
    holders: list[set[int]],
    holds: list[set[int]],
    constraints: list[SequenceConstraint],
) -> tuple[list[set[int]], list[str]]:
    """Apply constraints one-by-one without polluting `holders`/`holds` on stale/cyclic rules."""
    grouped: list[set[int]] = []
    warnings: list[str] = []
    for c in constraints:
        try:
            g = _apply_sequence_constraints(units, holders, holds, [c])
            grouped.extend(g)
        except ValueError as exc:
            warnings.append(str(exc))
    return grouped, warnings


def _coalesce_grouped_steps(
    steps: list[list[tuple[int, np.ndarray, bool]]],
    grouped_units: list[set[int]],
) -> list[list[tuple[int, np.ndarray, bool]]]:
    """Keep constrained units together without changing their solved assembly order."""
    out = steps
    for members in grouped_units:
        positions = [
            idx
            for idx, step in enumerate(out)
            if any(unit_idx in members for unit_idx, _, _ in step)
        ]
        if len(positions) < 2:
            continue
        first, last = positions[0], positions[-1]
        merged = [item for step in out[first : last + 1] for item in step]
        out = out[:first] + [merged] + out[last + 1 :]
    return out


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
        for bmin, bmax, inv_mat, mid in unit_leaf_records[j]:
            if not _swept_ray_hits_aabb(pts, d, bmin, bmax, max_dist, margin=margin, contact_eps=contact_eps):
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
            if stop_after is not None and len(blockers) > stop_after:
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


def classify_unit_role(
    unit: AssemblyNode,
    model_min: Optional[np.ndarray] = None,
    model_max: Optional[np.ndarray] = None,
    median_vol: float = 1.0,
    contact_degree: int = 0,
    up_axis: UpAxisChoice = "+Y",
) -> tuple[int, str, str, float]:
    """
    Pure-geometry single-unit role classifier (no part names/prefixes/fixed axes).
    Returns (tier, tag, role_label, confidence).
    """
    up_vec = _up_vector(up_axis)
    h1, h2, u_ax = _orthonormal_basis(up_vec)
    bmin, bmax = _unit_bbox(unit)
    corners = _bbox_corners(bmin, bmax)
    u_vals = corners @ u_ax
    h1_vals = corners @ h1
    h2_vals = corners @ h2
    u_span = max(1e-3, float(u_vals.max() - u_vals.min()))
    h_span = max(1e-3, float(np.hypot(h1_vals.max() - h1_vals.min(), h2_vals.max() - h2_vals.min())))
    dims = sorted(float(x) for x in np.maximum(1e-3, bmax - bmin))

    if model_min is not None and model_max is not None:
        m_corners = _bbox_corners(model_min, model_max)
        m_u = m_corners @ u_ax
        m_h = max(1e-3, float(m_u.max() - m_u.min()))
        rel_bottom = float(u_vals.min() - m_u.min()) / m_h
        rel_top = float(u_vals.max() - m_u.min()) / m_h
        if rel_bottom <= 0.05 and h_span >= u_span:
            return TIER_BASE, "base", _TIER_ROLE_LABELS[TIER_BASE], 0.88
        if u_span > min(float(h1_vals.max() - h1_vals.min()), float(h2_vals.max() - h2_vals.min())) and rel_bottom <= 0.15:
            return TIER_UPRIGHT, "upright", _TIER_ROLE_LABELS[TIER_UPRIGHT], 0.82
        if dims[0] < dims[1] and rel_top >= 0.95:
            return TIER_DOOR if unit.node_type == "subassembly" else TIER_PANEL, "outer", _TIER_ROLE_LABELS[TIER_PANEL], 0.80
        if u_span <= dims[1]:
            return TIER_DECK, "deck", _TIER_ROLE_LABELS[TIER_DECK], 0.78

    if unit.node_type == "subassembly":
        return TIER_DOOR, "door", _TIER_ROLE_LABELS[TIER_DOOR], 0.75
    return TIER_INNER, "inner", _TIER_ROLE_LABELS[TIER_INNER], 0.70


def _auto_step_name_and_notes(
    step_num: int,
    tier: int,
    any_blocked: bool = False,
) -> tuple[str, str]:
    """Generate descriptive step title & notes purely from geometric structural tier."""
    short_title, base_note = _TIER_TITLES.get(tier, _TIER_TITLES[TIER_INNER])
    title = f"Step {step_num} - {short_title}"
    notes = f"PRELIMINARY: {base_note}"
    if any_blocked:
        notes += " [Warning: clearance interlock detected; verify installation path.]"
    return title, notes


def _prepare_solver_context(
    units: list[AssemblyNode],
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    contact_tol_mm: float,
    up_vec: np.ndarray,
    cache_cg: bool = True,
):
    mesh_cache: dict[str, trimesh.Trimesh] = {}
    intersector_cache: dict[str, object] = {}
    mesh_dir = cache_dir / file_hash / "meshes"
    for mesh_id in glb_files:
        p = mesh_dir / f"{mesh_id}.glb"
        if p.exists():
            try:
                scene_or_mesh = trimesh.load(str(p), force="mesh")
                if isinstance(scene_or_mesh, trimesh.Trimesh):
                    proxy = decimate_mesh_to(scene_or_mesh, 2500, max_reduction=0.995)
                    mesh_cache[mesh_id] = proxy
                    intersector_cache[mesh_id] = _build_intersector(proxy)
            except Exception:
                pass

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
    cg_path = cache_dir / file_hash / "contact_graph.json"
    unit_ids_hash = hashlib.md5(",".join(u.id for u in units).encode("utf-8")).hexdigest()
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
                and len(raw_cg.get("adj", {})) == len(units)
            ):
                adj = {int(k): v for k, v in raw_cg["adj"].items()}
        except Exception:
            adj = None

    if adj is None:
        raw_adj = build_contact_graph(units, tol_mm=contact_tol_mm)
        adj = _refine_contact_graph_with_meshes(raw_adj, unit_leaf_records, intersector_cache, contact_tol_mm)
        if cache_cg:
            atomic_write_text(
                cg_path,
                json.dumps(
                    {
                        "parser_version": PARSER_VERSION,
                        "refined": True,
                        "mesh_count": len(intersector_cache),
                        "tol_mm": contact_tol_mm,
                        "unit_ids_hash": unit_ids_hash,
                        "adj": {str(k): v for k, v in adj.items()},
                    }
                ),
            )

    geom = _extract_geometry(units, boxes, up_vec, contact_tol_mm)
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


def _compute_step_explode_distances(
    group: list[tuple[int, np.ndarray, bool]],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    placed_boxes: list[tuple[np.ndarray, np.ndarray]],
    model_diag: float,
    tolerance_mm: float,
) -> list[float]:
    """
    Compute non-overlapping explode distances for parts in a step so each part clears
    previously placed geometry along `remove_dir` and never overlaps sibling parts in the step.
    """
    base_margin = max(tolerance_mm * 2.0, 0.12 * model_diag)
    placed_corners = (
        np.vstack([_bbox_corners(b0, b1) for b0, b1 in placed_boxes]) if placed_boxes else None
    )
    step_exploded_boxes: list[tuple[np.ndarray, np.ndarray]] = []
    dists: list[float] = []

    for idx, rdir, _ in group:
        bmin, bmax = boxes[idx]
        p_corners = _bbox_corners(bmin, bmax)
        p_proj = p_corners @ rdir
        p_min_p, p_max_p = float(p_proj.min()), float(p_proj.max())

        if placed_corners is None:
            dist = max(tolerance_mm * 2.0, 0.08 * model_diag)
        else:
            env_max = float((placed_corners @ rdir).max())
            clearance = max(0.0, env_max - p_min_p)
            dist = min(clearance + base_margin, 0.45 * model_diag)
            dist = max(dist, base_margin)

        # Shift outward along rdir if this exploded box overlaps any placed or sibling exploded box
        for _ in range(len(step_exploded_boxes) + 2):
            eb0 = bmin + dist * rdir
            eb1 = bmax + dist * rdir
            conflict = None
            for sb0, sb1 in step_exploded_boxes:
                if _boxes_overlap(eb0, eb1, sb0, sb1, tolerance_mm):
                    conflict = (sb0, sb1)
                    break
            if conflict is None:
                for pb0, pb1 in placed_boxes:
                    if _boxes_overlap(eb0, eb1, pb0, pb1, tolerance_mm * 0.5):
                        conflict = (pb0, pb1)
                        break
            if conflict is None:
                break
            c_proj = float((_bbox_corners(conflict[0], conflict[1]) @ rdir).max())
            needed = (c_proj - p_min_p) + tolerance_mm * 2.0
            if needed <= dist + 1e-3:
                dist += max(tolerance_mm * 2.0, (p_max_p - p_min_p) * 0.5 + tolerance_mm)
            else:
                dist = needed

        dist = round(max(tolerance_mm, dist), 1)
        step_exploded_boxes.append((bmin + dist * rdir, bmax + dist * rdir))
        dists.append(dist)

    return dists


def _partition_assembly_steps(
    assembly_order: list[tuple[int, np.ndarray, bool]],
    tiers: list[int],
    min_parts_per_step: int,
    max_parts_per_step: int,
) -> list[list[tuple[int, np.ndarray, bool]]]:
    """
    Partition an ordered assembly sequence into steps that:
      - Preserve strict tier-monotone order with zero backtracking.
      - Respect [min_parts_per_step, max_parts_per_step] whenever total parts permit.
      - Split large tiers balancedly so no tiny 1-2 part tail steps bloat PDF output.
    """
    if not assembly_order:
        return []
    step_max = max(1, int(max_parts_per_step))
    step_min = max(1, min(int(min_parts_per_step), step_max))

    # Build contiguous runs grouped by tier
    runs: list[list[tuple[int, np.ndarray, bool]]] = []
    cur_tier: Optional[int] = None
    for item in assembly_order:
        t = tiers[item[0]]
        if not runs or t != cur_tier:
            runs.append([item])
            cur_tier = t
        else:
            runs[-1].append(item)

    # Coalesce runs smaller than step_min (when total items >= step_min) while preserving order
    if len(assembly_order) >= step_min:
        changed = True
        while changed and len(runs) > 1:
            changed = False
            for idx in range(len(runs)):
                if len(runs[idx]) >= step_min:
                    continue
                need = step_min - len(runs[idx])
                # First run (e.g. single base part): borrow head of next run or merge
                if idx == 0:
                    nxt = runs[1]
                    if len(nxt) >= step_min + need:
                        runs[0].extend(nxt[:need])
                        del nxt[:need]
                    else:
                        runs[0].extend(nxt)
                        runs.pop(1)
                    changed = True
                    break
                # Last run (e.g. 2 final doors): borrow tail of previous run or merge
                if idx == len(runs) - 1:
                    prv = runs[-2]
                    if len(prv) >= step_min + need:
                        runs[-1] = prv[-need:] + runs[-1]
                        del prv[-need:]
                    else:
                        prv.extend(runs[-1])
                        runs.pop()
                    changed = True
                    break
                # Interior small run: prefer merging into or borrowing from adjacent run
                prv, nxt = runs[idx - 1], runs[idx + 1]
                if len(prv) + len(runs[idx]) <= step_max:
                    prv.extend(runs[idx])
                    runs.pop(idx)
                elif len(runs[idx]) + len(nxt) <= step_max:
                    runs[idx].extend(nxt)
                    runs.pop(idx + 1)
                elif len(nxt) >= step_min + need:
                    runs[idx].extend(nxt[:need])
                    del nxt[:need]
                elif len(prv) >= step_min + need:
                    runs[idx] = prv[-need:] + runs[idx]
                    del prv[-need:]
                else:
                    prv.extend(runs[idx])
                    runs.pop(idx)
                changed = True
                break

    # Balanced split for runs exceeding step_max so every step stays in [step_min, step_max]
    steps_indices: list[list[tuple[int, np.ndarray, bool]]] = []
    for run in runs:
        total = len(run)
        if total <= step_max:
            steps_indices.append(run)
            continue
        num_chunks = math.ceil(total / step_max)
        base_sz, rem = divmod(total, num_chunks)
        pos = 0
        for c_idx in range(num_chunks):
            sz = base_sz + (1 if c_idx < rem else 0)
            steps_indices.append(run[pos : pos + sz])
            pos += sz

    return steps_indices


def _classify_category_phases(
    units: list[AssemblyNode],
    tiers: list[int],
    profile: str,
    role_overrides: Optional[dict[str, str]] = None,
) -> list[int]:
    """Soft phase classification (0..5) tuned by selected assembly category profile; `role_overrides` win."""
    phases = list(tiers)
    if profile and profile != "generic":
        for i, u in enumerate(units):
            name = f"{u.part_no} {u.step_name}".lower()
            if profile == "electrical_panel":
                if any(k in name for k in ("chassis", "backplate", "back_plate", "base", "enclosure_body")):
                    phases[i] = 0
                elif any(k in name for k in ("din", "rail", "duct", "channel", "mounting")):
                    phases[i] = 1
                elif any(k in name for k in ("psu", "power", "plc", "breaker", "relay", "drive", "contactor", "xfmr")):
                    phases[i] = 2
                elif any(k in name for k in ("term", "conn", "harness", "wire", "cable", "busbar", "plug")):
                    phases[i] = 3
                elif any(k in name for k in ("door", "cover", "lid", "panel", "bezel")):
                    phases[i] = 5
            elif profile == "mechanical_frame":
                if tiers[i] == TIER_BASE or any(k in name for k in ("base", "weldment", "frame_bottom")):
                    phases[i] = 0
                elif tiers[i] == TIER_UPRIGHT or any(k in name for k in ("upright", "post", "column", "beam")):
                    phases[i] = 1
                elif tiers[i] == TIER_DECK or any(k in name for k in ("shelf", "deck", "plate", "bracket")):
                    phases[i] = 2
                elif any(k in name for k in ("shaft", "bearing", "gear", "motor", "pulley", "spindle")):
                    phases[i] = 3
                elif tiers[i] in (TIER_PANEL, TIER_DOOR) or any(k in name for k in ("guard", "cover", "door")):
                    phases[i] = 4
            elif profile == "enclosure":
                if tiers[i] == TIER_BASE:
                    phases[i] = 0
                elif tiers[i] == TIER_UPRIGHT:
                    phases[i] = 1
                elif tiers[i] in (TIER_DECK, TIER_INNER):
                    phases[i] = 2 if tiers[i] == TIER_DECK else 3
                elif tiers[i] == TIER_PANEL:
                    phases[i] = 4
                elif tiers[i] == TIER_DOOR:
                    phases[i] = 5
    if role_overrides:
        role_to_phase = {"base": 0, "upright": 1, "deck": 2, "inner": 3, "panel": 4, "door": 5}
        for i, u in enumerate(units):
            ov = role_overrides.get(u.id) or role_overrides.get(u.part_no)
            if ov is None:
                cands = [(k, v) for k, v in role_overrides.items() if u.id.startswith(k) or u.part_no.startswith(k) or u.step_name.startswith(k)]
                if cands:
                    ov = sorted(cands, key=lambda p: len(p[0]), reverse=True)[0][1]
            if ov in role_to_phase:
                phases[i] = role_to_phase[ov]
    return phases


_STRATEGY_LABELS: dict[str, str] = {
    "outside_in": "Reverse Disassembly",
    "bottom_up": "Bottom-Up",
    "inside_out": "Inside-Out",
    "subassembly_first": "Sub-assembly First",
    "axial_stack": "Axial Stack",
    "exposure_peel": "Exposure Peel",
    "line_sweep": "Line Sweep",
}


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
        shifted_pts = [p + d1 * shift_mag for p in pts_list]
        for l2, d2 in ortho:
            if abs(float(np.dot(d1, d2))) > 0.9:
                continue
            rem_blks = _find_blocking_obstacles_for_dir(
                idx, d2, obstacles, shifted_pts, unit_leaf_records, boxes,
                model_diag, tolerance_mm, mesh_cache, intersector_cache, stop_after=0,
            )
            if not rem_blks:
                return f"Shift {l1} (~{int(round(shift_mag))}mm) then install along {l2}"
    return None


def _split_intra_step_collisions(
    steps_indices: list[list[tuple[int, np.ndarray, bool]]],
    ctx,
    tolerance_mm: float,
    grouped_units: list[set[int]],
) -> list[list[tuple[int, np.ndarray, bool]]]:
    """Split steps whenever a part would collide with an earlier sibling in the same step (unless grouped together)."""
    mesh_cache, intersector_cache, boxes = ctx[0], ctx[1], ctx[2]
    geom, pts_list, unit_leaf_records = ctx[4], ctx[8], ctx[9]
    forced_same_group: dict[int, set[int]] = {}
    for grp in grouped_units:
        for u in grp:
            forced_same_group[u] = grp

    out_steps: list[list[tuple[int, np.ndarray, bool]]] = []
    for group in steps_indices:
        if len(group) <= 1:
            out_steps.append(group)
            continue
        cur_chunk: list[tuple[int, np.ndarray, bool]] = []
        prior_uids: set[int] = set()
        for item in group:
            u_idx, rdir, _ = item
            if prior_uids:
                same_grp = forced_same_group.get(u_idx, set())
                check_uids = prior_uids - same_grp
                if check_uids:
                    blks = _find_blocking_obstacles_for_dir(
                        u_idx,
                        rdir,
                        check_uids,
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
                        out_steps.append(cur_chunk)
                        cur_chunk = []
                        prior_uids = set()
            cur_chunk.append(item)
            prior_uids.add(u_idx)
        if cur_chunk:
            out_steps.append(cur_chunk)
    return out_steps


def _materialize_steps_from_order(
    assembly_order: list[tuple[int, np.ndarray, bool]],
    units: list[AssemblyNode],
    ctx,
    tiers: list[int],
    confs: list[float],
    fixed: set[int],
    min_parts_per_step: int,
    max_parts_per_step: int,
    tolerance_mm: float,
    grouped_units: list[set[int]],
    start_step_num: int,
    step_source: Literal["auto", "manual"],
) -> list[dict]:
    """Convert solved `(unit_idx, remove_dir, is_free)` assembly order into step dicts."""
    boxes, centers, geom = ctx[2], ctx[3], ctx[4]
    steps_indices = _partition_assembly_steps(
        assembly_order, tiers, min_parts_per_step, max_parts_per_step
    )
    steps_indices = _coalesce_grouped_steps(steps_indices, grouped_units)
    steps_indices = _split_intra_step_collisions(steps_indices, ctx, tolerance_mm, grouped_units)

    steps: list[dict] = []
    placed_boxes: list[tuple[np.ndarray, np.ndarray]] = [boxes[i] for i in fixed]

    for offset_idx, group in enumerate(steps_indices):
        s_num = start_step_num + offset_idx
        step_units = [units[i] for i, _, _ in group]
        any_blocked = any(not is_free for _, _, is_free in group)

        step_tiers = [tiers[i] for i, _, _ in group]
        dom_tier = (
            min(step_tiers)
            if TIER_BASE in step_tiers
            else max(set(step_tiers), key=lambda t: (step_tiers.count(t), t))
        )
        title, notes = _auto_step_name_and_notes(s_num, dom_tier, any_blocked=any_blocked)

        bom_counts: dict[tuple[str, str], dict] = {}
        for u in step_units:
            key = (u.part_no or u.step_name, u.step_name)
            if key not in bom_counts:
                bom_counts[key] = {
                    "part_no": u.part_no or u.step_name,
                    "qty": 0,
                    "step_name": u.step_name,
                    "node_type": "subassembly" if u.node_type == "subassembly" else "part",
                    "volume_mm3": round(float(u.volume_mm3), 3),
                }
            bom_counts[key]["qty"] += 1

        step_dists = _compute_step_explode_distances(
            group, boxes, placed_boxes, geom.model_diag, tolerance_mm
        )

        step_parts = []
        for (idx, rem_dir, is_free), dist in zip(group, step_dists):
            u = units[idx]
            pno = u.part_no or u.step_name
            rdir = [float(v) for v in rem_dir]
            norm_r = float(np.linalg.norm(rdir))
            if norm_r > 1e-8:
                rdir = [v / norm_r for v in rdir]

            leaf_ids = [l.id for l in _collect_leaves(u)]
            c = centers[idx]
            step_parts.append(
                {
                    "unit_id": u.id,
                    "leaf_ids": leaf_ids,
                    "part_no": pno,
                    "step_name": u.step_name,
                    "instance_path": u.instance_path,
                    "node_type": u.node_type,
                    "center": [round(float(v), 2) for v in c],
                    "remove_dir": [round(float(v), 4) for v in rdir],
                    "explode_dist": dist,
                    "collision_checked": True,
                    "collision_free": is_free,
                    "suggested": False,
                    "role": _TIER_ROLE_LABELS.get(tiers[idx], "Component"),
                    "confidence": round(float(confs[idx]), 2),
                    "explode_override": False,
                    "manual_insertion": False,
                    "manual_reason": None,
                }
            )

        for idx, _, _ in group:
            placed_boxes.append(boxes[idx])

        steps.append(
            {
                "step_number": s_num,
                "title": title,
                "notes": notes,
                "bom": list(bom_counts.values()),
                "parts": step_parts,
                "source": step_source,
            }
        )
    return steps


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
    phases = _classify_category_phases(units, tiers, category_profile, role_overrides=role_overrides)
    holders, holds = _build_support_dag(geom, adj, tiers, anchor_idx, tolerance_mm)
    grouped_units, _constraint_warns = _apply_constraints_safe(
        units, holders, holds, sequence_constraints or []
    )
    fasteners, fastener_hosts = _identify_fastener_hosts(units, geom, adj)
    pattern_groups = _build_spatial_pattern_groups(units, geom, adj, fasteners, fastener_hosts, active)
    # Merge non-conflicting spatial pattern groups into grouped_units so they stay in one step
    existing_grouped = {m for g in grouped_units for m in g}
    for pg in pattern_groups:
        if not (pg & existing_grouped):
            grouped_units.append(pg)
            existing_grouped.update(pg)
    if len(active) > 3:
        traps, _trapped_by, _closing = _build_trap_graph(
            units, ctx, tiers, tolerance_mm, time_budget_s=2.5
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
        _exposures = _compute_unit_exposures(units, ctx, tolerance_mm)
        _vols = [float(u.volume_mm3 or 0.0) for u in units]
        _max_vol = max(_vols) if _vols and max(_vols) > 0 else 1.0
        _effort_bias = [1.0 - (v / _max_vol) for v in _vols]
        try:
            _bg = _build_blocking_graph(units, ctx, holders, tolerance_mm)
            _unit_layer = dict(_bg.get("unit_layer") or {})
            _idx_by_id = {units[i].id: i for i in range(len(units))}
            _rem_snapshot = {i: set(holders[i] or set()) for i in range(len(units))}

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
                    stack2.extend(_rem_snapshot.get(cur, set()))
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
            pass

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
        features = {
            "reorient": reorient,
            "travel": travel,
            "top_down": top_down,
            "unheld": unheld,
            "exposure": exp_term,
            "fastener_bias": 0.0,
            "same_pattern_group": 0.0,
            "tool_clearance_margin": 0.0,
            "role_tier_delta": 0.0,
        }
        return score_candidate(features)

    def _soft_cost(
        u: int,
        prev_u: Optional[int] = None,
        prev_dir: Optional[np.ndarray] = None,
        placed_set: Optional[set[int]] = None,
        anchored_set: Optional[set[int]] = None,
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
            return (needs_anchor, fbias if fastener_order == "batch_end" else 0, -len(enclosed_by[u]), round(_exposures[u], 3), phys_c, fbias, round(g.u_mid, 2), units[u].id)
        if strategy_id == "subassembly_first":
            is_sub = 0 if (units[u].node_type == "subassembly" or g.is_grounded) else 1
            return (needs_anchor, fbias if fastener_order == "batch_end" else 0, is_sub, phys_c, -g.volume, fbias, units[u].id)
        if strategy_id == "exposure_peel":
            return (
                needs_anchor,
                fbias if fastener_order == "batch_end" else 0,
                round(_exposures[u], 3),
                -_unit_layer.get(units[u].id, 0),
                phys_c,
                round(g.u_min / tol_s, 2),
                0 if g.is_grounded else 1,
                round(_effort_bias[u], 4),
                fbias,
                units[u].id,
            )
        if strategy_id == "line_sweep":
            axis_sign = -1 if line_axis and line_axis.startswith("-") else 1
            axis_index = {"X": 0, "Y": 1, "Z": 2}.get(line_axis[-1:] if line_axis else "", 2)
            line_coord = float(centers[u][axis_index]) * axis_sign
            return (
                needs_anchor,
                fbias if fastener_order == "batch_end" else 0,
                round(line_coord / tol_s, 2),
                phys_c,
                phases[u],
                units[u].id,
            )
        # axial_stack
        return (needs_anchor, fbias if fastener_order == "batch_end" else 0, round(g.u_min / tol_s, 2), phys_c, fbias, units[u].id)

    def _select_pool(
        act_set: set[int],
        rem_h: dict[int, int],
        is_first_pick: bool,
        placed_set: Optional[set[int]] = None,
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
            )
            if use_cache:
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
            pool = _select_pool(active, rem_holders, is_first_pick=(len(assembly_order) == 0), placed_set=placed)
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
                if dir_cache[k][1]:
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
                pool = _select_pool(b_act, b_rem, is_first_pick=(step_i == 0), placed_set=b_plc)
                ordered = sorted(pool, key=lambda u: _soft_cost(u, b_prev_u, b_prev_dir, b_plc, b_anc))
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
    )


def build_fastener_bindings(units: list[AssemblyNode], settings: Optional[ProjectSettings]) -> list[dict]:
    if settings is None:
        return []
    bindings: list[dict] = []
    for joint in settings.joints or []:
        host_ids = [joint.host_unit_id] + list(joint.mate_unit_ids or [])
        host_ids = list(dict.fromkeys(uid for uid in host_ids if uid and uid != joint.fastener_unit_id))
        fastener_ids = list(dict.fromkeys(
            [joint.fastener_unit_id] + list(getattr(joint, "fastener_unit_ids", []) or [])
        ))
        for fastener_id in fastener_ids:
            bindings.append({
                "fastener_unit_id": fastener_id,
                "host_ids": host_ids,
                "pattern_group_id": joint.group_key or None,
            })
    return bindings


def cluster_tightly_coupled_units(
    units: list[AssemblyNode],
    adj: dict[int, list[int]],
    geom,
    tolerance_mm: float = 2.0,
) -> list[set[int]]:
    """Cluster mutually compact liaison groups for hierarchical macro-unit solving."""
    n = len(units)
    if n < 3:
        return [{i} for i in range(n)]
    clusters: list[set[int]] = []
    visited: set[int] = set()
    for start in range(n):
        if start in visited:
            continue
        component = {start}
        stack = [start]
        while stack:
            u = stack.pop()
            if u in visited:
                continue
            visited.add(u)
            for v in adj.get(u, []):
                if v in visited or v not in range(n):
                    continue
                gu = geom.units[u]
                gv = geom.units[v]
                distance = float(np.linalg.norm(
                    np.asarray(gu.center if hasattr(gu, "center") else [0, 0, 0])
                    - np.asarray(gv.center if hasattr(gv, "center") else [0, 0, 0])
                ))
                liaison_span = max(1.0, float(gu.dims_sorted[0] + gv.dims_sorted[0]))
                if distance <= liaison_span + tolerance_mm:
                    component.add(v)
                    stack.append(v)
        clusters.append(component)
    return [c for c in clusters if c]


def build_precedence_dag(
    units: list[AssemblyNode],
    holders: list[set[int]],
    holds: list[set[int]],
    fastener_hosts: dict[int, set[int]],
    fastener_indexes: set[int],
    sequence_constraints: Optional[list[SequenceConstraint]] = None,
) -> dict:
    """Build an acyclic hard-precedence DAG from support, fastener, geometry and user constraints."""
    nodes = [u.id for u in units]
    node_set = set(nodes)
    edges: list[dict] = []
    seen: set[tuple[str, str, str]] = set()

    def add(before: str, after: str, reason: str, confirmed: bool = False) -> None:
        if before not in node_set or after not in node_set or before == after:
            return
        key = (before, after, reason)
        if key not in seen:
            seen.add(key)
            edges.append({
                "before_unit_id": before,
                "after_unit_id": after,
                "reason": reason,
                "confirmed": confirmed,
            })

    for before_idx, held in enumerate(holds):
        for after_idx in held:
            if isinstance(after_idx, str):
                add(units[before_idx].id, after_idx, "support", True)
                continue
            if before_idx < len(units) and after_idx < len(units):
                add(units[after_idx].id, units[before_idx].id, "support", True)
    for fastener_idx in fastener_indexes:
        for host_idx in fastener_hosts.get(fastener_idx, set()):
            if isinstance(fastener_idx, str) or isinstance(host_idx, str):
                fastener_id = str(fastener_idx)
                host_id = str(host_idx)
                if fastener_id in node_set and host_id in node_set:
                    add(host_id, fastener_id, "fastener", False)
                continue
            if host_idx < len(units) and fastener_idx < len(units):
                add(units[host_idx].id, units[fastener_idx].id, "fastener", False)
    for constraint in sequence_constraints or []:
        before_id = getattr(constraint, "before_unit_id", None)
        after_id = getattr(constraint, "after_unit_id", None)
        if before_id is None and getattr(constraint, "kind", None) == "before":
            before_id = getattr(constraint, "a_part_or_unit", None)
            after_id = getattr(constraint, "b_part_or_unit", None)
        if before_id and after_id:
            add(str(before_id), str(after_id), "user", True)

    # Detect cycles and remove edges inside cycles using a bounded DFS.
    acyclic = True
    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    for edge in edges:
        adjacency[edge["before_unit_id"]].append(edge["after_unit_id"])
    state: dict[str, int] = {node: 0 for node in nodes}
    cycle_edges: set[tuple[str, str]] = set()

    def dfs(node: str, path: list[str]) -> None:
        nonlocal acyclic
        state[node] = 1
        for nxt in adjacency.get(node, []):
            if state[nxt] == 0:
                dfs(nxt, path + [nxt])
            elif state[nxt] == 1:
                acyclic = False
                cycle_edges.add((node, nxt))
        state[node] = 2

    for node in nodes:
        if state[node] == 0:
            dfs(node, [node])
    if cycle_edges:
        edges = [
            edge for edge in edges
            if (edge["before_unit_id"], edge["after_unit_id"]) not in cycle_edges
            or edge["reason"] != "support"
        ]
    return {"nodes": nodes, "edges": edges, "acyclic": acyclic and not cycle_edges}


def topological_linearize_dag(dag: dict, units: list[AssemblyNode], cache_dir: Optional[Path] = None) -> list[str]:
    """Choose a minimum-cost topological linearization using the local sequence scorer."""
    nodes = list(dag.get("nodes", []))
    indegree = {node: 0 for node in nodes}
    adjacency: dict[str, list[str]] = {node: [] for node in nodes}
    for edge in dag.get("edges", []):
        before = edge["before_unit_id"]
        after = edge["after_unit_id"]
        if before in adjacency and after in adjacency:
            adjacency[before].append(after)
            indegree[after] += 1
    unit_by_id = {u.id: u for u in units}
    out: list[str] = []
    while indegree:
        ready = [node for node, degree in indegree.items() if degree == 0]
        if not ready:
            break
        ready.sort(key=lambda node: (
            score_candidate({
                "role_tier_delta": float(units.index(unit_by_id[node])) if node in unit_by_id else 0.0,
                "travel": 0.0,
            }, cache_dir=cache_dir),
            node,
        ))
        node = ready[0]
        out.append(node)
        del indegree[node]
        for nxt in adjacency[node]:
            indegree[nxt] -= 1
    return out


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
    for cluster in cluster_tightly_coupled_units(units, adj, geom, tolerance_mm):
        if len(cluster) > 1:
            grouped_units.append(cluster)

    fastener_ids: set[str] = set()
    for joint in (settings.joints if settings is not None else []) or []:
        fastener_ids.add(joint.fastener_unit_id)
        fastener_ids.update(getattr(joint, "fastener_unit_ids", []) or [])
    fastener_indexes = {i for i, u in enumerate(units) if u.id in fastener_ids}

    beam: list[tuple[set[int], set[int], list[tuple[int, np.ndarray, bool]], float]] = [
        (set(remaining), set(fixed), [], 0.0)
    ]
    checks = 0

    while beam and beam[0][0]:
        if cancel_check and cancel_check():
            raise RuntimeError("Beam search cancelled by user.")
        next_states: list[tuple[set[int], set[int], list[tuple[int, np.ndarray, bool]], float]] = []
        for rem, placed, disassembly_order, cost in beam:
            held_count = {u: len(holds[u] & rem) for u in rem}
            eligible = [u for u in rem if held_count.get(u, 0) == 0]
            eligible = [u for u in eligible if u not in fastener_indexes]
            if not eligible:
                eligible = [u for u in rem if u not in fastener_indexes] or list(rem)
            obstacles = rem | placed
            candidates = sorted(
                eligible,
                key=lambda u: (
                    -tiers[u],
                    not _is_removal_supported(u, obstacles, adj, anchor_idx),
                    -round(geom.units[u].u_mid, 2),
                    units[u].instance_path or units[u].id,
                ),
            )[: max(4, max_parts_per_step)]

            for u in candidates:
                if checks >= max_checks:
                    break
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
                )

                # Reverse-disassembly tool check: a fastener must remain removable
                # when the unit that is currently on the fixture would block its cone.
                tool_blocked = False
                if u in fastener_indexes:
                    for joint in (settings.joints if settings is not None else []) or []:
                        ids = {joint.fastener_unit_id, *list(getattr(joint, "fastener_unit_ids", []) or [])}
                        if units[u].id not in ids:
                            continue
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
                tier_delta = abs(float(tiers[u] - (max((tiers[x] for x in new_rem), default=tiers[u]))))
                features = {
                    "reorient": travel,
                    "travel": travel,
                    "top_down": 0.0,
                    "unheld": support_penalty,
                    "exposure": float(blockers) / max(1.0, float(n)),
                    "fastener_bias": 0.0,
                    "same_pattern_group": 0.0,
                    "tool_clearance_margin": 0.0,
                    "role_tier_delta": tier_delta,
                }
                new_cost = cost + score_candidate(features)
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
        return _solve_disassembly_sequence(
            units,
            ctx,
            active_subset=best[0],
            fixed_obstacles=fixed | best[1],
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
    assembly_order = list(reversed(best[2]))
    grouped_units = _apply_sequence_constraints(units, holders, holds, sequence_constraints or [])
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
    for cluster in cluster_tightly_coupled_units(units, adj, geom, tolerance_mm):
        if len(cluster) > 1:
            grouped_units.append(cluster)
    for members in grouped_units:
        if members & active and members & fixed:
            raise ValueError(
                "A keep-together rule spans recorded and unrecorded parts. Use Full Auto-Record or update the rule."
            )

    # Active dependent count: a unit u can only be removed once held_count[u] == 0
    held_count = {u: len(holds[u] & active) for u in active}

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


def generate_assembly_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    max_parts_per_step: int = 8,
    min_parts_per_step: int = 3,
    contact_tol_mm: float = 2.0,
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> list[dict]:
    """Compute physically valid base-to-top assembly sequence from geometry, contact graph & settings."""
    units = tree.children
    if not units:
        return []
    eff_tol = float(settings.tolerance_mm) if settings is not None else float(contact_tol_mm)
    eff_max = int(settings.max_parts_per_step) if settings is not None else int(max_parts_per_step)
    eff_min = int(settings.min_parts_per_step) if settings is not None else int(min_parts_per_step)
    eff_up = up_axis or (settings.up_axis if settings is not None else "+Y")
    up_vec = _up_vector(eff_up)

    if cancel_check and cancel_check():
        raise RuntimeError("STEP import cancelled by user.")
    ctx = _prepare_solver_context(units, cache_dir, file_hash, glb_files, eff_tol, up_vec, cache_cg=True)
    return _solve_disassembly_sequence(
        units,
        ctx,
        min_parts_per_step=eff_min,
        max_parts_per_step=eff_max,
        tolerance_mm=eff_tol,
        start_step_num=1,
        step_source="auto",
        cancel_check=cancel_check,
    )


_SOLVER_CACHE_LOCK = threading.Lock()
_SOLVER_CTX_CACHE: OrderedDict[tuple, tuple[list[AssemblyNode], tuple]] = OrderedDict()


_EXPOSURE_CACHE: "OrderedDict[tuple, tuple[list[float], list[float]]]" = OrderedDict()
_EXPOSURE_CACHE_LOCK = threading.Lock()
_EXPOSURE_CACHE_MAX = 8


def _compute_unit_exposures(units, ctx, tolerance_mm: float) -> list[float]:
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
    exposures: list[float] = []
    for bi in range(n):
        open_dirs = 0
        for d in CANDIDATE_DIRS:
            blockers = _find_blocking_obstacles_for_dir(
                bi, np.asarray(d, dtype=np.float64), all_idx, pts_list,
                unit_leaf_records, boxes, geom.model_diag, tolerance_mm,
                mesh_cache, intersector_cache, stop_after=1,
            )
            if not blockers:
                open_dirs += 1
        exposures.append(open_dirs / float(len(CANDIDATE_DIRS)))
    return exposures


def _get_unit_exposures(units, ctx, cache_dir: Path, file_hash: str, tolerance_mm: float,
                        up_axis: str) -> tuple[list[float], list[float]]:
    """Memoized exposures keyed like the solver context (never a ctx tuple element).

    Returns (exposures, effort_bias) where effort_bias is a small key component
    derived from per-unit effort metrics, kept separate so ctx arity is unchanged.
    """
    bbox_sig = tuple(
        (u.id, tuple(round(float(v), 3) for v in (u.bbox.min if u.bbox else [0.0, 0.0, 0.0])),
         tuple(round(float(v), 3) for v in (u.bbox.max if u.bbox else [0.0, 0.0, 0.0])))
        for u in units[:48]
    )
    key = (str(cache_dir), file_hash, up_axis, round(float(tolerance_mm), 4),
           tuple(u.id for u in units), bbox_sig)
    with _EXPOSURE_CACHE_LOCK:
        hit = _EXPOSURE_CACHE.get(key)
        if hit is not None:
            _EXPOSURE_CACHE.move_to_end(key)
            return hit
        exposures = _compute_unit_exposures(units, ctx, tolerance_mm)
        # Effort bias: larger-volume units slightly preferred among exposure ties.
        vols = [float(u.volume_mm3 or 0.0) for u in units]
        max_vol = max(vols) if vols and max(vols) > 0 else 1.0
        effort_bias = [1.0 - (v / max_vol) for v in vols]
        result = (exposures, effort_bias)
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
):
    bbox_sig = tuple(
        (
            u.id,
            tuple(round(float(x), 1) for x in u.bbox.min) if u.bbox else None,
            tuple(round(float(x), 1) for x in u.bbox.max) if u.bbox else None,
        )
        for u in units[:48]
    )
    b_sig = tuple(round(float(x), 4) for x in build_axis) if build_axis else None
    key = (str(cache_dir), file_hash, eff_up, b_sig, round(eff_tol, 4), tuple(u.id for u in units), bbox_sig)
    with _SOLVER_CACHE_LOCK:
        hit = _SOLVER_CTX_CACHE.get(key)
        if hit is not None:
            _SOLVER_CTX_CACHE.move_to_end(key)
            return hit[0], hit[1]
    ctx = _prepare_solver_context(
        units,
        cache_dir,
        file_hash,
        glb_files,
        eff_tol,
        _up_vector(eff_up, build_axis),
        cache_cg=True,
    )
    with _SOLVER_CACHE_LOCK:
        _SOLVER_CTX_CACHE[key] = (list(units), ctx)
        while len(_SOLVER_CTX_CACHE) > 2:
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


def validate_manual_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    steps: list[AssemblyStep],
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
) -> dict:
    """
    Validate user-edited/manual sequence steps using the shared feasibility checker (`_check_part_feasibility`)
    and return updated steps (`collision_checked=True` with true geometric `collision_free`), warnings,
    and deduplicated root-cause diagnostics. Preserves accepted `manual_insertion=True` without falsifying
    `collision_free`.
    """
    suppressed = set(settings.suppressed_leaf_ids) if settings else set()
    units, _ = _resolve_units_for_steps(tree, steps, suppressed)
    omitted_unit_ids, duplicate_unit_ids, unresolved_unit_ids, coverage_diagnostics = _sequence_coverage(
        units, steps
    )
    validation_notices: list[str] = []
    if (
        settings is not None
        and settings.solver_rule_version < 3
        and not settings.joints
    ):
        validation_notices.append(
            "This legacy project skips joint and tool-access checks. Upgrade the validation rules to v3; no joints will be guessed by name."
        )
    if not units or not steps:
        return {
            "steps": [s.model_dump() for s in steps],
            "support_warnings": [],
            "interlock_warnings": [],
            "reachable_next_unit_ids": [],
            "diagnostics": coverage_diagnostics,
            "raw_warnings_count": len(coverage_diagnostics),
            "accepted_manual_count": 0,
            "unresolved_count": len(coverage_diagnostics),
            "omitted_unit_ids": omitted_unit_ids,
            "duplicate_unit_ids": duplicate_unit_ids,
            "unresolved_unit_ids": unresolved_unit_ids,
            "validation_notices": validation_notices,
        }

    eff_tol = float(settings.tolerance_mm) if settings else 2.0
    eff_up = up_axis or (settings.up_axis if settings else "+Y")
    units_ordered, ctx = _get_cached_solver_context(
        units, cache_dir, file_hash, glb_files, eff_tol, eff_up,
        build_axis=(settings.build_axis if settings else None),
    )
    mesh_cache, intersector_cache, boxes, _c, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, _pax = ctx

    idx_by_unit_id = {u.id: i for i, u in enumerate(units_ordered)}
    idx_by_leaf: dict[str, int] = {}
    for i, u in enumerate(units_ordered):
        for l in _collect_leaves(u):
            idx_by_leaf[l.id] = i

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
    heuristic_holders: list[set[int]] = [set() for _ in range(len(units_ordered))]
    holders, holds = _build_support_dag(
        geom, adj, tiers, anchor_idx, eff_tol, out_heuristic_holders=heuristic_holders
    )
    all_constraints = list(getattr(settings, "sequence_constraints", []) or []) + list(
        getattr(settings, "learned_rules", []) or []
    )
    constraint_notes: list[str] = []
    if settings and all_constraints:
        _grp_val, constraint_notes = _apply_constraints_safe(units_ordered, holders, holds, all_constraints)

    joints = _detect_joints_from_geometry(
        units_ordered, ctx, getattr(settings, "joints", None) if settings else None
    )
    joint_by_fastener_uid: dict[str, JointSpec] = {j.fastener_unit_id: j for j in joints}
    run_joint_layers = (
        (settings is None)
        or (getattr(settings, "solver_rule_version", 3) >= 3)
        or bool(getattr(settings, "joints", None))
    )

    placed_indices: set[int] = set()
    loose_frame_units: set[int] = set()
    support_warnings: list[str] = []
    interlock_warnings: list[str] = []
    raw_diags: list[dict] = list(coverage_diagnostics)
    for c_note in constraint_notes:
        raw_diags.append({
            "severity": "info",
            "step_number": 1,
            "unit_id": "",
            "part_no": "Rules",
            "kind": "support",
            "blocked_by": [],
            "blocked_by_ids": [],
            "message": c_note,
            "suggestion": "Review or remove stale/cyclic learned rules.",
            "can_accept_manual": False,
        })
    diag_contexts: list[tuple[int, int, np.ndarray, set[int], list[int]]] = []
    accepted_manual_count = 0
    updated_steps: list[dict] = []

    def _order_step_parts_if_valid(
        pairs: list[tuple[StepPart, Optional[int], np.ndarray]],
        step_set: set[int],
    ) -> list[tuple[StepPart, Optional[int], np.ndarray]]:
        if len(pairs) <= 1:
            return pairs
        prior_fast: set[int] = set()
        fast_ok = True
        for _sp, ui, rd in pairs:
            if ui is None:
                continue
            if (holders[ui] & step_set) - prior_fast - {ui}:
                fast_ok = False
                break
            if prior_fast and _find_blocking_obstacles_for_dir(
                ui, rd, prior_fast, pts_list, unit_leaf_records, boxes,
                geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
            ):
                fast_ok = False
                break
            prior_fast.add(ui)
        if fast_ok:
            return pairs

        rem = list(pairs)
        ordered_out: list[tuple[StepPart, Optional[int], np.ndarray]] = []
        prior_run: set[int] = set()
        while rem:
            rem_uids = {ui for _sp, ui, _rd in rem if ui is not None}
            pick_idx = None
            for k, (_sp, ui, rd) in enumerate(rem):
                if ui is None:
                    pick_idx = k
                    break
                if (holders[ui] & rem_uids) - {ui}:
                    continue
                if prior_run and _find_blocking_obstacles_for_dir(
                    ui, rd, prior_run, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                ):
                    continue
                pick_idx = k
                break
            if pick_idx is None:
                return pairs
            item = rem.pop(pick_idx)
            ordered_out.append(item)
            if item[1] is not None:
                prior_run.add(item[1])
        return ordered_out

    for st_num, st in enumerate(steps, start=1):
        step_indices: set[int] = set()
        raw_pairs: list[tuple[StepPart, Optional[int], np.ndarray]] = []
        for sp in st.parts:
            ui = idx_by_unit_id.get(sp.unit_id)
            if ui is None:
                for lid in sp.leaf_ids:
                    if lid in idx_by_leaf:
                        ui = idx_by_leaf[lid]
                        break
            rdir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
            rn = float(np.linalg.norm(rdir))
            rdir = (rdir / rn) if rn > 1e-8 else _up_vector(eff_up)
            raw_pairs.append((sp, ui, rdir))
            if ui is not None:
                step_indices.add(ui)

        working_pairs = _order_step_parts_if_valid(raw_pairs, step_indices)
        anchored_avail = _compute_anchored_units(placed_indices | step_indices, holders, holds, geom, adj)
        prior_in_step: set[int] = set()
        seen_support_units: set[int] = set()
        new_parts: list[dict] = []
        step_requires_loose = False
        spread_tol = max(eff_tol * 2.5, min(14.0, 0.015 * geom.model_diag))
        st_op = getattr(st, "operation", "place") or "place"
        st_js = getattr(st, "joint_state", None)

        for sp, u_idx, rdir in working_pairs:
            if u_idx is None:
                new_parts.append(sp.model_dump())
                continue

            is_supported, missing_holders, is_floating, prior_blockers, intra_blockers = _check_part_feasibility(
                u_idx,
                rdir,
                placed_indices,
                prior_in_step,
                anchored_avail,
                holders,
                geom,
                pts_list,
                unit_leaf_records,
                boxes,
                eff_tol,
                mesh_cache,
                intersector_cache,
                stop_after=3,
                adj=adj,
            )

            if not is_supported and u_idx not in seen_support_units:
                seen_support_units.add(u_idx)
                holder_idxs = sorted(missing_holders)[:3]
                holder_names = [units_ordered[h].part_no for h in holder_idxs]
                holder_ids = [units_ordered[h].id for h in holder_idxs]
                only_heuristic = bool(missing_holders) and not is_floating and missing_holders.issubset(heuristic_holders[u_idx])
                sup_sev = "warning" if only_heuristic else "error"
                if holder_names:
                    msg = f"{st.title or f'Step {st_num}'}: {units_ordered[u_idx].part_no} missing prerequisite support ({', '.join(holder_names)})."
                    sug = f"Place {', '.join(holder_names)} in an earlier step or run Auto-Fix."
                else:
                    msg = f"{st.title or f'Step {st_num}'}: {units_ordered[u_idx].part_no} lacks contact with anchored structure."
                    sug = "Install connected base/frame support first or run Auto-Fix."
                support_warnings.append(msg)
                raw_diags.append({
                    "severity": sup_sev,
                    "step_number": st_num,
                    "unit_id": units_ordered[u_idx].id,
                    "part_no": units_ordered[u_idx].part_no,
                    "kind": "support",
                    "blocked_by": holder_names,
                    "blocked_by_ids": holder_ids,
                    "message": msg,
                    "suggestion": sug,
                    "can_accept_manual": False,
                })

            geom_is_free = (len(prior_blockers) == 0) and (len(intra_blockers) == 0)
            # Gap 2: Dual loose-fit check applied ONLY along joints currently in `loose` state
            loose_fit_free: Optional[bool] = None
            req_loose = False
            if not geom_is_free and not intra_blockers and loose_frame_units and all(lb in loose_frame_units for lb in prior_blockers):
                non_loose_obs = placed_indices - loose_frame_units
                non_loose_blks = _find_blocking_obstacles_for_dir(
                    u_idx, rdir, non_loose_obs, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                )
                if not non_loose_blks:
                    # Only loose-joint parts blocked `u_idx`: verify lateral overlap stays within localized loose-fit play
                    u0, u1 = boxes[u_idx]
                    abs_r = np.abs(rdir)
                    perp_axes = [ax for ax in range(3) if abs_r[ax] < 0.7] or [0, 2]
                    within_play = True
                    for lb in prior_blockers:
                        b0, b1 = boxes[lb]
                        lat_ovs = [max(0.0, float(min(u1[ax], b1[ax]) - max(u0[ax], b0[ax]))) for ax in perp_axes]
                        ov_perp = min(lat_ovs) if lat_ovs else 0.0
                        if ov_perp > spread_tol:
                            within_play = False
                            break
                    loose_fit_free = within_play
                    if within_play:
                        req_loose = True
                        step_requires_loose = True
                else:
                    loose_fit_free = False

            all_blk_idxs = prior_blockers + intra_blockers
            all_blk_ids = [units_ordered[b].id for b in all_blk_idxs[:3]]
            cur_fp = _manual_insertion_fingerprint(sp.unit_id, [round(float(v), 4) for v in rdir], all_blk_ids)

            # Gap 6: Revoke stale manual acceptance when geometry becomes free OR step/vector/blockers changed
            keep_manual = False
            next_fp: Optional[str] = None
            if sp.manual_insertion:
                if not geom_is_free and (not sp.manual_fingerprint or sp.manual_fingerprint == cur_fp):
                    keep_manual = True
                    next_fp = sp.manual_fingerprint or cur_fp

            if keep_manual:
                accepted_manual_count += 1
            elif not geom_is_free and not req_loose:
                if intra_blockers:
                    blk_idxs = intra_blockers[:3]
                    blk_names = [units_ordered[b].part_no for b in blk_idxs]
                    blk_ids = [units_ordered[b].id for b in blk_idxs]
                    msg = f"{st.title or f'Step {st_num}'}: {sp.part_no} crosses same-step sibling {', '.join(blk_names)}."
                    interlock_warnings.append(msg)
                    raw_diags.append({
                        "severity": "warning",
                        "step_number": st_num,
                        "unit_id": sp.unit_id,
                        "part_no": sp.part_no,
                        "kind": "intra_step",
                        "blocked_by": blk_names,
                        "blocked_by_ids": blk_ids,
                        "message": msg,
                        "suggestion": sp.manual_reason or f"Split {sp.part_no} vs {', '.join(blk_names)} into separate steps via Auto-Fix.",
                        "can_accept_manual": True,
                        "manual_reason": sp.manual_reason,
                    })
                    diag_contexts.append((u_idx, st_num, rdir, set(prior_in_step), blk_idxs))
                if prior_blockers:
                    blk_idxs = prior_blockers[:3]
                    blk_names = [units_ordered[b].part_no for b in blk_idxs]
                    blk_ids = [units_ordered[b].id for b in blk_idxs]
                    msg = f"{st.title or f'Step {st_num}'}: {sp.part_no} hits {', '.join(blk_names)} along its vector."
                    interlock_warnings.append(msg)
                    raw_diags.append({
                        "severity": "warning",
                        "step_number": st_num,
                        "unit_id": sp.unit_id,
                        "part_no": sp.part_no,
                        "kind": "interlock",
                        "blocked_by": blk_names,
                        "blocked_by_ids": blk_ids,
                        "message": msg,
                        "suggestion": sp.manual_reason or f"Defer {', '.join(blk_names)}, re-route vector in 3D, or Accept Manual.",
                        "can_accept_manual": True,
                        "manual_reason": sp.manual_reason,
                    })
                    diag_contexts.append((u_idx, st_num, rdir, set(placed_indices), blk_idxs))

            # Layer 2 & 3: Joint & Tool-Access Checks (skipped for legacy projects solver_rule_version < 3)
            if run_joint_layers:
                jnt = joint_by_fastener_uid.get(sp.unit_id)
                if jnt is not None:
                    h_idx = idx_by_unit_id.get(jnt.host_unit_id)
                    if h_idx is not None and h_idx not in (placed_indices | prior_in_step):
                        raw_diags.append({
                            "severity": "error" if jnt.confirmed else "info",
                            "step_number": st_num,
                            "unit_id": sp.unit_id,
                            "part_no": sp.part_no,
                            "kind": "joint",
                            "confidence": "confirmed" if jnt.confirmed else "guessed",
                            "blocked_by": [jnt.host_part_no],
                            "blocked_by_ids": [jnt.host_unit_id],
                            "message": f"{st.title or f'Step {st_num}'}: fastener {sp.part_no} scheduled before host {jnt.host_part_no}.",
                            "suggestion": f"Install {jnt.host_part_no} before {sp.part_no}.",
                            "can_accept_manual": False,
                        })
                    if jnt.tool_access_dir:
                        tdir = np.array(jnt.tool_access_dir, dtype=np.float64)
                        tn = float(np.linalg.norm(tdir))
                        if tn > 1e-6:
                            tdir /= tn
                            tool_blks = _find_blocking_obstacles_for_dir(
                                u_idx,
                                tdir,
                                placed_indices,
                                pts_list,
                                unit_leaf_records,
                                boxes,
                                min(0.35 * geom.model_diag, 280.0),
                                eff_tol,
                                mesh_cache,
                                intersector_cache,
                                stop_after=2,
                            )
                            if tool_blks:
                                tb_names = [units_ordered[b].part_no for b in tool_blks[:3]]
                                tb_ids = [units_ordered[b].id for b in tool_blks[:3]]
                                raw_diags.append({
                                    # Gap 8: Tool access starts at info when unconfirmed, promoted to warning once confirmed
                                    "severity": "warning" if jnt.confirmed else "info",
                                    "step_number": st_num,
                                    "unit_id": sp.unit_id,
                                    "part_no": sp.part_no,
                                    "kind": "access",
                                    "confidence": "confirmed" if jnt.confirmed else "guessed",
                                    "blocked_by": tb_names,
                                    "blocked_by_ids": tb_ids,
                                    "message": f"{st.title or f'Step {st_num}'}: driver cone for {sp.part_no} obstructed by {', '.join(tb_names)}.",
                                    "suggestion": "Fasten/torque before obstructing part or confirm alternate driver access.",
                                    "can_accept_manual": False,
                                })

            new_parts.append(
                sp.model_copy(
                    update={
                        "collision_checked": True,
                        "collision_free": geom_is_free,
                        "collision_free_with_loose_fit": loose_fit_free,
                        "requires_loose_fit": req_loose,
                        "manual_insertion": keep_manual,
                        "manual_fingerprint": next_fp,
                    }
                ).model_dump()
            )
            prior_in_step.add(u_idx)

        if st_op == "fit_loose" or st_js == "loose":
            loose_frame_units.update(step_indices)
        elif st_op in ("torque", "close") or st_js in ("snug", "final"):
            loose_frame_units.clear()

        placed_indices.update(step_indices)
        step_dict = st.model_copy(update={"parts": []}).model_dump() | {
            "parts": new_parts,
            "requires_loose_fit": bool(step_requires_loose or getattr(st, "requires_loose_fit", False)),
            "working_part_order": [p["unit_id"] for p in new_parts],
        }
        updated_steps.append(step_dict)

    unplaced = set(range(len(units_ordered))) - placed_indices
    reachable_next: list[str] = []
    for u_idx in sorted(unplaced):
        req = holders[u_idx]
        if req.issubset(placed_indices) or not placed_indices:
            reachable_next.append(units_ordered[u_idx].id)

    counterfactual_knock_on: dict[str, int] = {}
    unique_blocker_idxs = {b for _ui, _sn, _rd, _obs, b_list in diag_contexts for b in b_list}
    for b_idx in unique_blocker_idxs:
        b_pno = units_ordered[b_idx].part_no
        cleared = 0
        for ui, _sn, rdir, obs_set, b_list in diag_contexts:
            if ui == b_idx or b_idx not in b_list:
                continue
            rem_blks = _find_blocking_obstacles_for_dir(
                ui,
                rdir,
                obs_set - {b_idx},
                pts_list,
                unit_leaf_records,
                boxes,
                geom.model_diag,
                eff_tol,
                mesh_cache,
                intersector_cache,
                stop_after=1,
            )
            if not rem_blks:
                cleared += 1
        counterfactual_knock_on[b_pno] = max(counterfactual_knock_on.get(b_pno, 0), cleared)

    grouped_diags = _compute_root_cause_triage(raw_diags, knock_on_override=counterfactual_knock_on)

    # Report-only blocking graph (Idea #3): forced precedence + deadlock SCCs.
    # Additive keys only; no effect on steps, warnings, or effort metrics.
    _bg_complete = False
    _bg_forced: list = []
    _bg_sccs: list = []
    _bg_blocking: dict = {}
    try:
        _bg = _build_blocking_graph(units_ordered, ctx, holders, eff_tol)
        _bg_complete = bool(_bg.get("complete"))
        _bg_forced = list(_bg.get("forced_precedence") or [])
        _bg_sccs = list(_bg.get("deadlock_sccs") or [])
        _bg_blocking = dict(_bg.get("blocking") or {})
    except Exception:
        _bg_complete = False
    _scc_by_unit: dict[str, list[str]] = {}
    for _comp in _bg_sccs:
        for _uid in _comp:
            _scc_by_unit[_uid] = list(_comp)
    if _scc_by_unit:
        for _d in grouped_diags:
            _uid = _d.get("unit_id")
            if _uid and _uid in _scc_by_unit and _d.get("kind") in ("interlock", "intra_step"):
                _grp = ", ".join(_scc_by_unit[_uid])
                _d["suggestion"] = (
                    f"Part of straight-move deadlock group [{_grp}]: consider loose-fit, "
                    "sub-assembly, or Accept Manual."
                )

    unresolved_count = sum(1 for d in grouped_diags if d.get("severity") != "info")
    tier_by_unit_id = {units_ordered[i].id: int(tiers[i]) for i in range(len(units_ordered))}
    effort = _compute_effort_metrics(updated_steps, grouped_diags, tier_by_unit_id=tier_by_unit_id)
    joints_confirmed = sum(1 for j in joints if j.confirmed)
    fasteners, fastener_hosts = _identify_fastener_hosts(units_ordered, geom, adj)
    precedence_dag = build_precedence_dag(
        units_ordered,
        holders,
        holds,
        fastener_hosts,
        fasteners,
        all_constraints,
    )
    precedence_dag["linearized_order"] = topological_linearize_dag(
        precedence_dag,
        units_ordered,
    )

    return {
        "steps": updated_steps,
        "support_warnings": support_warnings,
        "interlock_warnings": interlock_warnings,
        "reachable_next_unit_ids": reachable_next,
        "diagnostics": grouped_diags,
        "raw_warnings_count": len(raw_diags),
        "accepted_manual_count": accepted_manual_count,
        "unresolved_count": unresolved_count,
        "omitted_unit_ids": omitted_unit_ids,
        "duplicate_unit_ids": duplicate_unit_ids,
        "unresolved_unit_ids": unresolved_unit_ids,
        "validation_notices": validation_notices,
        "joints": [j.model_dump() for j in joints],
        "joints_confirmed_count": joints_confirmed,
        "joints_total_count": len(joints),
        "effort_metrics": effort,
        "blocking_graph_complete": _bg_complete,
        "forced_precedence": _bg_forced,
        "deadlock_sccs": _bg_sccs,
        "blocking_6dir": _bg_blocking,
        "precedence_dag": precedence_dag,
    }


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
    iteration_cap_hit = False
    blocked_locked_steps: set[str] = set()
    locked_step_snapshot = [
        json.dumps(st.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        for st in steps
        if st.locked
    ]

    cur_repair_report = simulation_report
    def _commit_simulated_repair(candidate: list[AssemblyStep], rung: str) -> bool:
        nonlocal cur_repair_report, iteration_cap_hit
        if repair_iterations >= MAX_REPAIR_ITERS:
            iteration_cap_hit = True
            rung3_skips.append(f"{rung}: repair iteration limit reached")
            return False
        candidate_sig = _sequence_signature(candidate)
        if candidate_sig in visited_hashes:
            rung3_skips.append(f"{rung}: oscillation guard rejected repeated sequence")
            return False
        try:
            from .simulator import compute_step_state_hash, simulate_sequence
            effective_settings = settings or ProjectSettings()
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
            )
            expected_candidate_hash = compute_step_state_hash(tree, candidate, effective_settings)
            if new_report.step_state_hash != expected_candidate_hash:
                rung3_skips.append(f"{rung}: candidate simulation hash did not match; repair rejected")
                return False
            old_validation = validate_manual_sequence(
                tree, cache_dir, file_hash, glb_files, work_steps, settings=effective_settings, up_axis=eff_up
            )
            new_validation = validate_manual_sequence(
                tree, cache_dir, file_hash, glb_files, candidate, settings=effective_settings, up_axis=eff_up
            )
        except Exception as exc:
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
            rung3_skips.append(
                f"{rung}: regression rollback red {old_red}->{new_red}, "
                f"amber {old_amber}->{new_amber}, unresolved {old_unresolved}->{new_unresolved}"
            )
            return False
        cur_repair_report = new_report
        visited_hashes.add(candidate_sig)
        return True

    # Route obvious process failures before entering the generic rung ladder.
    if cur_repair_report is not None:
        for step_report in getattr(cur_repair_report, "steps", []) or []:
            if repair_iterations >= MAX_REPAIR_ITERS:
                iteration_cap_hit = True
                rung3_skips.append(f"Repair iteration limit ({MAX_REPAIR_ITERS}) reached; remaining candidates were not attempted.")
                break
            for pr in getattr(step_report, "parts", []) or []:
                if getattr(pr, "verdict", "green") not in {"red", "amber"}:
                    continue
                ui = getattr(pr, "unit_id", "")
                if getattr(pr, "fastener_after_host_ok", True) is False or getattr(pr, "tool_access_ok", True) is False:
                    source_i = next(
                        (s_i for s_i, st in enumerate(work_steps) if any(sp.unit_id == ui for sp in st.parts)),
                        None,
                    )
                    host_ids = list(getattr(pr, "tool_cone_blockers", []) or [])
                    if source_i is not None:
                        repaired = [st.model_copy(deep=True) for st in work_steps]
                        repaired_source = next((st for st in repaired if any(sp.unit_id == ui for sp in st.parts)), None)
                        repaired_part = next((sp for sp in repaired_source.parts if sp.unit_id == ui), None) if repaired_source else None
                        target_i = source_i
                        for host_id in host_ids:
                            host_i = next((s_i for s_i, st in enumerate(repaired) if any(sp.unit_id == host_id for sp in st.parts)), None)
                            if host_i is not None:
                                target_i = max(target_i, host_i + 1)
                        if repaired_source is not None and repaired_part is not None and target_i != source_i:
                            repaired_source.parts.remove(repaired_part)
                            target_i = min(len(repaired) - 1, target_i)
                            repaired[target_i].parts.insert(0, repaired_part)
                            if _commit_simulated_repair(repaired, "Rung 2/3 fastener/tool repair"):
                                work_steps = repaired
                                repair_iterations += 1
                                rung2_moved += 1
                if getattr(pr, "supported", True) is False:
                    placed_hosts = {
                        sp.unit_id
                        for si, st in enumerate(work_steps)
                        for sp in st.parts
                        if si <= int(getattr(step_report, "step_number", 1)) - 1
                    }
                    source_i = next(
                        (s_i for s_i, st in enumerate(work_steps) if any(sp.unit_id == ui for sp in st.parts)),
                        None,
                    )
                    if source_i is not None:
                        candidate = work_steps[source_i].parts
                        part_obj = next((sp for sp in candidate if sp.unit_id == ui), None)
                        if part_obj is not None:
                            repaired = [st.model_copy(deep=True) for st in work_steps]
                            repaired_source = next((st for st in repaired if any(sp.unit_id == ui for sp in st.parts)), None)
                            if repaired_source is not None:
                                repaired_part = next(sp for sp in repaired_source.parts if sp.unit_id == ui)
                                repaired_source.parts.remove(repaired_part)
                                target = min(len(repaired) - 1, source_i + 1)
                                repaired[target].parts.insert(0, repaired_part)
                                if _commit_simulated_repair(repaired, "Rung 2 floating-part move"):
                                    work_steps = repaired
                                    repair_iterations += 1
                                    rung2_moved += 1
                if getattr(pr, "local_interference_mm", 0.0) > eff_tol:
                    rung3_skips.append(
                        f"{getattr(pr, 'part_no', ui)}: True physical interlock — group as subassembly or accept manual fit"
                    )

    safe_steps_before_generic = [st.model_copy(deep=True) for st in work_steps]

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
        return AssemblyStep(
            step_number=len(work_steps) + 1,
            title=f"Step {len(work_steps) + 1} - {short_title}",
            notes=f"PRELIMINARY: {base_note}",
            bom=[],
            parts=part_objs,
            source="auto",
            locked=False,
        )

    def _heal_directions(cur_steps: list[AssemblyStep]) -> tuple[int, int]:
        healed = 0
        locked_blocked = 0
        placed: set[int] = set()
        for st in cur_steps:
            prior_in_step: set[int] = set()
            st_indices: set[int] = set()
            for p_i, sp in enumerate(st.parts):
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

                target_slot = next(
                    (
                        k
                        for k in range(lower_bound, min(len(work_steps), min_dep_step + 1))
                        if not work_steps[k].locked
                    ),
                    None,
                )
                if target_slot is not None and target_slot != s_i:
                    part_obj = st.parts.pop(p_i)
                    work_steps[target_slot].parts.append(part_obj)
                    step_of_unit[ui] = target_slot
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

            for r_size in (1, 2):
                if len(unlocked_blks) < r_size or chosen_subset is not None:
                    break
                for cand_b in itertools.combinations(unlocked_blks[:6], r_size):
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
            if not intra_blks:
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
                            xd = np.array(x.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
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
        if split_out:
            next_unlocked = s_i + 1 if (s_i + 1 < len(work_steps) and not work_steps[s_i + 1].locked) else None
            if next_unlocked is not None:
                work_steps[next_unlocked].parts = split_out + work_steps[next_unlocked].parts
            else:
                first_ui = _u_idx_for_part(split_out[0])
                work_steps.insert(s_i + 1, _make_extra_step(split_out, tiers[first_ui] if first_ui is not None else TIER_INNER))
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

    # Rung 7: 2-segment / angled escape route hints (`manual_reason`) for remaining blocked parts
    if include_two_segment:
        placed_r5: set[int] = set()
        for st in work_steps:
            prior_in_step: set[int] = set()
            step_indices = {ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
            if not st.locked:
                for p_i, sp in enumerate(st.parts):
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
            from .models import BomLine as _BomLine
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

    val = validate_manual_sequence(
        tree, cache_dir, file_hash, glb_files, work_steps, settings=settings, up_axis=eff_up
    )
    if _sequence_signature(work_steps) != _sequence_signature(safe_steps_before_generic):
        if repair_iterations >= MAX_REPAIR_ITERS:
            iteration_cap_hit = True
            rung3_skips.append(
                f"Repair iteration limit ({MAX_REPAIR_ITERS}) reached; final candidate was not committed."
            )
            work_steps = safe_steps_before_generic
            val = validate_manual_sequence(
                tree, cache_dir, file_hash, glb_files, work_steps, settings=settings, up_axis=eff_up
            )
        else:
            try:
                from .simulator import compute_step_state_hash, simulate_sequence

                effective_settings = settings or ProjectSettings()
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
                    val = validate_manual_sequence(
                        tree, cache_dir, file_hash, glb_files, work_steps, settings=settings, up_axis=eff_up
                    )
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
                        )
                    candidate_report = simulate_sequence(
                        tree,
                        cache_dir,
                        file_hash,
                        glb_files,
                        work_steps,
                        settings=effective_settings,
                        state_source="live_request",
                    )
                    baseline_validation = validate_manual_sequence(
                        tree,
                        cache_dir,
                        file_hash,
                        glb_files,
                        safe_steps_before_generic,
                        settings=effective_settings,
                        up_axis=eff_up,
                    )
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
                        rung3_skips.append(
                            "Final repair rolled back after simulation: Red, Amber, or unresolved root issues did not meet the safe-improvement rule."
                        )
                        work_steps = safe_steps_before_generic
                        val = validate_manual_sequence(
                            tree, cache_dir, file_hash, glb_files, work_steps, settings=settings, up_axis=eff_up
                        )
                    else:
                        cur_repair_report = candidate_report
                        repair_iterations += 1
            except Exception as exc:
                rung3_skips.append(f"Final repair rolled back because simulation could not verify it: {exc}")
                work_steps = safe_steps_before_generic
                val = validate_manual_sequence(
                    tree, cache_dir, file_hash, glb_files, work_steps, settings=settings, up_axis=eff_up
                )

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
        "blocked_locked_steps": sorted(blocked_locked_steps),
        "rung_summary": rung_summary,
        "joints": val.get("joints", []),
        "joints_confirmed_count": val.get("joints_confirmed_count", 0),
        "joints_total_count": val.get("joints_total_count", 0),
        "effort_metrics": val.get("effort_metrics", {}),
    }


def check_single_part_path(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    unit_id: str,
    remove_dir: list[float],
    obstacle_unit_ids: list[str],
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    allow_empty_obstacles: bool = False,
) -> dict:
    """Fast real-time collision check for a single unit vector used by the 3D Explode Arrow Gizmo (prior + same-step)."""
    eff_tol = float(settings.tolerance_mm) if settings else 2.0
    eff_up = up_axis or (settings.up_axis if settings else "+Y")
    suppressed = set(settings.suppressed_leaf_ids) if settings else set()
    all_units = [u for u in tree.children if not ({l.id for l in _collect_leaves(u)}.issubset(suppressed))]
    top_ids = {u.id for u in all_units}
    if unit_id not in top_ids:
        leaf_units = [l for l in _collect_leaves(tree) if l.id not in suppressed]
        if any(l.id == unit_id for l in leaf_units):
            all_units = leaf_units
    if not all_units:
        all_units = list(tree.children)

    units_ordered, ctx = _get_cached_solver_context(
        all_units, cache_dir, file_hash, glb_files, eff_tol, eff_up
    )
    mesh_cache, intersector_cache, boxes, _c, geom, _adj, _eb, _en, pts_list, unit_leaf_records, _pax = ctx
    idx_by_unit_id = {u.id: i for i, u in enumerate(units_ordered)}
    u_idx = idx_by_unit_id.get(unit_id)
    if u_idx is None:
        return {"collision_free": True, "blocking_part_nos": [], "blocking_unit_ids": []}

    rdir = np.array(remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
    rn = float(np.linalg.norm(rdir))
    rdir = (rdir / rn) if rn > 1e-8 else _up_vector(eff_up)

    if obstacle_unit_ids:
        obs_set = {idx_by_unit_id[oid] for oid in obstacle_unit_ids if oid in idx_by_unit_id and oid != unit_id}
    elif allow_empty_obstacles:
        return {"collision_free": True, "blocking_part_nos": [], "blocking_unit_ids": []}
    else:
        obs_set = set(range(len(units_ordered))) - {u_idx}

    blockers = _find_blocking_obstacles_for_dir(
        u_idx,
        rdir,
        obs_set,
        pts_list,
        unit_leaf_records,
        boxes,
        geom.model_diag,
        eff_tol,
        mesh_cache,
        intersector_cache,
        stop_after=3,
    )
    return {
        "collision_free": len(blockers) == 0,
        "blocking_part_nos": [units_ordered[b].part_no for b in blockers],
        "blocking_unit_ids": [units_ordered[b].id for b in blockers],
    }


def generate_auto_recorded_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    existing_steps: list[AssemblyStep],
    mode: Literal["full", "remaining", "selection"] = "remaining",
    granularity: Literal["units", "leaves"] = "units",
    max_parts_per_step: int = 8,
    min_parts_per_step: int = 3,
    contact_tol_mm: float = 2.0,
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    selected_step_numbers: Optional[list[int]] = None,
    strategy: Optional[Literal["auto", "outside_in", "bottom_up", "inside_out", "subassembly_first", "axial_stack", "exposure_peel", "line_sweep"]] = None,
    category_profile: Optional[Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"]] = None,
    fastener_order: Optional[Literal["after_host", "batch_end"]] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """
    Server-side dynamic Auto-Recorder for Record Mode & Unified Workbench.
    - `full`: regenerates full sequence (blocked if any step is locked). Supports multi-strategy `auto` scoreboard.
    - `remaining`: preserves existing steps and appends unsequenced units using selected strategy.
    - `selection`: regenerates unlocked contiguous `selected_step_numbers` with selected strategy and splices cleanly.
    """
    if mode == "full" and any(step.locked for step in existing_steps):
        raise ValueError("Full Auto-Record would overwrite locked steps; unlock them first.")

    selected_nums = set(selected_step_numbers or [])
    if mode == "selection":
        if not selected_nums:
            raise ValueError("Select at least one unlocked step to re-run.")
        if all(st.locked for st in existing_steps if st.step_number in selected_nums):
            raise ValueError("Selected steps are all locked; unlock them before re-running Auto-Record.")
        sel_indices = [
            i
            for i, st in enumerate(existing_steps)
            if st.step_number in selected_nums and not st.locked
        ]
        if sel_indices and any(
            not (existing_steps[i].step_number in selected_nums and not existing_steps[i].locked)
            for i in range(sel_indices[0], sel_indices[-1] + 1)
        ):
            raise ValueError(
                "Please select a contiguous range of unlocked steps to re-run Auto-Record."
            )

    if progress_cb:
        progress_cb(5.0, "Preparing geometry & contact graph")

    suppressed = set(settings.suppressed_leaf_ids) if settings is not None else set()
    if granularity == "leaves":
        units = [l for l in _collect_leaves(tree) if l.id not in suppressed]
    else:
        units = [u for u in tree.children if not ({l.id for l in _collect_leaves(u)}.issubset(suppressed))]
    if not units:
        return {
            "steps": [],
            "support_warnings": [],
            "interlock_warnings": [],
            "diagnostics": [],
            "raw_warnings_count": 0,
            "accepted_manual_count": 0,
            "unresolved_count": 0,
            "selected_strategy": "outside_in",
            "strategy_scores": [],
            "rung_summary": [],
        }

    eff_tol = float(settings.tolerance_mm) if settings is not None else float(contact_tol_mm)
    eff_max = int(settings.max_parts_per_step) if settings is not None else int(max_parts_per_step)
    eff_min = int(settings.min_parts_per_step) if settings is not None else int(min_parts_per_step)
    eff_up = up_axis or (settings.up_axis if settings is not None else "+Y")
    eff_strategy = strategy or (settings.sequence_strategy if settings is not None else "auto")
    eff_profile = category_profile or (settings.category_profile if settings is not None else "generic")
    eff_fastener_order = fastener_order or (settings.fastener_order if settings is not None else "after_host")

    prefix_steps: list[AssemblyStep] = []
    suffix_steps: list[AssemblyStep] = []
    preserved_steps: list[AssemblyStep] = []
    prefix_leaf_ids: set[str] = set()
    suffix_leaf_ids: set[str] = set()
    target_leaf_ids: set[str] = set()
    sequenced_leaf_ids: set[str] = set()

    if mode == "selection" and existing_steps:
        seen_target_slot = False
        for st in existing_steps:
            if not st.parts:
                continue
            if st.step_number in selected_nums and not st.locked:
                seen_target_slot = True
                for sp in st.parts:
                    target_leaf_ids.update(sp.leaf_ids)
                continue
            kept = st.model_copy(update={"source": st.source or "manual"})
            lids = [lid for sp in kept.parts for lid in sp.leaf_ids]
            if not seen_target_slot:
                prefix_steps.append(kept)
                prefix_leaf_ids.update(lids)
            else:
                suffix_steps.append(kept)
                suffix_leaf_ids.update(lids)
        preserved_steps = [*prefix_steps, *suffix_steps]
        sequenced_leaf_ids = prefix_leaf_ids | suffix_leaf_ids
    elif mode == "remaining" and existing_steps:
        for st in existing_steps:
            if st.parts:
                preserved_steps.append(st.model_copy(update={"source": st.source or "manual"}))
                for sp in st.parts:
                    sequenced_leaf_ids.update(sp.leaf_ids)
        prefix_steps = preserved_steps
        prefix_leaf_ids = set(sequenced_leaf_ids)

    # Split partially-sequenced subassemblies so already-sequenced leaves are never duplicated in `remaining`
    if granularity != "leaves" and sequenced_leaf_ids:
        expanded_units: list[AssemblyNode] = []
        for u in units:
            u_leaves_list = _collect_leaves(u)
            u_lids = {l.id for l in u_leaves_list}
            overlap = u_lids & sequenced_leaf_ids
            if overlap and len(overlap) < len(u_lids):
                expanded_units.extend([l for l in u_leaves_list if l.id not in suppressed])
            else:
                expanded_units.append(u)
        units = expanded_units

    units, ctx = _get_cached_solver_context(
        units, cache_dir, file_hash, glb_files, eff_tol, eff_up,
        build_axis=(settings.build_axis if settings else None),
    )

    fixed_obstacles: set[int] = set()
    active_subset: set[int] = set()
    unit_idx_by_leaf: dict[str, int] = {}
    for idx, u in enumerate(units):
        u_leaves = {l.id for l in _collect_leaves(u)}
        for lid in u_leaves:
            unit_idx_by_leaf[lid] = idx
        if mode == "selection":
            if u_leaves and (u_leaves & target_leaf_ids) and not (u_leaves.issubset(sequenced_leaf_ids)):
                active_subset.add(idx)
            elif u_leaves and u_leaves.issubset(prefix_leaf_ids):
                fixed_obstacles.add(idx)
        else:
            if u_leaves and u_leaves.issubset(sequenced_leaf_ids):
                fixed_obstacles.add(idx)
            else:
                active_subset.add(idx)

    if fixed_obstacles and settings is not None and settings.sequence_constraints:
        raise ValueError(
            "Sequence rules require Full Auto-Record while existing steps are preserved. "
            "Unlock or clear the current sequence, then run Full Auto-Record."
        )

    eff_constraints = (
        list(settings.sequence_constraints) + list(getattr(settings, "learned_rules", []) or [])
        if settings is not None
        else []
    )
    start_step_num = (len(prefix_steps) + 1) if mode == "selection" else (len(preserved_steps) + 1)

    def _run_one_strategy(strat_id: str, prog_cb=None) -> list[dict]:
        if strat_id == "beam":
            return _solve_beam_sequence(
                units,
                ctx,
                active_subset=active_subset,
                fixed_obstacles=fixed_obstacles,
                beam_width=4,
                max_checks=6000,
                min_parts_per_step=eff_min,
                max_parts_per_step=eff_max,
                tolerance_mm=eff_tol,
                sequence_constraints=eff_constraints,
                category_profile=eff_profile,
                fastener_order=eff_fastener_order,
                role_overrides=(settings.role_overrides if settings is not None else None),
                anchor_unit_id=(settings.anchor_unit_id if settings is not None else None),
                anchor_instance_path=(settings.anchor_instance_path if settings is not None else None),
                anchor_part_no=(settings.anchor_part_no if settings is not None else None),
                start_step_num=start_step_num,
                step_source="auto",
                settings=settings,
                progress_cb=prog_cb,
                cancel_check=cancel_check,
            )
        if strat_id == "outside_in":
            return _solve_disassembly_sequence(
                units,
                ctx,
                active_subset=active_subset,
                fixed_obstacles=fixed_obstacles,
                min_parts_per_step=eff_min,
                max_parts_per_step=eff_max,
                tolerance_mm=eff_tol,
                sequence_constraints=eff_constraints,
                category_profile=eff_profile,
                fastener_order=eff_fastener_order,
                role_overrides=(settings.role_overrides if settings is not None else None),
                anchor_unit_id=(settings.anchor_unit_id if settings is not None else None),
                anchor_instance_path=(settings.anchor_instance_path if settings is not None else None),
                anchor_part_no=(settings.anchor_part_no if settings is not None else None),
                start_step_num=start_step_num,
                step_source="auto",
                progress_cb=prog_cb,
                cancel_check=cancel_check,
            )
        return _solve_forward_strategy(
            strat_id,  # type: ignore[arg-type]
            units,
            ctx,
            active_subset=active_subset,
            fixed_obstacles=fixed_obstacles,
            min_parts_per_step=eff_min,
            max_parts_per_step=eff_max,
            tolerance_mm=eff_tol,
            sequence_constraints=eff_constraints,
            category_profile=eff_profile,
            fastener_order=eff_fastener_order,
            line_axis=(settings.line_axis if settings is not None else None),
            exposure_band_margin=(settings.exposure_band_margin if settings is not None else 0.25),
            role_overrides=(settings.role_overrides if settings is not None else None),
            start_step_num=start_step_num,
            step_source="auto",
            cancel_check=cancel_check,
        )

    strategy_scores: list[dict] = []
    candidate_strategies: list[str] = ["beam", "outside_in", "bottom_up", "exposure_peel", "line_sweep", "inside_out", "subassembly_first", "axial_stack"]
    eval_settings = (settings.model_copy(update={"sequence_strategy": eff_strategy, "category_profile": eff_profile, "fastener_order": eff_fastener_order}) if settings is not None else None)

    if mode == "full" and eff_strategy == "auto" and active_subset:
        best_rank = None
        best_out = None
        selected_strategy = "outside_in"
        race_t0 = time.time()
        race_budget_s = 18.0
        for s_idx, s_id in enumerate(candidate_strategies):
            if cancel_check and cancel_check():
                raise RuntimeError("Auto-record cancelled by user.")
            if s_idx >= 2 and (time.time() - race_t0) > race_budget_s:
                break
            if progress_cb:
                pct = 12.0 + (s_idx / max(1, len(candidate_strategies))) * 76.0
                progress_cb(pct, f"Evaluating {_STRATEGY_LABELS.get(s_id, s_id)} strategy")
            cand_steps_dicts = _run_one_strategy(s_id)
            for idx_s, s_d in enumerate(cand_steps_dicts, start=1):
                s_d["step_number"] = idx_s
            cand_objs = [AssemblyStep(**s_d) for s_d in cand_steps_dicts]
            # Fast Rung 1-5 Auto-Fix during race (skip expensive 30-ray Rung 7 until winner chosen)
            eval_res = diagnose_and_fix_sequence(
                tree,
                cache_dir,
                file_hash,
                glb_files,
                cand_objs,
                settings=eval_settings,
                up_axis=eff_up,
                include_two_segment=False,
                cancel_check=cancel_check,
            )
            diags = eval_res.get("diagnostics", [])
            eff = eval_res.get("effort_metrics") or _compute_effort_metrics(eval_res.get("steps", []), diags)
            unres_err = int(eff.get("unresolved_errors", 0))
            unres_warn = int(eff.get("unresolved_warnings", 0))
            phase_invs = int(eff.get("phase_inversions", 0))
            flips = int(eff.get("fixture_flips", 0))
            rehand = int(eff.get("loose_rehandling", 0))
            t_chg = int(eff.get("tool_changes", 0))
            st_cnt = int(eff.get("step_count", len(eval_res.get("steps", []))))
            strategy_scores.append({
                "id": s_id,
                "label": _STRATEGY_LABELS[s_id],
                "warnings": unres_err + unres_warn,
                "unresolved_errors": unres_err,
                "unresolved_warnings": unres_warn,
                "phase_inversions": phase_invs,
                "support_warnings": len(eval_res.get("support_warnings", [])),
                "interlock_warnings": len(eval_res.get("interlock_warnings", [])),
                "steps": st_cnt,
                "effort_score": int(eff.get("effort_score", 0)),
                "fixture_flips": flips,
                "loose_rehandling": rehand,
            })
            # Effort-based ranking (root errors -> root warnings -> phase inversions -> flips/rehandling/tools -> steps last)
            rank_key = (unres_err, unres_warn, phase_invs, flips, rehand, t_chg, st_cnt)
            if best_rank is None or rank_key < best_rank:
                best_rank = rank_key
                best_out = eval_res
                selected_strategy = s_id

        assert best_out is not None
        # Finalize winning candidate with full Rung 7 2-segment escape route hints
        win_objs = [AssemblyStep(**s_d) for s_d in best_out["steps"]]
        best_out = diagnose_and_fix_sequence(
            tree, cache_dir, file_hash, glb_files, win_objs, settings=eval_settings, up_axis=eff_up, include_two_segment=True, cancel_check=cancel_check
        )
        combined = best_out["steps"]
        support_warnings = best_out["support_warnings"]
        interlock_warnings = best_out["interlock_warnings"]
        diagnostics = best_out.get("diagnostics", [])
        raw_warnings_count = best_out.get("raw_warnings_count", len(support_warnings) + len(interlock_warnings))
        accepted_manual_count = best_out.get("accepted_manual_count", 0)
        unresolved_count = best_out.get("unresolved_count", len([d for d in diagnostics if d.get("severity") != "info"]))
        rung_summary = best_out.get("rung_summary", [])
        joints_out = best_out.get("joints", [])
        joints_confirmed_out = best_out.get("joints_confirmed_count", 0)
        joints_total_out = best_out.get("joints_total_count", len(joints_out))
        forced_precedence_out = best_out.get("forced_precedence", [])
        deadlock_sccs_out = best_out.get("deadlock_sccs", [])
    else:
        selected_strategy = "outside_in" if eff_strategy == "auto" else eff_strategy
        new_steps_dicts = _run_one_strategy(selected_strategy, prog_cb=progress_cb)
        orig_prefix_locks = [bool(s.locked) for s in prefix_steps]
        locked_prefix = [s.model_copy(update={"locked": True}) for s in prefix_steps] if mode == "remaining" else list(prefix_steps)
        combined = [s.model_dump() for s in locked_prefix] + new_steps_dicts + [s.model_dump() for s in suffix_steps]
        for idx, s in enumerate(combined, start=1):
            s["step_number"] = idx
        step_objs = [AssemblyStep(**s) for s in combined]
        fix_out = diagnose_and_fix_sequence(
            tree,
            cache_dir,
            file_hash,
            glb_files,
            step_objs,
            settings=eval_settings,
            up_axis=eff_up,
            cancel_check=cancel_check,
        )
        combined = fix_out["steps"]
        if mode == "remaining":
            for p_i, was_locked in enumerate(orig_prefix_locks):
                if p_i < len(combined):
                    combined[p_i]["locked"] = was_locked
        support_warnings = fix_out["support_warnings"]
        interlock_warnings = fix_out["interlock_warnings"]
        diagnostics = fix_out.get("diagnostics", [])
        raw_warnings_count = fix_out.get("raw_warnings_count", len(support_warnings) + len(interlock_warnings))
        accepted_manual_count = fix_out.get("accepted_manual_count", 0)
        unresolved_count = fix_out.get("unresolved_count", len([d for d in diagnostics if d.get("severity") != "info"]))
        rung_summary = fix_out.get("rung_summary", [])
        joints_out = fix_out.get("joints", [])
        joints_confirmed_out = fix_out.get("joints_confirmed_count", 0)
        joints_total_out = fix_out.get("joints_total_count", len(joints_out))
        forced_precedence_out = fix_out.get("forced_precedence", [])
        deadlock_sccs_out = fix_out.get("deadlock_sccs", [])

    # Populate station, operation, joint_state, and gate_check cleanly on unlocked auto steps when unset
    for idx_s, s_d in enumerate(combined):
        if s_d.get("locked"):
            continue
        title_l = str(s_d.get("title") or "").lower()
        if not s_d.get("station"):
            if "base" in title_l or "side frame" in title_l or "upright" in title_l:
                s_d["station"] = "Frame jig"
            elif "door" in title_l or "panel" in title_l or "cover" in title_l:
                s_d["station"] = "Final assembly"
            else:
                s_d["station"] = "Assembly bench"
        if idx_s == 0 and not s_d.get("gate_check"):
            s_d["gate_check"] = "Level check"
        if (s_d.get("operation") or "place") == "place" and ("door" in title_l or "closure" in title_l):
            s_d["operation"] = "close"
            s_d["joint_state"] = s_d.get("joint_state") or "final"
            s_d["gate_check"] = s_d.get("gate_check") or "Fit & gap check"

    if progress_cb:
        progress_cb(100.0, f"Auto-recorded {len(combined)} steps ({_STRATEGY_LABELS.get(selected_strategy, selected_strategy)})")

    return {
        "steps": combined,
        "support_warnings": support_warnings,
        "interlock_warnings": interlock_warnings,
        "diagnostics": diagnostics,
        "raw_warnings_count": raw_warnings_count,
        "accepted_manual_count": accepted_manual_count,
        "unresolved_count": unresolved_count,
        "selected_strategy": selected_strategy,
        "strategy_scores": strategy_scores,
        "rung_summary": rung_summary,
        "joints": joints_out,
        "joints_confirmed_count": joints_confirmed_out,
        "joints_total_count": joints_total_out,
        "forced_precedence": forced_precedence_out,
        "deadlock_sccs": deadlock_sccs_out,
    }
