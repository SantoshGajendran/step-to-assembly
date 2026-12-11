"""Sequencing submodule: classifiers."""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import re
import sys
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np
import trimesh

from ..models import (
    AssemblyNode,
    AssemblyStep,
    JointSpec,
    MountingTree,
    MountingTreeNode,
    ProjectSettings,
    PrecedenceDAG,
    PrecedenceEdge,
    SequenceConstraint,
    StepPart,
    UpAxisChoice,
    atomic_write_text,
)
from ..step_parser import PARSER_VERSION
from ..u3d_writer import decimate_mesh_to
from ..sequence_scorer import score_candidate

from .core import TIER_BASE, TIER_DECK, TIER_DOOR, TIER_INNER, TIER_PANEL, TIER_UPRIGHT, _AssemblyGeomSummary, _FASTENER_TOKEN_RE, _TIER_ROLE_LABELS, _UnitGeom, _bbox_corners, _find_blocking_obstacles_for_dir, _horizontal_overlap, _orthonormal_basis, _unit_bbox, _up_vector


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

