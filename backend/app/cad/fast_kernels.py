"""Optional Numba-accelerated geometry kernels with safe first-call warm-compile fallback to NumPy.

All kernels guarantee identical hit/miss semantics to their pure-NumPy equivalents.
If Numba fails to import, JIT-compile, or cache (including TypingError or PyInstaller
frozen-build RuntimeError), the module logs the error once and permanently falls back
to pure NumPy.
"""

from __future__ import annotations

import logging
import math
import sys
import threading

import numpy as np

_LOGGER = logging.getLogger(__name__)

_NUMBA_AVAILABLE = False
_NUMBA_INIT_DONE = False
_NUMBA_INIT_LOCK = threading.Lock()
_NUMBA_ERROR: str | None = None


def _fast_ray_bundle_hits_mesh_numpy(
    tris: np.ndarray,
    t_min: np.ndarray,
    t_max: np.ndarray,
    origins: np.ndarray,
    direction: np.ndarray,
    contact_eps: float,
    max_dist: float,
) -> bool:
    """Pure-NumPy ray-bundle vs triangle-mesh intersection (exact reference implementation)."""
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
    dx = float(direction[0])
    dy = float(direction[1])
    dz = float(direction[2])
    if abs(dx) < 0.9:
        rx, ry, rz = 1.0, 0.0, 0.0
    else:
        rx, ry, rz = 0.0, 1.0, 0.0
    # Manual 3D cross products avoid np.cross axis-normalization overhead
    ux = ry * dz - rz * dy
    uy = rz * dx - rx * dz
    uz = rx * dy - ry * dx
    un = math.sqrt(ux * ux + uy * uy + uz * uz)
    if un < 1e-12:
        un = 1e-12
    ux, uy, uz = ux / un, uy / un, uz / un
    vx = dy * uz - dz * uy
    vy = dz * ux - dx * uz
    vz = dx * uy - dy * ux
    basis = np.array(
        [[ux, vx, dx], [uy, vy, dy], [uz, vz, dz]],
        dtype=np.float64,
    )

    ro = origins @ basis
    ru, rv, rd = ro[:, 0], ro[:, 1], ro[:, 2]

    tp = sub_tris @ basis
    pu, pv, pd = tp[:, :, 0], tp[:, :, 1], tp[:, :, 2]

    ru_min, ru_max = float(ru.min()), float(ru.max())
    rv_min, rv_max = float(rv.min()), float(rv.max())
    rd_min, rd_max = float(rd.min()), float(rd.max())

    cand = (
        (pu.max(axis=1) >= ru_min - 1e-6)
        & (pu.min(axis=1) <= ru_max + 1e-6)
        & (pv.max(axis=1) >= rv_min - 1e-6)
        & (pv.min(axis=1) <= rv_max + 1e-6)
        & (pd.max(axis=1) >= rd_min + contact_eps - 1e-6)
        & (pd.min(axis=1) <= rd_max + max_dist + 1e-6)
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


def _build_numba_kernels():
    """Attempt to import, define, and warm-compile Numba kernels with real dtypes."""
    from numba import njit

    use_cache = not bool(getattr(sys, "frozen", False))

    @njit(cache=use_cache, nogil=True)
    def _ray_bundle_hits_mesh_jit(
        tris: np.ndarray,
        t_min: np.ndarray,
        t_max: np.ndarray,
        origins: np.ndarray,
        direction: np.ndarray,
        contact_eps: float,
        max_dist: float,
    ) -> bool:
        n_tris = tris.shape[0]
        n_rays = origins.shape[0]
        if n_tris == 0 or n_rays == 0:
            return False

        dx = direction[0]
        dy = direction[1]
        dz = direction[2]

        # Swept ray-bundle AABB
        b_lo0 = 1e300
        b_lo1 = 1e300
        b_lo2 = 1e300
        b_hi0 = -1e300
        b_hi1 = -1e300
        b_hi2 = -1e300
        for r in range(n_rays):
            ox = origins[r, 0]
            oy = origins[r, 1]
            oz = origins[r, 2]
            sx = ox + contact_eps * dx
            sy = oy + contact_eps * dy
            sz = oz + contact_eps * dz
            ex = ox + max_dist * dx
            ey = oy + max_dist * dy
            ez = oz + max_dist * dz
            if sx < b_lo0:
                b_lo0 = sx
            if ex < b_lo0:
                b_lo0 = ex
            if sy < b_lo1:
                b_lo1 = sy
            if ey < b_lo1:
                b_lo1 = ey
            if sz < b_lo2:
                b_lo2 = sz
            if ez < b_lo2:
                b_lo2 = ez
            if sx > b_hi0:
                b_hi0 = sx
            if ex > b_hi0:
                b_hi0 = ex
            if sy > b_hi1:
                b_hi1 = sy
            if ey > b_hi1:
                b_hi1 = ey
            if sz > b_hi2:
                b_hi2 = sz
            if ez > b_hi2:
                b_hi2 = ez
        b_lo0 -= 1e-4
        b_lo1 -= 1e-4
        b_lo2 -= 1e-4
        b_hi0 += 1e-4
        b_hi1 += 1e-4
        b_hi2 += 1e-4

        # Orthonormal ray basis (u, v, d)
        if abs(dx) < 0.9:
            rx, ry, rz = 1.0, 0.0, 0.0
        else:
            rx, ry, rz = 0.0, 1.0, 0.0
        ux = ry * dz - rz * dy
        uy = rz * dx - rx * dz
        uz = rx * dy - ry * dx
        un = math.sqrt(ux * ux + uy * uy + uz * uz)
        if un < 1e-12:
            un = 1e-12
        ux /= un
        uy /= un
        uz /= un
        vx = dy * uz - dz * uy
        vy = dz * ux - dx * uz
        vz = dx * uy - dy * ux

        # Precompute projected ray origins
        ru = np.empty(n_rays, dtype=np.float64)
        rv = np.empty(n_rays, dtype=np.float64)
        rd = np.empty(n_rays, dtype=np.float64)
        ru_min = 1e300
        ru_max = -1e300
        rv_min = 1e300
        rv_max = -1e300
        rd_min = 1e300
        rd_max = -1e300
        for r in range(n_rays):
            ox = origins[r, 0]
            oy = origins[r, 1]
            oz = origins[r, 2]
            cu = ox * ux + oy * uy + oz * uz
            cv = ox * vx + oy * vy + oz * vz
            cd = ox * dx + oy * dy + oz * dz
            ru[r] = cu
            rv[r] = cv
            rd[r] = cd
            if cu < ru_min:
                ru_min = cu
            if cu > ru_max:
                ru_max = cu
            if cv < rv_min:
                rv_min = cv
            if cv > rv_max:
                rv_max = cv
            if cd < rd_min:
                rd_min = cd
            if cd > rd_max:
                rd_max = cd

        ru_lo = ru_min - 1e-6
        ru_hi = ru_max + 1e-6
        rv_lo = rv_min - 1e-6
        rv_hi = rv_max + 1e-6
        rd_lo = rd_min + contact_eps - 1e-6
        rd_hi = rd_max + max_dist + 1e-6

        for i in range(n_tris):
            # 3D swept-bundle AABB pre-cull
            if (
                t_max[i, 0] < b_lo0
                or t_min[i, 0] > b_hi0
                or t_max[i, 1] < b_lo1
                or t_min[i, 1] > b_hi1
                or t_max[i, 2] < b_lo2
                or t_min[i, 2] > b_hi2
            ):
                continue

            x0, y0, z0 = tris[i, 0, 0], tris[i, 0, 1], tris[i, 0, 2]
            x1, y1, z1 = tris[i, 1, 0], tris[i, 1, 1], tris[i, 1, 2]
            x2, y2, z2 = tris[i, 2, 0], tris[i, 2, 1], tris[i, 2, 2]

            u0 = x0 * ux + y0 * uy + z0 * uz
            u1 = x1 * ux + y1 * uy + z1 * uz
            u2 = x2 * ux + y2 * uy + z2 * uz
            tu_lo = u0 if u0 < u1 else u1
            if u2 < tu_lo:
                tu_lo = u2
            tu_hi = u0 if u0 > u1 else u1
            if u2 > tu_hi:
                tu_hi = u2
            if tu_hi < ru_lo or tu_lo > ru_hi:
                continue

            v0 = x0 * vx + y0 * vy + z0 * vz
            v1 = x1 * vx + y1 * vy + z1 * vz
            v2 = x2 * vx + y2 * vy + z2 * vz
            tv_lo = v0 if v0 < v1 else v1
            if v2 < tv_lo:
                tv_lo = v2
            tv_hi = v0 if v0 > v1 else v1
            if v2 > tv_hi:
                tv_hi = v2
            if tv_hi < rv_lo or tv_lo > rv_hi:
                continue

            d0 = x0 * dx + y0 * dy + z0 * dz
            d1 = x1 * dx + y1 * dy + z1 * dz
            d2 = x2 * dx + y2 * dy + z2 * dz
            td_lo = d0 if d0 < d1 else d1
            if d2 < td_lo:
                td_lo = d2
            td_hi = d0 if d0 > d1 else d1
            if d2 > td_hi:
                td_hi = d2
            if td_hi < rd_lo or td_lo > rd_hi:
                continue

            area = (u1 - u0) * (v2 - v0) - (v1 - v0) * (u2 - u0)
            if abs(area) <= 1e-9:
                continue
            sign = 1.0 if area > 0.0 else -1.0
            tol = -1e-6 * abs(area)
            tu_lo -= 1e-5
            tu_hi += 1e-5
            tv_lo -= 1e-5
            tv_hi += 1e-5
            td_lo -= 1e-5
            td_hi += 1e-5

            for r in range(n_rays):
                ou = ru[r]
                if ou < tu_lo or ou > tu_hi:
                    continue
                ov = rv[r]
                if ov < tv_lo or ov > tv_hi:
                    continue
                od = rd[r]
                if td_hi < od + contact_eps or td_lo > od + max_dist:
                    continue

                w0 = (u2 - u1) * (ov - v1) - (v2 - v1) * (ou - u1)
                if w0 * sign < tol:
                    continue
                w1 = (u0 - u2) * (ov - v2) - (v0 - v2) * (ou - u2)
                if w1 * sign < tol:
                    continue
                w2 = (u1 - u0) * (ov - v0) - (v1 - v0) * (ou - u0)
                if w2 * sign < tol:
                    continue

                t = (w0 * d0 + w1 * d1 + w2 * d2) / area - od
                if contact_eps <= t <= max_dist:
                    return True

        return False

    @njit(cache=use_cache, nogil=True)
    def _segments_intersect_triangles_jit(
        seg_starts: np.ndarray,
        seg_ends: np.ndarray,
        tris: np.ndarray,
        eps: float,
    ) -> bool:
        n_segs = seg_starts.shape[0]
        n_tris = tris.shape[0]
        if n_segs == 0 or n_tris == 0:
            return False

        # Compute global overlap AABB first to reject non-overlapping geometry in O(n)
        gs_lo0, gs_lo1, gs_lo2 = 1e300, 1e300, 1e300
        gs_hi0, gs_hi1, gs_hi2 = -1e300, -1e300, -1e300
        for s_i in range(n_segs):
            ox, oy, oz = seg_starts[s_i, 0], seg_starts[s_i, 1], seg_starts[s_i, 2]
            ex, ey, ez = seg_ends[s_i, 0], seg_ends[s_i, 1], seg_ends[s_i, 2]
            x0 = ox if ox < ex else ex
            x1 = ox if ox > ex else ex
            y0 = oy if oy < ey else ey
            y1 = oy if oy > ey else ey
            z0 = oz if oz < ez else ez
            z1 = oz if oz > ez else ez
            if x0 < gs_lo0:
                gs_lo0 = x0
            if x1 > gs_hi0:
                gs_hi0 = x1
            if y0 < gs_lo1:
                gs_lo1 = y0
            if y1 > gs_hi1:
                gs_hi1 = y1
            if z0 < gs_lo2:
                gs_lo2 = z0
            if z1 > gs_hi2:
                gs_hi2 = z1
        gs_lo0 -= eps
        gs_lo1 -= eps
        gs_lo2 -= eps
        gs_hi0 += eps
        gs_hi1 += eps
        gs_hi2 += eps

        gt_lo0, gt_lo1, gt_lo2 = 1e300, 1e300, 1e300
        gt_hi0, gt_hi1, gt_hi2 = -1e300, -1e300, -1e300
        for t_i in range(n_tris):
            for v_i in range(3):
                vx, vy, vz = tris[t_i, v_i, 0], tris[t_i, v_i, 1], tris[t_i, v_i, 2]
                if vx < gt_lo0:
                    gt_lo0 = vx
                if vx > gt_hi0:
                    gt_hi0 = vx
                if vy < gt_lo1:
                    gt_lo1 = vy
                if vy > gt_hi1:
                    gt_hi1 = vy
                if vz < gt_lo2:
                    gt_lo2 = vz
                if vz > gt_hi2:
                    gt_hi2 = vz
        gt_lo0 -= eps
        gt_lo1 -= eps
        gt_lo2 -= eps
        gt_hi0 += eps
        gt_hi1 += eps
        gt_hi2 += eps

        ov_lo0 = gs_lo0 if gs_lo0 > gt_lo0 else gt_lo0
        ov_hi0 = gs_hi0 if gs_hi0 < gt_hi0 else gt_hi0
        if ov_hi0 < ov_lo0:
            return False
        ov_lo1 = gs_lo1 if gs_lo1 > gt_lo1 else gt_lo1
        ov_hi1 = gs_hi1 if gs_hi1 < gt_hi1 else gt_hi1
        if ov_hi1 < ov_lo1:
            return False
        ov_lo2 = gs_lo2 if gs_lo2 > gt_lo2 else gt_lo2
        ov_hi2 = gs_hi2 if gs_hi2 < gt_hi2 else gt_hi2
        if ov_hi2 < ov_lo2:
            return False

        # Collect only segments touching the mutual overlap AABB and sort by sx_lo for sweep-and-prune
        keep_seg = np.empty(n_segs, dtype=np.int64)
        keep_sx_lo = np.empty(n_segs, dtype=np.float64)
        m_segs = 0
        for s_i in range(n_segs):
            ox, oy, oz = seg_starts[s_i, 0], seg_starts[s_i, 1], seg_starts[s_i, 2]
            ex, ey, ez = seg_ends[s_i, 0], seg_ends[s_i, 1], seg_ends[s_i, 2]
            sx_lo = ox if ox < ex else ex
            sx_hi = ox if ox > ex else ex
            if sx_hi < ov_lo0 or sx_lo > ov_hi0:
                continue
            sy_lo = oy if oy < ey else ey
            sy_hi = oy if oy > ey else ey
            if sy_hi < ov_lo1 or sy_lo > ov_hi1:
                continue
            sz_lo = oz if oz < ez else ez
            sz_hi = oz if oz > ez else ez
            if sz_hi < ov_lo2 or sz_lo > ov_hi2:
                continue
            keep_seg[m_segs] = s_i
            keep_sx_lo[m_segs] = sx_lo
            m_segs += 1
        if m_segs == 0:
            return False

        order = np.argsort(keep_sx_lo[:m_segs])
        s_idx_sorted = keep_seg[order]
        s_lo_sorted = keep_sx_lo[order]
        s_max_hi = -1e300
        s_hi_sorted = np.empty(m_segs, dtype=np.float64)
        for k in range(m_segs):
            si = s_idx_sorted[k]
            ox = seg_starts[si, 0]
            ex = seg_ends[si, 0]
            hi = ox if ox > ex else ex
            s_hi_sorted[k] = hi
            if hi > s_max_hi:
                s_max_hi = hi

        # Sweep-and-prune over sorted segments (breaks early when sx_lo > tx_hi)
        for t_i in range(n_tris):
            x0, y0, z0 = tris[t_i, 0, 0], tris[t_i, 0, 1], tris[t_i, 0, 2]
            x1, y1, z1 = tris[t_i, 1, 0], tris[t_i, 1, 1], tris[t_i, 1, 2]
            x2, y2, z2 = tris[t_i, 2, 0], tris[t_i, 2, 1], tris[t_i, 2, 2]
            tx_lo = x0 if x0 < x1 else x1
            if x2 < tx_lo:
                tx_lo = x2
            tx_hi = x0 if x0 > x1 else x1
            if x2 > tx_hi:
                tx_hi = x2
            tx_lo -= eps
            tx_hi += eps
            if tx_hi < ov_lo0 or tx_lo > ov_hi0 or tx_lo > s_max_hi:
                continue
            ty_lo = y0 if y0 < y1 else y1
            if y2 < ty_lo:
                ty_lo = y2
            ty_hi = y0 if y0 > y1 else y1
            if y2 > ty_hi:
                ty_hi = y2
            ty_lo -= eps
            ty_hi += eps
            if ty_hi < ov_lo1 or ty_lo > ov_hi1:
                continue
            tz_lo = z0 if z0 < z1 else z1
            if z2 < tz_lo:
                tz_lo = z2
            tz_hi = z0 if z0 > z1 else z1
            if z2 > tz_hi:
                tz_hi = z2
            tz_lo -= eps
            tz_hi += eps
            if tz_hi < ov_lo2 or tz_lo > ov_hi2:
                continue

            e1x, e1y, e1z = x1 - x0, y1 - y0, z1 - z0
            e2x, e2y, e2z = x2 - x0, y2 - y0, z2 - z0

            for k in range(m_segs):
                if s_lo_sorted[k] > tx_hi:
                    break
                if s_hi_sorted[k] < tx_lo:
                    continue
                s_i = s_idx_sorted[k]
                ox, oy, oz = seg_starts[s_i, 0], seg_starts[s_i, 1], seg_starts[s_i, 2]
                ex, ey, ez = seg_ends[s_i, 0], seg_ends[s_i, 1], seg_ends[s_i, 2]
                sy_lo = oy if oy < ey else ey
                sy_hi = oy if oy > ey else ey
                if sy_hi < ty_lo or sy_lo > ty_hi:
                    continue
                sz_lo = oz if oz < ez else ez
                sz_hi = oz if oz > ez else ez
                if sz_hi < tz_lo or sz_lo > tz_hi:
                    continue

                dvx, dvy, dvz = ex - ox, ey - oy, ez - oz
                seg_len = math.sqrt(dvx * dvx + dvy * dvy + dvz * dvz)
                if seg_len <= 1e-9:
                    continue
                dx, dy, dz = dvx / seg_len, dvy / seg_len, dvz / seg_len

                hx = dy * e2z - dz * e2y
                hy = dz * e2x - dx * e2z
                hz = dx * e2y - dy * e2x
                a = e1x * hx + e1y * hy + e1z * hz
                if abs(a) <= 1e-9:
                    continue
                f = 1.0 / a
                sx, sy, sz = ox - x0, oy - y0, oz - z0
                u = f * (sx * hx + sy * hy + sz * hz)
                if u <= 1e-4 or u >= 1.0 - 1e-4:
                    continue
                qx = sy * e1z - sz * e1y
                qy = sz * e1x - sx * e1z
                qz = sx * e1y - sy * e1x
                v = f * (dx * qx + dy * qy + dz * qz)
                if v <= 1e-4 or (u + v) >= 1.0 - 1e-4:
                    continue
                t = f * (e2x * qx + e2y * qy + e2z * qz)
                end_eps = 1e-3 if 1e-3 < 0.05 * seg_len else 0.05 * seg_len
                if end_eps < t < seg_len - end_eps:
                    return True

        return False

    @njit(cache=use_cache, nogil=True)
    def _seg_tri_hit(
        sx: float, sy: float, sz: float,
        ex: float, ey: float, ez: float,
        v0x: float, v0y: float, v0z: float,
        v1x: float, v1y: float, v1z: float,
        v2x: float, v2y: float, v2z: float,
        eps: float,
    ) -> bool:
        dx = ex - sx
        dy = ey - sy
        dz = ez - sz
        seg_len = (dx * dx + dy * dy + dz * dz) ** 0.5
        if seg_len <= 1e-8:
            return False
        inv_l = 1.0 / seg_len
        dx *= inv_l
        dy *= inv_l
        dz *= inv_l

        e1x = v1x - v0x
        e1y = v1y - v0y
        e1z = v1z - v0z
        e2x = v2x - v0x
        e2y = v2y - v0y
        e2z = v2z - v0z

        hx = dy * e2z - dz * e2y
        hy = dz * e2x - dx * e2z
        hz = dx * e2y - dy * e2x
        a = e1x * hx + e1y * hy + e1z * hz
        if a > -1e-9 and a < 1e-9:
            return False
        f = 1.0 / a
        tx = sx - v0x
        ty = sy - v0y
        tz = sz - v0z
        u = f * (tx * hx + ty * hy + tz * hz)
        if u <= 1e-4 or u >= 1.0 - 1e-4:
            return False
        qx = ty * e1z - tz * e1y
        qy = tz * e1x - tx * e1z
        qz = tx * e1y - ty * e1x
        v = f * (dx * qx + dy * qy + dz * qz)
        if v <= 1e-4 or (u + v) >= 1.0 - 1e-4:
            return False
        t = f * (e2x * qx + e2y * qy + e2z * qz)
        end_eps = 1e-3 if 1e-3 < 0.05 * seg_len else 0.05 * seg_len
        return t > end_eps and t < seg_len - end_eps

    @njit(cache=use_cache, nogil=True)
    def _triangles_intersect_jit(
        tris_a: np.ndarray,
        ta_min: np.ndarray,
        ta_max: np.ndarray,
        tris_b: np.ndarray,
        tb_min: np.ndarray,
        tb_max: np.ndarray,
        ox: float, oy: float, oz: float,
        bmin_bx: float, bmin_by: float, bmin_bz: float,
        bmax_bx: float, bmax_by: float, bmax_bz: float,
        eps: float,
    ) -> bool:
        n_a = tris_a.shape[0]
        n_b = tris_b.shape[0]
        if n_a == 0 or n_b == 0:
            return False

        # Pass 1: collect triangles of A overlapping B's global box, build tight A box
        cand_a = np.empty(n_a, dtype=np.int64)
        ma = 0
        sa_lx, sa_ly, sa_lz = 1e300, 1e300, 1e300
        sa_hx, sa_hy, sa_hz = -1e300, -1e300, -1e300
        for i in range(n_a):
            ax0 = ta_min[i, 0] + ox
            ax1 = ta_max[i, 0] + ox
            if ax1 < bmin_bx - eps or ax0 > bmax_bx + eps:
                continue
            ay0 = ta_min[i, 1] + oy
            ay1 = ta_max[i, 1] + oy
            if ay1 < bmin_by - eps or ay0 > bmax_by + eps:
                continue
            az0 = ta_min[i, 2] + oz
            az1 = ta_max[i, 2] + oz
            if az1 < bmin_bz - eps or az0 > bmax_bz + eps:
                continue
            cand_a[ma] = i
            ma += 1
            if ax0 < sa_lx: sa_lx = ax0
            if ax1 > sa_hx: sa_hx = ax1
            if ay0 < sa_ly: sa_ly = ay0
            if ay1 > sa_hy: sa_hy = ay1
            if az0 < sa_lz: sa_lz = az0
            if az1 > sa_hz: sa_hz = az1
        if ma == 0:
            return False

        # Pass 2: collect triangles of B overlapping tight A box, build tight B box
        cand_b = np.empty(n_b, dtype=np.int64)
        mb = 0
        sb_lx, sb_ly, sb_lz = 1e300, 1e300, 1e300
        sb_hx, sb_hy, sb_hz = -1e300, -1e300, -1e300
        for j in range(n_b):
            bx0 = tb_min[j, 0]
            bx1 = tb_max[j, 0]
            if bx1 < sa_lx - eps or bx0 > sa_hx + eps:
                continue
            by0 = tb_min[j, 1]
            by1 = tb_max[j, 1]
            if by1 < sa_ly - eps or by0 > sa_hy + eps:
                continue
            bz0 = tb_min[j, 2]
            bz1 = tb_max[j, 2]
            if bz1 < sa_lz - eps or bz0 > sa_hz + eps:
                continue
            cand_b[mb] = j
            mb += 1
            if bx0 < sb_lx: sb_lx = bx0
            if bx1 > sb_hx: sb_hx = bx1
            if by0 < sb_ly: sb_ly = by0
            if by1 > sb_hy: sb_hy = by1
            if bz0 < sb_lz: sb_lz = bz0
            if bz1 > sb_hz: sb_hz = bz1
        if mb == 0:
            return False

        # Pass 3: tighten A against tight B box
        keep_a = np.empty(ma, dtype=np.int64)
        ka = 0
        for idx in range(ma):
            i = cand_a[idx]
            if (ta_max[i, 0] + ox < sb_lx - eps or ta_min[i, 0] + ox > sb_hx + eps or
                ta_max[i, 1] + oy < sb_ly - eps or ta_min[i, 1] + oy > sb_hy + eps or
                ta_max[i, 2] + oz < sb_lz - eps or ta_min[i, 2] + oz > sb_hz + eps):
                continue
            keep_a[ka] = i
            ka += 1
        if ka == 0:
            return False

        # Best sweep axis (widest span of mutual overlap box)
        sx = (sa_hx if sa_hx < sb_hx else sb_hx) - (sa_lx if sa_lx > sb_lx else sb_lx)
        sy = (sa_hy if sa_hy < sb_hy else sb_hy) - (sa_ly if sa_ly > sb_ly else sb_ly)
        sz = (sa_hz if sa_hz < sb_hz else sb_hz) - (sa_lz if sa_lz > sb_lz else sb_lz)
        ax = 0
        if sy > sx and sy >= sz:
            ax = 1
        elif sz > sx and sz > sy:
            ax = 2
        off_ax = ox if ax == 0 else (oy if ax == 1 else oz)

        # Sort B along best axis for sweep-and-prune
        b_lo = np.empty(mb, dtype=np.float64)
        for idx in range(mb):
            b_lo[idx] = tb_min[cand_b[idx], ax]
        order_b = np.argsort(b_lo)
        b_sorted = np.empty(mb, dtype=np.int64)
        b_lo_s = np.empty(mb, dtype=np.float64)
        b_hi_max = np.empty(mb, dtype=np.float64)
        cur_max = -1e300
        for k in range(mb):
            j = cand_b[order_b[k]]
            b_sorted[k] = j
            b_lo_s[k] = tb_min[j, ax]
            hi = tb_max[j, ax]
            if hi > cur_max:
                cur_max = hi
            b_hi_max[k] = cur_max

        # Sweep-and-prune pairwise triangle AABB overlap + bidirectional edge-vs-tri
        for ia in range(ka):
            i = keep_a[ia]
            ax0 = ta_min[i, 0] + ox
            ax1 = ta_max[i, 0] + ox
            ay0 = ta_min[i, 1] + oy
            ay1 = ta_max[i, 1] + oy
            az0 = ta_min[i, 2] + oz
            az1 = ta_max[i, 2] + oz
            alo = ta_min[i, ax] + off_ax - eps
            ahi = ta_max[i, ax] + off_ax + eps

            p0x = tris_a[i, 0, 0] + ox; p0y = tris_a[i, 0, 1] + oy; p0z = tris_a[i, 0, 2] + oz
            p1x = tris_a[i, 1, 0] + ox; p1y = tris_a[i, 1, 1] + oy; p1z = tris_a[i, 1, 2] + oz
            p2x = tris_a[i, 2, 0] + ox; p2y = tris_a[i, 2, 1] + oy; p2z = tris_a[i, 2, 2] + oz

            for k in range(mb):
                if b_lo_s[k] > ahi:
                    break
                if b_hi_max[k] < alo:
                    continue
                j = b_sorted[k]
                if (tb_max[j, 0] < ax0 - eps or tb_min[j, 0] > ax1 + eps or
                    tb_max[j, 1] < ay0 - eps or tb_min[j, 1] > ay1 + eps or
                    tb_max[j, 2] < az0 - eps or tb_min[j, 2] > az1 + eps):
                    continue
                q0x = tris_b[j, 0, 0]; q0y = tris_b[j, 0, 1]; q0z = tris_b[j, 0, 2]
                q1x = tris_b[j, 1, 0]; q1y = tris_b[j, 1, 1]; q1z = tris_b[j, 1, 2]
                q2x = tris_b[j, 2, 0]; q2y = tris_b[j, 2, 1]; q2z = tris_b[j, 2, 2]
                if (_seg_tri_hit(p0x, p0y, p0z, p1x, p1y, p1z, q0x, q0y, q0z, q1x, q1y, q1z, q2x, q2y, q2z, eps) or
                    _seg_tri_hit(p1x, p1y, p1z, p2x, p2y, p2z, q0x, q0y, q0z, q1x, q1y, q1z, q2x, q2y, q2z, eps) or
                    _seg_tri_hit(p2x, p2y, p2z, p0x, p0y, p0z, q0x, q0y, q0z, q1x, q1y, q1z, q2x, q2y, q2z, eps) or
                    _seg_tri_hit(q0x, q0y, q0z, q1x, q1y, q1z, p0x, p0y, p0z, p1x, p1y, p1z, p2x, p2y, p2z, eps) or
                    _seg_tri_hit(q1x, q1y, q1z, q2x, q2y, q2z, p0x, p0y, p0z, p1x, p1y, p1z, p2x, p2y, p2z, eps) or
                    _seg_tri_hit(q2x, q2y, q2z, q0x, q0y, q0z, p0x, p0y, p0z, p1x, p1y, p1z, p2x, p2y, p2z, eps)):
                    return True
        return False

    @njit(cache=use_cache, nogil=True)
    def _coplanar_sliding_overlap_jit(
        tris_a: np.ndarray,
        ta_min: np.ndarray,
        ta_max: np.ndarray,
        na: np.ndarray,
        tris_b: np.ndarray,
        tb_min: np.ndarray,
        tb_max: np.ndarray,
        nb: np.ndarray,
        ox: float, oy: float, oz: float,
        bmin_bx: float, bmin_by: float, bmin_bz: float,
        bmax_bx: float, bmax_by: float, bmax_bz: float,
        dx: float, dy: float, dz: float,
        gap_tol: float,
    ) -> bool:
        n_a = tris_a.shape[0]
        n_b = tris_b.shape[0]
        if n_a == 0 or n_b == 0:
            return False

        cand_a = np.empty(n_a, dtype=np.int64)
        ma = 0
        sa_lx, sa_ly, sa_lz = 1e300, 1e300, 1e300
        sa_hx, sa_hy, sa_hz = -1e300, -1e300, -1e300
        for i in range(n_a):
            ax0 = ta_min[i, 0] + ox
            ax1 = ta_max[i, 0] + ox
            if ax1 < bmin_bx - gap_tol or ax0 > bmax_bx + gap_tol:
                continue
            ay0 = ta_min[i, 1] + oy
            ay1 = ta_max[i, 1] + oy
            if ay1 < bmin_by - gap_tol or ay0 > bmax_by + gap_tol:
                continue
            az0 = ta_min[i, 2] + oz
            az1 = ta_max[i, 2] + oz
            if az1 < bmin_bz - gap_tol or az0 > bmax_bz + gap_tol:
                continue
            nd = na[i, 0] * dx + na[i, 1] * dy + na[i, 2] * dz
            if nd > 0.25 or nd < -0.25:
                continue
            cand_a[ma] = i
            ma += 1
            if ax0 < sa_lx: sa_lx = ax0
            if ax1 > sa_hx: sa_hx = ax1
            if ay0 < sa_ly: sa_ly = ay0
            if ay1 > sa_hy: sa_hy = ay1
            if az0 < sa_lz: sa_lz = az0
            if az1 > sa_hz: sa_hz = az1
        if ma == 0:
            return False

        cand_b = np.empty(n_b, dtype=np.int64)
        mb = 0
        for j in range(n_b):
            bx0 = tb_min[j, 0]
            bx1 = tb_max[j, 0]
            if bx1 < sa_lx - gap_tol or bx0 > sa_hx + gap_tol:
                continue
            by0 = tb_min[j, 1]
            by1 = tb_max[j, 1]
            if by1 < sa_ly - gap_tol or by0 > sa_hy + gap_tol:
                continue
            bz0 = tb_min[j, 2]
            bz1 = tb_max[j, 2]
            if bz1 < sa_lz - gap_tol or bz0 > sa_hz + gap_tol:
                continue
            nd = nb[j, 0] * dx + nb[j, 1] * dy + nb[j, 2] * dz
            if nd > 0.36 or nd < -0.36:
                continue
            cand_b[mb] = j
            mb += 1
        if mb == 0:
            return False

        for ia in range(ma):
            i = cand_a[ia]
            nax, nay, naz = na[i, 0], na[i, 1], na[i, 2]
            anx = -nax if nax < 0 else nax
            any_ = -nay if nay < 0 else nay
            anz = -naz if naz < 0 else naz
            drop_ax = 0
            if any_ > anx and any_ >= anz:
                drop_ax = 1
            elif anz > anx and anz > any_:
                drop_ax = 2
            ax0 = ta_min[i, 0] + ox; ax1 = ta_max[i, 0] + ox
            ay0 = ta_min[i, 1] + oy; ay1 = ta_max[i, 1] + oy
            az0 = ta_min[i, 2] + oz; az1 = ta_max[i, 2] + oz
            v0x = tris_a[i, 0, 0] + ox; v0y = tris_a[i, 0, 1] + oy; v0z = tris_a[i, 0, 2] + oz

            for ib in range(mb):
                j = cand_b[ib]
                dot = nax * nb[j, 0] + nay * nb[j, 1] + naz * nb[j, 2]
                if dot < 0.0:
                    dot = -dot
                if dot <= 0.995:
                    continue
                pd = (v0x - tris_b[j, 0, 0]) * nax + (v0y - tris_b[j, 0, 1]) * nay + (v0z - tris_b[j, 0, 2]) * naz
                if pd < 0.0:
                    pd = -pd
                if pd > gap_tol:
                    continue
                if drop_ax != 0:
                    lo = ax0 if ax0 > tb_min[j, 0] else tb_min[j, 0]
                    hi = ax1 if ax1 < tb_max[j, 0] else tb_max[j, 0]
                    if hi - lo <= 0.2:
                        continue
                if drop_ax != 1:
                    lo = ay0 if ay0 > tb_min[j, 1] else tb_min[j, 1]
                    hi = ay1 if ay1 < tb_max[j, 1] else tb_max[j, 1]
                    if hi - lo <= 0.2:
                        continue
                if drop_ax != 2:
                    lo = az0 if az0 > tb_min[j, 2] else tb_min[j, 2]
                    hi = az1 if az1 < tb_max[j, 2] else tb_max[j, 2]
                    if hi - lo <= 0.2:
                        continue
                return True
        return False

    # Warm-compile kernels once with real dtypes so TypingError / cache RuntimeError
    # are caught immediately at init instead of mid-request.
    dummy_tris = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]], dtype=np.float64)
    dummy_min = dummy_tris.min(axis=1)
    dummy_max = dummy_tris.max(axis=1)
    dummy_norm = np.array([[0.0, 0.0, 1.0]], dtype=np.float64)
    dummy_origins = np.array([[0.25, 0.25, -1.0]], dtype=np.float64)
    dummy_dir = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    dummy_end = np.array([[0.25, 0.25, 1.0]], dtype=np.float64)

    _ = _ray_bundle_hits_mesh_jit(dummy_tris, dummy_min, dummy_max, dummy_origins, dummy_dir, 0.1, 10.0)
    _ = _segments_intersect_triangles_jit(dummy_origins, dummy_end, dummy_tris, 1e-6)
    _ = _triangles_intersect_jit(dummy_tris, dummy_min, dummy_max, dummy_tris, dummy_min, dummy_max, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1e-5)
    _ = _coplanar_sliding_overlap_jit(dummy_tris, dummy_min, dummy_max, dummy_norm, dummy_tris, dummy_min, dummy_max, dummy_norm, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.05)
    return _ray_bundle_hits_mesh_jit, _segments_intersect_triangles_jit, _triangles_intersect_jit, _coplanar_sliding_overlap_jit


_ray_bundle_jit = None
_segments_jit = None
_triangles_jit = None
_coplanar_jit = None


def _ensure_numba_kernels() -> bool:
    """Lazy thread-safe Numba initialization so cold imports and parse workers stay fast."""
    global _NUMBA_AVAILABLE, _NUMBA_INIT_DONE, _NUMBA_ERROR
    global _ray_bundle_jit, _segments_jit, _triangles_jit, _coplanar_jit
    if _NUMBA_INIT_DONE:
        return _NUMBA_AVAILABLE
    with _NUMBA_INIT_LOCK:
        if _NUMBA_INIT_DONE:
            return _NUMBA_AVAILABLE
        try:
            _ray_bundle_jit, _segments_jit, _triangles_jit, _coplanar_jit = _build_numba_kernels()
            _NUMBA_AVAILABLE = True
        except Exception as _exc:
            _NUMBA_AVAILABLE = False
            _NUMBA_ERROR = f"{type(_exc).__name__}: {_exc}"
            _LOGGER.warning("Numba fast kernels unavailable; falling back to NumPy: %s", _NUMBA_ERROR)
        finally:
            _NUMBA_INIT_DONE = True
        return _NUMBA_AVAILABLE


def fast_triangles_intersect(
    tris_a: np.ndarray,
    ta_min: np.ndarray,
    ta_max: np.ndarray,
    tris_b: np.ndarray,
    tb_min: np.ndarray,
    tb_max: np.ndarray,
    offset_a: np.ndarray | None,
    bounds_b: tuple[np.ndarray, np.ndarray],
    eps: float = 1e-5,
) -> bool | None:
    """Zero-allocation Numba triangle-triangle intersection with best-axis sweep-and-prune."""
    if not (_ensure_numba_kernels() and _triangles_jit is not None):
        return None
    if len(tris_a) == 0 or len(tris_b) == 0:
        return False
    ox = float(offset_a[0]) if offset_a is not None else 0.0
    oy = float(offset_a[1]) if offset_a is not None else 0.0
    oz = float(offset_a[2]) if offset_a is not None else 0.0
    bmin_b, bmax_b = bounds_b
    return bool(
        _triangles_jit(
            tris_a, ta_min, ta_max, tris_b, tb_min, tb_max,
            ox, oy, oz,
            float(bmin_b[0]), float(bmin_b[1]), float(bmin_b[2]),
            float(bmax_b[0]), float(bmax_b[1]), float(bmax_b[2]),
            float(eps),
        )
    )


def fast_coplanar_sliding_overlap(
    tris_a: np.ndarray,
    ta_min: np.ndarray,
    ta_max: np.ndarray,
    na: np.ndarray,
    tris_b: np.ndarray,
    tb_min: np.ndarray,
    tb_max: np.ndarray,
    nb: np.ndarray,
    offset_a: np.ndarray | None,
    bounds_b: tuple[np.ndarray, np.ndarray],
    seg_dir: np.ndarray,
    gap_tol: float = 0.05,
) -> bool | None:
    """Zero-allocation Numba coplanar sliding overlap check."""
    if not (_ensure_numba_kernels() and _coplanar_jit is not None):
        return None
    if len(tris_a) == 0 or len(tris_b) == 0:
        return False
    ox = float(offset_a[0]) if offset_a is not None else 0.0
    oy = float(offset_a[1]) if offset_a is not None else 0.0
    oz = float(offset_a[2]) if offset_a is not None else 0.0
    bmin_b, bmax_b = bounds_b
    return bool(
        _coplanar_jit(
            tris_a, ta_min, ta_max, na, tris_b, tb_min, tb_max, nb,
            ox, oy, oz,
            float(bmin_b[0]), float(bmin_b[1]), float(bmin_b[2]),
            float(bmax_b[0]), float(bmax_b[1]), float(bmax_b[2]),
            float(seg_dir[0]), float(seg_dir[1]), float(seg_dir[2]),
            float(gap_tol),
        )
    )


def numba_enabled() -> bool:
    return _ensure_numba_kernels()


def fast_ray_bundle_hits_mesh(
    tris: np.ndarray,
    t_min: np.ndarray,
    t_max: np.ndarray,
    origins: np.ndarray,
    direction: np.ndarray,
    contact_eps: float,
    max_dist: float,
) -> bool:
    """Fast ray-bundle vs triangle-mesh intersection (Numba when available, NumPy fallback)."""
    if len(tris) == 0 or len(origins) == 0:
        return False
    if _ensure_numba_kernels() and _ray_bundle_jit is not None:
        return bool(
            _ray_bundle_jit(
                np.ascontiguousarray(tris, dtype=np.float64),
                np.ascontiguousarray(t_min, dtype=np.float64),
                np.ascontiguousarray(t_max, dtype=np.float64),
                np.ascontiguousarray(origins, dtype=np.float64),
                np.ascontiguousarray(direction, dtype=np.float64),
                float(contact_eps),
                float(max_dist),
            )
        )
    return _fast_ray_bundle_hits_mesh_numpy(tris, t_min, t_max, origins, direction, contact_eps, max_dist)


def fast_segments_intersect_triangles(
    seg_starts: np.ndarray,
    seg_ends: np.ndarray,
    tris: np.ndarray,
    eps: float = 1e-6,
) -> bool | None:
    """Fast Moller-Trumbore segment-vs-triangle test via Numba; returns None if Numba unavailable."""
    if not (_ensure_numba_kernels() and _segments_jit is not None):
        return None
    if len(seg_starts) == 0 or len(tris) == 0:
        return False
    return bool(
        _segments_jit(
            np.ascontiguousarray(seg_starts, dtype=np.float64),
            np.ascontiguousarray(seg_ends, dtype=np.float64),
            np.ascontiguousarray(tris, dtype=np.float64),
            float(eps),
        )
    )
