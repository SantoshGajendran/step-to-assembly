"""Dynamic geometry- and contact-graph-driven Holder (Support) Graph."""

from __future__ import annotations

from collections import deque
from typing import Any, Optional

import numpy as np

from .models import AssemblyNode, SequencerSettings


def unit_bbox(node: AssemblyNode) -> tuple[np.ndarray, np.ndarray]:
    if node.bbox is not None:
        return np.array(node.bbox.min, dtype=np.float64), np.array(node.bbox.max, dtype=np.float64)
    m = np.array(node.transform, dtype=np.float64).reshape(4, 4)
    p = m[:3, 3]
    return p - 1.0, p + 1.0


def detect_up_axis(
    boxes: list[tuple[np.ndarray, np.ndarray]],
    up_axis_setting: str = "auto",
) -> tuple[int, int]:
    """Return (axis_index, sign) where axis_index in {0,1,2} and sign in {+1,-1}."""
    mapping = {
        "+X": (0, 1), "-X": (0, -1),
        "+Y": (1, 1), "-Y": (1, -1),
        "+Z": (2, 1), "-Z": (2, -1),
    }
    if up_axis_setting in mapping:
        return mapping[up_axis_setting]
    if not boxes:
        return (1, 1)

    mins = np.array([b[0] for b in boxes])
    maxs = np.array([b[1] for b in boxes])
    gmin = mins.min(axis=0)
    gmax = maxs.max(axis=0)
    spans = np.maximum(1.0, gmax - gmin)

    # Compare Y (1) vs Z (2): which axis has a larger flat base footprint near its bottom
    best_axis = 1
    best_score = -1.0
    for ax in (1, 2):
        h_axes = [a for a in (0, 1, 2) if a != ax]
        band = gmin[ax] + 0.10 * spans[ax]
        # Sum horizontal area of parts resting near the bottom of axis `ax`
        bottom_area = 0.0
        for bmin, bmax in boxes:
            if bmin[ax] <= band:
                h_area = max(1.0, (bmax[h_axes[0]] - bmin[h_axes[0]]) * (bmax[h_axes[1]] - bmin[h_axes[1]]))
                thickness = max(1.0, bmax[ax] - bmin[ax])
                if thickness < 0.35 * spans[ax]:
                    bottom_area += h_area
        # Tie-breaker favors Y slightly
        score = bottom_area * (1.02 if ax == 1 else 1.0)
        if score > best_score:
            best_score = score
            best_axis = ax
    return (best_axis, 1)


def _up_coord(vec: np.ndarray, up_idx: int, up_sign: int) -> float:
    return float(vec[up_idx] * up_sign)


def _up_range(bmin: np.ndarray, bmax: np.ndarray, up_idx: int, up_sign: int) -> tuple[float, float]:
    v1 = float(bmin[up_idx] * up_sign)
    v2 = float(bmax[up_idx] * up_sign)
    return (min(v1, v2), max(v1, v2))


def _horiz_overlap_area(
    bmin_a: np.ndarray,
    bmax_a: np.ndarray,
    bmin_b: np.ndarray,
    bmax_b: np.ndarray,
    up_idx: int,
    tol: float,
) -> float:
    h_axes = [a for a in (0, 1, 2) if a != up_idx]
    ov = 1.0
    for a in h_axes:
        lo = max(bmin_a[a] - tol, bmin_b[a] - tol)
        hi = min(bmax_a[a] + tol, bmax_b[a] + tol)
        if hi <= lo:
            return 0.0
        ov *= max(0.0, hi - lo)
    return float(ov)


def _contact_interface_area(
    bmin_a: np.ndarray,
    bmax_a: np.ndarray,
    bmin_b: np.ndarray,
    bmax_b: np.ndarray,
    tol: float,
) -> float:
    """Estimate shared contact surface area between two AABBs."""
    overlaps = []
    for a in range(3):
        lo = max(bmin_a[a] - tol, bmin_b[a] - tol)
        hi = min(bmax_a[a] + tol, bmax_b[a] + tol)
        if hi <= lo:
            return 0.0
        overlaps.append(hi - lo)
    # Smallest overlap is along the contact normal; product of the other two is interface area
    s = sorted(overlaps)
    return float(s[1] * s[2])


def select_base_units(
    units: list[AssemblyNode],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    adj: dict[int, list[int]],
    up_idx: int,
    up_sign: int,
    settings: SequencerSettings,
    base_unit_id: Optional[str] = None,
) -> set[int]:
    if not units:
        return set()
    if base_unit_id:
        for i, u in enumerate(units):
            if u.id == base_unit_id:
                return {i}

    h_axes = [a for a in (0, 1, 2) if a != up_idx]
    up_mins = np.array([_up_range(b[0], b[1], up_idx, up_sign)[0] for b in boxes])
    up_maxs = np.array([_up_range(b[0], b[1], up_idx, up_sign)[1] for b in boxes])
    g_min = float(up_mins.min())
    g_max = float(up_maxs.max())
    g_span = max(1.0, g_max - g_min)

    areas = np.array([
        max(1.0, (b[1][h_axes[0]] - b[0][h_axes[0]]) * (b[1][h_axes[1]] - b[0][h_axes[1]]))
        for b in boxes
    ])
    max_area = max(1.0, float(areas.max()))
    vols = np.array([max(1.0, float(u.volume_mm3 or 1.0)) for u in units])
    max_vol = max(1.0, float(vols.max()))

    scores: list[tuple[float, int]] = []
    for i in range(len(units)):
        bottom_prox = max(0.0, 1.0 - (up_mins[i] - g_min) / max(1.0, settings.base_band_ratio * g_span * 2.0))
        area_norm = float(areas[i] / max_area)
        vol_norm = float(vols[i] / max_vol)
        deg = len(adj.get(i, []))
        deg_norm = min(1.0, deg / 8.0)
        score = 0.45 * bottom_prox + 0.30 * area_norm + 0.15 * vol_norm + 0.10 * deg_norm
        scores.append((score, i))

    scores.sort(key=lambda x: (-x[0], up_mins[x[1]], x[1]))
    best_idx = scores[0][1]
    base_set = {best_idx}

    # Include co-planar structural base members at the very bottom band
    band_limit = up_mins[best_idx] + settings.base_band_ratio * g_span
    for sc, i in scores[1:]:
        if up_mins[i] <= band_limit and areas[i] >= 0.25 * areas[best_idx]:
            base_set.add(i)
    return base_set


def classify_geometric_role(
    unit: AssemblyNode,
    box: tuple[np.ndarray, np.ndarray],
    model_min: np.ndarray,
    model_max: np.ndarray,
    median_vol: float,
    is_base: bool,
    up_idx: int,
    settings: SequencerSettings,
) -> str:
    """Classify part role purely from geometry and relative bounding-box position."""
    if is_base:
        return "base"

    bmin, bmax = box
    spans = np.maximum(0.1, bmax - bmin)
    m_spans = np.maximum(1.0, model_max - model_min)
    h_axes = [a for a in (0, 1, 2) if a != up_idx]

    min_dim = float(spans.min())
    max_dim = float(spans.max())
    aspect_thin = min_dim / max_dim

    up_span = float(spans[up_idx])
    h_max = max(float(spans[h_axes[0]]), float(spans[h_axes[1]]))
    vol = float(unit.volume_mm3 or float(np.prod(spans)))

    # Distance to outer perimeter in horizontal plane
    margin_x = settings.perimeter_margin_ratio * float(m_spans[h_axes[0]])
    margin_z = settings.perimeter_margin_ratio * float(m_spans[h_axes[1]])
    on_perimeter = (
        (bmin[h_axes[0]] <= model_min[h_axes[0]] + margin_x)
        or (bmax[h_axes[0]] >= model_max[h_axes[0]] - margin_x)
        or (bmin[h_axes[1]] <= model_min[h_axes[1]] + margin_z)
        or (bmax[h_axes[1]] >= model_max[h_axes[1]] - margin_z)
    )

    # Small hardware: small volume relative to model median
    if median_vol > 0 and vol < settings.hardware_vol_ratio * median_vol:
        return "hardware"

    # Upright frame / post: elongated vertically along up_idx
    if up_span / max(0.1, h_max) >= settings.elongated_aspect_ratio:
        return "upright_frame"

    # Horizontal rail: elongated along ONE horizontal axis (narrow in the other two, not a wide sheet)
    h_min = min(float(spans[h_axes[0]]), float(spans[h_axes[1]]))
    mid_dim = sorted(float(v) for v in spans)[1]
    if (
        mid_dim / max(0.1, max_dim) < 0.35
        and h_max / max(0.1, up_span) >= settings.elongated_aspect_ratio
        and h_max / max(0.1, h_min) >= settings.elongated_aspect_ratio
    ):
        return "rail"

    # Thin plate: either horizontal deck, outer panel, or door
    if aspect_thin <= settings.thin_aspect_ratio:
        # Thin along up_idx and wide in both horizontal axes -> horizontal deck / shelf / roof plate
        if spans[up_idx] == min_dim:
            return "horizontal_deck"
        # Thin along a horizontal axis & on outer perimeter
        if on_perimeter:
            if unit.node_type == "subassembly":
                return "door"
            return "outer_panel"

    if not on_perimeter:
        return "internal"

    return "outer_panel" if on_perimeter and unit.node_type == "subassembly" else "general"


def _tarjan_scc(nodes: list[int], edges: dict[int, set[int]]) -> list[list[int]]:
    index_counter = [0]
    indices: dict[int, int] = {}
    lowlink: dict[int, int] = {}
    stack: list[int] = []
    on_stack: set[int] = set()
    sccs: list[list[int]] = []

    def strongconnect(v: int) -> None:
        indices[v] = index_counter[0]
        lowlink[v] = index_counter[0]
        index_counter[0] += 1
        stack.append(v)
        on_stack.add(v)

        for w in edges.get(v, ()):
            if w not in indices:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])

        if lowlink[v] == indices[v]:
            comp: list[int] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(sorted(comp))

    for v in nodes:
        if v not in indices:
            strongconnect(v)
    return sccs


def build_holder_graph(
    units: list[AssemblyNode],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    adj: dict[int, list[int]],
    up_idx: int,
    up_sign: int,
    base_indices: set[int],
    settings: SequencerSettings,
) -> dict[str, Any]:
    """
    Build holder graph for all units:
    - under_supports[i]: parts below i that i rests on
    - side_holders[i]: parts touching i laterally whose elevation range overlaps/encloses i
    - fastening_neighbours[i]: touching parts sorted by contact interface area
    - grounded[i]: reachable from base_indices through holder chains
    - cycles: SCCs of mutual holders (len >= 2)
    """
    n = len(units)
    if n == 0:
        return {"nodes": [], "cycles": [], "up_axis_idx": up_idx, "up_sign": up_sign, "base_indices": []}

    tol = settings.contact_tolerance_mm
    mins = np.array([b[0] for b in boxes])
    maxs = np.array([b[1] for b in boxes])
    model_min = mins.min(axis=0)
    model_max = maxs.max(axis=0)

    up_ranges = [_up_range(b[0], b[1], up_idx, up_sign) for b in boxes]
    g_up_min = min(r[0] for r in up_ranges)
    g_up_max = max(r[1] for r in up_ranges)
    g_up_span = max(1.0, g_up_max - g_up_min)
    base_band_max = (
        max(up_ranges[i][1] for i in base_indices)
        if base_indices
        else g_up_min + settings.base_band_ratio * g_up_span
    )

    vols = [
        float(u.volume_mm3 or np.prod(np.maximum(0.1, boxes[i][1] - boxes[i][0])))
        for i, u in enumerate(units)
    ]
    median_vol = float(np.median(vols)) if vols else 1.0

    roles = [
        classify_geometric_role(
            units[i], boxes[i], model_min, model_max, median_vol, i in base_indices, up_idx, settings
        )
        for i in range(n)
    ]

    under_supports: dict[int, list[int]] = {i: [] for i in range(n)}
    side_holders: dict[int, list[int]] = {i: [] for i in range(n)}
    fastening: dict[int, list[int]] = {i: [] for i in range(n)}
    holders: dict[int, set[int]] = {i: set() for i in range(n)}

    for i in range(n):
        i_lo, i_hi = up_ranges[i]
        i_span = max(1.0, i_hi - i_lo)
        i_center_up = 0.5 * (i_lo + i_hi)

        scored_nbrs: list[tuple[float, int]] = []
        for j in adj.get(i, []):
            if j == i:
                continue
            area = _contact_interface_area(boxes[i][0], boxes[i][1], boxes[j][0], boxes[j][1], tol)
            scored_nbrs.append((area, j))

            j_lo, j_hi = up_ranges[j]
            j_center_up = 0.5 * (j_lo + j_hi)
            h_ov = _horiz_overlap_area(boxes[i][0], boxes[i][1], boxes[j][0], boxes[j][1], up_idx, tol)

            # a) Under-support: j rests below i with horizontal overlap
            is_under = (
                h_ov > 0.0
                and j_center_up < i_center_up - 0.5
                and j_lo < i_lo + tol
                and j_hi <= i_lo + max(tol * 2.0, 0.25 * i_span)
            )
            if is_under:
                under_supports[i].append(j)
                holders[i].add(j)
                continue

            # b) Side-holder: j touches i laterally, elevation overlaps/encloses i,
            #    and j is structural (not small hardware, and outer_panel/door cannot hold upright_frame/rail)
            ov_lo = max(i_lo, j_lo)
            ov_hi = min(i_hi, j_hi)
            ov_up = max(0.0, ov_hi - ov_lo)
            encloses = j_lo <= i_lo + tol and j_hi >= i_hi - tol
            non_trivial = roles[j] != "hardware" and (vols[j] >= 0.08 * vols[i] or j in base_indices)
            can_hold = not (
                (roles[j] == "door" and roles[i] in ("upright_frame", "rail", "base"))
                or (roles[j] == "outer_panel" and roles[i] in ("upright_frame", "base"))
            )
            is_side = (
                non_trivial
                and can_hold
                and (encloses or (ov_up / i_span) >= settings.side_overlap_ratio)
                and (roles[j] in ("base", "upright_frame", "rail", "internal", "outer_panel", "general") or j_lo <= i_lo + tol)
            )
            if is_side:
                side_holders[i].append(j)
                holders[i].add(j)

        scored_nbrs.sort(key=lambda x: (-x[0], x[1]))
        fastening[i] = [j for _, j in scored_nbrs]

    # Groundedness BFS from base_indices
    dependents: dict[int, set[int]] = {i: set() for i in range(n)}
    for i in range(n):
        for h in holders[i]:
            dependents[h].add(i)

    grounded = {i: False for i in range(n)}
    q = deque(base_indices)
    for b in base_indices:
        grounded[b] = True
    while q:
        cur = q.popleft()
        for dep in dependents[cur]:
            if not grounded[dep]:
                grounded[dep] = True
                q.append(dep)

    # Holder cycles (SCC)
    sccs = _tarjan_scc(list(range(n)), holders)
    cycles = [c for c in sccs if len(c) >= 2]

    nodes_out = []
    for i in range(n):
        i_lo, i_hi = up_ranges[i]
        needs_h = (i not in base_indices) and (i_lo > base_band_max)
        h_sorted = sorted(holders[i])
        req_h = min(settings.min_holders, len(h_sorted)) if needs_h else 0
        nodes_out.append(
            {
                "index": i,
                "unit_id": units[i].id,
                "part_no": units[i].part_no,
                "step_name": units[i].step_name,
                "role": roles[i],
                "is_base": i in base_indices,
                "elevation_min": round(i_lo, 2),
                "elevation_max": round(i_hi, 2),
                "under_supports": sorted(under_supports[i]),
                "side_holders": sorted(side_holders[i]),
                "holders": h_sorted,
                "fastening_neighbours": fastening[i][:6],
                "needs_holders": needs_h,
                "required_holders": req_h,
                "grounded": grounded[i],
            }
        )

    return {
        "up_axis_idx": up_idx,
        "up_sign": up_sign,
        "base_indices": sorted(base_indices),
        "base_band_max": round(base_band_max, 2),
        "cycles": cycles,
        "nodes": nodes_out,
    }
