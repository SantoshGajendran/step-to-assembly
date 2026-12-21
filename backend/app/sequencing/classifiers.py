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

from ..cad.brep_features import get_cached_brep_features, infer_pair_mate_evidence
from ..part_classifier import classify_part_with_evidence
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


def _matches_override_prefix(value: str, prefix: str) -> bool:
    """Match exact key or prefix followed by a structural delimiter (so 'P1' never matches 'P10')."""
    if not value or not prefix:
        return False
    if value == prefix:
        return True
    if not value.startswith(prefix):
        return False
    next_ch = value[len(prefix)]
    return next_ch in ("-", "_", "/", ".", ":", " ") or prefix[-1] in ("-", "_", "/", ".", ":", " ")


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
                    if (
                        _matches_override_prefix(u.id, key)
                        or _matches_override_prefix(u.part_no, key)
                        or _matches_override_prefix(u.step_name, key)
                    )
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
        if not name_hit:
            cls_res = classify_part_with_evidence(
                u.part_no,
                u.step_name,
                extracted_metadata=getattr(u, "extracted_metadata", None),
            )
            name_hit = cls_res.get("assembly_role") == "fastener"
        nbs = adj.get(i, [])
        larger_hosts = {
            nb for nb in nbs
            if geom.units[nb].volume > 4.0 * max(1e-6, gi.volume)
        }
        if (name_hit and gi.volume <= ref_vol * 0.5) or (larger_hosts and gi.volume < ref_vol * 0.04):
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
        evidence = ["fastener_host_proximity"]
        confidence = 0.50 if kind == "heuristic" else 0.65
        f_feat = get_cached_brep_features(fu.mesh_id)
        h_feat = get_cached_brep_features(hu.mesh_id)
        if f_feat is not None and h_feat is not None:
            mate = infer_pair_mate_evidence(f_feat, fu.transform, h_feat, hu.transform)
            if mate["evidence"]:
                evidence.extend(mate["evidence"])
                confidence = round(min(0.95, max(confidence, 0.45 + float(mate["score"]))), 3)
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
                confidence=confidence,
                evidence=evidence,
            )
        )

    # Spatially filtered non-fastener mechanical mates (e.g., shaft-bearing / pin-bore coaxial int-ext)
    seen_pairs: set[tuple[int, int]] = set()
    for i in range(len(units)):
        if i in fasteners:
            continue
        fi = get_cached_brep_features(units[i].mesh_id)
        if fi is None:
            continue
        for j in adj.get(i, []):
            if j in fasteners or i == j:
                continue
            pair = (min(i, j), max(i, j))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            fj = get_cached_brep_features(units[j].mesh_id)
            if fj is None:
                continue
            mate = infer_pair_mate_evidence(fi, units[i].transform, fj, units[j].transform)
            if not mate["coaxial_internal_external"]:
                continue
            # Smaller volume part as secondary mate against larger host
            sec_idx, host_idx = (i, j) if geom.units[i].volume <= geom.units[j].volume else (j, i)
            su, hu = units[sec_idx], units[host_idx]
            jid = f"jnt:{su.id}:{hu.id}"
            if jid in existing_by_id:
                if existing_by_id[jid] not in joints:
                    joints.append(existing_by_id[jid])
                continue
            gkey = f"{su.part_no}::{hu.part_no}"
            joints.append(
                JointSpec(
                    joint_id=jid,
                    kind="press",
                    fastener_unit_id=su.id,
                    part_no=su.part_no,
                    host_unit_id=hu.id,
                    host_part_no=hu.part_no,
                    count=1,
                    tool_access_dir=mate["axis"],
                    confirmed=(gkey in confirmed_groups),
                    group_key=gkey,
                    confidence=float(mate["score"]),
                    evidence=list(mate["evidence"]),
                )
            )
    return joints


def _collect_unit_mate_axes(
    units: list[AssemblyNode],
    adj: dict[int, list[int]],
    cache_dir: Optional[Path] = None,
    fit_tol_mm: float = 0.5,
    max_axes_per_unit: int = 4,
) -> dict[int, list[np.ndarray]]:
    """Collect deduplicated B-Rep mate candidate axes per unit across adjacent pairs only."""
    feats: list[Optional[object]] = [
        get_cached_brep_features(u.mesh_id, cache_dir=cache_dir) for u in units
    ]
    out: dict[int, list[np.ndarray]] = {}
    if not any(f is not None for f in feats):
        return out

    def _add_axis(uidx: int, ax_list: list[float]) -> None:
        arr = np.asarray(ax_list, dtype=np.float64)
        nrm = float(np.linalg.norm(arr))
        if nrm < 1e-9:
            return
        u = arr / nrm
        bucket = out.setdefault(uidx, [])
        if len(bucket) >= max_axes_per_unit:
            return
        for ex in bucket:
            if abs(float(np.dot(u, ex))) > 0.995:
                return
        bucket.append(u)

    seen_pairs: set[tuple[int, int]] = set()
    for i in range(len(units)):
        fi = feats[i]
        if fi is None:
            continue
        for j in adj.get(i, []):
            if j == i:
                continue
            pair = (i, j) if i < j else (j, i)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            fj = feats[j]
            if fj is None:
                continue
            mate = infer_pair_mate_evidence(fi, units[i].transform, fj, units[j].transform, fit_tol_mm=fit_tol_mm)
            for ax in mate.get("candidate_axes") or []:
                _add_axis(i, ax)
                _add_axis(j, ax)
    return out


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
    patterns: Optional[dict[str, list[dict]]] = None,
) -> list[int]:
    """Soft phase classification (0..5) tuned by selected assembly category profile; `role_overrides` win."""
    phases = list(tiers)
    if profile and profile != "generic":
        weld_units = {
            uidx
            for w in (patterns or {}).get("weldment", [])
            for uidx in w.get("unit_indices", [])
        }
        drivetrain_units = {
            idx
            for bs in (patterns or {}).get("bearing_shaft", [])
            for idx in (bs.get("bearing_idx"), bs.get("shaft_idx"))
            if idx is not None
        }
        door_hinge_doors = {
            dh.get("door_idx")
            for dh in (patterns or {}).get("door_hinge", [])
            if dh.get("door_idx") is not None
        }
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
                elif i in door_hinge_doors or any(k in name for k in ("door", "cover", "lid", "panel", "bezel")):
                    phases[i] = 5
            elif profile == "mechanical_frame":
                if tiers[i] == TIER_BASE or i in weld_units or any(k in name for k in ("base", "weldment", "frame_bottom")):
                    phases[i] = 0 if tiers[i] == TIER_BASE else 1
                elif tiers[i] == TIER_UPRIGHT or any(k in name for k in ("upright", "post", "column", "beam")):
                    phases[i] = 1
                elif tiers[i] == TIER_DECK or any(k in name for k in ("shelf", "deck", "plate", "bracket")):
                    phases[i] = 2
                elif i in drivetrain_units or any(k in name for k in ("shaft", "bearing", "gear", "motor", "pulley", "spindle")):
                    phases[i] = 3
                elif i in door_hinge_doors or tiers[i] in (TIER_PANEL, TIER_DOOR) or any(k in name for k in ("guard", "cover", "door")):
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
                elif i in door_hinge_doors or tiers[i] == TIER_DOOR:
                    phases[i] = 5
    if role_overrides:
        role_to_phase = {"base": 0, "upright": 1, "deck": 2, "inner": 3, "panel": 4, "door": 5}
        for i, u in enumerate(units):
            ov = role_overrides.get(u.id) or role_overrides.get(u.part_no)
            if ov is None:
                cands = [
                    (k, v)
                    for k, v in role_overrides.items()
                    if (
                        _matches_override_prefix(u.id, k)
                        or _matches_override_prefix(u.part_no, k)
                        or _matches_override_prefix(u.step_name, k)
                    )
                ]
                if cands:
                    ov = sorted(cands, key=lambda p: len(p[0]), reverse=True)[0][1]
            if ov in role_to_phase:
                phases[i] = role_to_phase[ov]
    return phases


def _symmetry_or_long_axis(
    unit: AssemblyNode,
    g: _UnitGeom,
    pts: np.ndarray,
    pax: Optional[np.ndarray],
) -> tuple[Optional[np.ndarray], bool]:
    """Return `(unit_axis, is_elongated)` for shaft-like or ring/disc-like parts."""
    if pax is not None and float(np.linalg.norm(pax)) > 1e-6:
        return pax / float(np.linalg.norm(pax)), True
    d0, d1, d2 = g.dims_sorted
    if d2 >= 2.2 * max(1e-3, d1):
        bmin, bmax = _unit_bbox(unit)
        span = np.maximum(1e-3, bmax - bmin)
        ax = np.zeros(3, dtype=np.float64)
        ax[int(np.argmax(span))] = 1.0
        return ax, True
    if d0 < 0.75 * max(1e-3, d1) and d2 <= 1.35 * max(1e-3, d1):
        if pts is not None and len(pts) >= 6:
            centered = pts - pts.mean(axis=0)
            cov = centered.T @ centered
            eigvals, eigvecs = np.linalg.eigh(cov)
            order = np.argsort(eigvals)
            ax = eigvecs[:, order[0]]
            norm = float(np.linalg.norm(ax))
            if norm > 1e-6:
                return ax / norm, False
        bmin, bmax = _unit_bbox(unit)
        span = np.maximum(1e-3, bmax - bmin)
        ax = np.zeros(3, dtype=np.float64)
        ax[int(np.argmin(span))] = 1.0
        return ax, False
    return None, False


def _compute_star_torque_order(positions: np.ndarray, axis: np.ndarray) -> list[int]:
    """Order circular pattern indices in an alternating cross/star tightening sequence."""
    n = len(positions)
    if n <= 2:
        return list(range(n))
    ax_norm = float(np.linalg.norm(axis))
    ax = (axis / ax_norm) if ax_norm > 1e-8 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    u1, u2, _ = _orthonormal_basis(ax)
    centroid = positions.mean(axis=0)
    rel = positions - centroid
    angles = np.arctan2(rel @ u2, rel @ u1)
    ring = [int(i) for i in np.argsort(angles)]
    ordered: list[int] = []
    used: set[int] = set()
    half = n // 2
    for offset in range(half + (n % 2)):
        first = ring[offset]
        if first not in used:
            ordered.append(first)
            used.add(first)
        opp_idx = (offset + half) % n
        opp = ring[opp_idx]
        if opp not in used:
            ordered.append(opp)
            used.add(opp)
    for idx in ring:
        if idx not in used:
            ordered.append(idx)
    return ordered


def _detect_assembly_patterns(
    units: list[AssemblyNode],
    ctx,
    joints: Optional[list[JointSpec]] = None,
    tiers: Optional[list[int]] = None,
    anchor_idx: int = 0,
) -> dict[str, list[dict]]:
    """
    Detect real-world assembly patterns purely from geometry, contact graph, and joints:
      - `bolt_circle`: 3+ fasteners arranged circularly on a shared host -> star torque sequence
      - `bearing_shaft`: coaxial ring/bearing + shaft (+ optional housing) -> collision-verified sequence
      - `door_hinge`: panel/door + 2+ small hardware joints along one shared edge
      - `weldment`: contiguous structural sub-clusters with zero fastener joints
    """
    empty: dict[str, list[dict]] = {
        "bearing_shaft": [],
        "bolt_circle": [],
        "door_hinge": [],
        "weldment": [],
    }
    n = len(units)
    if n < 2 or ctx is None or len(ctx) < 11:
        return empty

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
    if tiers is None:
        tiers, _ = _classify_all_units(geom, adj, encloses, enclosed_by, geom.skin_tol, anchor_idx, units=units)

    fasteners, hosts_of = _identify_fastener_hosts(units, geom, adj)
    id_to_idx = {u.id: i for i, u in enumerate(units)}
    joint_by_fastener: dict[int, JointSpec] = {}
    jointed_units: set[int] = set()
    for j in joints or []:
        f_idx = id_to_idx.get(j.fastener_unit_id)
        h_idx = id_to_idx.get(j.host_unit_id)
        if f_idx is not None:
            joint_by_fastener.setdefault(f_idx, j)
            jointed_units.add(f_idx)
        if h_idx is not None:
            jointed_units.add(h_idx)
        for mid in j.mate_unit_ids or []:
            m_idx = id_to_idx.get(mid)
            if m_idx is not None:
                jointed_units.add(m_idx)

    patterns: dict[str, list[dict]] = {
        "bearing_shaft": [],
        "bolt_circle": [],
        "door_hinge": [],
        "weldment": [],
    }

    # 1. Bolt circles (3+ coplanar circular fasteners sharing a host)
    bolt_buckets: dict[tuple, list[int]] = {}
    for f_idx in sorted(fasteners):
        j = joint_by_fastener.get(f_idx)
        if j is not None and j.kind not in ("bolt", "heuristic", "press"):
            continue
        h_idx = id_to_idx.get(j.host_unit_id) if j is not None else None
        if h_idx is None:
            cand_hosts = [h for h in hosts_of.get(f_idx, set()) if h not in fasteners]
            if not cand_hosts:
                continue
            h_idx = max(cand_hosts, key=lambda h: (geom.units[h].volume, -h))
        vol_q = round(float(geom.units[f_idx].volume), 1)
        pno = (units[f_idx].part_no or "").strip().lower()
        bolt_buckets.setdefault((h_idx, pno, vol_q), []).append(f_idx)

    bolt_circle_bolts: set[int] = set()
    for (h_idx, _pno, _vol_q), b_indices in sorted(bolt_buckets.items()):
        if len(b_indices) < 3:
            continue
        pts = np.asarray([centers[i] for i in b_indices], dtype=np.float64)
        tdirs = []
        j_ids: list[str] = []
        for bi in b_indices:
            jb = joint_by_fastener.get(bi)
            if jb is not None:
                j_ids.append(jb.joint_id)
                if jb.tool_access_dir:
                    tdirs.append(np.asarray(jb.tool_access_dir, dtype=np.float64))
        if tdirs:
            ax = np.mean(tdirs, axis=0)
        else:
            ax = pts.mean(axis=0) - centers[h_idx]
        ax_n = float(np.linalg.norm(ax))
        ax = (ax / ax_n) if ax_n > 1e-6 else geom.up_vec.copy()

        # Project onto plane normal to tool axis and test circularity
        u1, u2, n_ax = _orthonormal_basis(ax)
        rel = pts - pts.mean(axis=0)
        xy = np.column_stack([rel @ u1, rel @ u2])
        radii = np.linalg.norm(xy, axis=1)
        mean_r = float(np.mean(radii))
        axial_spread = float(np.std(rel @ n_ax))
        if mean_r > max(1.0, geom.skin_tol) and (float(np.std(radii)) / mean_r) <= 0.22 and axial_spread <= max(2.5 * geom.skin_tol, 0.20 * mean_r):
            order_local = _compute_star_torque_order(pts, n_ax)
            ordered_indices = [b_indices[k] for k in order_local]
            bolt_circle_bolts.update(b_indices)
            patterns["bolt_circle"].append({
                "host_idx": h_idx,
                "host_id": units[h_idx].id,
                "bolt_indices": b_indices,
                "bolt_ids": [units[i].id for i in b_indices],
                "torque_order_indices": ordered_indices,
                "torque_order_ids": [units[i].id for i in ordered_indices],
                "pattern": "star",
                "torque_steps": 2,
                "axis": [round(float(v), 4) for v in n_ax],
                "joint_ids": j_ids,
            })

    # 2. Bearing + Shaft coaxial pairs (collision-verified order)
    axes_info = [
        _symmetry_or_long_axis(units[i], geom.units[i], pts_list[i], principal_axes[i])
        for i in range(n)
    ]
    seen_bs_pairs: set[tuple[int, int]] = set()
    for s_idx in range(n):
        if s_idx in fasteners or tiers[s_idx] == TIER_BASE:
            continue
        s_ax, s_elong = axes_info[s_idx]
        if not s_elong or s_ax is None:
            continue
        gs = geom.units[s_idx]
        # Shafts are elongated with roughly compact/round cross-section (never thin flat plates)
        if gs.dims_sorted[1] > 1.8 * max(1e-3, gs.dims_sorted[0]):
            continue
        for b_idx in adj.get(s_idx, []):
            if b_idx == s_idx or b_idx in fasteners:
                continue
            gb = geom.units[b_idx]
            b_ax, b_elong = axes_info[b_idx]
            if b_ax is None or abs(float(np.dot(b_ax, s_ax))) < 0.88:
                continue
            # Compare axial span vs shaft axial span (bearings/collars are shorter along the shaft axis)
            b_corners = _bbox_corners(*boxes[b_idx])
            s_corners = _bbox_corners(*boxes[s_idx])
            b_ax_span = float((b_corners @ s_ax).max() - (b_corners @ s_ax).min())
            s_ax_span = float((s_corners @ s_ax).max() - (s_corners @ s_ax).min())
            if b_ax_span >= 0.75 * max(1e-3, s_ax_span):
                continue
            diff_c = centers[b_idx] - centers[s_idx]
            along_s = float(np.dot(diff_c, s_ax))
            perp_dist = float(np.linalg.norm(diff_c - along_s * s_ax))
            b_rad_est = 0.5 * max(gb.dims_sorted[1], 1e-3)
            name_b = f"{units[b_idx].part_no} {units[b_idx].step_name}".lower()
            ring_hint = any(tok in name_b for tok in ("bearing", "bushing", "collar", "seal", "sleeve", "gear", "pulley", "spacer"))
            is_ring_geom = (not b_elong) and gb.dims_sorted[2] <= 1.35 * max(1e-3, gb.dims_sorted[1])
            if not (ring_hint or is_ring_geom):
                continue
            if perp_dist > max(2.5 * geom.skin_tol, 0.35 * b_rad_est):
                continue
            pair_key = (b_idx, s_idx)
            if pair_key in seen_bs_pairs:
                continue
            seen_bs_pairs.add(pair_key)

            # Find optional housing enclosing/contacting bearing
            housing_cands = [
                nb for nb in (set(adj.get(b_idx, [])) | set(adj.get(s_idx, [])))
                if nb not in {b_idx, s_idx} and nb not in fasteners and geom.units[nb].volume > gb.volume * 1.4
            ]
            h_idx = max(housing_cands, key=lambda h: (1 if h == anchor_idx else 0, geom.units[h].volume)) if housing_cands else None

            # Test collision along ±shaft axis to verify whether bearing-first or shaft-first is less blocked
            obs_base = {h_idx} if (h_idx is not None and h_idx == anchor_idx) else set()
            b_blk_after_s = min(
                len(_find_blocking_obstacles_for_dir(
                    b_idx, d, obs_base | {s_idx}, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, geom.skin_tol, mesh_cache, intersector_cache, stop_after=2,
                ))
                for d in (s_ax, -s_ax)
            )
            s_blk_after_b = min(
                len(_find_blocking_obstacles_for_dir(
                    s_idx, d, obs_base | {b_idx}, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, geom.skin_tol, mesh_cache, intersector_cache, stop_after=2,
                ))
                for d in (s_ax, -s_ax)
            )
            if b_blk_after_s < s_blk_after_b:
                seq = "shaft_first"
            elif s_blk_after_b < b_blk_after_s:
                seq = "bearing_first"
            else:
                seq = "bearing_before_housing" if (h_idx is not None and h_idx != anchor_idx) else "coaxial_pair"

            patterns["bearing_shaft"].append({
                "bearing_idx": b_idx,
                "bearing_id": units[b_idx].id,
                "shaft_idx": s_idx,
                "shaft_id": units[s_idx].id,
                "housing_idx": h_idx,
                "housing_id": (units[h_idx].id if h_idx is not None else None),
                "sequence": seq,
                "axis": [round(float(v), 4) for v in s_ax],
            })

    # 3. Door + Hinge clusters (door/panel + 2+ small edge-aligned hardware parts bridging to a frame)
    for d_idx in range(n):
        if d_idx in fasteners:
            continue
        gd = geom.units[d_idx]
        is_door_plate = tiers[d_idx] in (TIER_DOOR, TIER_PANEL) or gd.dims_sorted[0] < 0.12 * max(1e-3, gd.dims_sorted[1])
        if not is_door_plate:
            continue
        hinge_by_frame: dict[int, list[int]] = {}
        for h_idx in adj.get(d_idx, []):
            if h_idx == d_idx or h_idx in bolt_circle_bolts:
                continue
            gh = geom.units[h_idx]
            if gh.volume >= 0.08 * max(1e-6, gd.volume):
                continue
            frame_cands = [
                nb for nb in adj.get(h_idx, [])
                if nb not in {d_idx, h_idx}
                and (nb not in fasteners or tiers[nb] in (TIER_BASE, TIER_UPRIGHT))
                and geom.units[nb].volume > gh.volume * 2.0
            ]
            for f_idx in frame_cands:
                hinge_by_frame.setdefault(f_idx, []).append(h_idx)

        for f_idx, h_list in sorted(hinge_by_frame.items()):
            uniq_h = sorted(set(h_list))
            if len(uniq_h) < 2:
                continue
            h_centers = np.asarray([centers[h] for h in uniq_h], dtype=np.float64)
            spread = h_centers.max(axis=0) - h_centers.min(axis=0)
            s_sorted = np.sort(spread)
            # Hinges lie along one edge (one dominant span axis, tight along the other two)
            name_hits = any("hinge" in f"{units[h].part_no} {units[h].step_name}".lower() for h in uniq_h)
            if name_hits or (s_sorted[2] > max(5.0, 2.0 * geom.skin_tol) and s_sorted[1] <= 0.25 * s_sorted[2] + 2.0 * geom.skin_tol):
                patterns["door_hinge"].append({
                    "door_idx": d_idx,
                    "door_id": units[d_idx].id,
                    "frame_idx": f_idx,
                    "frame_id": units[f_idx].id,
                    "hinge_indices": uniq_h,
                    "hinge_ids": [units[h].id for h in uniq_h],
                    "sequence": "hinge_before_door",
                })
                break

    # 4. Weldments (contiguous structural components with zero fastener joints)
    structural_pool = {
        i for i in range(n)
        if i not in fasteners and i not in jointed_units and tiers[i] in (TIER_BASE, TIER_UPRIGHT, TIER_DECK)
    }
    visited_w: set[int] = set()
    for start_w in sorted(structural_pool):
        if start_w in visited_w:
            continue
        comp: list[int] = []
        queue = deque([start_w])
        visited_w.add(start_w)
        while queue:
            cur = queue.popleft()
            comp.append(cur)
            for nb in adj.get(cur, []):
                if nb in structural_pool and nb not in visited_w:
                    visited_w.add(nb)
                    queue.append(nb)
        if 2 <= len(comp) <= 12:
            has_weld_cue = any(
                any(k in f"{units[i].part_no} {units[i].step_name}".lower() for k in ("weld", "weldment", "frame", "chassis"))
                for i in comp
            )
            # Require explicit weld/frame cue or >=3 multi-part structural frame members
            if has_weld_cue or (len(comp) >= 3 and sum(1 for i in comp if tiers[i] in (TIER_BASE, TIER_UPRIGHT)) >= 2):
                patterns["weldment"].append({
                    "unit_indices": sorted(comp),
                    "part_ids": [units[i].id for i in sorted(comp)],
                    "station": "Welding cell",
                    "confidence": "heuristic",
                })

    return patterns


def _patterns_to_constraints(
    units: list[AssemblyNode],
    patterns: dict[str, list[dict]],
    tiers: list[int],
    anchor_idx: int,
) -> list[SequenceConstraint]:
    """Convert unambiguous collision-verified assembly patterns into SequenceConstraints."""
    constraints: list[SequenceConstraint] = []
    for bc in patterns.get("bolt_circle", []):
        b_ids = bc.get("bolt_ids") or []
        if len(b_ids) >= 3:
            constraints.append(SequenceConstraint(kind="group", unit_or_part_nos=b_ids))
        h_id = bc.get("host_id")
        if h_id:
            for bid in b_ids:
                constraints.append(SequenceConstraint(kind="before", a_part_or_unit=h_id, b_part_or_unit=bid))

    for bs in patterns.get("bearing_shaft", []):
        seq = bs.get("sequence")
        b_id = bs.get("bearing_id")
        s_id = bs.get("shaft_id")
        h_id = bs.get("housing_id")
        h_idx = bs.get("housing_idx")
        if seq == "bearing_first" and b_id and s_id:
            constraints.append(SequenceConstraint(kind="before", a_part_or_unit=b_id, b_part_or_unit=s_id))
        elif seq == "shaft_first" and b_id and s_id:
            constraints.append(SequenceConstraint(kind="before", a_part_or_unit=s_id, b_part_or_unit=b_id))
        elif seq == "bearing_before_housing" and b_id and h_id and h_idx is not None and h_idx != anchor_idx and tiers[h_idx] != TIER_BASE:
            constraints.append(SequenceConstraint(kind="before", a_part_or_unit=b_id, b_part_or_unit=h_id))

    for dh in patterns.get("door_hinge", []):
        d_id = dh.get("door_id")
        f_id = dh.get("frame_id")
        for hid in dh.get("hinge_ids") or []:
            if f_id:
                constraints.append(SequenceConstraint(kind="before", a_part_or_unit=f_id, b_part_or_unit=hid))
            if d_id:
                constraints.append(SequenceConstraint(kind="before", a_part_or_unit=hid, b_part_or_unit=d_id))
    return constraints


def _infer_category_profile(
    units: list[AssemblyNode],
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
    tiers: list[int],
    patterns: Optional[dict[str, list[dict]]] = None,
) -> Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"]:
    """Auto-classify assembly profile from geometry ratios and detected patterns when settings use 'generic'."""
    n = len(units)
    if n < 3:
        return "generic"
    pat = patterns or {}
    panel_door_cnt = sum(1 for t in tiers if t in (TIER_PANEL, TIER_DOOR))
    thin_plate_cnt = sum(
        1 for g in geom.units
        if g.dims_sorted[0] <= 0.10 * max(1e-3, g.dims_sorted[1])
    )
    enclosure_ratio = (panel_door_cnt + len([1 for g in geom.units if g.is_interior_recessed])) / float(n)
    elec_tokens = sum(
        1 for u in units
        if any(k in f"{u.part_no} {u.step_name}".lower() for k in ("din", "psu", "plc", "breaker", "relay", "terminal", "backplate", "busbar"))
    )
    if elec_tokens >= max(2, n // 6):
        return "electrical_panel"
    has_explicit_weldment = any(
        any(k in f"{units[i].part_no} {units[i].step_name}".lower() for k in ("weld", "weldment"))
        for w in pat.get("weldment", [])
        for i in w.get("unit_indices", [])
    )
    if len(pat.get("bearing_shaft", [])) >= 1 or (has_explicit_weldment and panel_door_cnt <= max(1, n // 6)):
        return "mechanical_frame"
    if panel_door_cnt >= 2 and (thin_plate_cnt / float(n)) >= 0.25 and enclosure_ratio >= 0.35:
        return "enclosure"
    return "generic"


