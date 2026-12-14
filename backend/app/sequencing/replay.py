"""Sequencing submodule: replay."""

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
from ..part_classifier import normalize_part_no
from ..sequence_scorer import score_candidate, update_pairwise

from .classifiers import _classify_all_units, _classify_category_phases, _detect_assembly_patterns, _identify_fastener_hosts, _select_base_anchor
from .core import _compute_unit_exposures
from .dag import _apply_constraints_safe, _build_support_dag


def compute_manual_correction_diff(
    raw_steps: list[AssemblyStep],
    final_steps: list[AssemblyStep],
) -> dict:
    """Count concrete step/part/direction edits between raw generated and final sequence."""
    raw_step_by_uid: dict[str, int] = {}
    raw_dir_by_uid: dict[str, tuple[float, ...]] = {}
    for st in raw_steps:
        for sp in st.parts:
            raw_step_by_uid[sp.unit_id] = st.step_number
            raw_dir_by_uid[sp.unit_id] = tuple(round(float(x), 3) for x in (sp.remove_dir or []))
    final_step_by_uid: dict[str, int] = {}
    final_dir_by_uid: dict[str, tuple[float, ...]] = {}
    for st in final_steps:
        for sp in st.parts:
            final_step_by_uid[sp.unit_id] = st.step_number
            final_dir_by_uid[sp.unit_id] = tuple(round(float(x), 3) for x in (sp.remove_dir or []))

    all_uids = set(raw_step_by_uid) | set(final_step_by_uid)
    parts_reordered = sum(
        1 for uid in all_uids if raw_step_by_uid.get(uid) != final_step_by_uid.get(uid)
    )
    directions_changed = sum(
        1 for uid in (set(raw_dir_by_uid) & set(final_dir_by_uid))
        if raw_dir_by_uid[uid] != final_dir_by_uid[uid]
    )
    steps_added = max(0, len(final_steps) - len(raw_steps))
    steps_removed = max(0, len(raw_steps) - len(final_steps))
    return {
        "steps_added": steps_added,
        "steps_removed": steps_removed,
        "parts_moved": parts_reordered,
        "directions_changed": directions_changed,
        "corrected_steps_count": len({
            st.step_number
            for st in final_steps
            if any(
                raw_step_by_uid.get(sp.unit_id) != st.step_number
                or raw_dir_by_uid.get(sp.unit_id) != tuple(round(float(x), 3) for x in (sp.remove_dir or []))
                for sp in st.parts
            )
        }),
    }


def _strategy_primary_key_fn(
    strategy: str,
    units: list[AssemblyNode],
    ctx,
    holders: list[set[int]],
    settings: Optional[ProjectSettings] = None,
):
    """Build per-unit primary ordering key for replay conformance checks."""
    (
        _mesh_cache, _intersector_cache, _boxes, centers, geom, adj,
        enclosed_by, encloses, _pts_list, _ulr, _pax,
    ) = ctx
    n = len(units)
    tol = float(settings.tolerance_mm) if settings is not None else 2.0
    tol_s = max(1.0, tol)
    anchor_idx = _select_base_anchor(
        geom, adj, set(range(n)), units=units,
        anchor_unit_id=(settings.anchor_unit_id if settings else None),
        anchor_instance_path=(settings.anchor_instance_path if settings else None),
        anchor_part_no=(settings.anchor_part_no if settings else None),
    )
    tiers, _ = _classify_all_units(
        geom, adj, encloses, enclosed_by, tol, anchor_idx,
        units=units, role_overrides=(settings.role_overrides if settings else None),
    )
    profile = settings.category_profile if settings else "generic"
    phases = _classify_category_phases(units, tiers, profile, role_overrides=(settings.role_overrides if settings else None))
    support_layers = [0] * n
    for idx in range(n):
        if idx != anchor_idx and holders[idx]:
            support_layers[idx] = 1 + len(holders[idx])

    exposures: list[float] = [0.0] * n
    if strategy == "exposure_peel":
        exposures = _compute_unit_exposures(units, ctx, tol)
    line_axis = settings.line_axis if settings else None
    axis_sign = -1 if line_axis and line_axis.startswith("-") else 1
    axis_index = {"X": 0, "Y": 1, "Z": 2}.get(line_axis[-1:] if line_axis else "", 2)

    def _key(idx: int) -> tuple:
        g = geom.units[idx]
        if strategy == "bottom_up":
            return (support_layers[idx], phases[idx], round(g.u_min / tol_s, 2))
        if strategy == "axial_stack":
            return (round(g.u_min / tol_s, 2), phases[idx])
        if strategy == "inside_out":
            return (-len(enclosed_by[idx]),)
        if strategy == "exposure_peel":
            return (round(exposures[idx], 3),)
        if strategy == "line_sweep":
            return (round((float(centers[idx][axis_index]) * axis_sign) / tol_s, 2),)
        if strategy == "subassembly_first":
            return (0 if (units[idx].node_type == "subassembly" or g.is_grounded) else 1,)
        return (0,)

    return _key


def replay_strategy_conformance(
    strategy: str,
    raw_steps: list[AssemblyStep],
    final_steps: list[AssemblyStep],
    precedence: PrecedenceDAG | dict,
    *,
    units: Optional[list[AssemblyNode]] = None,
    ctx=None,
    holders: Optional[list[set[int]]] = None,
    settings: Optional[ProjectSettings] = None,
    is_manual_edit: bool = False,
) -> tuple[str, list[dict]]:
    """Replay final order against hard precedence and the strategy's primary key."""
    dag_obj = (
        precedence
        if isinstance(precedence, PrecedenceDAG)
        else PrecedenceDAG.model_validate({
            "nodes": precedence.get("nodes", []),
            "edges": precedence.get("edges", []),
            "acyclic": precedence.get("acyclic", True),
        })
    )

    if not dag_obj.acyclic:
        return "conflict", [{
            "kind": "precedence_cycle",
            "unit_ids": dag_obj.nodes,
            "edges": [edge.model_dump(mode="json") for edge in dag_obj.edges],
        }]

    def unit_rows(steps: list[AssemblyStep]) -> list[tuple[int, tuple[str, ...]]]:
        rows: list[tuple[int, tuple[str, ...]]] = []
        for step in steps:
            unit_ids = tuple(
                dict.fromkeys(
                    sp.unit_id
                    for sp in step.parts
                    if sp.unit_id
                )
            )
            if unit_ids:
                rows.append((step.step_number, unit_ids))
        return rows

    raw_rows = unit_rows(raw_steps)
    final_rows = unit_rows(final_steps)
    final_order = [unit_id for _step, ids in final_rows for unit_id in ids]
    final_position = {unit_id: index for index, unit_id in enumerate(final_order)}
    for edge in dag_obj.edges:
        before_idx = final_position.get(edge.before_unit_id)
        after_idx = final_position.get(edge.after_unit_id)
        if (
            before_idx is not None
            and after_idx is not None
            and before_idx > after_idx
        ):
            return "conflict", [{
                "kind": "hard_precedence_violation",
                "before_unit_id": edge.before_unit_id,
                "after_unit_id": edge.after_unit_id,
                "reason": edge.reason,
                "confirmed": edge.confirmed,
            }]

    if raw_rows == final_rows and raw_steps:
        return "honored", []

    raw_order = [unit_id for _step, ids in raw_rows for unit_id in ids]
    diff_summary = compute_manual_correction_diff(raw_steps, final_steps)

    # Primary-key replay check over hard-feasible ready units when geometry context is provided
    primary_key_violations: list[dict] = []
    if (
        units is not None
        and ctx is not None
        and holders is not None
        and strategy in {"bottom_up", "axial_stack", "inside_out", "exposure_peel", "line_sweep", "subassembly_first"}
    ):
        idx_by_id = {u.id: i for i, u in enumerate(units)}
        key_fn = _strategy_primary_key_fn(strategy, units, ctx, holders, settings)
        hard_before: dict[int, set[int]] = {i: set() for i in range(len(units))}
        for edge in dag_obj.edges:
            if edge.confirmed:
                bi = idx_by_id.get(edge.before_unit_id)
                ai = idx_by_id.get(edge.after_unit_id)
                if bi is not None and ai is not None:
                    hard_before[ai].add(bi)
        placed_idx: set[int] = set()
        remaining_idx = set(range(len(units)))
        margin = float(settings.exposure_band_margin) if (settings and strategy == "exposure_peel") else 0.0
        for st in final_steps:
            if st.locked:
                for sp in st.parts:
                    ui = idx_by_id.get(sp.unit_id)
                    if ui is not None:
                        placed_idx.add(ui)
                        remaining_idx.discard(ui)
                continue
            for sp in st.parts:
                ui = idx_by_id.get(sp.unit_id)
                if ui is None or ui not in remaining_idx:
                    continue
                ready = [cand for cand in remaining_idx if hard_before[cand].issubset(placed_idx)]
                if ready:
                    min_key = min(key_fn(cand) for cand in ready)
                    actual_key = key_fn(ui)
                    allowed = (
                        (actual_key[0] <= min_key[0] + margin + 1e-6)
                        if strategy == "exposure_peel"
                        else (actual_key == min_key)
                    )
                    if not allowed:
                        primary_key_violations.append({
                            "step_number": st.step_number,
                            "unit_id": sp.unit_id,
                            "actual_key": list(actual_key),
                            "min_ready_key": list(min_key),
                        })
                placed_idx.add(ui)
                remaining_idx.discard(ui)

    if is_manual_edit:
        return "modified", [{
            "kind": "manual_edit",
            "diff": diff_summary,
            "primary_key_violations": primary_key_violations[:5],
        }]

    if raw_order == final_order and not primary_key_violations:
        return "honored", []

    if primary_key_violations or raw_rows != final_rows:
        return "repaired_not_honored", [{
            "kind": "raw_to_final_order",
            "moved_or_changed_unit_ids": sorted(set(raw_order) ^ set(final_order)),
            "diff": diff_summary,
            "primary_key_violations": primary_key_violations[:5],
        }]
    return "honored", []


def extract_reorder_pairs(
    raw_steps: list[AssemblyStep],
    final_steps: list[AssemblyStep],
) -> list[tuple[str, str]]:
    """
    Return `(earlier_unit_id, later_unit_id)` pairs where `earlier_unit_id`
    was placed AFTER `later_unit_id` in `raw_steps` and moved BEFORE it in `final_steps`.
    """
    raw_pos: dict[str, int] = {}
    idx_counter = 0
    for st in raw_steps:
        for sp in st.parts:
            if sp.unit_id and sp.unit_id not in raw_pos:
                raw_pos[sp.unit_id] = idx_counter
                idx_counter += 1

    final_pos: dict[str, int] = {}
    idx_counter = 0
    for st in final_steps:
        for sp in st.parts:
            if sp.unit_id and sp.unit_id not in final_pos:
                final_pos[sp.unit_id] = idx_counter
                idx_counter += 1

    common = [uid for uid in final_pos if uid in raw_pos]
    flips: list[tuple[str, str]] = []
    for i, uid_a in enumerate(common):
        for uid_b in common[i + 1 :]:
            # In final_steps uid_a < uid_b; flipped if raw_pos[uid_a] > raw_pos[uid_b]
            if raw_pos[uid_a] > raw_pos[uid_b]:
                flips.append((uid_a, uid_b))
    return flips


def learn_rules_from_correction(
    raw_steps: list[AssemblyStep],
    final_steps: list[AssemblyStep],
    units: list[AssemblyNode],
    ctx,
    settings: Optional[ProjectSettings] = None,
    min_matches: int = 3,
    cache_dir: Optional[Path] = None,
) -> list[SequenceConstraint]:
    """
    One-shot pattern generalization from manual step corrections.
    Inspects flipped pairs `(a_id, b_id)` (`a` moved before `b`), matches them to
    detected assembly patterns or contacted normalized-part-no + volume-ratio signatures,
    and if `>= min_matches` analogous pairs exist in the model, synthesizes cycle-free
    `SequenceConstraint(kind="before")` rules.
    """
    if not units or not raw_steps or not final_steps or ctx is None or len(ctx) < 11:
        return []
    flips = extract_reorder_pairs(raw_steps, final_steps)
    if not flips:
        return []

    (
        _mesh_cache,
        _intersector_cache,
        _boxes,
        _centers,
        geom,
        adj,
        enclosed_by,
        encloses,
        _pts_list,
        _ulr,
        _pax,
    ) = ctx
    id_to_idx = {u.id: i for i, u in enumerate(units)}
    tol = float(settings.tolerance_mm) if settings is not None else 2.0
    anchor_idx = _select_base_anchor(
        geom, adj, set(range(len(units))), units=units,
        anchor_unit_id=(settings.anchor_unit_id if settings else None),
        anchor_instance_path=(settings.anchor_instance_path if settings else None),
        anchor_part_no=(settings.anchor_part_no if settings else None),
    )
    tiers, _ = _classify_all_units(
        geom, adj, encloses, enclosed_by, tol, anchor_idx,
        units=units, role_overrides=(settings.role_overrides if settings else None),
    )
    holders, holds = _build_support_dag(geom, adj, tiers, anchor_idx, tol)
    existing_constraints = (
        list(settings.sequence_constraints) + list(getattr(settings, "learned_rules", []) or [])
        if settings is not None
        else []
    )
    _apply_constraints_safe(units, holders, holds, existing_constraints)

    patterns = _detect_assembly_patterns(
        units, ctx, joints=(settings.joints if settings else None), tiers=tiers, anchor_idx=anchor_idx
    )
    fasteners, _ = _identify_fastener_hosts(units, geom, adj)

    # Index detected pattern pair roles for generalization
    bs_bearing_before_shaft = {
        (bs["bearing_id"], bs["shaft_id"])
        for bs in patterns.get("bearing_shaft", [])
        if bs.get("bearing_id") and bs.get("shaft_id")
    }
    bs_shaft_before_bearing = {(s, b) for b, s in bs_bearing_before_shaft}
    dh_hinge_before_door = {
        (hid, dh["door_id"])
        for dh in patterns.get("door_hinge", [])
        for hid in (dh.get("hinge_ids") or [])
        if dh.get("door_id")
    }
    dh_door_before_hinge = {(d, h) for h, d in dh_hinge_before_door}

    existing_before = {
        (c.a_part_or_unit, c.b_part_or_unit)
        for c in existing_constraints
        if c.kind == "before" and c.a_part_or_unit and c.b_part_or_unit
    }

    candidate_pairs: list[tuple[str, str]] = []
    seen_candidates: set[tuple[str, str]] = set()
    adj_sets = {i: set(nbs) for i, nbs in adj.items()}

    for a_id, b_id in flips:
        pair = (a_id, b_id)
        matched_family: list[tuple[str, str]] = []
        if pair in bs_bearing_before_shaft:
            if len(bs_bearing_before_shaft) >= min_matches:
                matched_family = sorted(bs_bearing_before_shaft)
        elif pair in bs_shaft_before_bearing:
            if len(bs_shaft_before_bearing) >= min_matches:
                matched_family = sorted(bs_shaft_before_bearing)
        elif pair in dh_hinge_before_door:
            if len(dh_hinge_before_door) >= min_matches:
                matched_family = sorted(dh_hinge_before_door)
        elif pair in dh_door_before_hinge:
            if len(dh_door_before_hinge) >= min_matches:
                matched_family = sorted(dh_door_before_hinge)
        else:
            ai = id_to_idx.get(a_id)
            bi = id_to_idx.get(b_id)
            if ai is not None and bi is not None and bi in adj_sets.get(ai, set()):
                p_a = normalize_part_no(units[ai].part_no)
                p_b = normalize_part_no(units[bi].part_no)
                v_a = max(1e-6, geom.units[ai].volume)
                v_b = max(1e-6, geom.units[bi].volume)
                ratio = v_a / v_b
                f_sig = (ai in fasteners, bi in fasteners)
                similar: set[tuple[str, str]] = set()
                for xi in range(len(units)):
                    px = normalize_part_no(units[xi].part_no)
                    if p_a and px != p_a:
                        continue
                    for yi in adj.get(xi, []):
                        if yi == xi:
                            continue
                        py = normalize_part_no(units[yi].part_no)
                        if p_b and py != p_b:
                            continue
                        if (xi in fasteners, yi in fasteners) != f_sig:
                            continue
                        r_xy = max(1e-6, geom.units[xi].volume) / max(1e-6, geom.units[yi].volume)
                        if 0.5 * ratio <= r_xy <= 2.0 * ratio:
                            similar.add((units[xi].id, units[yi].id))
                if len(similar) >= min_matches:
                    matched_family = sorted(similar)

        for ca, cb in matched_family:
            if (ca, cb) not in existing_before and (ca, cb) not in seen_candidates:
                seen_candidates.add((ca, cb))
                candidate_pairs.append((ca, cb))

    accepted: list[SequenceConstraint] = []
    for ca, cb in candidate_pairs:
        rule = SequenceConstraint(kind="before", a_part_or_unit=ca, b_part_or_unit=cb)
        _, warns = _apply_constraints_safe(units, holders, holds, [rule])
        if not warns:
            accepted.append(rule)

    if accepted and cache_dir is not None:
        try:
            profile = settings.category_profile if settings is not None else "generic"
            update_pairwise(
                cache_dir,
                rejected_features={"role_tier_delta": 1.0},
                chosen_features={"role_tier_delta": 0.0, "same_pattern_group": 1.0},
                profile=profile,
            )
        except Exception:
            pass
    return accepted

