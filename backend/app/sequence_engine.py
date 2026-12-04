"""Dynamic geometry- and contact-graph-driven assembly sequence & collision solver."""

from __future__ import annotations

import json
import math
import threading
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np
import trimesh

from .models import (
    AssemblyNode,
    AssemblyStep,
    ProjectSettings,
    SequenceConstraint,
    UpAxisChoice,
    atomic_write_text,
)
from .step_parser import PARSER_VERSION
from .u3d_writer import decimate_mesh_to

# 26 symmetric candidate directions: 6 cardinal + 12 edge + 8 corner
_RAW_DIRS = (
    [[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]]
    + [[sx, sy, 0] for sx in (1, -1) for sy in (1, -1)]
    + [[0, sy, sz] for sy in (1, -1) for sz in (1, -1)]
    + [[sx, 0, sz] for sx in (1, -1) for sz in (1, -1)]
    + [[sx, sy, sz] for sx in (1, -1) for sy in (1, -1) for sz in (1, -1)]
)
CANDIDATE_DIRS = [np.array(d, dtype=np.float64) / np.linalg.norm(d) for d in _RAW_DIRS]
SEQUENCER_VERSION = 2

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


def _up_vector(up_axis: Optional[str]) -> np.ndarray:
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


def _select_base_anchor(geom: _AssemblyGeomSummary, adj: dict[int, list[int]], pool: set[int]) -> int:
    """Select the primary physical foundation unit purely from elevation, footprint, contacts & volume."""
    max_deg = max((len(adj.get(i, [])) for i in pool), default=1) or 1
    max_vol = max((geom.units[i].volume for i in pool), default=1.0) or 1.0
    min_u = min(geom.units[i].u_min for i in pool)
    floor_tol = geom.skin_tol
    grounded_pool = [i for i in pool if geom.units[i].u_min <= min_u + floor_tol] or list(pool)

    def _foundation_key(i: int):
        g = geom.units[i]
        # Prefer horizontally broad or hollow-frame base foundations over tall thin side walls
        is_horiz_dominant = 1 if (g.horiz_span >= g.u_span or g.fill_ratio < 0.5) else 0
        score = g.rel_footprint * (1.0 + len(adj.get(i, [])) / max_deg) * (1.0 + g.volume / max_vol)
        return (-is_horiz_dominant, -round(score, 6), round(g.u_min, 2), -g.volume, i)

    return min(grounded_pool, key=_foundation_key)


def _classify_all_units(
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
    encloses: list[set[int]],
    enclosed_by: list[set[int]],
    contact_tol_mm: float,
    anchor_idx: int,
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

    return tiers, confs


def _build_support_dag(
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
    tiers: list[int],
    anchor_idx: int,
    contact_tol_mm: float,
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
            # Strictly respect tier hierarchy: higher tiers never support lower tiers
            u, v = (i, j) if ranks[i] < ranks[j] else (j, i)
            if tiers[u] > tiers[v]:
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
            frame_holds_elevated = (
                tiers[u] < tiers[v]
                and not gv.is_grounded
                and gu.u_min <= gv.u_min + contact_tol_mm
                and gu.u_max >= gv.u_min - contact_tol_mm
            )
            host_holds_attachment = (
                (tiers[u] < tiers[v] or (tiers[u] == tiers[v] and gu.volume > gv.volume and gu.footprint > gv.footprint))
                and (gu.volume >= gv.volume or tiers[v] == TIER_DOOR)
            )

            if larger_bearing_below or frame_holds_elevated or host_holds_attachment:
                holders[v].add(u)
                holds[u].add(v)

    # Containment support: hollow base/frame perimeters hold interior units enclosed within their footprint
    for u in range(n):
        gu = geom.units[u]
        if tiers[u] not in (TIER_BASE, TIER_UPRIGHT):
            continue
        if gu.fill_ratio >= 0.5 and tiers[u] != TIER_BASE:
            continue
        for v in range(n):
            if v == u or tiers[v] <= tiers[u]:
                continue
            gv = geom.units[v]
            if (
                gv.h1_min >= gu.h1_min - contact_tol_mm
                and gv.h1_max <= gu.h1_max + contact_tol_mm
                and gv.h2_min >= gu.h2_min - contact_tol_mm
                and gv.h2_max <= gu.h2_max + contact_tol_mm
                and gv.u_min >= gu.u_min - contact_tol_mm
            ):
                holders[v].add(u)
                holds[u].add(v)

    # Gravity-support fallback for non-grounded units with small CAD modeling gaps > contact_tol_mm
    gap_limit = max(contact_tol_mm * 3.0, 0.05 * geom.model_height)
    for v in range(n):
        gv = geom.units[v]
        if gv.is_grounded or holders[v]:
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

    return holders, holds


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

    grouped_units: list[set[int]] = []
    for constraint in constraints:
        if constraint.kind == "before":
            earlier = resolve(constraint.a_part_or_unit or "")
            later = resolve(constraint.b_part_or_unit or "")
            if earlier & later:
                raise ValueError("A 'before' rule cannot refer to overlapping parts or units.")
            for earlier_idx in earlier:
                for later_idx in later:
                    holds[earlier_idx].add(later_idx)
                    holders[later_idx].add(earlier_idx)
        elif constraint.kind == "last":
            last_units = set().union(*(resolve(reference) for reference in constraint.unit_or_part_nos))
            for earlier_idx in range(len(units)):
                if earlier_idx in last_units:
                    continue
                for last_idx in last_units:
                    holds[earlier_idx].add(last_idx)
                    holders[last_idx].add(earlier_idx)
        else:
            group_units = set().union(*(resolve(reference) for reference in constraint.unit_or_part_nos))
            if len(group_units) < 2:
                raise ValueError("A 'keep together' rule must match at least two distinct assembly units.")
            grouped_units.append(group_units)

    indegree = [len(edges) for edges in holders]
    ready = deque(idx for idx, degree in enumerate(indegree) if degree == 0)
    visited = 0
    while ready:
        current = ready.popleft()
        visited += 1
        for dependent in holds[current]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
    if visited != len(units):
        raise ValueError("Sequence constraints conflict with physical support requirements (cycle detected).")

    return grouped_units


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
    pts = pts_list[idx]
    bmin_i, bmax_i = unit_boxes[idx] if unit_boxes is not None else (pts.min(axis=0), pts.max(axis=0))
    min_thick = max(1e-3, float(np.min(np.maximum(0.0, bmax_i - bmin_i))))
    margin = min(max(0.25, tolerance_mm), max(0.25, 0.25 * min_thick))
    contact_eps = min(max(0.25, tolerance_mm), max(0.25, 0.25 * min_thick))
    max_dist = model_diag

    # Quick coarse envelope pre-cull across `idx`'s swept AABB before calling per-unit ray-box tests
    p_lo = pts.min(axis=0)
    p_hi = pts.max(axis=0)
    env_pad = max(margin, contact_eps) + 1e-3
    env_lo = np.minimum(p_lo, p_lo + max_dist * d) - env_pad
    env_hi = np.maximum(p_hi, p_hi + max_dist * d) + env_pad

    blockers: list[int] = []
    for j in active_indices:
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
    if cache_cg and cg_path.exists():
        try:
            raw_cg = json.loads(cg_path.read_text(encoding="utf-8"))
            if (
                isinstance(raw_cg, dict)
                and raw_cg.get("parser_version") == PARSER_VERSION
                and raw_cg.get("refined") is True
                and raw_cg.get("mesh_count") == len(intersector_cache)
                and abs(float(raw_cg.get("tol_mm", -1.0)) - contact_tol_mm) < 1e-6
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


def _solve_disassembly_sequence(
    units: list[AssemblyNode],
    ctx,
    active_subset: Optional[set[int]] = None,
    fixed_obstacles: Optional[set[int]] = None,
    min_parts_per_step: int = 3,
    max_parts_per_step: int = 8,
    tolerance_mm: float = 2.0,
    sequence_constraints: Optional[list[SequenceConstraint]] = None,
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
    anchor_idx = _select_base_anchor(geom, adj, all_pool)
    tiers, confs = _classify_all_units(geom, adj, encloses, enclosed_by, tolerance_mm, anchor_idx)
    holders, holds = _build_support_dag(geom, adj, tiers, anchor_idx, tolerance_mm)
    grouped_units = _apply_sequence_constraints(units, holders, holds, sequence_constraints or [])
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
    steps_indices = _partition_assembly_steps(
        assembly_order, tiers, min_parts_per_step, max_parts_per_step
    )
    steps_indices = _coalesce_grouped_steps(steps_indices, grouped_units)

    steps: list[dict] = []
    placed_boxes: list[tuple[np.ndarray, np.ndarray]] = [boxes[i] for i in fixed]

    for offset_idx, group in enumerate(steps_indices):
        s_num = start_step_num + offset_idx
        step_units = [units[i] for i, _, _ in group]
        any_blocked = any(not is_free for _, _, is_free in group)

        # Dominant tier of the step (Base anchors Step 1; closing doors anchor final closure steps)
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


def _get_cached_solver_context(
    units: list[AssemblyNode],
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    eff_tol: float,
    eff_up: str,
):
    key = (str(cache_dir), file_hash, eff_up, round(eff_tol, 4), tuple(u.id for u in units))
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
        _up_vector(eff_up),
        cache_cg=True,
    )
    with _SOLVER_CACHE_LOCK:
        _SOLVER_CTX_CACHE[key] = (list(units), ctx)
        while len(_SOLVER_CTX_CACHE) > 2:
            _SOLVER_CTX_CACHE.popitem(last=False)
    return list(units), ctx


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
    Validate user-edited/manual sequence steps against the physical support DAG and swept BVH
    without mutating step ordering. Returns updated steps (`collision_checked=True`), warnings,
    and next reachable candidate unit IDs.
    """
    suppressed = set(settings.suppressed_leaf_ids) if settings else set()
    units = [
        u
        for u in tree.children
        if not ({l.id for l in _collect_leaves(u)}.issubset(suppressed))
    ]
    if not units or not steps:
        return {
            "steps": [s.model_dump() for s in steps],
            "support_warnings": [],
            "interlock_warnings": [],
            "reachable_next_unit_ids": [],
        }

    eff_tol = float(settings.tolerance_mm) if settings else 2.0
    eff_up = up_axis or (settings.up_axis if settings else "+Y")
    units_ordered, ctx = _get_cached_solver_context(units, cache_dir, file_hash, glb_files, eff_tol, eff_up)
    mesh_cache, intersector_cache, boxes, _c, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, _pax = ctx

    idx_by_unit_id = {u.id: i for i, u in enumerate(units_ordered)}
    idx_by_leaf: dict[str, int] = {}
    for i, u in enumerate(units_ordered):
        for l in _collect_leaves(u):
            idx_by_leaf[l.id] = i

    anchor_idx = _select_base_anchor(geom, adj, set(range(len(units_ordered))))
    tiers, _ = _classify_all_units(geom, adj, encloses, enclosed_by, eff_tol, anchor_idx)
    holders, _ = _build_support_dag(geom, adj, tiers, anchor_idx, eff_tol)

    placed_indices: set[int] = set()
    support_warnings: list[str] = []
    interlock_warnings: list[str] = []
    updated_steps: list[dict] = []

    for st_num, st in enumerate(steps, start=1):
        step_indices: set[int] = set()
        for sp in st.parts:
            if sp.unit_id in idx_by_unit_id:
                step_indices.add(idx_by_unit_id[sp.unit_id])
            else:
                for lid in sp.leaf_ids:
                    if lid in idx_by_leaf:
                        step_indices.add(idx_by_leaf[lid])

        for u_idx in sorted(step_indices):
            missing_holders = holders[u_idx] - placed_indices - step_indices
            neighbors = set(adj.get(u_idx, []))
            is_lowest = geom.units[u_idx].is_grounded
            if missing_holders or (placed_indices and not is_lowest and not (neighbors & placed_indices)):
                support_warnings.append(
                    f"{st.title or f'Step {st_num}'}: {units_ordered[u_idx].part_no} lacks prior supporting contact."
                )

        new_parts: list[dict] = []
        for sp in st.parts:
            u_idx = idx_by_unit_id.get(sp.unit_id)
            if u_idx is None:
                for lid in sp.leaf_ids:
                    if lid in idx_by_leaf:
                        u_idx = idx_by_leaf[lid]
                        break
            if u_idx is None:
                new_parts.append(sp.model_dump())
                continue
            rdir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
            rn = float(np.linalg.norm(rdir))
            rdir = (rdir / rn) if rn > 1e-8 else _up_vector(eff_up)
            blockers = _find_blocking_obstacles_for_dir(
                u_idx,
                rdir,
                placed_indices,
                pts_list,
                unit_leaf_records,
                boxes,
                geom.model_diag,
                eff_tol,
                mesh_cache,
                intersector_cache,
                stop_after=0,
            )
            is_free = len(blockers) == 0
            if not is_free:
                blocker_names = ", ".join(units_ordered[b].part_no for b in blockers[:3])
                interlock_warnings.append(
                    f"{st.title or f'Step {st_num}'}: {sp.part_no} hits {blocker_names} along its vector."
                )
            new_parts.append(
                sp.model_copy(update={"collision_checked": True, "collision_free": is_free}).model_dump()
            )

        placed_indices.update(step_indices)
        updated_steps.append(st.model_copy(update={"parts": []}).model_dump() | {"parts": new_parts})

    unplaced = set(range(len(units_ordered))) - placed_indices
    reachable_next: list[str] = []
    for u_idx in sorted(unplaced):
        req = holders[u_idx]
        if req.issubset(placed_indices) or not placed_indices:
            reachable_next.append(units_ordered[u_idx].id)

    return {
        "steps": updated_steps,
        "support_warnings": support_warnings,
        "interlock_warnings": interlock_warnings,
        "reachable_next_unit_ids": reachable_next,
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
) -> dict:
    """Fast real-time collision check for a single unit vector used by the 3D Explode Arrow Gizmo."""
    eff_tol = float(settings.tolerance_mm) if settings else 2.0
    eff_up = up_axis or (settings.up_axis if settings else "+Y")
    units_ordered, ctx = _get_cached_solver_context(
        tree.children, cache_dir, file_hash, glb_files, eff_tol, eff_up
    )
    mesh_cache, intersector_cache, boxes, _c, geom, _adj, _eb, _en, pts_list, unit_leaf_records, _pax = ctx
    idx_by_unit_id = {u.id: i for i, u in enumerate(units_ordered)}
    u_idx = idx_by_unit_id.get(unit_id)
    if u_idx is None:
        return {"collision_free": True, "blocking_part_nos": []}

    rdir = np.array(remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
    rn = float(np.linalg.norm(rdir))
    rdir = (rdir / rn) if rn > 1e-8 else _up_vector(eff_up)

    if obstacle_unit_ids:
        obs_set = {idx_by_unit_id[oid] for oid in obstacle_unit_ids if oid in idx_by_unit_id and oid != unit_id}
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
    }


def generate_auto_recorded_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    existing_steps: list[AssemblyStep],
    mode: Literal["full", "remaining"] = "remaining",
    granularity: Literal["units", "leaves"] = "units",
    max_parts_per_step: int = 8,
    min_parts_per_step: int = 3,
    contact_tol_mm: float = 2.0,
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """
    Server-side dynamic Auto-Recorder for Record Mode.
    In `remaining` mode, preserves existing manual steps untouched and validates support order.
    """
    if mode == "full" and any(step.locked for step in existing_steps):
        raise ValueError("Full Auto-Record would overwrite locked steps; unlock them first.")

    if progress_cb:
        progress_cb(5.0, "Preparing geometry & contact graph")

    units = _collect_leaves(tree) if granularity == "leaves" else tree.children
    if not units:
        return {"steps": [], "support_warnings": [], "interlock_warnings": []}

    eff_tol = float(settings.tolerance_mm) if settings is not None else float(contact_tol_mm)
    eff_max = int(settings.max_parts_per_step) if settings is not None else int(max_parts_per_step)
    eff_min = int(settings.min_parts_per_step) if settings is not None else int(min_parts_per_step)
    eff_up = up_axis or (settings.up_axis if settings is not None else "+Y")
    up_vec = _up_vector(eff_up)

    if granularity == "units":
        units, ctx = _get_cached_solver_context(units, cache_dir, file_hash, glb_files, eff_tol, eff_up)
    else:
        ctx = _prepare_solver_context(
            units,
            cache_dir,
            file_hash,
            glb_files,
            eff_tol,
            up_vec,
            cache_cg=False,
        )
    boxes = ctx[2]
    geom: _AssemblyGeomSummary = ctx[4]
    adj = ctx[5]
    enclosed_by = ctx[6]
    encloses = ctx[7]

    preserved_steps: list[AssemblyStep] = []
    sequenced_leaf_ids: set[str] = set()
    if mode == "remaining" and existing_steps:
        for st in existing_steps:
            if st.parts:
                preserved_steps.append(st.model_copy(update={"source": st.source or "manual"}))
                for sp in st.parts:
                    sequenced_leaf_ids.update(sp.leaf_ids)

    fixed_obstacles: set[int] = set()
    active_subset: set[int] = set()
    unit_idx_by_leaf: dict[str, int] = {}
    for idx, u in enumerate(units):
        u_leaves = {l.id for l in _collect_leaves(u)}
        for lid in u_leaves:
            unit_idx_by_leaf[lid] = idx
        if u_leaves and u_leaves.issubset(sequenced_leaf_ids):
            fixed_obstacles.add(idx)
        else:
            active_subset.add(idx)

    if fixed_obstacles and settings is not None and settings.sequence_constraints:
        raise ValueError(
            "Sequence rules require Full Auto-Record while existing steps are preserved. "
            "Unlock or clear the current sequence, then run Full Auto-Record."
        )

    # Check physical support warnings on preserved manual steps using the support DAG
    support_warnings: list[str] = []
    if preserved_steps:
        anchor_idx = _select_base_anchor(geom, adj, set(range(len(units))))
        tiers, _ = _classify_all_units(geom, adj, encloses, enclosed_by, eff_tol, anchor_idx)
        holders, _ = _build_support_dag(geom, adj, tiers, anchor_idx, eff_tol)
        placed_indices: set[int] = set()
        for st in preserved_steps:
            step_indices = {unit_idx_by_leaf[lid] for sp in st.parts for lid in sp.leaf_ids if lid in unit_idx_by_leaf}
            for u_idx in sorted(step_indices):
                missing_holders = holders[u_idx] - placed_indices - step_indices
                neighbors = set(adj.get(u_idx, []))
                is_lowest = geom.units[u_idx].is_grounded
                if missing_holders or (placed_indices and not is_lowest and not (neighbors & placed_indices)):
                    support_warnings.append(
                        f"{st.title}: {units[u_idx].part_no} is missing supporting part(s) from earlier steps."
                    )
            placed_indices.update(step_indices)

    new_steps_dicts = _solve_disassembly_sequence(
        units,
        ctx,
        active_subset=active_subset,
        fixed_obstacles=fixed_obstacles,
        min_parts_per_step=eff_min,
        max_parts_per_step=eff_max,
        tolerance_mm=eff_tol,
        sequence_constraints=settings.sequence_constraints if settings is not None else [],
        start_step_num=len(preserved_steps) + 1,
        step_source="auto",
        progress_cb=progress_cb,
        cancel_check=cancel_check,
    )

    interlock_warnings = [
        f"{st['title']}: {sp['part_no']} flagged potential clearance interlock"
        for st in new_steps_dicts
        for sp in st["parts"]
        if not sp.get("collision_free", True)
    ]

    combined = [s.model_dump() for s in preserved_steps] + new_steps_dicts
    for idx, s in enumerate(combined, start=1):
        s["step_number"] = idx

    if progress_cb:
        progress_cb(100.0, f"Auto-recorded {len(new_steps_dicts)} steps")

    return {
        "steps": combined,
        "support_warnings": support_warnings,
        "interlock_warnings": interlock_warnings,
    }
