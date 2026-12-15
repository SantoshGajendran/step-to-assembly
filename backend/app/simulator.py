"""Independent kinematic build simulator for STEP-to-Assembly (Phases 1-2).

Uses full-resolution meshes, rtree broad-phase pruning, cKDTree unsigned
clearance, vectorized Möller-Trumbore triangle-triangle intersection for
near-misses, adaptive path stepping (anti-tunneling), and a dual metric:
  - retraction_mm for approach-path collisions
  - local_interference_mm for seated/fit states
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np
import trimesh
from rtree import index as rtree_index
from scipy.spatial import cKDTree

from .models import (
    AssemblyNode,
    AssemblyStep,
    ProjectSettings,
    SimulationBadge,
    SimulationDisagreement,
    SimulationPartReport,
    SimulationPathSegment,
    SimulationReport,
    SimulationStepReport,
    atomic_write_text,
    SIMULATOR_VERSION,
)
from .step_parser import PARSER_VERSION
PREFIX_CACHE_SCHEMA_VERSION = 2
MAX_PREFIX_CACHE_ENTRIES = 500
logger = logging.getLogger(__name__)

_PREFIX_CACHE_LOCKS_GUARD = threading.Lock()
_PREFIX_CACHE_LOCKS: dict[str, threading.Lock] = {}
_PREFIX_CACHE_ORDER_LOCK = threading.Lock()
_PREFIX_CACHE_ACCESS_ORDER: "OrderedDict[str, int]" = OrderedDict()
_PREFIX_CACHE_ACCESS_SEQ = 0


def _get_process_peak_ram_mb() -> Optional[float]:
    """Return process peak/resident memory in MiB without requiring external dependencies."""
    try:
        import psutil  # type: ignore

        mem = psutil.Process().memory_info()
        peak_bytes = getattr(mem, "peak_wset", None) or mem.rss
        return round(float(peak_bytes) / (1024.0 * 1024.0), 2)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_uint32),
                    ("PageFaultCount", ctypes.c_uint32),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = _PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
            h_proc = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(h_proc, ctypes.byref(pmc), pmc.cb):
                val = pmc.PeakWorkingSetSize or pmc.WorkingSetSize
                if val > 0:
                    return round(float(val) / (1024.0 * 1024.0), 2)
        except Exception:
            pass
    try:
        import resource  # type: ignore

        ru = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        if ru > 0:
            div = (1024.0 * 1024.0) if sys.platform == "darwin" else 1024.0
            return round(ru / div, 2)
    except Exception:
        pass
    return None

_UNIT_DATA_CACHE_LOCK = threading.Lock()
_UNIT_DATA_CACHE: "OrderedDict[tuple, tuple[dict[str, dict], dict[str, tuple[str, str]], dict[str, str]]]" = OrderedDict()
_UNIT_DATA_CACHE_MAX = 8


def _prefix_cache_lock(cache_dir: Path, file_hash: str) -> threading.Lock:
    key = str((cache_dir / file_hash).resolve())
    with _PREFIX_CACHE_LOCKS_GUARD:
        lock = _PREFIX_CACHE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PREFIX_CACHE_LOCKS[key] = lock
        return lock


def _prefix_entry_path(cache_dir: Path, file_hash: str, prefix_hash: str) -> Path:
    return cache_dir / file_hash / "sim_prefix_cache_v2" / f"{prefix_hash}.json"


def _load_prefix_entry(cache_dir: Path, file_hash: str, prefix_hash: str) -> Optional[dict]:
    path = _prefix_entry_path(cache_dir, file_hash, prefix_hash)
    if not path.exists():
        return None
    with _prefix_cache_lock(cache_dir, file_hash):
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Ignoring unreadable simulation prefix cache entry %s: %s", path.name, exc)
            return None
        if (
            entry.get("schema_version") != PREFIX_CACHE_SCHEMA_VERSION
            or entry.get("prefix_hash") != prefix_hash
            or not isinstance(entry.get("step_report"), dict)
        ):
            return None
        try:
            os.utime(path, None)
        except OSError as exc:
            logger.warning("Could not refresh simulation prefix cache age for %s: %s", path.name, exc)
        global _PREFIX_CACHE_ACCESS_SEQ
        with _PREFIX_CACHE_ORDER_LOCK:
            _PREFIX_CACHE_ACCESS_SEQ += 1
            key = str(path)
            _PREFIX_CACHE_ACCESS_ORDER[key] = _PREFIX_CACHE_ACCESS_SEQ
            _PREFIX_CACHE_ACCESS_ORDER.move_to_end(key)
        return entry["step_report"]


def _store_prefix_entry(
    cache_dir: Path,
    file_hash: str,
    prefix_hash: str,
    report: SimulationStepReport,
) -> None:
    path = _prefix_entry_path(cache_dir, file_hash, prefix_hash)
    directory = path.parent
    payload = {
        "schema_version": PREFIX_CACHE_SCHEMA_VERSION,
        "prefix_hash": prefix_hash,
        "step_report": report.model_dump(mode="json"),
    }
    with _prefix_cache_lock(cache_dir, file_hash):
        try:
            atomic_write_text(path, json.dumps(payload, separators=(",", ":"), sort_keys=True))
            global _PREFIX_CACHE_ACCESS_SEQ
            key = str(path)
            with _PREFIX_CACHE_ORDER_LOCK:
                _PREFIX_CACHE_ACCESS_SEQ += 1
                _PREFIX_CACHE_ACCESS_ORDER[key] = _PREFIX_CACHE_ACCESS_SEQ
                _PREFIX_CACHE_ACCESS_ORDER.move_to_end(key)
                order_snapshot = list(_PREFIX_CACHE_ACCESS_ORDER.keys())
            entries = list(directory.glob("*.json"))
            if len(entries) > MAX_PREFIX_CACHE_ENTRIES:
                tracked = {str(entry): entry for entry in entries}
                stale_count = len(entries) - MAX_PREFIX_CACHE_ENTRIES
                ordered_evict: list[str] = [k for k in order_snapshot if k in tracked and k != key]
                seen_evict = set(ordered_evict)
                # Fallback after process restart or untracked files: oldest mtime first
                untracked_disk = [
                    str(entry)
                    for entry in sorted(entries, key=lambda p: p.stat().st_mtime_ns if p.exists() else 0)
                    if str(entry) not in seen_evict and str(entry) != key
                ]
                ordered_evict.extend(untracked_disk)
                for stale_key in ordered_evict[:stale_count]:
                    stale_path = tracked.get(stale_key)
                    if stale_path is None:
                        continue
                    try:
                        stale_path.unlink()
                    except OSError as exc:
                        logger.warning("Could not evict simulation prefix cache entry %s: %s", stale_path.name, exc)
                    with _PREFIX_CACHE_ORDER_LOCK:
                        _PREFIX_CACHE_ACCESS_ORDER.pop(stale_key, None)
        except OSError as exc:
            logger.warning("Could not persist simulation prefix cache entry %s: %s", path.name, exc)

_AXIS_DIR_MAP: dict[str, np.ndarray] = {
    "+X": np.array([1.0, 0.0, 0.0], dtype=np.float64),
    "-X": np.array([-1.0, 0.0, 0.0], dtype=np.float64),
    "+Y": np.array([0.0, 1.0, 0.0], dtype=np.float64),
    "-Y": np.array([0.0, -1.0, 0.0], dtype=np.float64),
    "+Z": np.array([0.0, 0.0, 1.0], dtype=np.float64),
    "-Z": np.array([0.0, 0.0, -1.0], dtype=np.float64),
}

_TWO_SEG_RE = re.compile(r"Shift\s+([+-][XYZ])\s+\(~?(\d+(?:\.\d+)?)mm\)\s+then\s+install\s+along\s+([+-][XYZ])", re.I)


def _collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    for ch in node.children:
        out.extend(_collect_leaves(ch))
    return out


def compute_step_state_hash(
    tree: AssemblyNode,
    steps: list[AssemblyStep],
    settings: ProjectSettings,
    granularity: str = "units",
    variant_id: Optional[str] = None,
) -> str:
    """Hash the full saved project state so any edit invalidates the simulation badge."""
    leaves = sorted(_collect_leaves(tree), key=lambda leaf: (leaf.instance_path, leaf.id))
    payload = {
        "simulator_version": SIMULATOR_VERSION,
        "parser_version": PARSER_VERSION,
        "granularity": granularity,
        "variant_id": variant_id,
        "settings": {
            "up_axis": settings.up_axis,
            "build_axis": settings.build_axis,
            "tolerance_mm": float(settings.tolerance_mm),
            "fit_tolerance_mm": float(settings.fit_tolerance_mm),
            "solver_rule_version": settings.solver_rule_version,
            "suppressed_leaf_ids": sorted(settings.suppressed_leaf_ids),
            "geometry_exemptions": sorted((settings.geometry_exemptions or {}).items()),
            "anchor_unit_id": settings.anchor_unit_id,
            "anchor_instance_path": settings.anchor_instance_path,
            "anchor_part_no": settings.anchor_part_no,
            "role_overrides": sorted((settings.role_overrides or {}).items()),
            "joints": sorted(
                (joint.model_dump(mode="json") for joint in settings.joints),
                key=lambda joint: joint["joint_id"],
            ),
        },
        "leaf_transforms": [
            (
                l.id,
                l.instance_path,
                l.mesh_id,
                list(l.transform) if getattr(l, "transform", None) else None,
                ([float(x) for x in l.bbox.min] + [float(x) for x in l.bbox.max])
                if getattr(l, "bbox", None)
                else None,
            )
            for l in leaves
        ],
        "steps": [step.model_dump(mode="json") for step in steps],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _segments_intersect_triangles_vec(
    seg_starts: np.ndarray,
    seg_ends: np.ndarray,
    tris: np.ndarray,
    eps: float = 1e-6,
) -> bool:
    """Vectorized Möller-Trumbore segment-vs-triangle batch test (returns True on any hit)."""
    if len(seg_starts) == 0 or len(tris) == 0:
        return False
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
    # Broad-phase per-segment AABB against per-triangle AABB
    s_min = np.minimum(seg_starts, seg_ends) - eps
    s_max = np.maximum(seg_starts, seg_ends) + eps
    t_min = tris.min(axis=1) - eps
    t_max = tris.max(axis=1) + eps

    # (S, 1, 3) vs (1, T, 3)
    overlap = np.all((s_max[:, None, :] >= t_min[None, :, :]) & (s_min[:, None, :] <= t_max[None, :, :]), axis=2)
    s_idx, t_idx = np.nonzero(overlap)
    if len(s_idx) == 0:
        return False

    # Batch Möller-Trumbore on overlapping (segment, triangle) pairs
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

    if tri_bounds_a is not None:
        ta_min = tri_bounds_a[0] + offset_a if offset_a is not None else tri_bounds_a[0]
        ta_max = tri_bounds_a[1] + offset_a if offset_a is not None else tri_bounds_a[1]
    else:
        ta_raw = tris_a + offset_a if offset_a is not None else tris_a
        ta_min, ta_max = ta_raw.min(axis=1), ta_raw.max(axis=1)
    mask_a = np.all((ta_max >= bmin_b - eps) & (ta_min <= bmax_b + eps), axis=1)
    if not np.any(mask_a):
        return False
    ta_sub = (tris_a[mask_a] + offset_a) if offset_a is not None else tris_a[mask_a]

    if tri_bounds_b is not None:
        tb_min, tb_max = tri_bounds_b
    else:
        tb_min, tb_max = tris_b.min(axis=1), tris_b.max(axis=1)
    mask_b = np.all((tb_max >= bmin_a - eps) & (tb_min <= bmax_a + eps), axis=1)
    if not np.any(mask_b):
        return False
    tb_sub = tris_b[mask_b]

    # Edges of A vs faces of B
    p0, p1, p2 = ta_sub[:, 0, :], ta_sub[:, 1, :], ta_sub[:, 2, :]
    if _segments_intersect_triangles_vec(
        np.concatenate([p0, p1, p2], axis=0),
        np.concatenate([p1, p2, p0], axis=0),
        tb_sub,
        eps=eps,
    ):
        return True

    # Edges of B vs faces of A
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
    # 6-direction ray-parity majority vote against tris_b (with perpendicular AABB pre-cull per ray)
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
        # Count hits along ray pt -> pt + d*span using vectorized Möller-Trumbore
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
) -> bool:
    """Detect two coplanar faces sliding across each other at ~0mm gap with 2D area overlap."""
    bmin_a = bounds_a[0] + offset_a if offset_a is not None else bounds_a[0]
    bmax_a = bounds_a[1] + offset_a if offset_a is not None else bounds_a[1]
    bmin_b, bmax_b = bounds_b
    if np.any(bmax_a < bmin_b - gap_tol) or np.any(bmax_b < bmin_a - gap_tol):
        return False
    ta = tris_a + offset_a if offset_a is not None else tris_a
    ta_min, ta_max = ta.min(axis=1), ta.max(axis=1)
    mask_a = np.all((ta_max >= bmin_b - gap_tol) & (ta_min <= bmax_b + gap_tol), axis=1)
    tb_min, tb_max = tris_b.min(axis=1), tris_b.max(axis=1)
    mask_b = np.all((tb_max >= bmin_a - gap_tol) & (tb_min <= bmax_a + gap_tol), axis=1)
    ta_sub, tb_sub = ta[mask_a], tris_b[mask_b]
    if len(ta_sub) == 0 or len(tb_sub) == 0:
        return False

    na = np.cross(ta_sub[:, 1] - ta_sub[:, 0], ta_sub[:, 2] - ta_sub[:, 0])
    na_l = np.linalg.norm(na, axis=1, keepdims=True)
    na = na / np.maximum(1e-12, na_l)
    nb = np.cross(tb_sub[:, 1] - tb_sub[:, 0], tb_sub[:, 2] - tb_sub[:, 0])
    nb_l = np.linalg.norm(nb, axis=1, keepdims=True)
    nb = nb / np.maximum(1e-12, nb_l)

    # Check if any triangle pair is coplanar (normals parallel, perpendicular to motion, plane distance <= gap_tol)
    dots = np.abs(na @ nb.T)
    ia, ib = np.nonzero(dots > 0.995)
    if len(ia) == 0:
        return False
    for a_i, b_i in zip(ia[:64], ib[:64]):
        n_vec = na[a_i]
        # Sliding in-plane: motion direction is roughly perpendicular to face normal
        if abs(float(np.dot(n_vec, seg_dir))) > 0.25:
            continue
        plane_d = abs(float(np.dot(ta_sub[a_i, 0] - tb_sub[b_i, 0], n_vec)))
        if plane_d <= gap_tol:
            # Check strict 2D AABB overlap in the 2 axes perpendicular to n_vec
            drop_ax = int(np.argmax(np.abs(n_vec)))
            keep_ax = [k for k in (0, 1, 2) if k != drop_ax]
            a2_min, a2_max = ta_sub[a_i][:, keep_ax].min(axis=0), ta_sub[a_i][:, keep_ax].max(axis=0)
            b2_min, b2_max = tb_sub[b_i][:, keep_ax].min(axis=0), tb_sub[b_i][:, keep_ax].max(axis=0)
            ov = np.minimum(a2_max, b2_max) - np.maximum(a2_min, b2_min)
            if np.all(ov > 0.2):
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
    # Use signed distance if watertight; otherwise sample lateral penetration against obstacle AABB/surface
    if mesh_b.is_watertight:
        try:
            sd = trimesh.proximity.signed_distance(mesh_b, moved_pts)
            pen = float(np.max(sd))
            return max(0.0, pen)
        except Exception:
            pass
    # Non-watertight fallback: for points inside obstacle bounds, measure nearest distance to obstacle surface
    # projected perpendicular to motion_dir (so deep axial holes don't inflate radial fit depth).
    bmin_b, bmax_b = mesh_b.bounds
    inside = np.all((moved_pts >= bmin_b - 1e-4) & (moved_pts <= bmax_b + 1e-4), axis=1)
    if not np.any(inside):
        return 0.0
    sub = moved_pts[inside]
    dists, idxs = tree_b.query(sub, k=1)
    obs_pts = tree_b.data[idxs]
    delta = sub - obs_pts
    # Remove axial component along motion_dir
    axial = np.outer(np.dot(delta, motion_dir), motion_dir)
    lateral = np.linalg.norm(delta - axial, axis=1)
    return float(np.max(lateral)) if len(lateral) > 0 else 0.0


def _build_part_path(
    remove_dir: np.ndarray,
    explode_dist: float,
    manual_reason: Optional[str],
) -> list[SimulationPathSegment]:
    """Build path segments from exploded start pose to seated [0,0,0] end pose."""
    nrm = float(np.linalg.norm(remove_dir))
    rdir = (remove_dir / nrm) if nrm > 1e-8 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    dist = max(1.0, float(explode_dist))

    if manual_reason:
        m = _TWO_SEG_RE.search(manual_reason)
        if m:
            ax1 = _AXIS_DIR_MAP.get(m.group(1).upper())
            mag1 = float(m.group(2))
            ax2 = _AXIS_DIR_MAP.get(m.group(3).upper())
            if ax1 is not None and ax2 is not None and mag1 > 0.1:
                mid = ax1 * mag1
                start = mid + ax2 * dist
                return [
                    SimulationPathSegment(start_offset=start.tolist(), end_offset=mid.tolist(), length_mm=dist),
                    SimulationPathSegment(start_offset=mid.tolist(), end_offset=[0.0, 0.0, 0.0], length_mm=mag1),
                ]

    start = rdir * dist
    return [SimulationPathSegment(start_offset=start.tolist(), end_offset=[0.0, 0.0, 0.0], length_mm=dist)]


_FASTENER_NAME_RE = re.compile(
    r"\b(bolt|screw|nut|washer|rivet|dowel|circlip|snap[_\s-]?ring|set[_\s-]?screw|fastener|pin|stud)\b",
    re.I,
)


def _up_vector_from_settings(
    settings: ProjectSettings,
    up_axis_override: Optional[str] = None,
) -> np.ndarray:
    """Resolve active build/up vector from settings.build_axis, solver up_axis override, or settings.up_axis."""
    if getattr(settings, "build_axis", None) and len(settings.build_axis) == 3:
        v = np.array(settings.build_axis, dtype=np.float64)
        n = float(np.linalg.norm(v))
        if n > 1e-8:
            return v / n
    if up_axis_override and up_axis_override in _AXIS_DIR_MAP:
        return _AXIS_DIR_MAP[up_axis_override]
    return _AXIS_DIR_MAP.get(settings.up_axis or "+Y", np.array([0.0, 1.0, 0.0], dtype=np.float64))


def _is_fastener_unit(unit_node: Optional[AssemblyNode], sp, settings: ProjectSettings) -> bool:
    """Determine whether a unit is a fastener from role_overrides or part/step naming."""
    # Explicit joint fasteners are fasteners regardless of naming (e.g. "M6_Bolt"
    # has no word boundary before "bolt" for _FASTENER_NAME_RE).
    if any(
        sp.unit_id in ([j.fastener_unit_id] + list(getattr(j, "fastener_unit_ids", []) or []))
        for j in (settings.joints or [])
    ):
        return True
    role = (settings.role_overrides or {}).get(sp.unit_id, "")
    if role == "fastener":
        return True
    if role and role != "fastener":
        return False
    text = f"{sp.part_no or ''} {getattr(unit_node, 'step_name', '') or ''} {getattr(unit_node, 'instance_name', '') or ''}"
    return bool(_FASTENER_NAME_RE.search(text))


def _intended_joint_pair(
    uid: str,
    other_uid: str,
    settings: ProjectSettings,
) -> tuple[bool, bool, str]:
    """Return (intended pair, confirmed, joint kind) for a fastener/host connection."""
    for joint in settings.joints or []:
        fastener_ids = list(dict.fromkeys(
            [joint.fastener_unit_id] + list(getattr(joint, "fastener_unit_ids", []) or [])
        ))
        joint_parts = {
            joint.host_unit_id,
            *list(joint.mate_unit_ids or []),
            *fastener_ids,
        }
        if uid in joint_parts and other_uid in joint_parts and uid != other_uid:
            return True, bool(joint.confirmed), joint.kind
    return False, False, ""


def _check_gravity_support(
    uid: str,
    unit_data: dict[str, dict],
    placed_ids_before: list[str],
    up_vec: np.ndarray,
    contact_tol: float,
    is_anchor: bool,
) -> tuple[bool, str]:
    """Heuristic gravity support & CoM projection estimate over placed parts or ground."""
    if is_anchor or not placed_ids_before:
        return True, "Root/anchor supported on build fixture"
    ud = unit_data.get(uid)
    if ud is None or len(ud["tris"]) == 0:
        return True, "No mesh geometry"

    bmin, bmax = ud["bounds"]
    # Build orthonormal basis (t1, t2, up_vec)
    ref = np.array([1.0, 0.0, 0.0]) if abs(up_vec[0]) < 0.85 else np.array([0.0, 1.0, 0.0])
    t1 = np.cross(up_vec, ref)
    t1 /= max(1e-8, float(np.linalg.norm(t1)))
    t2 = np.cross(up_vec, t1)

    corners = np.array(
        [[x, y, z] for x in (bmin[0], bmax[0]) for y in (bmin[1], bmax[1]) for z in (bmin[2], bmax[2])],
        dtype=np.float64,
    )
    u_proj = corners @ up_vec
    u_min = float(np.min(u_proj))
    com = 0.5 * (bmin + bmax)
    c1, c2 = float(com @ t1), float(com @ t2)
    margin = max(2.0, contact_tol + 1.5)

    # Check support against placed units (contact beneath/around unit + floor of placed set)
    placed_mins = [
        float(
            np.min(
                (
                    np.array(
                        [
                            [x, y, z]
                            for x in (unit_data[p]["bounds"][0][0], unit_data[p]["bounds"][1][0])
                            for y in (unit_data[p]["bounds"][0][1], unit_data[p]["bounds"][1][1])
                            for z in (unit_data[p]["bounds"][0][2], unit_data[p]["bounds"][1][2])
                        ]
                    )
                    @ up_vec
                )
            )
        )
        for p in placed_ids_before
        if p in unit_data and len(unit_data[p]["tris"]) > 0
    ]
    global_min = min(placed_mins) if placed_mins else u_min
    if u_min <= global_min + margin:
        return True, "Supported on base/ground datum"

    for pid in placed_ids_before:
        pud = unit_data.get(pid)
        if pud is None or len(pud["tris"]) == 0:
            continue
        pb0, pb1 = pud["bounds"]
        # Quick AABB overlap with contact margin
        if np.any(bmin - margin > pb1) or np.any(pb0 - margin > bmax):
            continue
        p_corners = np.array(
            [[x, y, z] for x in (pb0[0], pb1[0]) for y in (pb0[1], pb1[1]) for z in (pb0[2], pb1[2])],
            dtype=np.float64,
        )
        p_t1 = p_corners @ t1
        p_t2 = p_corners @ t2
        p_u = p_corners @ up_vec
        # Support exists if placed part reaches within margin of unit's bottom or overlaps along up_vec
        if float(np.max(p_u)) >= u_min - margin and float(np.min(p_u)) <= float(np.max(u_proj)) + margin:
            if (float(np.min(p_t1)) - margin <= c1 <= float(np.max(p_t1)) + margin) and (
                float(np.min(p_t2)) - margin <= c2 <= float(np.max(p_t2)) + margin
            ):
                return True, f"CoM supported over {pid}"
            return True, f"Lateral contact support with {pid} (held estimate)"

    return False, "Floating: no contact with placed parts or base datum"


def _check_fastener_after_host(
    uid: str,
    unit_data: dict[str, dict],
    placed_ids_before: list[str],
    all_unit_ids: list[str],
    settings: ProjectSettings,
    is_fastener: bool,
    contact_tol: float,
) -> tuple[bool, list[str], str]:
    """Verify fastener is placed after at least one host part."""
    if not is_fastener:
        return True, [], ""

    # 1. Explicit joint host lookup (JointSpec: host_unit_id + mate_unit_ids)
    explicit_hosts: list[str] = []
    self_cycle_note = ""
    for j in settings.joints or []:
        fastener_ids = list(dict.fromkeys(
            [j.fastener_unit_id] + list(getattr(j, "fastener_unit_ids", []) or [])
        ))
        if uid in fastener_ids:
            explicit_hosts.extend(
                [x for x in ([j.host_unit_id] + list(j.mate_unit_ids or [])) if x and x != uid]
            )
        elif uid == j.host_unit_id:
            # Never make a joint's host wait on its own fastener (prevents host<->fastener self-cycle)
            self_cycle_note = f"Joint {j.joint_id} host-fastener cycle prevented"
            continue
        elif uid in (j.mate_unit_ids or []):
            if j.host_unit_id and j.host_unit_id != uid and j.host_unit_id not in fastener_ids:
                explicit_hosts.append(j.host_unit_id)

    placed_set = set(placed_ids_before)
    if explicit_hosts:
        missing = [h for h in explicit_hosts if h not in placed_set]
        if missing:
            return False, explicit_hosts, f"Fastener placed before host(s): {missing}"
        return True, explicit_hosts, self_cycle_note
    if self_cycle_note:
        return True, [], self_cycle_note

    # 2. Geometric proximity host inference among non-fastener units
    ud = unit_data.get(uid)
    if ud is None or len(ud["tris"]) == 0:
        return True, [], ""
    bmin, bmax = ud["bounds"]
    pad = max(3.0, contact_tol + 1.0)
    cand_hosts: list[str] = []
    for oid in all_unit_ids:
        if oid == uid:
            continue
        oud = unit_data.get(oid)
        if oud is None or len(oud["tris"]) == 0:
            continue
        ob0, ob1 = oud["bounds"]
        if not (np.any(bmin - pad > ob1) or np.any(ob0 - pad > bmax)):
            cand_hosts.append(oid)

    if cand_hosts and not any(h in placed_set for h in cand_hosts):
        return False, cand_hosts, f"Fastener placed before host(s): {cand_hosts[:2]}"
    return True, cand_hosts, ""


def _check_tool_cone(
    uid: str,
    rdir: np.ndarray,
    unit_data: dict[str, dict],
    placed_ids_before: list[str],
    host_ids: list[str],
) -> tuple[Optional[bool], list[str], Optional[SimulationPathSegment], bool]:
    """Check tool approach corridor along +rdir from fastener head against placed parts.

    Hosts are exempt only when they do not intrude into the corridor: a host
    (or mate) sitting over the fastener head still blocks the tool, so it is
    reported as a blocker rather than skipped.
    """
    ud = unit_data.get(uid)
    if ud is None or len(ud["tris"]) == 0:
        return None, [], None, False
    bmin, bmax = ud["bounds"]
    center = 0.5 * (bmin + bmax)
    ext = np.maximum(1.0, bmax - bmin)
    half_len = 0.5 * float(np.abs(rdir) @ ext)
    cone_start = center + rdir * (half_len + 1.0)
    cone_len = 45.0
    cone_end = cone_start + rdir * cone_len
    cone_seg = SimulationPathSegment(
        start_offset=(cone_start - center).tolist(),
        end_offset=(cone_end - center).tolist(),
        length_mm=cone_len,
    )
    cone_rad = max(3.0, float(np.min(ext)) * 0.45)
    cmin = np.minimum(cone_start, cone_end) - cone_rad
    cmax = np.maximum(cone_start, cone_end) + cone_rad

    # Hosts are not blanket-exempt: a host/mate intruding into the corridor
    # (e.g. a hood placed over the fastener head) must still be reported.
    blockers: list[str] = []
    checked = True
    for pid in placed_ids_before:
        pud = unit_data.get(pid)
        if pud is None or len(pud["tris"]) == 0:
            checked = False
            continue
        pb0, pb1 = pud["bounds"]
        if np.any(cmin > pb1) or np.any(pb0 > cmax):
            continue
        # Point-to-segment distance to the approach axis: points whose
        # projection falls within the corridor and whose perpendicular
        # distance is < cone_rad block tool access. (Scale projections by
        # cone_len — the axis is a segment, not a unit ray.)
        blocked = False
        pts = pud.get("pts")
        if pts is None or len(pts) == 0:
            checked = False
            continue
        rel = pts - cone_start
        along = rel @ rdir
        t = np.clip(along / cone_len, 0.0, 1.0)
        closest = cone_start + np.outer(t * cone_len, rdir)
        dists = np.linalg.norm(pts - closest, axis=1)
        blocked = bool(np.min(dists) < cone_rad and np.any((along >= 0.0) & (along <= cone_len)))
        if blocked:
            blockers.append(pid)

    result: Optional[bool] = False if blockers else (True if checked else None)
    return result, blockers, cone_seg, checked


def _sim_report_path(cache_dir: Path, file_hash: str, variant_id: Optional[str] = None) -> Path:
    if variant_id:
        safe_vid = re.sub(r"[^a-zA-Z0-9_-]", "_", variant_id)
        return cache_dir / file_hash / f"sim_report_{safe_vid}.json"
    return cache_dir / file_hash / "simulation_report.json"


def save_simulation_report(
    cache_dir: Path,
    file_hash: str,
    report: SimulationReport,
    variant_id: Optional[str] = None,
) -> Path:
    """Persist SimulationReport to cache_dir/file_hash/sim_report_<variant_id>.json (or simulation_report.json)."""
    vid = variant_id if variant_id is not None else getattr(report, "variant_id", None)
    out = _sim_report_path(cache_dir, file_hash, vid)
    out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(out, report.model_dump_json(indent=2))
    return out


def load_simulation_report(
    cache_dir: Path,
    file_hash: str,
    variant_id: Optional[str] = None,
) -> Optional[SimulationReport]:
    """Load persisted SimulationReport if available."""
    p = _sim_report_path(cache_dir, file_hash, variant_id)
    if not p.exists():
        return None
    try:
        return SimulationReport.model_validate_json(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def compute_simulation_badge(
    tree: AssemblyNode,
    steps: list[AssemblyStep],
    settings: ProjectSettings,
    report: Optional[SimulationReport] = None,
    granularity: str = "units",
    variant_id: Optional[str] = None,
) -> SimulationBadge:
    """Compute Phase 5 export badge strictly from the saved project state."""
    saved_hash = compute_step_state_hash(tree, steps, settings, granularity=granularity, variant_id=variant_id)
    if report is None:
        return SimulationBadge(
            status="not_simulated",
            label="Not simulated",
            variant_id=variant_id,
            saved_state_hash=saved_hash,
            simulator_version=SIMULATOR_VERSION,
        )
    if report.step_state_hash != saved_hash:
        return SimulationBadge(
            status="stale",
            label="Stale — project edited since last simulation",
            variant_id=variant_id,
            step_state_hash=report.step_state_hash,
            saved_state_hash=saved_hash,
            simulator_version=report.simulator_version,
            verdict=report.verdict,
            assumptions=report.assumptions,
            timestamp=report.timestamp or None,
            sequence_complete=report.sequence_complete,
            physical_verification_complete=report.physical_verification_complete,
        )
    if (
        report.verdict == "red"
        or not report.completeness_ok
        or not report.sequence_complete
        or not report.physical_verification_complete
    ):
        return SimulationBadge(
            status="failed",
            label="Failed or incomplete simulation checks",
            variant_id=variant_id,
            step_state_hash=report.step_state_hash,
            saved_state_hash=saved_hash,
            simulator_version=report.simulator_version,
            verdict=report.verdict,
            assumptions=report.assumptions,
            timestamp=report.timestamp or None,
            sequence_complete=report.sequence_complete,
            physical_verification_complete=report.physical_verification_complete,
        )
    unchecked_count = len(getattr(report, "unchecked_items", []) or [])
    if report.verdict == "amber" or unchecked_count > 0:
        return SimulationBadge(
            status="passed_with_unchecked",
            label=f"Passed with {unchecked_count} unchecked item{'s' if unchecked_count != 1 else ''}",
            variant_id=variant_id,
            step_state_hash=report.step_state_hash,
            saved_state_hash=saved_hash,
            simulator_version=report.simulator_version,
            verdict=report.verdict,
            assumptions=report.assumptions,
            timestamp=report.timestamp or None,
            sequence_complete=report.sequence_complete,
            physical_verification_complete=report.physical_verification_complete,
        )
    return SimulationBadge(
        status="passed",
        label="Passed under stated assumptions",
        variant_id=variant_id,
        step_state_hash=report.step_state_hash,
        saved_state_hash=saved_hash,
        simulator_version=report.simulator_version,
        verdict=report.verdict,
        assumptions=report.assumptions,
        timestamp=report.timestamp or None,
        sequence_complete=report.sequence_complete,
        physical_verification_complete=report.physical_verification_complete,
    )


def simulate_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    steps: list[AssemblyStep],
    settings: Optional[ProjectSettings] = None,
    state_source: Literal["live_request", "saved_project"] = "live_request",
    unit_meshes_override: Optional[dict[str, trimesh.Trimesh]] = None,
    validator_out: Optional[dict] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    variant_id: Optional[str] = None,
    up_axis: Optional[str] = None,
) -> SimulationReport:
    """Run independent kinematic simulation across all steps using full-resolution meshes."""
    return _simulate_sequence_impl(
        tree=tree,
        cache_dir=cache_dir,
        file_hash=file_hash,
        glb_files=glb_files,
        steps=steps,
        settings=settings,
        unit_meshes_override=unit_meshes_override,
        state_source=state_source,
        validator_out=validator_out,
        progress_cb=progress_cb,
        cancel_check=cancel_check,
        variant_id=variant_id,
        up_axis=up_axis,
    )


_MAX_SIM_MESH_BYTES = int(os.environ.get("STEP_SIM_MAX_MESH_BYTES", str(128 * 1024 * 1024)))
_MAX_SIM_MESH_FACES = int(os.environ.get("STEP_SIM_MAX_MESH_FACES", "1500000"))


def _simulate_sequence_impl(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    steps: list[AssemblyStep],
    settings: Optional[ProjectSettings] = None,
    unit_meshes_override: Optional[dict[str, trimesh.Trimesh]] = None,
    state_source: Literal["live_request", "saved_project"] = "live_request",
    validator_out: Optional[dict] = None,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    variant_id: Optional[str] = None,
    up_axis: Optional[str] = None,
) -> SimulationReport:
    t_start = time.perf_counter()
    eff_settings = settings or ProjectSettings()
    fit_tol = float(getattr(eff_settings, "fit_tolerance_mm", 0.3))
    contact_tol = float(eff_settings.tolerance_mm)
    suppressed = set(eff_settings.suppressed_leaf_ids or [])

    # Collect units & load full-resolution meshes (supporting top-level units, leaf granularity, and mixed nodes)
    all_nodes_by_id: dict[str, AssemblyNode] = {}
    stack_nodes: list[AssemblyNode] = list(tree.children)
    while stack_nodes:
        nd = stack_nodes.pop()
        all_nodes_by_id[nd.id] = nd
        if nd.children:
            stack_nodes.extend(nd.children)

    units = [u for u in tree.children if not ({l.id for l in _collect_leaves(u)}.issubset(suppressed))]
    unit_by_id = {u.id: u for u in units}
    for st in steps:
        for sp in st.parts:
            if sp.unit_id not in unit_by_id and sp.unit_id in all_nodes_by_id:
                cand_u = all_nodes_by_id[sp.unit_id]
                cand_leaves = {l.id for l in _collect_leaves(cand_u)}
                if not cand_leaves.issubset(suppressed):
                    units.append(cand_u)
                    unit_by_id[cand_u.id] = cand_u
    mesh_dir = cache_dir / file_hash / "meshes"
    unit_data: dict[str, dict] = {}
    geometry_status: dict[str, tuple[str, str]] = {}
    geometry_exemptions: dict[str, str] = {}

    ud_cache_key = None
    if unit_meshes_override is None:
        mtimes_sig = []
        for mid in sorted(glb_files):
            p = mesh_dir / f"{mid}.glb"
            try:
                st_m = p.stat()
                mtimes_sig.append((mid, st_m.st_mtime_ns, st_m.st_size))
            except OSError:
                mtimes_sig.append((mid, -1, -1))
        ud_cache_key = (
            str(cache_dir.resolve()),
            file_hash,
            tuple(mtimes_sig),
            tuple(
                (u.id, tuple(round(float(x), 5) for x in (u.transform or ())), tuple(lf.mesh_id or "" for lf in _collect_leaves(u)))
                for u in units
            ),
            tuple(sorted((k, (v or "").strip()) for k, v in (eff_settings.geometry_exemptions or {}).items())),
        )
        with _UNIT_DATA_CACHE_LOCK:
            cached_ud = _UNIT_DATA_CACHE.get(ud_cache_key)
            if cached_ud is not None:
                _UNIT_DATA_CACHE.move_to_end(ud_cache_key)
                unit_data, geometry_status, geometry_exemptions = cached_ud

    if not unit_data and units:
        raw_meshes: dict[str, trimesh.Trimesh] = {}
        mesh_load_errors: dict[str, tuple[str, str]] = {}
        if unit_meshes_override is None:
            def _load_sim_mesh(mid: str) -> tuple[str, Optional[trimesh.Trimesh], Optional[tuple[str, str]]]:
                p = mesh_dir / f"{mid}.glb"
                if not p.exists():
                    return mid, None, None
                try:
                    file_bytes = p.stat().st_size
                    if file_bytes > _MAX_SIM_MESH_BYTES:
                        return mid, None, ("corrupt", f"Mesh exceeds size limit ({file_bytes} > {_MAX_SIM_MESH_BYTES} bytes).")
                    tm = trimesh.load(str(p), force="mesh")
                    if isinstance(tm, trimesh.Trimesh):
                        if len(tm.faces) > _MAX_SIM_MESH_FACES:
                            return mid, None, ("corrupt", f"Mesh face count exceeds limit ({len(tm.faces)} > {_MAX_SIM_MESH_FACES}).")
                        return mid, tm, None
                    return mid, None, ("corrupt", "Mesh loader returned unsupported geometry.")
                except Exception as exc:
                    logger.warning("Could not load simulation mesh %s: %s", mid, exc)
                    return mid, None, ("corrupt", f"Mesh could not be loaded: {exc}")

            sorted_glb_ids = sorted(glb_files)
            if len(sorted_glb_ids) >= 4:
                workers = min(8, max(2, os.cpu_count() or 4), len(sorted_glb_ids))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    for mid, tm, err in pool.map(_load_sim_mesh, sorted_glb_ids):
                        if tm is not None:
                            raw_meshes[mid] = tm
                        elif err is not None:
                            mesh_load_errors[mid] = err
            else:
                for mid in sorted_glb_ids:
                    _mid, tm, err = _load_sim_mesh(mid)
                    if tm is not None:
                        raw_meshes[_mid] = tm
                    elif err is not None:
                        mesh_load_errors[_mid] = err

        for u in units:
            leaves = _collect_leaves(u)
            if unit_meshes_override is not None:
                cm = unit_meshes_override.get(u.id)
                if cm is None:
                    status, reason = "missing", "No mesh was supplied for this unit."
                elif not isinstance(cm, trimesh.Trimesh):
                    status, reason = "corrupt", "Supplied mesh is not triangular geometry."
                    cm = None
                else:
                    status, reason = "checked", ""
            else:
                parts = []
                missing_leaf_meshes = [lf for lf in leaves if not lf.mesh_id]
                unavailable_meshes = [lf for lf in leaves if lf.mesh_id and lf.mesh_id not in raw_meshes]
                if missing_leaf_meshes:
                    status, reason = "missing", "One or more leaves have no mesh reference."
                elif unavailable_meshes:
                    failed_ids = sorted({lf.mesh_id for lf in unavailable_meshes if lf.mesh_id})
                    corrupt_ids = [mid for mid in failed_ids if mid in mesh_load_errors]
                    if corrupt_ids:
                        status = "corrupt"
                        reason = f"Mesh data could not be read for: {', '.join(corrupt_ids[:3])}."
                    else:
                        status = "missing"
                        reason = f"Mesh files are missing for: {', '.join(failed_ids[:3])}."
                elif not leaves:
                    status, reason = "empty", "Unit has no geometry leaves."
                else:
                    status, reason = "checked", ""
                for lf in leaves:
                    if lf.mesh_id and lf.mesh_id in raw_meshes:
                        mat = np.array(lf.transform, dtype=np.float64).reshape(4, 4) if getattr(lf, "transform", None) else np.eye(4)
                        mc = raw_meshes[lf.mesh_id].copy()
                        mc.apply_transform(mat)
                        parts.append(mc)
                cm = trimesh.util.concatenate(parts) if parts else trimesh.Trimesh()

            if status == "checked" and (cm is None or len(cm.faces) == 0):
                status, reason = "empty", "Triangular mesh contains no faces."
            exemption = (eff_settings.geometry_exemptions.get(u.id) or "").strip()
            if status != "checked" and exemption:
                status, reason = "exempt", exemption
                geometry_exemptions[u.id] = exemption
            elif status != "checked":
                logger.warning("Simulation geometry unavailable for unit %s: %s", u.id, reason)
            geometry_status[u.id] = (status, reason)

            if status == "checked" and cm is not None:
                try:
                    n_samp = min(1500, max(200, len(cm.faces)))
                    pts = cm.sample(n_samp, seed=42) if "seed" in cm.sample.__code__.co_varnames else cm.sample(n_samp)
                    tris_arr = np.asarray(cm.triangles, dtype=np.float64)
                    tri_bounds = (tris_arr.min(axis=1), tris_arr.max(axis=1)) if len(tris_arr) > 0 else (np.zeros((0, 3)), np.zeros((0, 3)))
                    bmin, bmax = np.asarray(cm.bounds[0], dtype=np.float64), np.asarray(cm.bounds[1], dtype=np.float64)
                    min_thick = max(0.5, float(np.min(np.maximum(0.5, bmax - bmin))))
                    unit_data[u.id] = {
                        "mesh": cm,
                        "tris": tris_arr,
                        "tri_bounds": tri_bounds,
                        "bounds": (bmin, bmax),
                        "pts": np.asarray(pts, dtype=np.float64),
                        "tree": cKDTree(pts) if len(pts) else None,
                        "min_thick": min_thick,
                    }
                except Exception as exc:
                    geometry_status[u.id] = ("corrupt", f"Mesh sampling failed: {exc}")
                    logger.warning("Could not prepare simulation geometry for unit %s: %s", u.id, exc)
                    unit_data[u.id] = {
                        "mesh": trimesh.Trimesh(),
                        "tris": np.zeros((0, 3, 3), dtype=np.float64),
                        "tri_bounds": (np.zeros((0, 3)), np.zeros((0, 3))),
                        "bounds": (np.zeros(3), np.zeros(3)),
                        "pts": np.zeros((0, 3), dtype=np.float64),
                        "tree": None,
                        "min_thick": 2.0,
                    }
            else:
                unit_data[u.id] = {
                    "mesh": cm if cm is not None else trimesh.Trimesh(),
                    "tris": np.zeros((0, 3, 3), dtype=np.float64),
                    "tri_bounds": (np.zeros((0, 3)), np.zeros((0, 3))),
                    "bounds": (np.zeros(3), np.zeros(3)),
                    "pts": np.zeros((0, 3), dtype=np.float64),
                    "tree": None,
                    "min_thick": 2.0,
                }
        if ud_cache_key is not None:
            with _UNIT_DATA_CACHE_LOCK:
                _UNIT_DATA_CACHE[ud_cache_key] = (unit_data, geometry_status, geometry_exemptions)
                while len(_UNIT_DATA_CACHE) > _UNIT_DATA_CACHE_MAX:
                    _UNIT_DATA_CACHE.popitem(last=False)

    p_rt = rtree_index.Property()
    p_rt.dimension = 3
    placed_rt = rtree_index.Index(properties=p_rt)
    placed_ids: list[str] = []
    id_to_rt_idx: dict[str, int] = {}
    rt_idx_to_uid: list[str] = []

    step_reports: list[SimulationStepReport] = []
    green_cnt, amber_cnt, red_cnt = 0, 0, 0
    total_pairs_checked, kept_pairs_checked = 0, 0
    total_steps = max(1, len(steps))
    up_vec = _up_vector_from_settings(eff_settings, up_axis_override=up_axis)
    all_unit_ids = [u.id for u in units]
    anchor_uid = getattr(eff_settings, "anchor_unit_id", None) or (steps[0].parts[0].unit_id if steps and steps[0].parts else None)

    base_cfg_payload = {
        "cache_schema": PREFIX_CACHE_SCHEMA_VERSION,
        "simulator_version": SIMULATOR_VERSION,
        "parser_version": PARSER_VERSION,
        "solver_up_axis": up_axis or eff_settings.up_axis,
        "project_state": compute_step_state_hash(tree, [], eff_settings),
    }
    running_prefix_h = hashlib.sha256(json.dumps(base_cfg_payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    prev_step_dir: Optional[np.ndarray] = None
    total_reorientations = 0
    max_parts_held_est = 0
    prefix_cache_hits = 0
    placed_joints_seen: set[str] = set()

    for s_idx, st in enumerate(steps):
        if cancel_check and cancel_check():
            raise RuntimeError("Simulation cancelled by user.")
        if progress_cb:
            progress_cb(round((s_idx / total_steps) * 95.0, 1), f"Simulating Step {st.step_number or (s_idx + 1)}")

        step_sig = st.model_dump(mode="json")
        running_prefix_h = hashlib.sha256(
            f"{running_prefix_h}:{json.dumps(step_sig, sort_keys=True, separators=(',', ':'))}".encode("utf-8")
        ).hexdigest()[:20]

        cached_raw = _load_prefix_entry(cache_dir, file_hash, running_prefix_h)
        if cached_raw is not None:
            try:
                cached_sr = SimulationStepReport.model_validate(cached_raw)
                cached_sr.cache_hit = True
                step_reports.append(cached_sr)
                prefix_cache_hits += 1
                for pr in cached_sr.parts:
                    if pr.verdict == "green":
                        green_cnt += 1
                    elif pr.verdict == "amber":
                        amber_cnt += 1
                    else:
                        red_cnt += 1
                    ud = unit_data.get(pr.unit_id)
                    placed_ids.append(pr.unit_id)
                    if ud is not None and len(ud["tris"]) > 0 and pr.unit_id not in id_to_rt_idx:
                        b0, b1 = ud["bounds"]
                        rt_i = len(rt_idx_to_uid)
                        id_to_rt_idx[pr.unit_id] = rt_i
                        rt_idx_to_uid.append(pr.unit_id)
                        placed_rt.insert(rt_i, (b0[0], b0[1], b0[2], b1[0], b1[1], b1[2]))
                dirs_c = [
                    np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                    for sp in st.parts
                ]
                if dirs_c:
                    mean_d = np.mean(dirs_c, axis=0)
                    dn = float(np.linalg.norm(mean_d))
                    if dn > 1e-8:
                        prev_step_dir = mean_d / dn
                if cached_sr.reorientation_deg >= 25.0:
                    total_reorientations += 1
                max_parts_held_est = max(max_parts_held_est, cached_sr.parts_held_count)
                continue
            except Exception:
                pass

        ts0 = time.perf_counter()
        part_reports: list[SimulationPartReport] = []
        step_verdict: Literal["green", "amber", "red"] = "green"
        floating_uids: list[str] = []
        fastener_issues: list[str] = []
        tool_issues: list[str] = []
        step_dirs: list[np.ndarray] = []
        parts_held_est = 0

        for sp in st.parts:
            tp0 = time.perf_counter()
            uid = sp.unit_id
            ud = unit_data.get(uid)
            u_node = unit_by_id.get(uid)
            rdir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
            rn = float(np.linalg.norm(rdir))
            rdir = (rdir / rn) if rn > 1e-8 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
            step_dirs.append(rdir)
            segs = _build_part_path(rdir, sp.explode_dist or 50.0, sp.manual_reason)
            end_ok = bool(segs and np.linalg.norm(np.array(segs[-1].end_offset, dtype=np.float64)) <= 0.05)

            geometry_check_status, geometry_note = geometry_status.get(
                uid, ("missing", "Unit is not present in the active assembly.")
            )
            if geometry_check_status != "checked":
                is_exempt = geometry_check_status == "exempt"
                part_verdict: Literal["green", "amber", "red"] = "amber" if is_exempt else "red"
                reason = (
                    f"Geometry exemption: {geometry_note}"
                    if is_exempt
                    else f"Geometry {geometry_check_status}: {geometry_note}; physical collision check not performed."
                )
                pr = SimulationPartReport(
                    step_number=st.step_number or (s_idx + 1),
                    unit_id=uid,
                    part_no=sp.part_no,
                    verdict=part_verdict,
                    min_clearance_mm=0.0,
                    samples_checked=0,
                    path_segments=segs,
                    elapsed_ms=round((time.perf_counter() - tp0) * 1000.0, 2),
                    reason=reason,
                    supported=True,
                    support_note="Not evaluated because geometry is unavailable or explicitly exempt.",
                    endpoint_ok=end_ok,
                    geometry_check_status=geometry_check_status,
                    confidence="guessed",
                )
                part_reports.append(pr)
                if part_verdict == "amber":
                    amber_cnt += 1
                    if step_verdict == "green":
                        step_verdict = "amber"
                else:
                    red_cnt += 1
                    step_verdict = "red"
                placed_ids.append(uid)
                continue

            is_fast = _is_fastener_unit(u_node, sp, eff_settings)
            is_anc = (uid == anchor_uid) or (s_idx == 0 and len(placed_ids) == 0)
            supported, sup_note = _check_gravity_support(uid, unit_data, placed_ids, up_vec, contact_tol, is_anc)
            fast_ok, host_ids, fast_msg = _check_fastener_after_host(
                uid, unit_data, placed_ids, all_unit_ids, eff_settings, is_fast, contact_tol
            )
            confirmed_fastener_order = any(
                joint.confirmed
                and uid in {
                    joint.fastener_unit_id,
                    *(joint.fastener_unit_ids or []),
                }
                for joint in (eff_settings.joints or [])
            )
            tool_required = is_fast or bool(st.torque_spec)
            tool_obstacle_ids = [
                placed_id
                for placed_id in placed_ids
                if geometry_status.get(placed_id, ("missing", ""))[0] == "checked"
            ]
            tool_ok, tool_blockers, cone_seg, tool_checked = (
                _check_tool_cone(uid, rdir, unit_data, tool_obstacle_ids, host_ids)
                if tool_required
                else (True, [], None, True)
            )
            if not supported:
                floating_uids.append(uid)
                parts_held_est += 1
            elif "held estimate" in sup_note:
                parts_held_est += 1
            if not fast_ok:
                fastener_issues.append(fast_msg)
            if tool_ok is False:
                tool_issues.append(f"{sp.part_no} tool cone blocked by {tool_blockers}")
            elif not tool_checked:
                tool_issues.append(f"{sp.part_no} tool cone not checked because blocker geometry has no sample points")
            intended_joint_hit = False
            intended_joint_confirmed = False
            confidence: Literal["confirmed", "heuristic", "guessed"] = "confirmed"
            if not supported or (is_fast and not confirmed_fastener_order) or tool_required:
                confidence = "heuristic"
            if tool_required and not tool_checked:
                confidence = "guessed"

            if ud is None or len(ud["tris"]) == 0 or not placed_ids:
                p_verdict: Literal["green", "amber", "red"] = "green"
                reasons = ["No prior obstacles" if not placed_ids else "Empty geometry"]
                if not fast_ok:
                    p_verdict = "red" if confirmed_fastener_order else "amber"
                    reasons.append(fast_msg)
                if not supported and p_verdict != "red":
                    p_verdict = "amber"
                    reasons.append(sup_note)
                if not tool_checked:
                    p_verdict = "red"
                    reasons.append("Tool cone check not performed because required sample points are unavailable.")
                elif tool_ok is False and p_verdict == "green":
                    p_verdict = "amber"
                    reasons.append(f"Tool cone blocked by {tool_blockers}")
                if not end_ok:
                    p_verdict = "red"
                    reasons.append("Path endpoint mismatch")
                pr = SimulationPartReport(
                    step_number=st.step_number or (s_idx + 1),
                    unit_id=uid,
                    part_no=sp.part_no,
                    verdict=p_verdict,
                    min_clearance_mm=999.0,
                    samples_checked=1,
                    path_segments=segs,
                    elapsed_ms=round((time.perf_counter() - tp0) * 1000.0, 2),
                    reason="; ".join(reasons),
                    supported=supported,
                    support_note=sup_note,
                    fastener_after_host_ok=fast_ok,
                    tool_access_ok=tool_ok is True,
                    tool_cone_blockers=tool_blockers,
                    tool_cone_segment=cone_seg,
                    endpoint_ok=end_ok,
                    tool_access_checked=tool_checked,
                    confidence=confidence,
                )
                part_reports.append(pr)
                if p_verdict == "green":
                    green_cnt += 1
                elif p_verdict == "amber":
                    amber_cnt += 1
                    if step_verdict == "green":
                        step_verdict = "amber"
                else:
                    red_cnt += 1
                    step_verdict = "red"
                placed_ids.append(uid)
                if ud is not None and len(ud["tris"]) > 0 and uid not in id_to_rt_idx:
                    b0, b1 = ud["bounds"]
                    rt_i = len(rt_idx_to_uid)
                    id_to_rt_idx[uid] = rt_i
                    rt_idx_to_uid.append(uid)
                    placed_rt.insert(rt_i, (b0[0], b0[1], b0[2], b1[0], b1[1], b1[2]))
                continue

            # Swept AABB broad-phase pruning across all segments
            bmin_u, bmax_u = ud["bounds"]
            sw_min = bmin_u.copy()
            sw_max = bmax_u.copy()
            for seg in segs:
                s0 = np.array(seg.start_offset, dtype=np.float64)
                s1 = np.array(seg.end_offset, dtype=np.float64)
                sw_min = np.minimum(sw_min, np.minimum(bmin_u + s0, bmin_u + s1))
                sw_max = np.maximum(sw_max, np.maximum(bmax_u + s0, bmax_u + s1))
            pad = max(1.0, fit_tol * 2.0)
            cand_rt = list(placed_rt.intersection((sw_min[0] - pad, sw_min[1] - pad, sw_min[2] - pad,
                                                   sw_max[0] + pad, sw_max[1] + pad, sw_max[2] + pad)))
            cand_uids = [rt_idx_to_uid[idx] for idx in sorted(cand_rt) if idx < len(rt_idx_to_uid)]
            total_pairs_checked += len(placed_ids)
            kept_pairs_checked += len(cand_uids)

            intended_map = {cuid: _intended_joint_pair(uid, cuid, eff_settings) for cuid in cand_uids}
            # Check if start of explode_dist is already colliding -> explode_too_short
            start_off = np.array(segs[0].start_offset, dtype=np.float64)
            explode_too_short = False
            indeterminate_containment = False
            for cuid in cand_uids:
                intended_pair, _, _ = intended_map[cuid]
                if intended_pair:
                    continue
                cud = unit_data[cuid]
                hit_start = _triangles_intersect(
                    ud["tris"], ud["bounds"], cud["tris"], cud["bounds"], offset_a=start_off,
                    tri_bounds_a=ud.get("tri_bounds"), tri_bounds_b=cud.get("tri_bounds"),
                )
                if not hit_start and len(ud["pts"]) > 0:
                    pt_c = 0.5 * (ud["bounds"][0] + ud["bounds"][1]) + start_off
                    cont_start = _point_containment_state(pt_c, cud["mesh"], cud["tris"], cud["bounds"])
                    hit_start = cont_start == "inside"
                    if cont_start == "indeterminate":
                        indeterminate_containment = True
                if hit_start:
                    explode_too_short = True
                    break

            # Adaptive path sampling (never tunnels thin plates)
            min_clr = 999.0
            max_retract = 0.0
            max_local_pen = 0.0
            intended_joint_pen = 0.0
            intended_joint_hit = False
            intended_joint_confirmed = False
            intended_joint_kind = ""
            hit_uids: list[str] = []
            samples_checked = 0

            if not cand_uids:
                samples_checked = len(segs) * 2
            else:
                for seg_i, seg in enumerate(segs):
                    if cancel_check and cancel_check():
                        raise RuntimeError("Simulation cancelled by user.")
                    p_start = np.array(seg.start_offset, dtype=np.float64)
                    p_end = np.array(seg.end_offset, dtype=np.float64)
                    seg_vec = p_end - p_start
                    seg_len = float(np.linalg.norm(seg_vec))
                    seg_dir = (-seg_vec / seg_len) if seg_len > 1e-8 else rdir
                    # Adaptive step: at most half the thinness of moving/obstacle near contact, capped at 50mm
                    min_cand_thick = min([ud["min_thick"], *(unit_data[c]["min_thick"] for c in cand_uids)], default=ud["min_thick"])
                    fine_step = max(0.5, 0.45 * min_cand_thick)

                    t_pos = 0.0
                    while t_pos <= 1.0 + 1e-9:
                        if cancel_check and cancel_check():
                            raise RuntimeError("Simulation cancelled by user.")
                        t_clamped = min(1.0, t_pos)
                        off = p_start + seg_vec * t_clamped
                        samples_checked += 1
                        is_final_seated = (seg_i == len(segs) - 1) and (t_clamped >= 1.0 - 1e-6)

                        # Mid-phase unsigned distance + exact triangle check on near-misses
                        step_clr = 999.0
                        for cuid in cand_uids:
                            cud = unit_data[cuid]
                            intended_pair, confirmed_joint, joint_kind = intended_map[cuid]
                            if cud["tree"] is not None and len(ud["pts"]) > 0:
                                d_c = float(cud["tree"].query(ud["pts"] + off, k=1)[0].min())
                                step_clr = min(step_clr, d_c)
                                near_miss = d_c <= max(2.0, 2.0 * fine_step)
                            else:
                                near_miss = True
                            hit_now = near_miss and _triangles_intersect(
                                ud["tris"], ud["bounds"], cud["tris"], cud["bounds"], offset_a=off,
                                tri_bounds_a=ud.get("tri_bounds"), tri_bounds_b=cud.get("tri_bounds"),
                            )
                            if not hit_now and near_miss and not is_final_seated:
                                hit_now = _coplanar_sliding_overlap(ud["tris"], ud["bounds"], cud["tris"], cud["bounds"], off, seg_dir)
                            if not hit_now and len(ud["pts"]) > 0:
                                pt_c = 0.5 * (ud["bounds"][0] + ud["bounds"][1]) + off
                                cont_state = _point_containment_state(pt_c, cud["mesh"], cud["tris"], cud["bounds"])
                                if cont_state == "inside":
                                    hit_now = True
                                elif cont_state == "indeterminate" and not intended_pair:
                                    indeterminate_containment = True
                            if hit_now:
                                step_clr = 0.0
                                lpen = _local_interference_depth(ud["pts"], off, cud["mesh"], cud["tree"], seg_dir)
                                if intended_pair:
                                    intended_joint_hit = True
                                    intended_joint_pen = max(intended_joint_pen, lpen)
                                    intended_joint_confirmed = intended_joint_confirmed or confirmed_joint
                                    intended_joint_kind = joint_kind or intended_joint_kind
                                    continue
                                if cuid not in hit_uids:
                                    hit_uids.append(cuid)
                                max_local_pen = max(max_local_pen, lpen)
                                if not is_final_seated and not (0.0 < lpen <= fit_tol):
                                    # Bisection refinement (< 0.02mm resolution) along seg_dir to clear obstacle
                                    hi = max(fit_tol, seg_len * 0.25)
                                    pt_c0 = 0.5 * (ud["bounds"][0] + ud["bounds"][1]) + off
                                    for _ in range(12):
                                        cand_off = off + seg_dir * hi
                                        still_inside = (
                                            len(ud["pts"]) > 0
                                            and cud["mesh"].is_watertight
                                            and _point_containment_state(pt_c0 + seg_dir * hi, cud["mesh"], cud["tris"], cud["bounds"]) == "inside"
                                        )
                                        if (
                                            not still_inside
                                            and not _triangles_intersect(
                                                ud["tris"], ud["bounds"], cud["tris"], cud["bounds"], offset_a=cand_off,
                                                tri_bounds_a=ud.get("tri_bounds"), tri_bounds_b=cud.get("tri_bounds"),
                                            )
                                            and not _coplanar_sliding_overlap(ud["tris"], ud["bounds"], cud["tris"], cud["bounds"], cand_off, seg_dir)
                                        ):
                                            break
                                        hi *= 2.0
                                    lo = 0.0
                                    for _ in range(14):
                                        mid = 0.5 * (lo + hi)
                                        cand_off = off + seg_dir * mid
                                        still_inside = (
                                            len(ud["pts"]) > 0
                                            and cud["mesh"].is_watertight
                                            and _point_containment_state(pt_c0 + seg_dir * mid, cud["mesh"], cud["tris"], cud["bounds"]) == "inside"
                                        )
                                        if (
                                            still_inside
                                            or _triangles_intersect(
                                                ud["tris"], ud["bounds"], cud["tris"], cud["bounds"], offset_a=cand_off,
                                                tri_bounds_a=ud.get("tri_bounds"), tri_bounds_b=cud.get("tri_bounds"),
                                            )
                                            or _coplanar_sliding_overlap(ud["tris"], ud["bounds"], cud["tris"], cud["bounds"], cand_off, seg_dir)
                                        ):
                                            lo = mid
                                        else:
                                            hi = mid
                                        if hi - lo <= 0.02:
                                            break
                                    max_retract = max(max_retract, hi)

                        min_clr = min(min_clr, step_clr)
                        if t_clamped >= 1.0:
                            break
                        # Conservative Lipschitz step skipping in empty space
                        ds = fine_step if step_clr <= max(4.0, 2.0 * fine_step) else min(50.0, max(fine_step, 0.7 * (step_clr - fine_step)))
                        next_t = t_pos + ds / max(1e-6, seg_len)
                        t_pos = 1.0 if (t_pos < 1.0 and next_t > 1.0) else next_t

            # Re-evaluate confidence after path-sampling updates intended_joint_* and containment state
            if (tool_required and not tool_checked) or (intended_joint_hit and not intended_joint_confirmed) or indeterminate_containment:
                confidence = "guessed"

            # Single tolerance policy verdict
            if max_retract > fit_tol or max_local_pen > fit_tol:
                verdict: Literal["green", "amber", "red"] = "red"
            elif intended_joint_hit and intended_joint_pen > fit_tol and intended_joint_confirmed:
                verdict = "red"
            elif intended_joint_hit and intended_joint_pen > fit_tol:
                verdict = "amber"
            elif max_retract > 0.0 or max_local_pen > 0.0 or hit_uids:
                verdict = "amber"
            elif intended_joint_hit:
                verdict = "green" if intended_joint_confirmed else "amber"
            elif indeterminate_containment:
                verdict = "amber"
            else:
                verdict = "green"

            hit_part_nos = [unit_by_id[h].part_no if h in unit_by_id else h for h in hit_uids]
            eff_local_pen = max(max_local_pen, intended_joint_pen)
            reason = (
                (
                    f"Clear path through confirmed {intended_joint_kind or 'joint'} fit"
                    if intended_joint_hit and intended_joint_confirmed
                    else (
                        f"Heuristic {intended_joint_kind or 'joint'} fit within tolerance"
                        if intended_joint_hit
                        else "Clear path"
                    )
                )
                if verdict == "green"
                else (
                    "Indeterminate non-watertight containment (split ray parity)"
                    if (verdict == "amber" and indeterminate_containment and max_retract == 0.0 and eff_local_pen == 0.0 and not hit_uids)
                    else f"Tight fit within {fit_tol:.2f}mm (local={eff_local_pen:.2f}mm, retract={max_retract:.2f}mm)"
                    if verdict == "amber"
                    else f"Collision with {', '.join(hit_part_nos[:3])} (retract={max_retract:.2f}mm, local={max_local_pen:.2f}mm)"
                )
            )
            if explode_too_short:
                reason = f"{reason}; explode_dist too short (starts in collision)"
            if not fast_ok:
                if confirmed_fastener_order:
                    verdict = "red"
                elif verdict == "green":
                    verdict = "amber"
                reason = f"{reason}; {fast_msg}"
            if not supported and verdict != "red":
                verdict = "red"
                reason = f"{reason}; {sup_note}"
            if not tool_checked:
                verdict = "red"
                reason = f"{reason}; tool cone check not performed because required sample points are unavailable"
            elif tool_ok is False:
                if verdict == "green":
                    verdict = "amber"
                    step_verdict = "amber" if step_verdict == "green" else step_verdict
                reason = f"{reason}; Tool cone blocked by {tool_blockers}"
            if not end_ok:
                verdict = "red"
                reason = f"{reason}; Path endpoint mismatch"

            if verdict == "green":
                green_cnt += 1
            elif verdict == "amber":
                amber_cnt += 1
                if step_verdict == "green":
                    step_verdict = "amber"
            else:
                red_cnt += 1
                step_verdict = "red"

            part_reports.append(
                SimulationPartReport(
                    step_number=st.step_number or (s_idx + 1),
                    unit_id=uid,
                    part_no=sp.part_no,
                    verdict=verdict,
                    min_clearance_mm=round(min_clr, 3),
                    retraction_mm=round(max_retract, 3),
                    local_interference_mm=round(max_local_pen, 3),
                    colliding_unit_ids=hit_uids,
                    colliding_part_nos=hit_part_nos,
                    samples_checked=samples_checked,
                    explode_too_short=explode_too_short,
                    path_segments=segs,
                    elapsed_ms=round((time.perf_counter() - tp0) * 1000.0, 2),
                    reason=reason,
                    supported=supported,
                    support_note=sup_note,
                    fastener_after_host_ok=fast_ok,
                    tool_access_ok=tool_ok is True,
                    tool_cone_blockers=tool_blockers,
                    tool_cone_segment=cone_seg,
                    endpoint_ok=end_ok,
                    tool_access_checked=tool_checked,
                    confidence=confidence,
                )
            )
            placed_ids.append(uid)
            if uid not in id_to_rt_idx:
                b0, b1 = ud["bounds"]
                rt_i = len(rt_idx_to_uid)
                id_to_rt_idx[uid] = rt_i
                rt_idx_to_uid.append(uid)
                placed_rt.insert(rt_i, (b0[0], b0[1], b0[2], b1[0], b1[1], b1[2]))

        # Joint transitions + reorientation for this step
        placed_set_now = set(placed_ids)
        step_joint_trans: list[dict] = []
        for j in eff_settings.joints or []:
            # Joint is placed once its host and fastener are both placed;
            # mate_unit_ids, when present, are additional hosts to satisfy.
            joint_units = [j.host_unit_id] + list(j.mate_unit_ids or [])
            fastener_ids = list(dict.fromkeys(
                [j.fastener_unit_id] + list(getattr(j, "fastener_unit_ids", []) or [])
            ))
            if all(u in placed_set_now for u in joint_units) and all(u in placed_set_now for u in fastener_ids):
                if j.joint_id not in placed_joints_seen:
                    placed_joints_seen.add(j.joint_id)
                    state_to = "torque" if (st.torque_spec or j.confirmed or j.fastener_unit_id in placed_set_now) else "fit_loose"
                    step_joint_trans.append({"joint_id": j.joint_id, "from": "unplaced", "to": state_to})
                elif st.torque_spec or any(
                    uid in {sp.unit_id for sp in st.parts}
                    for uid in fastener_ids
                ):
                    step_joint_trans.append({"joint_id": j.joint_id, "from": "fit_loose", "to": "final"})

        reorient_deg = 0.0
        if step_dirs:
            mean_d = np.mean(step_dirs, axis=0)
            dn = float(np.linalg.norm(mean_d))
            if dn > 1e-8:
                cur_d = mean_d / dn
                if prev_step_dir is not None:
                    dot = float(np.clip(np.dot(cur_d, prev_step_dir), -1.0, 1.0))
                    reorient_deg = round(float(np.degrees(np.arccos(dot))), 1)
                    if reorient_deg >= 25.0:
                        total_reorientations += 1
                prev_step_dir = cur_d
        max_parts_held_est = max(max_parts_held_est, parts_held_est)

        sr_obj = SimulationStepReport(
            step_number=st.step_number or (s_idx + 1),
            title=st.title or f"Step {s_idx + 1}",
            verdict=step_verdict,
            parts=part_reports,
            elapsed_ms=round((time.perf_counter() - ts0) * 1000.0, 2),
            parts_held_count=parts_held_est,
            floating_unit_ids=floating_uids,
            fastener_host_issues=fastener_issues,
            tool_access_issues=tool_issues,
            joint_transitions=step_joint_trans,
            reorientation_deg=reorient_deg,
            cache_hit=False,
        )
        step_reports.append(sr_obj)
        _store_prefix_entry(cache_dir, file_hash, running_prefix_h, sr_obj)

    # Disagreement audit against validator_out (if supplied)
    disagreements: list[SimulationDisagreement] = []
    if validator_out is not None:
        val_parts: dict[tuple[int, str], dict] = {}
        for vst in validator_out.get("steps", []):
            s_no = int(vst.get("step_number", 0))
            for vsp in vst.get("parts", []):
                val_parts[(s_no, vsp.get("unit_id", ""))] = vsp
        for sr in step_reports:
            for pr in sr.parts:
                vsp = val_parts.get((pr.step_number, pr.unit_id))
                if vsp is None:
                    continue
                v_free = vsp.get("collision_free")
                if pr.verdict == "green" and v_free is False:
                    disagreements.append(
                        SimulationDisagreement(
                            step_number=pr.step_number,
                            unit_id=pr.unit_id,
                            part_no=pr.part_no,
                            simulator_verdict=pr.verdict,
                            validator_collision_free=v_free,
                            kind="defect",
                            detail="Simulator clear but validator flagged collision.",
                        )
                    )
                elif pr.verdict == "red" and v_free is True:
                    disagreements.append(
                        SimulationDisagreement(
                            step_number=pr.step_number,
                            unit_id=pr.unit_id,
                            part_no=pr.part_no,
                            simulator_verdict=pr.verdict,
                            validator_collision_free=v_free,
                            kind="defect",
                            detail=f"Validator passed but simulator hit {pr.colliding_part_nos} (retract={pr.retraction_mm}mm).",
                        )
                    )
                elif pr.verdict == "amber":
                    disagreements.append(
                        SimulationDisagreement(
                            step_number=pr.step_number,
                            unit_id=pr.unit_id,
                            part_no=pr.part_no,
                            simulator_verdict=pr.verdict,
                            validator_collision_free=v_free,
                            kind="definition_difference",
                            detail=f"Tight fit within fit_tolerance_mm={fit_tol}mm (validator collision_free={v_free}).",
                        )
                    )

    # Completeness & path-endpoint integrity check (duplicate/missing check, not independent transform evidence)
    seen_counts: dict[str, int] = {}
    endpoint_mismatch: list[str] = []
    for sr in step_reports:
        for pr in sr.parts:
            seen_counts[pr.unit_id] = seen_counts.get(pr.unit_id, 0) + 1
            if not pr.endpoint_ok:
                endpoint_mismatch.append(pr.unit_id)
    dup_uids = sorted([uid for uid, cnt in seen_counts.items() if cnt > 1])
    miss_uids = sorted([uid for uid in all_unit_ids if uid not in seen_counts])
    unresolved_uids = sorted(uid for uid in seen_counts if uid not in unit_by_id)
    geometry_unchecked_uids = sorted(
        uid for uid, (status, _) in geometry_status.items() if status not in {"checked", "exempt"}
    )
    geometry_error_messages = {
        uid: reason
        for uid, (status, reason) in geometry_status.items()
        if status not in {"checked", "exempt"}
    }
    geometry_exempt_uids = sorted(geometry_exemptions)
    tool_unchecked_uids = sorted(
        {pr.unit_id for sr in step_reports for pr in sr.parts if not pr.tool_access_checked}
    )
    unchecked_items: list[dict] = []
    for uid in geometry_exempt_uids:
        unchecked_items.append({
            "unit_id": uid,
            "reason": "explicit_user_geometry_exemption",
        })
    for uid in tool_unchecked_uids:
        unchecked_items.append({
            "unit_id": uid,
            "reason": "tool_cone_check_unavailable",
        })
    for sr in step_reports:
        for pr in sr.parts:
            if pr.confidence in {"heuristic", "guessed"}:
                unchecked_items.append({
                    "unit_id": pr.unit_id,
                    "reason": f"unconfirmed_joint_or_support:{pr.confidence}",
                })
    sequence_complete = not dup_uids and not miss_uids and not unresolved_uids
    physical_verification_complete = (
        not geometry_unchecked_uids and not endpoint_mismatch
    )
    completeness_ok = sequence_complete and physical_verification_complete

    overall: Literal["green", "amber", "red"] = (
        "red" if (red_cnt > 0 or not completeness_ok) else ("amber" if amber_cnt > 0 else "green")
    )
    pruning_ratio = round(1.0 - (kept_pairs_checked / max(1, total_pairs_checked)), 4) if total_pairs_checked > 0 else 1.0
    if progress_cb:
        progress_cb(100.0, f"Simulated {len(step_reports)} steps ({overall})")

    rep = SimulationReport(
        simulator_version=SIMULATOR_VERSION,
        variant_id=variant_id,
        state_source=state_source,
        assumptions=[
            "Rigid parts moving along straight or 2-segment paths (no springs, snap-fits, or cables).",
            f"Dual metric: retraction_mm for path collisions (<0.02mm bisection), local_interference_mm for seated fits (fit_tolerance_mm={fit_tol}mm).",
            "Full-resolution meshes with rtree broad-phase + cKDTree + vectorized exact triangle-triangle intersection + 6-axis non-watertight containment.",
            "Static gravity support & parts_held_count are heuristic CoM/AABB estimates until physical contacts/joints are confirmed.",
            *[
                f"Geometry exemption: {uid}: {reason}"
                for uid, reason in sorted(geometry_exemptions.items())
            ],
        ],
        step_state_hash=compute_step_state_hash(tree, steps, eff_settings, variant_id=variant_id),
        fit_tolerance_mm=fit_tol,
        tolerance_mm=contact_tol,
        verdict=overall,
        steps=step_reports,
        disagreements=disagreements,
        total_elapsed_s=round(time.perf_counter() - t_start, 3),
        pruning_ratio=pruning_ratio,
        peak_ram_mb=_get_process_peak_ram_mb(),
        green_count=green_cnt,
        amber_count=amber_cnt,
        red_count=red_cnt,
        completeness_ok=completeness_ok,
        sequence_complete=sequence_complete,
        physical_verification_complete=physical_verification_complete,
        duplicate_unit_ids=dup_uids,
        missing_unit_ids=miss_uids,
        endpoint_mismatch_unit_ids=endpoint_mismatch,
        geometry_unchecked_unit_ids=geometry_unchecked_uids,
        geometry_error_messages=geometry_error_messages,
        geometry_exempt_unit_ids=geometry_exempt_uids,
        tool_access_unchecked_unit_ids=tool_unchecked_uids,
        unchecked_items=unchecked_items,
        unresolved_unit_ids=unresolved_uids,
        total_reorientations=total_reorientations,
        max_parts_held_estimate=max_parts_held_est,
        prefix_cache_hits=prefix_cache_hits,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )
    if state_source == "saved_project" and unit_meshes_override is None:
        try:
            save_simulation_report(cache_dir, file_hash, rep, variant_id=variant_id)
        except Exception:
            pass
    return rep
