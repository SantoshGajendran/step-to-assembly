"""Low-level exact triangle/segment, coplanar sliding, containment, and local penetration checks."""

from __future__ import annotations

from typing import Literal, Optional

import numpy as np
from ..cad.fast_kernels import fast_segments_intersect_triangles as _fk_segments_intersect_triangles
from scipy.spatial import cKDTree
import trimesh


def _segments_intersect_triangles_vec(
    seg_starts: np.ndarray,
    seg_ends: np.ndarray,
    tris: np.ndarray,
    eps: float = 1e-6,
) -> bool:
    """Vectorized Moller-Trumbore segment-vs-triangle batch test (returns True on any hit)."""
    if len(seg_starts) == 0 or len(tris) == 0:
        return False
    jit_hit = _fk_segments_intersect_triangles(seg_starts, seg_ends, tris, eps=eps)
    if jit_hit is not None:
        return jit_hit
    if len(seg_starts) * len(tris) > 250_000 and len(seg_starts) > 64:
        chunk = 64
        for start_i in range(0, len(seg_starts), chunk):
            if _segments_intersect_triangles_vec(
                seg_starts[start_i : start_i + chunk],
                seg_ends[start_i : start_i + chunk],
                tris,
                eps=eps,
            ):
                return True
        return False
    s_min = np.minimum(seg_starts, seg_ends) - eps
    s_max = np.maximum(seg_starts, seg_ends) + eps
    t_min = tris.min(axis=1) - eps
    t_max = tris.max(axis=1) + eps

    overlap = np.all((s_max[:, None, :] >= t_min[None, :, :]) & (s_min[:, None, :] <= t_max[None, :, :]), axis=2)
    s_idx, t_idx = np.nonzero(overlap)
    if len(s_idx) == 0:
        return False

    orig = seg_starts[s_idx]
    dvec = seg_ends[s_idx] - orig
    seg_len = np.linalg.norm(dvec, axis=1)
    valid = seg_len > 1e-9
    if not np.any(valid):
        return False
    orig = orig[valid]
    dvec = dvec[valid] / seg_len[valid, None]
    seg_len = seg_len[valid]
    t_sub = tris[t_idx[valid]]

    v0 = t_sub[:, 0, :]
    e1 = t_sub[:, 1, :] - v0
    e2 = t_sub[:, 2, :] - v0
    h = np.cross(dvec, e2)
    a = np.einsum("ij,ij->i", e1, h)
    non_par = np.abs(a) > 1e-9
    if not np.any(non_par):
        return False

    f = 1.0 / a[non_par]
    s = orig[non_par] - v0[non_par]
    u = f * np.einsum("ij,ij->i", s, h[non_par])
    mask_u = (u > 1e-4) & (u < 1.0 - 1e-4)
    if not np.any(mask_u):
        return False

    f = f[mask_u]
    s = s[mask_u]
    u = u[mask_u]
    e1_m = e1[non_par][mask_u]
    e2_m = e2[non_par][mask_u]
    d_m = dvec[non_par][mask_u]
    len_m = seg_len[non_par][mask_u]

    q = np.cross(s, e1_m)
    v = f * np.einsum("ij,ij->i", d_m, q)
    mask_v = (v > 1e-4) & (u + v < 1.0 - 1e-4)
    if not np.any(mask_v):
        return False

    t = f[mask_v] * np.einsum("ij,ij->i", e2_m[mask_v], q[mask_v])
    end_eps = np.minimum(1e-3, 0.05 * len_m[mask_v])
    return bool(np.any((t > end_eps) & (t < len_m[mask_v] - end_eps)))


def _triangles_intersect(
    tris_a: np.ndarray,
    bounds_a: tuple[np.ndarray, np.ndarray],
    tris_b: np.ndarray,
    bounds_b: tuple[np.ndarray, np.ndarray],
    offset_a: Optional[np.ndarray] = None,
    eps: float = 1e-5,
    tri_bounds_a: Optional[tuple[np.ndarray, np.ndarray]] = None,
    tri_bounds_b: Optional[tuple[np.ndarray, np.ndarray]] = None,
) -> bool:
    """Exact triangle-triangle overlap test between two triangle arrays (with optional translation on A)."""
    bmin_a = bounds_a[0] + offset_a if offset_a is not None else bounds_a[0]
    bmax_a = bounds_a[1] + offset_a if offset_a is not None else bounds_a[1]
    bmin_b, bmax_b = bounds_b
    if np.any(bmax_a < bmin_b - eps) or np.any(bmax_b < bmin_a - eps):
        return False
    if len(tris_a) == 0 or len(tris_b) == 0:
        return False

    if tri_bounds_a is not None and tri_bounds_b is not None:
        from ..cad.fast_kernels import fast_triangles_intersect
        jit_hit = fast_triangles_intersect(
            tris_a, tri_bounds_a[0], tri_bounds_a[1],
            tris_b, tri_bounds_b[0], tri_bounds_b[1],
            offset_a, bounds_b, eps=eps,
        )
        if jit_hit is not None:
            return jit_hit

    if tri_bounds_a is not None:
        ta_min = tri_bounds_a[0] + offset_a if offset_a is not None else tri_bounds_a[0]
        ta_max = tri_bounds_a[1] + offset_a if offset_a is not None else tri_bounds_a[1]
    else:
        ta_raw = tris_a + offset_a if offset_a is not None else tris_a
        ta_min, ta_max = ta_raw.min(axis=1), ta_raw.max(axis=1)
    mask_a = np.all((ta_max >= bmin_b - eps) & (ta_min <= bmax_b + eps), axis=1)
    if not np.any(mask_a):
        return False
    ta_min_a = ta_min[mask_a]
    ta_max_a = ta_max[mask_a]
    sub_a_min = ta_min_a.min(axis=0)
    sub_a_max = ta_max_a.max(axis=0)

    if tri_bounds_b is not None:
        tb_min, tb_max = tri_bounds_b
    else:
        tb_min, tb_max = tris_b.min(axis=1), tris_b.max(axis=1)
    mask_b = np.all((tb_max >= sub_a_min - eps) & (tb_min <= sub_a_max + eps), axis=1)
    if not np.any(mask_b):
        return False
    tb_min_b = tb_min[mask_b]
    tb_max_b = tb_max[mask_b]
    sub_b_min = tb_min_b.min(axis=0)
    sub_b_max = tb_max_b.max(axis=0)
    keep_a = np.all((ta_max_a >= sub_b_min - eps) & (ta_min_a <= sub_b_max + eps), axis=1)
    if not np.any(keep_a):
        return False
    ta_sub = (tris_a[mask_a][keep_a] + offset_a) if offset_a is not None else tris_a[mask_a][keep_a]
    tb_sub = tris_b[mask_b]

    p0, p1, p2 = ta_sub[:, 0, :], ta_sub[:, 1, :], ta_sub[:, 2, :]
    if _segments_intersect_triangles_vec(
        np.concatenate([p0, p1, p2], axis=0),
        np.concatenate([p1, p2, p0], axis=0),
        tb_sub,
        eps=eps,
    ):
        return True

    q0, q1, q2 = tb_sub[:, 0, :], tb_sub[:, 1, :], tb_sub[:, 2, :]
    return _segments_intersect_triangles_vec(
        np.concatenate([q0, q1, q2], axis=0),
        np.concatenate([q1, q2, q0], axis=0),
        ta_sub,
        eps=eps,
    )


def _point_containment_state(
    pt: np.ndarray,
    mesh_b: trimesh.Trimesh,
    tris_b: np.ndarray,
    bounds_b: tuple[np.ndarray, np.ndarray],
) -> Literal["inside", "outside", "indeterminate"]:
    """Containment state distinguishing closed watertight solids from non-watertight shells."""
    bmin_b, bmax_b = bounds_b
    if np.any(pt < bmin_b - 1e-4) or np.any(pt > bmax_b + 1e-4):
        return "outside"
    if mesh_b.is_watertight:
        try:
            return "inside" if bool(mesh_b.contains(pt.reshape(1, 3))[0]) else "outside"
        except Exception:
            pass
    if len(tris_b) == 0:
        return "outside"
    span = float(np.linalg.norm(bmax_b - bmin_b)) + 10.0
    dirs = (
        (0, 1.0, np.array([1.0, 0.0, 0.0], dtype=np.float64)),
        (0, -1.0, np.array([-1.0, 0.0, 0.0], dtype=np.float64)),
        (1, 1.0, np.array([0.0, 1.0, 0.0], dtype=np.float64)),
        (1, -1.0, np.array([0.0, -1.0, 0.0], dtype=np.float64)),
        (2, 1.0, np.array([0.0, 0.0, 1.0], dtype=np.float64)),
        (2, -1.0, np.array([0.0, 0.0, -1.0], dtype=np.float64)),
    )
    tb_min = tris_b.min(axis=1)
    tb_max = tris_b.max(axis=1)
    odd_votes = 0
    for ax, sgn, d in dirs:
        k1 = (ax + 1) % 3
        k2 = (ax + 2) % 3
        aabb_mask = (
            (tb_min[:, k1] - 1e-5 <= pt[k1]) & (tb_max[:, k1] + 1e-5 >= pt[k1])
            & (tb_min[:, k2] - 1e-5 <= pt[k2]) & (tb_max[:, k2] + 1e-5 >= pt[k2])
            & ((tb_max[:, ax] > pt[ax] + 1e-5) if sgn > 0 else (tb_min[:, ax] < pt[ax] - 1e-5))
        )
        if not np.any(aabb_mask):
            continue
        tris_sub = tris_b[aabb_mask]
        v0 = tris_sub[:, 0, :]
        e1 = tris_sub[:, 1, :] - v0
        e2 = tris_sub[:, 2, :] - v0
        h = np.cross(np.broadcast_to(d, e2.shape), e2)
        a = np.einsum("ij,ij->i", e1, h)
        non_par = np.abs(a) > 1e-9
        if not np.any(non_par):
            continue
        f = 1.0 / a[non_par]
        s = pt - v0[non_par]
        u = f * np.einsum("ij,ij->i", s, h[non_par])
        mu = (u >= -1e-6) & (u <= 1.0 + 1e-6)
        if not np.any(mu):
            continue
        q = np.cross(s[mu], e1[non_par][mu])
        v = f[mu] * np.einsum("ij,ij->i", np.broadcast_to(d, q.shape), q)
        mv = (v >= -1e-6) & (u[mu] + v <= 1.0 + 1e-6)
        if not np.any(mv):
            continue
        t = f[mu][mv] * np.einsum("ij,ij->i", e2[non_par][mu][mv], q[mv])
        hits = int(np.sum((t > 1e-5) & (t < span)))
        if hits % 2 == 1:
            odd_votes += 1
    if odd_votes >= 4:
        return "inside"
    if odd_votes == 0:
        return "outside"
    return "indeterminate"


def _is_point_inside_mesh(
    pt: np.ndarray,
    mesh_b: trimesh.Trimesh,
    tris_b: np.ndarray,
    bounds_b: tuple[np.ndarray, np.ndarray],
) -> bool:
    """Containment check that works for both watertight and open/non-watertight CAD shells."""
    return _point_containment_state(pt, mesh_b, tris_b, bounds_b) == "inside"


def _coplanar_sliding_overlap(
    tris_a: np.ndarray,
    bounds_a: tuple[np.ndarray, np.ndarray],
    tris_b: np.ndarray,
    bounds_b: tuple[np.ndarray, np.ndarray],
    offset_a: Optional[np.ndarray],
    seg_dir: np.ndarray,
    gap_tol: float = 0.05,
    tri_bounds_a: Optional[tuple[np.ndarray, np.ndarray]] = None,
    tri_bounds_b: Optional[tuple[np.ndarray, np.ndarray]] = None,
    tri_normals_a: Optional[np.ndarray] = None,
    tri_normals_b: Optional[np.ndarray] = None,
) -> bool:
    """Detect two coplanar faces sliding across each other at ~0mm gap with 2D area overlap."""
    bmin_a = bounds_a[0] + offset_a if offset_a is not None else bounds_a[0]
    bmax_a = bounds_a[1] + offset_a if offset_a is not None else bounds_a[1]
    bmin_b, bmax_b = bounds_b
    if np.any(bmax_a < bmin_b - gap_tol) or np.any(bmax_b < bmin_a - gap_tol):
        return False
    if len(tris_a) == 0 or len(tris_b) == 0:
        return False
    if tri_bounds_a is not None and tri_bounds_b is not None and tri_normals_a is not None and tri_normals_b is not None:
        from ..cad.fast_kernels import fast_coplanar_sliding_overlap
        jit_hit = fast_coplanar_sliding_overlap(
            tris_a, tri_bounds_a[0], tri_bounds_a[1], tri_normals_a,
            tris_b, tri_bounds_b[0], tri_bounds_b[1], tri_normals_b,
            offset_a, bounds_b, seg_dir, gap_tol=gap_tol,
        )
        if jit_hit is not None:
            return jit_hit
    if tri_bounds_a is not None:
        ta_min = tri_bounds_a[0] + offset_a if offset_a is not None else tri_bounds_a[0]
        ta_max = tri_bounds_a[1] + offset_a if offset_a is not None else tri_bounds_a[1]
    else:
        ta_raw = tris_a + offset_a if offset_a is not None else tris_a
        ta_min, ta_max = ta_raw.min(axis=1), ta_raw.max(axis=1)
    mask_a = np.all((ta_max >= bmin_b - gap_tol) & (ta_min <= bmax_b + gap_tol), axis=1)
    if not np.any(mask_a):
        return False
    sub_a_min = ta_min[mask_a].min(axis=0)
    sub_a_max = ta_max[mask_a].max(axis=0)
    if tri_bounds_b is not None:
        tb_min, tb_max = tri_bounds_b
    else:
        tb_min, tb_max = tris_b.min(axis=1), tris_b.max(axis=1)
    mask_b = np.all((tb_max >= sub_a_min - gap_tol) & (tb_min <= sub_a_max + gap_tol), axis=1)
    if not np.any(mask_b):
        return False
    sub_b_min = tb_min[mask_b].min(axis=0)
    sub_b_max = tb_max[mask_b].max(axis=0)
    keep_a = np.all((ta_max[mask_a] >= sub_b_min - gap_tol) & (ta_min[mask_a] <= sub_b_max + gap_tol), axis=1)
    if not np.any(keep_a):
        return False

    if tri_normals_a is not None:
        na = tri_normals_a[mask_a][keep_a]
    else:
        ta_tmp = tris_a[mask_a][keep_a]
        na = np.cross(ta_tmp[:, 1] - ta_tmp[:, 0], ta_tmp[:, 2] - ta_tmp[:, 0])
        na_l = np.linalg.norm(na, axis=1, keepdims=True)
        na = na / np.maximum(1e-12, na_l)
    # Pre-filter faces nearly parallel to motion direction BEFORE building na @ nb.T
    slide_a = np.abs(na @ seg_dir) <= 0.25
    if not np.any(slide_a):
        return False
    na = na[slide_a]
    ta_sub_v0 = tris_a[mask_a][keep_a][slide_a, 0]
    if offset_a is not None:
        ta_sub_v0 = ta_sub_v0 + offset_a
    ta_sub_min = ta_min[mask_a][keep_a][slide_a]
    ta_sub_max = ta_max[mask_a][keep_a][slide_a]

    if tri_normals_b is not None:
        nb = tri_normals_b[mask_b]
    else:
        tb_tmp = tris_b[mask_b]
        nb = np.cross(tb_tmp[:, 1] - tb_tmp[:, 0], tb_tmp[:, 2] - tb_tmp[:, 0])
        nb_l = np.linalg.norm(nb, axis=1, keepdims=True)
        nb = nb / np.maximum(1e-12, nb_l)
    # Conservative upper bound: if |na·nb| > 0.995 and |na·d| <= 0.25, then
    # |nb·d| <= 0.25 + sqrt(2*(1-0.995)) = 0.35 < 0.36, so zero valid pairs can be dropped.
    slide_b = np.abs(nb @ seg_dir) <= 0.36
    if not np.any(slide_b):
        return False
    nb = nb[slide_b]
    tb_sub_v0 = tris_b[mask_b][slide_b, 0]
    tb_sub_min = tb_min[mask_b][slide_b]
    tb_sub_max = tb_max[mask_b][slide_b]

    # Chunk na @ nb.T if large to avoid huge allocations / OOM on high-poly CAD faces
    chunk_a = 256
    for s_a in range(0, len(na), chunk_a):
        e_a = min(len(na), s_a + chunk_a)
        dots = np.abs(na[s_a:e_a] @ nb.T)
        ia_loc, ib = np.nonzero(dots > 0.995)
        if len(ia_loc) == 0:
            continue
        ia = ia_loc + s_a
        n_vecs = na[ia]
        # Vectorized plane separation check
        plane_d = np.abs(np.einsum("ij,ij->i", ta_sub_v0[ia] - tb_sub_v0[ib], n_vecs))
        close_mask = plane_d <= gap_tol
        if not np.any(close_mask):
            continue
        ia = ia[close_mask]
        ib = ib[close_mask]
        n_vecs = n_vecs[close_mask]
        drop_ax = np.argmax(np.abs(n_vecs), axis=1)
        ov_all = np.minimum(ta_sub_max[ia], tb_sub_max[ib]) - np.maximum(ta_sub_min[ia], tb_sub_min[ib])
        # All 3 axes except `drop_ax` must overlap by > 0.2 mm
        for k_ax in (0, 1, 2):
            need = drop_ax != k_ax
            if np.any(need):
                ov_ok = ov_all[:, k_ax] > 0.2
                valid = (~need) | ov_ok
                if not np.any(valid):
                    ia = ia[:0]
                    break
                ia = ia[valid]
                ib = ib[valid]
                drop_ax = drop_ax[valid]
                ov_all = ov_all[valid]
        if len(ia) > 0:
            return True
    return False


def _local_interference_depth(
    pts_a: np.ndarray,
    offset_a: np.ndarray,
    mesh_b: trimesh.Trimesh,
    tree_b: Optional[cKDTree],
    motion_dir: np.ndarray,
) -> float:
    """Estimate local lateral/normal interference depth at a seated pose (0.0 if disjoint)."""
    moved_pts = pts_a + offset_a
    if len(moved_pts) == 0 or tree_b is None or len(mesh_b.faces) == 0:
        return 0.0
    if mesh_b.is_watertight:
        try:
            sd = trimesh.proximity.signed_distance(mesh_b, moved_pts)
            pen = float(np.max(sd))
            return max(0.0, pen)
        except Exception:
            pass
    bmin_b, bmax_b = mesh_b.bounds
    inside = np.all((moved_pts >= bmin_b - 1e-4) & (moved_pts <= bmax_b + 1e-4), axis=1)
    if not np.any(inside):
        return 0.0
    sub = moved_pts[inside]
    dists, idxs = tree_b.query(sub, k=1)
    obs_pts = tree_b.data[idxs]
    delta = sub - obs_pts
    axial = np.outer(np.dot(delta, motion_dir), motion_dir)
    lateral = np.linalg.norm(delta - axial, axis=1)
    return float(np.max(lateral)) if len(lateral) > 0 else 0.0
