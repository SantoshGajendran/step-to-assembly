"""Assembly physics and process checks: path construction, gravity support, fastener ordering, and tool cone."""

from __future__ import annotations

import re
from typing import Optional

import numpy as np

from ..cad.geometry_utils import AXIS_DIR_MAP as _AXIS_DIR_MAP, bbox_corners, orthonormal_basis
from ..models import AssemblyNode, ProjectSettings, SimulationPathSegment

_TWO_SEG_RE = re.compile(
    r"Shift\s+([+-][XYZ])\s+\(~?(\d+(?:\.\d+)?)mm\)\s+then\s+install\s+along\s+([+-][XYZ])",
    re.I,
)
_FASTENER_NAME_RE = re.compile(
    r"\b(bolt|screw|nut|washer|rivet|dowel|circlip|snap[_\s-]?ring|set[_\s-]?screw|fastener|pin|stud)\b",
    re.I,
)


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
        fastener_ids = list(
            dict.fromkeys([joint.fastener_unit_id] + list(getattr(joint, "fastener_unit_ids", []) or []))
        )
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
    t1, t2 = orthonormal_basis(up_vec)
    corners = bbox_corners(bmin, bmax)
    u_proj = corners @ up_vec
    u_min = float(np.min(u_proj))
    com = 0.5 * (bmin + bmax)
    c1, c2 = float(com @ t1), float(com @ t2)
    margin = max(2.0, contact_tol + 1.5)

    placed_mins = [
        float(np.min(bbox_corners(unit_data[p]["bounds"][0], unit_data[p]["bounds"][1]) @ up_vec))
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
        if np.any(bmin - margin > pb1) or np.any(pb0 - margin > bmax):
            continue
        p_corners = bbox_corners(pb0, pb1)
        p_t1 = p_corners @ t1
        p_t2 = p_corners @ t2
        p_u = p_corners @ up_vec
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

    explicit_hosts: list[str] = []
    self_cycle_note = ""
    for j in settings.joints or []:
        fastener_ids = list(
            dict.fromkeys([j.fastener_unit_id] + list(getattr(j, "fastener_unit_ids", []) or []))
        )
        if uid in fastener_ids:
            explicit_hosts.extend(
                [x for x in ([j.host_unit_id] + list(j.mate_unit_ids or [])) if x and x != uid]
            )
        elif uid == j.host_unit_id:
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
    """Check tool approach corridor along +rdir from fastener head against placed parts."""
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
