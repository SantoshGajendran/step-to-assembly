"""Shared CAD tree traversal, axis basis, bounding-box, and triangle intersection helpers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from typing import Any, Callable, Optional, Sequence, TypeVar

import numpy as np

from ..models import AssemblyNode, ExtractedMetadata, PartMeta

T = TypeVar("T")

UP_AXIS_VECTORS: dict[str, np.ndarray] = {
    "+Y": np.array([0.0, 1.0, 0.0], dtype=np.float64),
    "-Y": np.array([0.0, -1.0, 0.0], dtype=np.float64),
    "+Z": np.array([0.0, 0.0, 1.0], dtype=np.float64),
    "-Z": np.array([0.0, 0.0, -1.0], dtype=np.float64),
}

AXIS_DIR_MAP: dict[str, np.ndarray] = {
    "+X": np.array([1.0, 0.0, 0.0], dtype=np.float64),
    "-X": np.array([-1.0, 0.0, 0.0], dtype=np.float64),
    **UP_AXIS_VECTORS,
}


def collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    """Return all leaf `part` nodes under `node` in depth-first order."""
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    stack = list(reversed(node.children))
    while stack:
        cur = stack.pop()
        if cur.node_type == "part":
            out.append(cur)
        else:
            stack.extend(reversed(cur.children))
    return out


def collect_leaf_ids(node: AssemblyNode) -> list[str]:
    """Return leaf `id`s under `node` in depth-first order."""
    return [leaf.id for leaf in collect_leaves(node)]


def collect_extracted_metadata_by_part_no(root: Optional[AssemblyNode]) -> dict[str, ExtractedMetadata]:
    """Collect non-authoritative STEP XCAF metadata keyed by `part_no` (and `step_name` fallback)."""
    out: dict[str, ExtractedMetadata] = {}
    if root is None:
        return out
    stack = [root]
    while stack:
        cur = stack.pop()
        if cur.extracted_metadata is not None:
            for key in (cur.part_no, cur.step_name):
                if key and key not in out:
                    out[key] = cur.extracted_metadata
        stack.extend(reversed(cur.children))
    return out


def resolve_effective_part_meta(
    part_no: str,
    part_metadata: Optional[dict[str, PartMeta]],
    extracted_by_part: Optional[dict[str, ExtractedMetadata]],
) -> dict[str, str]:
    """Resolve display/export PartMeta fields, falling back to XCAF material only when unset."""
    pm = (part_metadata or {}).get(part_no)
    em = (extracted_by_part or {}).get(part_no)
    material = (pm.material if pm and pm.material else None) or (em.material if em and em.material else "") or ""
    return {
        "material": material,
        "finish": (pm.finish if pm and pm.finish else "") or "",
        "vendor": (pm.vendor if pm and pm.vendor else "") or "",
        "make_or_buy": (pm.make_or_buy if pm and pm.make_or_buy else "") or "",
    }


def resolve_up_vector(
    up_axis: str = "+Y",
    build_axis: Optional[Sequence[float]] = None,
) -> np.ndarray:
    """Resolve canonical unit up vector from `build_axis` override or named axis."""
    if build_axis is not None and len(build_axis) >= 3:
        vec = np.asarray(build_axis[:3], dtype=np.float64)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            return vec / norm
    return UP_AXIS_VECTORS.get(up_axis, UP_AXIS_VECTORS["+Y"]).copy()


def orthonormal_basis(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Build two unit vectors orthogonal to `axis`."""
    d = np.asarray(axis, dtype=np.float64)
    norm = float(np.linalg.norm(d))
    if norm > 1e-9:
        d = d / norm
    ref = np.array([1.0, 0.0, 0.0], dtype=np.float64)
    if abs(float(np.dot(d, ref))) > 0.9:
        ref = np.array([0.0, 1.0, 0.0], dtype=np.float64)
    u = np.cross(d, ref)
    u = u / max(1e-9, float(np.linalg.norm(u)))
    v = np.cross(d, u)
    v = v / max(1e-9, float(np.linalg.norm(v)))
    return u, v


def bbox_corners(bmin: Sequence[float], bmax: Sequence[float]) -> np.ndarray:
    """Return the 8 corners of an AABB as an `(8, 3)` float64 array."""
    return np.array(
        [
            [bmin[0], bmin[1], bmin[2]],
            [bmin[0], bmin[1], bmax[2]],
            [bmin[0], bmax[1], bmin[2]],
            [bmin[0], bmax[1], bmax[2]],
            [bmax[0], bmin[1], bmin[2]],
            [bmax[0], bmin[1], bmax[2]],
            [bmax[0], bmax[1], bmin[2]],
            [bmax[0], bmax[1], bmax[2]],
        ],
        dtype=np.float64,
    )


def load_items_parallel(
    items: Sequence[T],
    loader: Callable[[T], Any],
    *,
    max_workers: Optional[int] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> list[Any]:
    """Run `loader` across `items` using bounded thread parallelism with cancellation support."""
    if not items:
        return []
    if cancel_check and cancel_check():
        raise RuntimeError("Operation cancelled by user.")
    workers = max_workers or min(4, max(1, os.cpu_count() or 2), len(items))
    if workers <= 1 or len(items) == 1:
        results = []
        for item in items:
            if cancel_check and cancel_check():
                raise RuntimeError("Operation cancelled by user.")
            results.append(loader(item))
        return results

    results: list[Any] = [None] * len(items)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [(idx, pool.submit(loader, item)) for idx, item in enumerate(items)]
        for idx, fut in futures:
            if cancel_check and cancel_check():
                for _, pending in futures:
                    pending.cancel()
                raise RuntimeError("Operation cancelled by user.")
            results[idx] = fut.result()
    return results
