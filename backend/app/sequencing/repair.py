"""Sequencing submodule: repair."""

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

from .classifiers import _classify_all_units, _detect_joints_from_geometry, _identify_fastener_hosts, _select_base_anchor
from .core import MAX_ADDED_AMBER_FINDINGS, MAX_REPAIR_ITERS, TIER_DECK, TIER_INNER, _AssemblyGeomSummary, _TIER_TITLES, _collect_leaves, _compute_anchored_units, _compute_effort_metrics, _find_blocking_obstacles_for_dir, _find_collision_free_dir, _find_two_segment_escape, _get_cached_solver_context, _manual_insertion_fingerprint, _repair_quality_is_acceptable, _resolve_units_for_steps, _sequence_coverage, _sequence_signature, _up_vector
from .dag import _apply_constraints_safe, _apply_sequence_constraints, _build_blocking_graph, _build_support_dag, build_precedence_dag, topological_linearize_dag
from .step_builder import _compute_step_explode_distances


def _is_part_supported_in_pool(
    u_idx: int,
    placed_prior: set[int],
    prior_in_step: set[int],
    anchored_avail: set[int],
    holders: list[set[int]],
    geom: _AssemblyGeomSummary,
    adj: dict[int, list[int]],
) -> tuple[bool, set[int], bool]:
    """
    Shared physical support predicate used identically by solver, Rung 2, and `validate_manual_sequence`.
    Returns `(is_supported, missing_holders, is_floating)`.
    """
    avail = placed_prior | prior_in_step
    missing_holders = holders[u_idx] - avail
    is_floating = bool(placed_prior and not geom.units[u_idx].is_grounded and u_idx not in anchored_avail)
    is_supported = (len(missing_holders) == 0) and (not is_floating)
    if is_supported and placed_prior and not geom.units[u_idx].is_grounded and not holders[u_idx]:
        placed_anchored = anchored_avail & avail
        if placed_anchored and not (set(adj.get(u_idx, [])) & placed_anchored):
            is_supported = False
            is_floating = True
    return is_supported, missing_holders, is_floating


def _check_part_feasibility(
    u_idx: int,
    rdir: np.ndarray,
    placed_prior: set[int],
    prior_in_step: set[int],
    anchored_avail: set[int],
    holders: list[set[int]],
    geom: _AssemblyGeomSummary,
    pts_list: list[np.ndarray],
    unit_leaf_records: list[list[tuple[np.ndarray, np.ndarray, np.ndarray, Optional[str]]]],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    tolerance_mm: float,
    mesh_cache: dict[str, trimesh.Trimesh],
    intersector_cache: dict[str, object],
    stop_after: Optional[int] = None,
    adj: Optional[dict[int, list[int]]] = None,
) -> tuple[bool, set[int], bool, list[int], list[int]]:
    """
    Shared physical feasibility check called by both strategy solvers and `validate_manual_sequence`.
    Returns: `(is_supported, missing_holders, is_floating, prior_blockers, intra_blockers)`.
    """
    if adj is not None:
        is_supported, missing_holders, is_floating = _is_part_supported_in_pool(
            u_idx, placed_prior, prior_in_step, anchored_avail, holders, geom, adj
        )
    else:
        avail = placed_prior | prior_in_step
        missing_holders = holders[u_idx] - avail
        is_floating = bool(placed_prior and not geom.units[u_idx].is_grounded and u_idx not in anchored_avail)
        is_supported = (len(missing_holders) == 0) and (not is_floating)

    prior_blockers = _find_blocking_obstacles_for_dir(
        u_idx,
        rdir,
        placed_prior,
        pts_list,
        unit_leaf_records,
        boxes,
        geom.model_diag,
        tolerance_mm,
        mesh_cache,
        intersector_cache,
        stop_after=stop_after,
    )
    intra_blockers = (
        _find_blocking_obstacles_for_dir(
            u_idx,
            rdir,
            prior_in_step,
            pts_list,
            unit_leaf_records,
            boxes,
            geom.model_diag,
            tolerance_mm,
            mesh_cache,
            intersector_cache,
            stop_after=stop_after,
        )
        if prior_in_step
        else []
    )
    return is_supported, missing_holders, is_floating, prior_blockers, intra_blockers


def _compute_root_cause_triage(
    raw_diags: list[dict],
    knock_on_override: Optional[dict[str, int]] = None,
) -> list[dict]:
    """
    Group raw step diagnostics into deduplicated root-cause issues with severity,
    named blockers, knock-on counts, and actionable remediation hints.
    """
    if not raw_diags:
        return []

    grouped: dict[tuple[str, str, tuple[str, ...]], dict] = {}
    blocked_part_nos_all: list[str] = []
    for d in raw_diags:
        if d.get("severity") != "info":
            blocked_part_nos_all.extend(d.get("blocked_by") or [])

    for d in raw_diags:
        kind = d.get("kind", "interlock")
        pno = d.get("part_no", "")
        bnames = tuple(d.get("blocked_by") or [])
        bids = list(d.get("blocked_by_ids") or [])
        confidence = d.get("confidence")
        if confidence not in {"confirmed", "heuristic", "guessed"}:
            confidence = (
                "confirmed"
                if kind in {"coverage", "process"}
                else "heuristic"
                if kind in {"support", "interlock", "intra_step"}
                else "guessed"
            )
        key = (pno, kind, bnames)
        if key not in grouped:
            sev = d.get("severity")
            if not sev:
                sev = "error" if kind == "support" else "warning"
            grouped[key] = {
                "issue_id": f"{kind}:{pno}:{','.join(bnames) or 'none'}",
                "severity": sev,
                "kind": kind,
                "confidence": confidence,
                "step_number": int(d.get("step_number", 1)),
                "unit_id": d.get("unit_id", ""),
                "part_no": pno,
                "blocked_by": list(bnames),
                "blocked_by_ids": bids,
                "knock_on_count": 0,
                "instance_count": 1,
                "message": d.get("message", ""),
                "suggestion": d.get("suggestion", ""),
                "can_accept_manual": bool(d.get("can_accept_manual", kind == "interlock" and sev != "info")),
                "manual_reason": d.get("manual_reason"),
            }
        else:
            grouped[key]["instance_count"] += 1
            confidence_rank = {"confirmed": 0, "heuristic": 1, "guessed": 2}
            if confidence_rank[confidence] > confidence_rank[grouped[key]["confidence"]]:
                grouped[key]["confidence"] = confidence
            if int(d.get("step_number", 9999)) < grouped[key]["step_number"]:
                grouped[key]["step_number"] = int(d["step_number"])

    issues = list(grouped.values())
    for item in issues:
        pno = item["part_no"]
        if item["severity"] != "info" and pno:
            if knock_on_override is not None:
                item["knock_on_count"] = int(knock_on_override.get(pno, 0))
            else:
                item["knock_on_count"] = sum(
                    1
                    for other in issues
                    if other is not item
                    and other["severity"] != "info"
                    and pno in (other.get("blocked_by") or [])
                )

    sev_rank = {"error": 0, "warning": 1, "info": 2}
    issues.sort(
        key=lambda x: (
            sev_rank.get(x["severity"], 1),
            -x["knock_on_count"],
            x["step_number"],
            x["part_no"],
        )
    )
    return issues


def validate_manual_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    steps: list[AssemblyStep],
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    include_blocking_graph: bool = True,
) -> dict:
    """
    Validate user-edited/manual sequence steps using the shared feasibility checker (`_check_part_feasibility`)
    and return updated steps (`collision_checked=True` with true geometric `collision_free`), warnings,
    and deduplicated root-cause diagnostics. Preserves accepted `manual_insertion=True` without falsifying
    `collision_free`.
    """
    suppressed = set(settings.suppressed_leaf_ids) if settings else set()
    units, _ = _resolve_units_for_steps(tree, steps, suppressed)
    omitted_unit_ids, duplicate_unit_ids, unresolved_unit_ids, coverage_diagnostics = _sequence_coverage(
        units, steps
    )
    validation_notices: list[str] = []
    if (
        settings is not None
        and settings.solver_rule_version < 3
        and not settings.joints
    ):
        validation_notices.append(
            "This legacy project skips joint and tool-access checks. Upgrade the validation rules to v3; no joints will be guessed by name."
        )
    if not units or not steps:
        return {
            "steps": [s.model_dump() for s in steps],
            "support_warnings": [],
            "interlock_warnings": [],
            "reachable_next_unit_ids": [],
            "diagnostics": coverage_diagnostics,
            "raw_warnings_count": len(coverage_diagnostics),
            "accepted_manual_count": 0,
            "unresolved_count": len(coverage_diagnostics),
            "omitted_unit_ids": omitted_unit_ids,
            "duplicate_unit_ids": duplicate_unit_ids,
            "unresolved_unit_ids": unresolved_unit_ids,
            "validation_notices": validation_notices,
        }

    eff_tol = float(settings.tolerance_mm) if settings else 2.0
    eff_up = up_axis or (settings.up_axis if settings else "+Y")
    units_ordered, ctx = _get_cached_solver_context(
        units, cache_dir, file_hash, glb_files, eff_tol, eff_up,
        build_axis=(settings.build_axis if settings else None),
        cancel_check=cancel_check,
    )
    mesh_cache, intersector_cache, boxes, _c, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, _pax = ctx

    idx_by_unit_id = {u.id: i for i, u in enumerate(units_ordered)}
    idx_by_leaf: dict[str, int] = {}
    for i, u in enumerate(units_ordered):
        for l in _collect_leaves(u):
            idx_by_leaf[l.id] = i

    anchor_idx = _select_base_anchor(
        geom, adj, set(range(len(units_ordered))),
        units=units_ordered,
        anchor_unit_id=(settings.anchor_unit_id if settings else None),
        anchor_instance_path=(settings.anchor_instance_path if settings else None),
        anchor_part_no=(settings.anchor_part_no if settings else None),
    )
    tiers, _ = _classify_all_units(
        geom, adj, encloses, enclosed_by, eff_tol, anchor_idx,
        units=units_ordered,
        role_overrides=(settings.role_overrides if settings else None),
    )
    heuristic_holders: list[set[int]] = [set() for _ in range(len(units_ordered))]
    holders, holds = _build_support_dag(
        geom, adj, tiers, anchor_idx, eff_tol, out_heuristic_holders=heuristic_holders
    )
    all_constraints = list(getattr(settings, "sequence_constraints", []) or []) + list(
        getattr(settings, "learned_rules", []) or []
    )
    constraint_notes: list[str] = []
    if settings and all_constraints:
        _grp_val, constraint_notes = _apply_constraints_safe(units_ordered, holders, holds, all_constraints)

    joints = _detect_joints_from_geometry(
        units_ordered, ctx, getattr(settings, "joints", None) if settings else None
    )
    joint_by_fastener_uid: dict[str, JointSpec] = {j.fastener_unit_id: j for j in joints}
    run_joint_layers = (
        (settings is None)
        or (getattr(settings, "solver_rule_version", 3) >= 3)
        or bool(getattr(settings, "joints", None))
    )

    placed_indices: set[int] = set()
    loose_frame_units: set[int] = set()
    support_warnings: list[str] = []
    interlock_warnings: list[str] = []
    raw_diags: list[dict] = list(coverage_diagnostics)
    for c_note in constraint_notes:
        raw_diags.append({
            "severity": "info",
            "step_number": 1,
            "unit_id": "",
            "part_no": "Rules",
            "kind": "support",
            "blocked_by": [],
            "blocked_by_ids": [],
            "message": c_note,
            "suggestion": "Review or remove stale/cyclic learned rules.",
            "can_accept_manual": False,
        })
    diag_contexts: list[tuple[int, int, np.ndarray, set[int], list[int]]] = []
    accepted_manual_count = 0
    updated_steps: list[dict] = []

    def _order_step_parts_if_valid(
        pairs: list[tuple[StepPart, Optional[int], np.ndarray]],
        step_set: set[int],
    ) -> list[tuple[StepPart, Optional[int], np.ndarray]]:
        if len(pairs) <= 1:
            return pairs
        prior_fast: set[int] = set()
        fast_ok = True
        for _sp, ui, rd in pairs:
            if ui is None:
                continue
            if (holders[ui] & step_set) - prior_fast - {ui}:
                fast_ok = False
                break
            if prior_fast and _find_blocking_obstacles_for_dir(
                ui, rd, prior_fast, pts_list, unit_leaf_records, boxes,
                geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
            ):
                fast_ok = False
                break
            prior_fast.add(ui)
        if fast_ok:
            return pairs

        rem = list(pairs)
        ordered_out: list[tuple[StepPart, Optional[int], np.ndarray]] = []
        prior_run: set[int] = set()
        while rem:
            rem_uids = {ui for _sp, ui, _rd in rem if ui is not None}
            pick_idx = None
            for k, (_sp, ui, rd) in enumerate(rem):
                if ui is None:
                    pick_idx = k
                    break
                if (holders[ui] & rem_uids) - {ui}:
                    continue
                if prior_run and _find_blocking_obstacles_for_dir(
                    ui, rd, prior_run, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                ):
                    continue
                pick_idx = k
                break
            if pick_idx is None:
                return pairs
            item = rem.pop(pick_idx)
            ordered_out.append(item)
            if item[1] is not None:
                prior_run.add(item[1])
        return ordered_out

    for st_num, st in enumerate(steps, start=1):
        if cancel_check and cancel_check():
            raise RuntimeError("Validation cancelled by user.")
        step_indices: set[int] = set()
        raw_pairs: list[tuple[StepPart, Optional[int], np.ndarray]] = []
        for sp in st.parts:
            ui = idx_by_unit_id.get(sp.unit_id)
            if ui is None:
                for lid in sp.leaf_ids:
                    if lid in idx_by_leaf:
                        ui = idx_by_leaf[lid]
                        break
            rdir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
            rn = float(np.linalg.norm(rdir))
            rdir = (rdir / rn) if rn > 1e-8 else _up_vector(eff_up)
            raw_pairs.append((sp, ui, rdir))
            if ui is not None:
                step_indices.add(ui)

        working_pairs = _order_step_parts_if_valid(raw_pairs, step_indices)
        anchored_avail = _compute_anchored_units(placed_indices | step_indices, holders, holds, geom, adj)
        prior_in_step: set[int] = set()
        seen_support_units: set[int] = set()
        new_parts: list[dict] = []
        step_requires_loose = False
        spread_tol = max(eff_tol * 2.5, min(14.0, 0.015 * geom.model_diag))
        st_op = getattr(st, "operation", "place") or "place"
        st_js = getattr(st, "joint_state", None)

        for sp, u_idx, rdir in working_pairs:
            if u_idx is None:
                new_parts.append(sp.model_dump())
                continue

            is_supported, missing_holders, is_floating, prior_blockers, intra_blockers = _check_part_feasibility(
                u_idx,
                rdir,
                placed_indices,
                prior_in_step,
                anchored_avail,
                holders,
                geom,
                pts_list,
                unit_leaf_records,
                boxes,
                eff_tol,
                mesh_cache,
                intersector_cache,
                stop_after=3,
                adj=adj,
            )

            if not is_supported and u_idx not in seen_support_units:
                seen_support_units.add(u_idx)
                holder_idxs = sorted(missing_holders)[:3]
                holder_names = [units_ordered[h].part_no for h in holder_idxs]
                holder_ids = [units_ordered[h].id for h in holder_idxs]
                only_heuristic = bool(missing_holders) and not is_floating and missing_holders.issubset(heuristic_holders[u_idx])
                sup_sev = "warning" if only_heuristic else "error"
                if holder_names:
                    msg = f"{st.title or f'Step {st_num}'}: {units_ordered[u_idx].part_no} missing prerequisite support ({', '.join(holder_names)})."
                    sug = f"Place {', '.join(holder_names)} in an earlier step or run Auto-Fix."
                else:
                    msg = f"{st.title or f'Step {st_num}'}: {units_ordered[u_idx].part_no} lacks contact with anchored structure."
                    sug = "Install connected base/frame support first or run Auto-Fix."
                support_warnings.append(msg)
                raw_diags.append({
                    "severity": sup_sev,
                    "step_number": st_num,
                    "unit_id": units_ordered[u_idx].id,
                    "part_no": units_ordered[u_idx].part_no,
                    "kind": "support",
                    "blocked_by": holder_names,
                    "blocked_by_ids": holder_ids,
                    "message": msg,
                    "suggestion": sug,
                    "can_accept_manual": False,
                })

            geom_is_free = (len(prior_blockers) == 0) and (len(intra_blockers) == 0)
            # Gap 2: Dual loose-fit check applied ONLY along joints currently in `loose` state
            loose_fit_free: Optional[bool] = None
            req_loose = False
            if not geom_is_free and not intra_blockers and loose_frame_units and all(lb in loose_frame_units for lb in prior_blockers):
                non_loose_obs = placed_indices - loose_frame_units
                non_loose_blks = _find_blocking_obstacles_for_dir(
                    u_idx, rdir, non_loose_obs, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                )
                if not non_loose_blks:
                    # Only loose-joint parts blocked `u_idx`: verify lateral overlap stays within localized loose-fit play
                    u0, u1 = boxes[u_idx]
                    abs_r = np.abs(rdir)
                    perp_axes = [ax for ax in range(3) if abs_r[ax] < 0.7] or [0, 2]
                    within_play = True
                    for lb in prior_blockers:
                        b0, b1 = boxes[lb]
                        lat_ovs = [max(0.0, float(min(u1[ax], b1[ax]) - max(u0[ax], b0[ax]))) for ax in perp_axes]
                        ov_perp = min(lat_ovs) if lat_ovs else 0.0
                        if ov_perp > spread_tol:
                            within_play = False
                            break
                    loose_fit_free = within_play
                    if within_play:
                        req_loose = True
                        step_requires_loose = True
                else:
                    loose_fit_free = False

            all_blk_idxs = prior_blockers + intra_blockers
            all_blk_ids = [units_ordered[b].id for b in all_blk_idxs[:3]]
            cur_fp = _manual_insertion_fingerprint(sp.unit_id, [round(float(v), 4) for v in rdir], all_blk_ids)

            # Gap 6: Revoke stale manual acceptance when geometry becomes free OR step/vector/blockers changed
            keep_manual = False
            next_fp: Optional[str] = None
            if sp.manual_insertion:
                if (
                    not geom_is_free
                    and (not sp.manual_fingerprint or sp.manual_fingerprint == cur_fp)
                ):
                    keep_manual = True
                    next_fp = sp.manual_fingerprint or cur_fp

            if keep_manual:
                accepted_manual_count += 1
            elif not geom_is_free and not req_loose:
                if intra_blockers:
                    blk_idxs = intra_blockers[:3]
                    blk_names = [units_ordered[b].part_no for b in blk_idxs]
                    blk_ids = [units_ordered[b].id for b in blk_idxs]
                    msg = f"{st.title or f'Step {st_num}'}: {sp.part_no} crosses same-step sibling {', '.join(blk_names)}."
                    interlock_warnings.append(msg)
                    raw_diags.append({
                        "severity": "warning",
                        "step_number": st_num,
                        "unit_id": sp.unit_id,
                        "part_no": sp.part_no,
                        "kind": "intra_step",
                        "blocked_by": blk_names,
                        "blocked_by_ids": blk_ids,
                        "message": msg,
                        "suggestion": sp.manual_reason or f"Split {sp.part_no} vs {', '.join(blk_names)} into separate steps via Auto-Fix.",
                        "can_accept_manual": True,
                        "manual_reason": sp.manual_reason,
                    })
                    diag_contexts.append((u_idx, st_num, rdir, set(prior_in_step), blk_idxs))
                if prior_blockers:
                    blk_idxs = prior_blockers[:3]
                    blk_names = [units_ordered[b].part_no for b in blk_idxs]
                    blk_ids = [units_ordered[b].id for b in blk_idxs]
                    msg = f"{st.title or f'Step {st_num}'}: {sp.part_no} hits {', '.join(blk_names)} along its vector."
                    interlock_warnings.append(msg)
                    raw_diags.append({
                        "severity": "warning",
                        "step_number": st_num,
                        "unit_id": sp.unit_id,
                        "part_no": sp.part_no,
                        "kind": "interlock",
                        "blocked_by": blk_names,
                        "blocked_by_ids": blk_ids,
                        "message": msg,
                        "suggestion": sp.manual_reason or f"Defer {', '.join(blk_names)}, re-route vector in 3D, or Accept Manual.",
                        "can_accept_manual": True,
                        "manual_reason": sp.manual_reason,
                    })
                    diag_contexts.append((u_idx, st_num, rdir, set(placed_indices), blk_idxs))

            # Layer 2 & 3: Joint & Tool-Access Checks (skipped for legacy projects solver_rule_version < 3)
            if run_joint_layers:
                jnt = joint_by_fastener_uid.get(sp.unit_id)
                if jnt is not None:
                    h_idx = idx_by_unit_id.get(jnt.host_unit_id)
                    if h_idx is not None and h_idx not in (placed_indices | prior_in_step):
                        raw_diags.append({
                            "severity": "error" if jnt.confirmed else "info",
                            "step_number": st_num,
                            "unit_id": sp.unit_id,
                            "part_no": sp.part_no,
                            "kind": "joint",
                            "confidence": "confirmed" if jnt.confirmed else "guessed",
                            "blocked_by": [jnt.host_part_no],
                            "blocked_by_ids": [jnt.host_unit_id],
                            "message": f"{st.title or f'Step {st_num}'}: fastener {sp.part_no} scheduled before host {jnt.host_part_no}.",
                            "suggestion": f"Install {jnt.host_part_no} before {sp.part_no}.",
                            "can_accept_manual": False,
                        })
                    if jnt.tool_access_dir:
                        tdir = np.array(jnt.tool_access_dir, dtype=np.float64)
                        tn = float(np.linalg.norm(tdir))
                        if tn > 1e-6:
                            tdir /= tn
                            tool_blks = _find_blocking_obstacles_for_dir(
                                u_idx,
                                tdir,
                                placed_indices,
                                pts_list,
                                unit_leaf_records,
                                boxes,
                                min(0.35 * geom.model_diag, 280.0),
                                eff_tol,
                                mesh_cache,
                                intersector_cache,
                                stop_after=2,
                            )
                            if tool_blks:
                                tb_names = [units_ordered[b].part_no for b in tool_blks[:3]]
                                tb_ids = [units_ordered[b].id for b in tool_blks[:3]]
                                raw_diags.append({
                                    # Gap 8: Tool access starts at info when unconfirmed, promoted to warning once confirmed
                                    "severity": "warning" if jnt.confirmed else "info",
                                    "step_number": st_num,
                                    "unit_id": sp.unit_id,
                                    "part_no": sp.part_no,
                                    "kind": "access",
                                    "confidence": "confirmed" if jnt.confirmed else "guessed",
                                    "blocked_by": tb_names,
                                    "blocked_by_ids": tb_ids,
                                    "message": f"{st.title or f'Step {st_num}'}: driver cone for {sp.part_no} obstructed by {', '.join(tb_names)}.",
                                    "suggestion": "Fasten/torque before obstructing part or confirm alternate driver access.",
                                    "can_accept_manual": False,
                                })

            new_parts.append(
                sp.model_copy(
                    update={
                        "collision_checked": True,
                        "collision_free": geom_is_free,
                        "collision_free_with_loose_fit": loose_fit_free,
                        "requires_loose_fit": req_loose,
                        "manual_insertion": keep_manual,
                        "manual_fingerprint": next_fp,
                    }
                ).model_dump()
            )
            prior_in_step.add(u_idx)

        if st_op == "fit_loose" or st_js == "loose":
            loose_frame_units.update(step_indices)
        elif st_op in ("torque", "close") or st_js in ("snug", "final"):
            loose_frame_units.clear()

        placed_indices.update(step_indices)
        step_dict = st.model_copy(update={"parts": []}).model_dump() | {
            "parts": new_parts,
            "requires_loose_fit": bool(step_requires_loose or getattr(st, "requires_loose_fit", False)),
            "working_part_order": [p["unit_id"] for p in new_parts],
        }
        updated_steps.append(step_dict)

    unplaced = set(range(len(units_ordered))) - placed_indices
    reachable_next: list[str] = []
    for u_idx in sorted(unplaced):
        req = holders[u_idx]
        if req.issubset(placed_indices) or not placed_indices:
            reachable_next.append(units_ordered[u_idx].id)

    counterfactual_knock_on: dict[str, int] = {}
    unique_blocker_idxs = {b for _ui, _sn, _rd, _obs, b_list in diag_contexts for b in b_list}
    for b_idx in unique_blocker_idxs:
        b_pno = units_ordered[b_idx].part_no
        cleared = 0
        for ui, _sn, rdir, obs_set, b_list in diag_contexts:
            if ui == b_idx or b_idx not in b_list:
                continue
            rem_blks = _find_blocking_obstacles_for_dir(
                ui,
                rdir,
                obs_set - {b_idx},
                pts_list,
                unit_leaf_records,
                boxes,
                geom.model_diag,
                eff_tol,
                mesh_cache,
                intersector_cache,
                stop_after=1,
            )
            if not rem_blks:
                cleared += 1
        counterfactual_knock_on[b_pno] = max(counterfactual_knock_on.get(b_pno, 0), cleared)

    grouped_diags = _compute_root_cause_triage(raw_diags, knock_on_override=counterfactual_knock_on)

    # Report-only blocking graph (Idea #3): forced precedence + deadlock SCCs.
    # Additive keys only; no effect on steps, warnings, or effort metrics.
    _bg_complete = False
    _bg_forced: list = []
    _bg_sccs: list = []
    _bg_blocking: dict = {}
    if include_blocking_graph:
        try:
            _bg = _build_blocking_graph(units_ordered, ctx, holders, eff_tol)
            _bg_complete = bool(_bg.get("complete"))
            _bg_forced = list(_bg.get("forced_precedence") or [])
            _bg_sccs = list(_bg.get("deadlock_sccs") or [])
            _bg_blocking = dict(_bg.get("blocking") or {})
        except Exception:
            _bg_complete = False
    _scc_by_unit: dict[str, list[str]] = {}
    for _comp in _bg_sccs:
        for _uid in _comp:
            _scc_by_unit[_uid] = list(_comp)
    if _scc_by_unit:
        for _d in grouped_diags:
            _uid = _d.get("unit_id")
            if _uid and _uid in _scc_by_unit and _d.get("kind") in ("interlock", "intra_step"):
                _grp = ", ".join(_scc_by_unit[_uid])
                _d["suggestion"] = (
                    f"Part of straight-move deadlock group [{_grp}]: consider loose-fit, "
                    "sub-assembly, or Accept Manual."
                )

    unresolved_count = sum(1 for d in grouped_diags if d.get("severity") != "info")
    tier_by_unit_id = {units_ordered[i].id: int(tiers[i]) for i in range(len(units_ordered))}
    effort = _compute_effort_metrics(updated_steps, grouped_diags, tier_by_unit_id=tier_by_unit_id)
    joints_confirmed = sum(1 for j in joints if j.confirmed)
    fasteners, fastener_hosts = _identify_fastener_hosts(units_ordered, geom, adj)
    precedence_dag = build_precedence_dag(
        units_ordered,
        holders,
        holds,
        fastener_hosts,
        fasteners,
        all_constraints,
    )
    precedence_dag["linearized_order"] = topological_linearize_dag(
        precedence_dag,
        units_ordered,
    )

    return {
        "steps": updated_steps,
        "support_warnings": support_warnings,
        "interlock_warnings": interlock_warnings,
        "reachable_next_unit_ids": reachable_next,
        "diagnostics": grouped_diags,
        "raw_warnings_count": len(raw_diags),
        "accepted_manual_count": accepted_manual_count,
        "unresolved_count": unresolved_count,
        "omitted_unit_ids": omitted_unit_ids,
        "duplicate_unit_ids": duplicate_unit_ids,
        "unresolved_unit_ids": unresolved_unit_ids,
        "validation_notices": validation_notices,
        "joints": [j.model_dump() for j in joints],
        "joints_confirmed_count": joints_confirmed,
        "joints_total_count": len(joints),
        "effort_metrics": effort,
        "blocking_graph_complete": _bg_complete,
        "forced_precedence": _bg_forced,
        "deadlock_sccs": _bg_sccs,
        "blocking_6dir": _bg_blocking,
        "precedence_dag": precedence_dag,
    }


def diagnose_and_fix_sequence(
    tree: AssemblyNode,
    cache_dir: Path,
    file_hash: str,
    glb_files: dict[str, str],
    steps: list[AssemblyStep],
    settings: Optional[ProjectSettings] = None,
    up_axis: Optional[UpAxisChoice] = None,
    include_two_segment: bool = True,
    cancel_check: Optional[Callable[[], bool]] = None,
    simulation_report: Optional[object] = None,
) -> dict:
    """
    6-rung escalation auto-fixer across unlocked steps:
      Rung 1: Vector healing across axial + diagonal directions (checking prior steps + prior intra-step siblings).
      Rung 2: Hard-constraint repair (move unsupported/precedence-violating unlocked parts into valid slots).
      Rung 3: Minimal closing-blocker deferral (defer smallest unlocked earlier blocker set B while keeping B supported).
      Rung 4: Intra-step sibling conflict resolution (reorder within step or split into consecutive step).
      Rung 5: 2-segment / angled escape route proposal (`manual_reason`).
      Rung 6: Explicit manual-acceptance boundary + transparent `rung_summary`.
    Never alters locked steps, never breaks user precedence constraints, and never sets `collision_free=True` for manual fits.
    """
    suppressed = set(settings.suppressed_leaf_ids) if settings else set()
    units, _uses_leaves = _resolve_units_for_steps(tree, steps, suppressed)
    if not units or not steps:
        return {
            "steps": [s.model_dump() for s in steps],
            "fixed_directions": 0,
            "reordered_parts": 0,
            "support_warnings": [],
            "interlock_warnings": [],
            "reachable_next_unit_ids": [],
            "diagnostics": [],
            "raw_warnings_count": 0,
            "accepted_manual_count": 0,
            "unresolved_count": 0,
            "rung_summary": ["No steps or geometry to diagnose."],
        }

    eff_tol = float(settings.tolerance_mm) if settings else 2.0
    eff_up = up_axis or (settings.up_axis if settings else "+Y")
    units_ordered, ctx = _get_cached_solver_context(
        units, cache_dir, file_hash, glb_files, eff_tol, eff_up,
        build_axis=(settings.build_axis if settings else None),
        cancel_check=cancel_check,
    )
    mesh_cache, intersector_cache, boxes, centers, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, principal_axes = ctx

    idx_by_unit_id = {u.id: i for i, u in enumerate(units_ordered)}
    idx_by_leaf: dict[str, int] = {}
    for i, u in enumerate(units_ordered):
        for l in _collect_leaves(u):
            idx_by_leaf[l.id] = i

    def _u_idx_for_part(sp: StepPart) -> Optional[int]:
        if sp.unit_id in idx_by_unit_id:
            return idx_by_unit_id[sp.unit_id]
        for lid in sp.leaf_ids:
            if lid in idx_by_leaf:
                return idx_by_leaf[lid]
        return None

    anchor_idx = _select_base_anchor(
        geom, adj, set(range(len(units_ordered))),
        units=units_ordered,
        anchor_unit_id=(settings.anchor_unit_id if settings else None),
        anchor_instance_path=(settings.anchor_instance_path if settings else None),
        anchor_part_no=(settings.anchor_part_no if settings else None),
    )
    tiers, _ = _classify_all_units(
        geom, adj, encloses, enclosed_by, eff_tol, anchor_idx,
        units=units_ordered,
        role_overrides=(settings.role_overrides if settings else None),
    )
    holders, holds = _build_support_dag(geom, adj, tiers, anchor_idx, eff_tol)
    grouped_units: list[set[int]] = []
    all_constraints = list(getattr(settings, "sequence_constraints", []) or []) + list(
        getattr(settings, "learned_rules", []) or []
    )
    if settings and all_constraints:
        try:
            grouped_units = _apply_sequence_constraints(units_ordered, holders, holds, all_constraints)
        except ValueError:
            grouped_units = []
    grouped_members = {m for g in grouped_units for m in g}

    work_steps = [st.model_copy(deep=True) for st in steps]
    visited_hashes = {_sequence_signature(work_steps)}
    repair_iterations = 0
    fixed_directions = 0
    reordered_parts = 0
    rung2_moved = 0
    rung2_skips: list[str] = []
    rung3_deferred = 0
    rung3_skips: list[str] = []
    rung4_resolved = 0
    rung4_skips: list[str] = []
    rung5_proposed = 0
    rejected_amber_repairs: list[str] = []
    iteration_cap_hit = False
    blocked_locked_steps: set[str] = set()
    locked_step_snapshot = [
        json.dumps(st.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        for st in steps
        if st.locked
    ]

    cur_repair_report = simulation_report
    cur_validation_cache: dict[str, dict] = {}

    def _get_val(cand_steps: list[AssemblyStep]) -> dict:
        sig = _sequence_signature(cand_steps)
        cached_v = cur_validation_cache.get(sig)
        if cached_v is not None:
            return cached_v
        v = validate_manual_sequence(
            tree,
            cache_dir,
            file_hash,
            glb_files,
            cand_steps,
            settings=settings,
            up_axis=eff_up,
            cancel_check=cancel_check,
            include_blocking_graph=False,
        )
        cur_validation_cache[sig] = v
        return v

    def _commit_simulated_repair(candidate: list[AssemblyStep], rung: str) -> bool:
        nonlocal cur_repair_report, iteration_cap_hit
        if cancel_check and cancel_check():
            raise RuntimeError("Auto-fix cancelled by user.")
        if repair_iterations >= MAX_REPAIR_ITERS:
            iteration_cap_hit = True
            rung3_skips.append(f"{rung}: repair iteration limit reached")
            return False
        candidate_sig = _sequence_signature(candidate)
        if candidate_sig in visited_hashes:
            rung3_skips.append(f"{rung}: oscillation guard rejected repeated sequence")
            return False
        try:
            from ..simulator import compute_step_state_hash, simulate_sequence
            effective_settings = settings or ProjectSettings()
            candidate_locked_snapshot = [
                json.dumps(st.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
                for st in candidate
                if st.locked
            ]
            if candidate_locked_snapshot != locked_step_snapshot:
                locked_titles = [
                    st.title or f"Step {st.step_number}"
                    for st in candidate
                    if st.locked
                ]
                blocked_locked_steps.update(locked_titles)
                rung3_skips.append(
                    f"{rung}: locked step {', '.join(locked_titles[:2]) or '(unnamed)'} prevents repair"
                )
                return False

            expected_current_hash = compute_step_state_hash(tree, work_steps, effective_settings)
            if (
                cur_repair_report is None
                or getattr(cur_repair_report, "step_state_hash", None) != expected_current_hash
            ):
                cur_repair_report = simulate_sequence(
                    tree,
                    cache_dir,
                    file_hash,
                    glb_files,
                    work_steps,
                    settings=effective_settings,
                    state_source="live_request",
                    cancel_check=cancel_check,
                )
                if cur_repair_report.step_state_hash != expected_current_hash:
                    rung3_skips.append(f"{rung}: current-state simulation hash did not match; repair rejected")
                    return False

            new_report = simulate_sequence(
                tree,
                cache_dir,
                file_hash,
                glb_files,
                candidate,
                settings=effective_settings,
                state_source="live_request",
                cancel_check=cancel_check,
            )
            expected_candidate_hash = compute_step_state_hash(tree, candidate, effective_settings)
            if new_report.step_state_hash != expected_candidate_hash:
                rung3_skips.append(f"{rung}: candidate simulation hash did not match; repair rejected")
                return False
            old_validation = _get_val(work_steps)
            new_validation = _get_val(candidate)
        except Exception as exc:
            if cancel_check and cancel_check():
                raise
            rung3_skips.append(f"{rung}: re-simulation or validation failed; repair rejected: {exc}")
            return False
        old_red = int(getattr(cur_repair_report, "red_count", 0))
        old_amber = int(getattr(cur_repair_report, "amber_count", 0))
        new_red = int(getattr(new_report, "red_count", 0))
        new_amber = int(getattr(new_report, "amber_count", 0))
        old_unresolved = int(old_validation.get("unresolved_count", 0))
        new_unresolved = int(new_validation.get("unresolved_count", 0))
        if not _repair_quality_is_acceptable(
            old_red,
            old_amber,
            old_unresolved,
            new_red,
            new_amber,
            new_unresolved,
        ):
            msg = (
                f"{rung}: regression rollback red {old_red}->{new_red}, "
                f"amber {old_amber}->{new_amber}, unresolved {old_unresolved}->{new_unresolved}"
            )
            rung3_skips.append(msg)
            if new_amber > old_amber:
                rejected_amber_repairs.append(msg)
            return False
        cur_repair_report = new_report
        visited_hashes.add(candidate_sig)
        return True

    # Route obvious process failures before entering the generic rung ladder.
    if cur_repair_report is not None:
        sim_preroute_iters = 0
        for step_report in getattr(cur_repair_report, "steps", []) or []:
            if repair_iterations >= MAX_REPAIR_ITERS or sim_preroute_iters >= 2:
                if repair_iterations >= MAX_REPAIR_ITERS:
                    iteration_cap_hit = True
                    rung3_skips.append(f"Repair iteration limit ({MAX_REPAIR_ITERS}) reached; remaining candidates were not attempted.")
                break
            for pr in getattr(step_report, "parts", []) or []:
                if repair_iterations >= MAX_REPAIR_ITERS or sim_preroute_iters >= 2:
                    break
                if getattr(pr, "verdict", "green") not in {"red", "amber"}:
                    continue
                ui = getattr(pr, "unit_id", "")
                def _joint_hosts_for_unit(unit_id: str) -> list[str]:
                    out_h: list[str] = []
                    for j in (settings.joints if settings else []) or []:
                        f_ids = [j.fastener_unit_id] + list(getattr(j, "fastener_unit_ids", []) or [])
                        if unit_id in f_ids:
                            for cand_h in [j.host_unit_id] + list(j.mate_unit_ids or []):
                                if cand_h and cand_h != unit_id and cand_h not in out_h:
                                    out_h.append(cand_h)
                    return out_h

                if getattr(pr, "fastener_after_host_ok", True) is False or getattr(pr, "tool_access_ok", True) is False:
                    source_i = next(
                        (s_i for s_i, st in enumerate(work_steps) if any(sp.unit_id == ui for sp in st.parts)),
                        None,
                    )
                    if source_i is not None and not work_steps[source_i].locked:
                        joint_hosts = _joint_hosts_for_unit(ui)
                        preroute_committed = False
                        if getattr(pr, "fastener_after_host_ok", True) is False:
                            cand_hosts = list(joint_hosts)
                            if not cand_hosts and ui in idx_by_unit_id:
                                cand_hosts = [units_ordered[h].id for h in holders[idx_by_unit_id[ui]] if 0 <= h < len(units_ordered)]
                            host_steps = [
                                s_i for s_i, st in enumerate(work_steps)
                                if any(sp.unit_id in cand_hosts for sp in st.parts)
                            ]
                            if host_steps:
                                max_host_i = max(host_steps)
                                candidates_fast: list[list[AssemblyStep]] = []
                                if max_host_i + 1 < len(work_steps) and not work_steps[max_host_i + 1].locked and max_host_i + 1 != source_i:
                                    rep1 = [st.model_copy(deep=True) for st in work_steps]
                                    r_src = rep1[source_i]
                                    r_pt = next((sp for sp in r_src.parts if sp.unit_id == ui), None)
                                    if r_pt is not None:
                                        r_src.parts.remove(r_pt)
                                        rep1[max_host_i + 1].parts.insert(0, r_pt)
                                        candidates_fast.append([st for st in rep1 if st.parts or st.locked])
                                if not work_steps[max_host_i].locked:
                                    rep2 = [st.model_copy(deep=True) for st in work_steps]
                                    r_src = rep2[source_i]
                                    r_pt = next((sp for sp in r_src.parts if sp.unit_id == ui), None)
                                    if r_pt is not None:
                                        r_src.parts.remove(r_pt)
                                        rep2[max_host_i].parts.append(r_pt)
                                        candidates_fast.append([st for st in rep2 if st.parts or st.locked])
                                for cand in candidates_fast:
                                    if _commit_simulated_repair(cand, "Rung 2/3 fastener-after-host repair"):
                                        work_steps = cand
                                        repair_iterations += 1
                                        sim_preroute_iters += 1
                                        rung2_moved += 1
                                        preroute_committed = True
                                        break
                        if not preroute_committed and getattr(pr, "tool_access_ok", True) is False:
                            blk_ids = list(getattr(pr, "tool_cone_blockers", []) or [])
                            blk_steps = [
                                s_i for s_i, st in enumerate(work_steps)
                                if any(sp.unit_id in blk_ids for sp in st.parts)
                            ]
                            host_steps = [
                                s_i for s_i, st in enumerate(work_steps)
                                if any(sp.unit_id in joint_hosts for sp in st.parts)
                            ]
                            min_blk_i = min(blk_steps, default=None)
                            max_host_i = max(host_steps, default=-1)
                            candidates_tool: list[list[AssemblyStep]] = []
                            if min_blk_i is not None and max_host_i < min_blk_i and source_i >= min_blk_i:
                                target_before = max(max_host_i, min_blk_i - 1)
                                if 0 <= target_before < source_i and not work_steps[target_before].locked:
                                    rep_t = [st.model_copy(deep=True) for st in work_steps]
                                    r_src = rep_t[source_i]
                                    r_pt = next((sp for sp in r_src.parts if sp.unit_id == ui), None)
                                    if r_pt is not None:
                                        r_src.parts.remove(r_pt)
                                        rep_t[target_before].parts.append(r_pt)
                                        candidates_tool.append([st for st in rep_t if st.parts or st.locked])
                            if blk_ids and min_blk_i is not None and min_blk_i < source_i and not work_steps[min_blk_i].locked:
                                rep_d = [st.model_copy(deep=True) for st in work_steps]
                                blk_st = rep_d[min_blk_i]
                                mv_blks = [sp for sp in blk_st.parts if sp.unit_id in blk_ids]
                                if mv_blks:
                                    for bsp in mv_blks:
                                        blk_st.parts.remove(bsp)
                                    if source_i + 1 < len(rep_d) and not rep_d[source_i + 1].locked:
                                        for bsp in reversed(mv_blks):
                                            rep_d[source_i + 1].parts.insert(0, bsp)
                                    else:
                                        rep_d[source_i].parts.extend(mv_blks)
                                    candidates_tool.append([st for st in rep_d if st.parts or st.locked])
                            for cand in candidates_tool:
                                if _commit_simulated_repair(cand, "Rung 2/3 tool-cone clearance repair"):
                                    work_steps = cand
                                    repair_iterations += 1
                                    sim_preroute_iters += 1
                                    rung2_moved += 1
                                    break
                if getattr(pr, "supported", True) is False:
                    source_i = next(
                        (s_i for s_i, st in enumerate(work_steps) if any(sp.unit_id == ui for sp in st.parts)),
                        None,
                    )
                    if source_i is not None and not work_steps[source_i].locked:
                        u_idx = idx_by_unit_id.get(ui)
                        support_neighbors = (
                            (set(holders[u_idx]) | set(adj.get(u_idx, [])))
                            if u_idx is not None
                            else set()
                        )
                        support_ids = {units_ordered[nb].id for nb in support_neighbors if 0 <= nb < len(units_ordered)}
                        later_support_i = max(
                            (
                                s_i
                                for s_i, st in enumerate(work_steps)
                                if s_i > source_i and any(sp.unit_id in support_ids for sp in st.parts)
                            ),
                            default=None,
                        )
                        candidate_targets = []
                        if later_support_i is not None:
                            candidate_targets.append(min(len(work_steps) - 1, later_support_i + 1))
                        candidate_targets.append(min(len(work_steps) - 1, source_i + 1))
                        moved_ok = False
                        for target in dict.fromkeys(candidate_targets):
                            if target == source_i or work_steps[target].locked:
                                continue
                            repaired = [st.model_copy(deep=True) for st in work_steps]
                            repaired_source = repaired[source_i]
                            repaired_part = next((sp for sp in repaired_source.parts if sp.unit_id == ui), None)
                            if repaired_part is not None:
                                repaired_source.parts.remove(repaired_part)
                                repaired[target].parts.insert(0, repaired_part)
                                if _commit_simulated_repair(repaired, "Rung 2 floating-part move"):
                                    work_steps = repaired
                                    repair_iterations += 1
                                    sim_preroute_iters += 1
                                    rung2_moved += 1
                                    moved_ok = True
                                    break
                        if not moved_ok:
                            cand_loose = [st.model_copy(deep=True) for st in work_steps]
                            cand_loose[source_i] = cand_loose[source_i].model_copy(
                                update={
                                    "requires_loose_fit": True,
                                    "gate_check": cand_loose[source_i].gate_check or "Temporary support / fixture required",
                                }
                            )
                            if _commit_simulated_repair(cand_loose, "Rung 2 loose-fit fallback"):
                                work_steps = cand_loose
                                repair_iterations += 1
                                sim_preroute_iters += 1
                if getattr(pr, "local_interference_mm", 0.0) > eff_tol:
                    rung3_skips.append(
                        f"{getattr(pr, 'part_no', ui)}: True physical interlock — group as subassembly or accept manual fit"
                    )

    safe_steps_before_generic = [st.model_copy(deep=True) for st in work_steps]

    def _step_index_map(cur_steps: list[AssemblyStep]) -> dict[int, int]:
        m: dict[int, int] = {}
        for s_i, st in enumerate(cur_steps):
            for sp in st.parts:
                ui = _u_idx_for_part(sp)
                if ui is not None:
                    m[ui] = s_i
        return m

    def _make_extra_step(part_objs: list[StepPart], tier_hint: int) -> AssemblyStep:
        short_title, base_note = _TIER_TITLES.get(tier_hint, _TIER_TITLES[TIER_INNER])
        return AssemblyStep(
            step_number=len(work_steps) + 1,
            title=f"Step {len(work_steps) + 1} - {short_title}",
            notes=f"PRELIMINARY: {base_note}",
            bom=[],
            parts=part_objs,
            source="auto",
            locked=False,
        )

    def _heal_directions(cur_steps: list[AssemblyStep]) -> tuple[int, int]:
        healed = 0
        locked_blocked = 0
        placed: set[int] = set()
        for st in cur_steps:
            if cancel_check and cancel_check():
                raise RuntimeError("Auto-fix cancelled by user.")
            prior_in_step: set[int] = set()
            st_indices: set[int] = set()
            for p_i, sp in enumerate(st.parts):
                if cancel_check and cancel_check():
                    raise RuntimeError("Auto-fix cancelled by user.")
                ui = _u_idx_for_part(sp)
                if ui is None:
                    continue
                st_indices.add(ui)
                obs = placed | prior_in_step
                cur_dir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                cn = float(np.linalg.norm(cur_dir))
                cur_dir = (cur_dir / cn) if cn > 1e-8 else geom.up_vec.copy()
                cur_blks = _find_blocking_obstacles_for_dir(
                    ui, cur_dir, obs, pts_list, unit_leaf_records, boxes,
                    geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=6,
                )
                if st.locked:
                    if len(cur_blks) > 0:
                        locked_blocked += 1
                    prior_in_step.add(ui)
                    continue
                if sp.manual_insertion or sp.explode_override:
                    prior_in_step.add(ui)
                    continue
                if len(cur_blks) > 0:
                    best_dir, is_free, best_cnt = _find_collision_free_dir(
                        ui, obs, pts_list, unit_leaf_records, centers,
                        geom.model_center, geom.model_diag, geom.up_vec, eff_tol,
                        mesh_cache, intersector_cache, principal_ax=principal_axes[ui],
                        unit_boxes=boxes, include_diagonals=True,
                    )
                    if is_free or best_cnt < len(cur_blks):
                        healed += 1
                        st.parts[p_i] = sp.model_copy(
                            update={
                                "remove_dir": [round(float(v), 4) for v in best_dir],
                                "collision_checked": True,
                                "collision_free": is_free,
                            }
                        )
                    else:
                        st.parts[p_i] = sp.model_copy(
                            update={"collision_checked": True, "collision_free": False}
                        )
                else:
                    st.parts[p_i] = sp.model_copy(
                        update={"collision_checked": True, "collision_free": True}
                    )
                prior_in_step.add(ui)
            placed.update(st_indices)
        return healed, locked_blocked

    # Pre-pass: ensure unlocked steps order parts internally so intra-step holders precede dependents
    intra_holder_sorted = 0
    for st in work_steps:
        if st.locked or len(st.parts) < 2:
            continue
        p_u_list = [(p_idx, sp, _u_idx_for_part(sp)) for p_idx, sp in enumerate(st.parts)]
        uid_in_step = {ui for _, _, ui in p_u_list if ui is not None}
        if not uid_in_step:
            continue
        # Only re-order if at least one part precedes its same-step holder
        seen_so_far: set[int] = set()
        needs_topo = False
        for _, _, ui in p_u_list:
            if ui is not None:
                later_holders = (holders[ui] & uid_in_step) - seen_so_far - {ui}
                if later_holders:
                    needs_topo = True
                    break
                seen_so_far.add(ui)
        if needs_topo:
            rem_items = list(p_u_list)
            placed_topo: set[int] = set()
            sorted_parts: list[StepPart] = []
            while rem_items:
                picked_i = next(
                    (
                        k
                        for k, (_, _, ui) in enumerate(rem_items)
                        if ui is None or not ((holders[ui] & uid_in_step) - placed_topo - {ui})
                    ),
                    0,
                )
                _, sp_pick, ui_pick = rem_items.pop(picked_i)
                sorted_parts.append(sp_pick)
                if ui_pick is not None:
                    placed_topo.add(ui_pick)
            if sorted_parts != st.parts:
                st.parts = sorted_parts
                intra_holder_sorted += 1

    # Rung 1: Vector heal
    h1, locked_blk_cnt = _heal_directions(work_steps)
    fixed_directions += h1

    # Rung 2: Hard-constraint repair (true gravity holders, load-bearing reachability, user precedence)
    for _pass in range(2):
        step_of_unit = _step_index_map(work_steps)
        moved_this_pass = False
        placed: set[int] = set()
        for s_i in range(len(work_steps)):
            st = work_steps[s_i]
            step_indices = {
                ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None
            }
            if st.locked:
                anchored_locked = _compute_anchored_units(placed | step_indices, holders, holds, geom, adj)
                for sp in st.parts:
                    ui = _u_idx_for_part(sp)
                    if ui is not None:
                        miss_lk = holders[ui] - placed - step_indices
                        if miss_lk or (placed and not geom.units[ui].is_grounded and ui not in anchored_locked):
                            rung2_skips.append(f"{sp.part_no} is in locked Step {s_i + 1}")
                placed.update(step_indices)
                continue

            anchored_avail = _compute_anchored_units(placed | step_indices, holders, holds, geom, adj)
            for p_i in range(len(st.parts) - 1, -1, -1):
                sp = st.parts[p_i]
                ui = _u_idx_for_part(sp)
                if ui is None:
                    continue
                if ui in grouped_members:
                    continue

                req_holders = holders[ui]
                is_sup_pool, missing, is_floating = _is_part_supported_in_pool(
                    ui, placed, step_indices - {ui}, anchored_avail, holders, geom, adj
                )
                if is_sup_pool:
                    continue

                latest_holder_step = max((step_of_unit.get(h, -1) for h in req_holders), default=-1)
                min_dep_step = min((step_of_unit[d] for d in holds[ui] if d in step_of_unit), default=len(work_steps))
                lower_bound = max(s_i + 1, latest_holder_step + 1) if missing else (s_i + 1)

                target_slot = next(
                    (
                        k
                        for k in range(lower_bound, min(len(work_steps), min_dep_step + 1))
                        if not work_steps[k].locked
                    ),
                    None,
                )
                if target_slot is not None and target_slot != s_i:
                    part_obj = st.parts.pop(p_i)
                    work_steps[target_slot].parts.append(part_obj)
                    step_of_unit[ui] = target_slot
                    reordered_parts += 1
                    rung2_moved += 1
                    moved_this_pass = True
                elif missing and any(
                    h in step_of_unit and work_steps[step_of_unit[h]].locked and step_of_unit[h] > s_i
                    for h in missing
                ):
                    rung2_skips.append(f"{sp.part_no}: holder sits inside a later locked step")
                elif min_dep_step < lower_bound:
                    rung2_skips.append(f"{sp.part_no}: hard holder/dependent constraint window is empty")

            for sp in st.parts:
                ui = _u_idx_for_part(sp)
                if ui is not None:
                    placed.add(ui)

        work_steps = [st for st in work_steps if len(st.parts) > 0]
        if not moved_this_pass:
            break
        h_extra, _ = _heal_directions(work_steps)
        fixed_directions += h_extra

    def _count_phys_issues(cand_steps: list[AssemblyStep]) -> tuple[int, int]:
        err_cnt = 0
        warn_cnt = 0
        pl_idx: set[int] = set()
        for cs in cand_steps:
            st_uids = {ui for sp in cs.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
            anc = _compute_anchored_units(pl_idx | st_uids, holders, holds, geom, adj)
            pr_step: set[int] = set()
            for sp in cs.parts:
                ui = _u_idx_for_part(sp)
                if ui is None:
                    continue
                rd = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                rn = float(np.linalg.norm(rd))
                rd = (rd / rn) if rn > 1e-8 else geom.up_vec.copy()
                is_sup, _mh, _flt, p_blks, i_blks = _check_part_feasibility(
                    ui, rd, pl_idx, pr_step, anc, holders, geom, pts_list, unit_leaf_records,
                    boxes, eff_tol, mesh_cache, intersector_cache, stop_after=1, adj=adj,
                )
                if not is_sup:
                    err_cnt += 1
                if (p_blks or i_blks) and not sp.manual_insertion:
                    warn_cnt += 1
                pr_step.add(ui)
            pl_idx.update(st_uids)
        return err_cnt, warn_cnt

    if cancel_check and cancel_check():
        raise RuntimeError("Auto-fix cancelled by user.")

    # Rung 3: Minimal closing-blocker deferral (search |B|=1 then |B|=2)
    r3_snapshot = [s.model_copy(deep=True) for s in work_steps]
    r3_before = _count_phys_issues(work_steps)
    step_of_unit = _step_index_map(work_steps)
    placed_prefix: set[int] = set()
    s_i = 0
    max_rung3_deferrals = 16
    while s_i < len(work_steps) and rung3_deferred < max_rung3_deferrals:
        if cancel_check and cancel_check():
            raise RuntimeError("Auto-fix cancelled by user.")
        st = work_steps[s_i]
        step_indices = {ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
        if st.locked:
            placed_prefix.update(step_indices)
            s_i += 1
            continue

        deferred_here = False
        for p_i, sp in enumerate(st.parts):
            ui = _u_idx_for_part(sp)
            if ui is None or sp.collision_free or sp.manual_insertion or ui in grouped_members:
                continue

            cur_dir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
            cn = float(np.linalg.norm(cur_dir))
            cur_dir = (cur_dir / cn) if cn > 1e-8 else geom.up_vec.copy()
            blks = _find_blocking_obstacles_for_dir(
                ui, cur_dir, placed_prefix, pts_list, unit_leaf_records, boxes,
                geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=6,
            )
            early_blks = [b for b in blks if b in step_of_unit and step_of_unit[b] < s_i]
            if not early_blks:
                continue

            locked_blks = [units_ordered[b].part_no for b in early_blks if work_steps[step_of_unit[b]].locked]
            if locked_blks:
                rung3_skips.append(f"{sp.part_no} blocked by locked {', '.join(locked_blks[:2])}")

            unlocked_blks = [
                b for b in early_blks
                if not work_steps[step_of_unit[b]].locked and b not in grouped_members
            ]
            if not unlocked_blks:
                continue

            chosen_subset: Optional[tuple[int, ...]] = None
            chosen_ui_dir: Optional[np.ndarray] = None
            chosen_target_slot: Optional[int] = None
            chosen_insert_new = False
            chosen_blk_dirs: dict[int, np.ndarray] = {}

            for r_size in (1, 2):
                if len(unlocked_blks) < r_size or chosen_subset is not None:
                    break
                for cand_b in itertools.combinations(unlocked_blks[:6], r_size):
                    b_set = set(cand_b)
                    # Check ui stays free AND anchored without b_set
                    prior_without_b = placed_prefix - b_set
                    ui_anchored_pool = prior_without_b | step_indices
                    ui_anchored = _compute_anchored_units(ui_anchored_pool, holders, holds, geom, adj)
                    if geom.units[ui].is_grounded or (not (holders[ui] - ui_anchored_pool) and (not placed_prefix or ui in ui_anchored)):
                        pass
                    else:
                        continue

                    new_ui_dir, ui_now_free, _ = _find_collision_free_dir(
                        ui, prior_without_b, pts_list, unit_leaf_records, centers,
                        geom.model_center, geom.model_diag, geom.up_vec, eff_tol,
                        mesh_cache, intersector_cache, principal_ax=principal_axes[ui],
                        unit_boxes=boxes, include_diagonals=True,
                    )
                    if not ui_now_free:
                        continue

                    # Verify every b in b_set has no dependent in [s_b .. s_i] that blocks deferral past s_i
                    dep_min_step = len(work_steps)
                    bad_dep = False
                    for b in cand_b:
                        for d in holds[b]:
                            if d == ui:
                                bad_dep = True
                                break
                            ds = step_of_unit.get(d)
                            if ds is not None and ds <= s_i:
                                bad_dep = True
                                break
                            if ds is not None and ds < dep_min_step:
                                dep_min_step = ds
                        if bad_dep:
                            break
                    if bad_dep:
                        continue

                    # Candidate destination after s_i: unlocked step in (s_i+1 .. dep_min_step-1), or insert right after s_i
                    slot_options: list[tuple[int, bool]] = [
                        (k, False)
                        for k in range(s_i + 1, min(len(work_steps), dep_min_step))
                        if not work_steps[k].locked
                    ]
                    slot_options.append((s_i + 1, True))

                    for tgt_slot, is_insert in slot_options:
                        # Build virtual placed before tgt_slot (excluding b_set moved to tgt_slot)
                        virt_prior = set()
                        for kk in range(tgt_slot):
                            for pp in work_steps[kk].parts:
                                p_idx = _u_idx_for_part(pp)
                                if p_idx is not None and p_idx not in b_set:
                                    virt_prior.add(p_idx)
                        virt_pool = virt_prior | b_set
                        virt_anchored = _compute_anchored_units(virt_pool, holders, holds, geom, adj)

                        # Gap 2: Verify intermediate steps between earliest `b` and `tgt_slot` stay grounded-anchored without `b_set`
                        earliest_bs = min(step_of_unit[b] for b in cand_b)
                        inter_ok = True
                        run_mid = {
                            _u_idx_for_part(pp)
                            for prev_k in range(earliest_bs)
                            for pp in work_steps[prev_k].parts
                            if _u_idx_for_part(pp) is not None and _u_idx_for_part(pp) not in b_set
                        }
                        for mid_k in range(earliest_bs, tgt_slot):
                            mid_uids = {
                                _u_idx_for_part(pp)
                                for pp in work_steps[mid_k].parts
                                if _u_idx_for_part(pp) is not None and _u_idx_for_part(pp) not in b_set
                            }
                            run_mid.update(mid_uids)
                            if mid_uids:
                                mid_anch = _compute_anchored_units(run_mid, holders, holds, geom, adj)
                                if not mid_uids.issubset(mid_anch):
                                    inter_ok = False
                                    break
                        if not inter_ok:
                            continue

                        all_b_valid = True
                        b_dirs_tmp: dict[int, np.ndarray] = {}
                        obs_running = set(virt_prior)
                        for b in cand_b:
                            missing_bh = holders[b] - virt_pool
                            b_float = bool(virt_prior and not geom.units[b].is_grounded and b not in virt_anchored)
                            if missing_bh or b_float:
                                all_b_valid = False
                                break
                            bd, b_free, _ = _find_collision_free_dir(
                                b, obs_running, pts_list, unit_leaf_records, centers,
                                geom.model_center, geom.model_diag, geom.up_vec, eff_tol,
                                mesh_cache, intersector_cache, principal_ax=principal_axes[b],
                                unit_boxes=boxes, include_diagonals=True,
                            )
                            if not b_free:
                                all_b_valid = False
                                break
                            b_dirs_tmp[b] = bd
                            obs_running.add(b)
                        if all_b_valid:
                            chosen_subset = cand_b
                            chosen_ui_dir = new_ui_dir
                            chosen_target_slot = tgt_slot
                            chosen_insert_new = is_insert
                            chosen_blk_dirs = b_dirs_tmp
                            break
                    if chosen_subset is not None:
                        break

            if chosen_subset is not None and chosen_ui_dir is not None and chosen_target_slot is not None:
                # Extract chosen blockers from their earlier steps
                moved_objs: list[StepPart] = []
                b_set = set(chosen_subset)
                for b in chosen_subset:
                    bs = step_of_unit[b]
                    for idx_p in range(len(work_steps[bs].parts) - 1, -1, -1):
                        cand_sp = work_steps[bs].parts[idx_p]
                        if _u_idx_for_part(cand_sp) == b:
                            popped = work_steps[bs].parts.pop(idx_p)
                            moved_objs.append(
                                popped.model_copy(
                                    update={
                                        "remove_dir": [round(float(v), 4) for v in chosen_blk_dirs[b]],
                                        "collision_checked": True,
                                        "collision_free": True,
                                    }
                                )
                            )
                            break

                st.parts[p_i] = sp.model_copy(
                    update={
                        "remove_dir": [round(float(v), 4) for v in chosen_ui_dir],
                        "collision_checked": True,
                        "collision_free": True,
                    }
                )
                if chosen_insert_new:
                    new_step = _make_extra_step(moved_objs, tiers[chosen_subset[0]]).model_copy(
                        update={
                            "operation": "close",
                            "sub_operations": ["close", "torque"],
                            "station": "Frame jig" if tiers[chosen_subset[0]] <= TIER_DECK else "Final assembly",
                            "joint_state": "final",
                            "gate_check": "Squareness",
                            "reason": f"Closing part deferred so {sp.part_no} can enter",
                        }
                    )
                    work_steps.insert(chosen_target_slot, new_step)
                else:
                    work_steps[chosen_target_slot].parts.extend(moved_objs)
                    work_steps[chosen_target_slot].operation = "close"
                    work_steps[chosen_target_slot].sub_operations = ["close", "torque"]
                    work_steps[chosen_target_slot].joint_state = "final"
                    work_steps[chosen_target_slot].gate_check = work_steps[chosen_target_slot].gate_check or "Squareness"
                    work_steps[chosen_target_slot].reason = f"Closing part deferred so {sp.part_no} can enter"

                # Mark unlocked intermediate frame/trapped steps as fit_loose until the deferred closure
                for lf_idx in range(1, min(s_i + 1, chosen_target_slot)):
                    ws_lf = work_steps[lf_idx]
                    if not ws_lf.locked and ws_lf.operation == "place":
                        ws_lf.operation = "fit_loose"
                        ws_lf.joint_state = "loose"
                        ws_lf.reason = ws_lf.reason or f"Keep loose until {units_ordered[chosen_subset[0]].part_no} closes"

                work_steps = [ws for ws in work_steps if len(ws.parts) > 0]
                step_of_unit = _step_index_map(work_steps)
                rung3_deferred += len(moved_objs)
                reordered_parts += len(moved_objs)
                deferred_here = True
                break
            elif not locked_blks:
                rung3_skips.append(
                    f"{sp.part_no}: deferring {'/'.join(units_ordered[b].part_no for b in unlocked_blks[:2])} broke support or did not clear path"
                )

        if deferred_here:
            # Recompute prefix cleanly after structural shift
            placed_prefix = set()
            s_i = 0
            continue
        placed_prefix.update(step_indices)
        s_i += 1

    if rung3_deferred > 0:
        r3_after = _count_phys_issues(work_steps)
        if r3_after >= r3_before:
            work_steps = r3_snapshot
            rung3_skips.append(f"Rolled back {rung3_deferred} deferral(s) because physical issues did not decrease ({r3_before} -> {r3_after})")
            rung3_deferred = 0

    if cancel_check and cancel_check():
        raise RuntimeError("Auto-fix cancelled by user.")

    # Rung 4: Intra-step sibling conflict resolution (reorder within step or split to consecutive unlocked step)
    def _count_intra_issues(cur_steps: list[AssemblyStep]) -> int:
        cnt = 0
        for wst in cur_steps:
            prior_s: set[int] = set()
            for wsp in wst.parts:
                wui = _u_idx_for_part(wsp)
                if wui is None:
                    continue
                if not wsp.manual_insertion and prior_s:
                    wd = np.array(wsp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                    wn = float(np.linalg.norm(wd))
                    wd = (wd / wn) if wn > 1e-8 else geom.up_vec.copy()
                    if _find_blocking_obstacles_for_dir(
                        wui, wd, prior_s, pts_list, unit_leaf_records, boxes,
                        geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                    ):
                        cnt += 1
                prior_s.add(wui)
        return cnt

    r4_snapshot = [s.model_copy(deep=True) for s in work_steps]
    r4_before = _count_phys_issues(work_steps)
    r4_intra_before = _count_intra_issues(work_steps)
    placed_r4: set[int] = set()
    s_i = 0
    while s_i < len(work_steps):
        st = work_steps[s_i]
        step_indices = {ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
        if st.locked:
            placed_r4.update(step_indices)
            s_i += 1
            continue

        prior_in_step: list[int] = []
        split_out: list[StepPart] = []
        changed_step = False
        new_order: list[StepPart] = []

        for sp in st.parts:
            ui = _u_idx_for_part(sp)
            if ui is None or sp.manual_insertion:
                new_order.append(sp)
                if ui is not None:
                    prior_in_step.append(ui)
                continue
            cur_dir = np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
            cn = float(np.linalg.norm(cur_dir))
            cur_dir = (cur_dir / cn) if cn > 1e-8 else geom.up_vec.copy()
            intra_blks = _find_blocking_obstacles_for_dir(
                ui, cur_dir, set(prior_in_step), pts_list, unit_leaf_records, boxes,
                geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=3,
            )
            if not intra_blks:
                new_order.append(sp)
                prior_in_step.append(ui)
                continue

            # Try placing `sp` *before* earliest hitting sibling inside `new_order` if holders allow and reverse is clear
            hit_pos = next((k for k, prev_sp in enumerate(new_order) if _u_idx_for_part(prev_sp) in intra_blks), None)
            swapped_clean = False
            if hit_pos is not None:
                displaced_uids = {_u_idx_for_part(x) for x in new_order[hit_pos:] if _u_idx_for_part(x) is not None}
                if not (holders[ui] & displaced_uids):
                    # Verify ui is clear before hit_pos AND displaced siblings don't hit ui
                    obs_before_hit = placed_r4 | {_u_idx_for_part(x) for x in new_order[:hit_pos] if _u_idx_for_part(x) is not None}
                    ui_blks_early = _find_blocking_obstacles_for_dir(
                        ui, cur_dir, obs_before_hit, pts_list, unit_leaf_records, boxes,
                        geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                    )
                    if not ui_blks_early:
                        disp_ok = True
                        for x in new_order[hit_pos:]:
                            xu = _u_idx_for_part(x)
                            if xu is None:
                                continue
                            xd_raw = np.array(x.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
                            xd_norm = float(np.linalg.norm(xd_raw))
                            xd = (xd_raw / xd_norm) if xd_norm > 1e-8 else geom.up_vec.copy()
                            if _find_blocking_obstacles_for_dir(
                                xu, xd, {ui}, pts_list, unit_leaf_records, boxes,
                                geom.model_diag, eff_tol, mesh_cache, intersector_cache, stop_after=1,
                            ):
                                disp_ok = False
                                break
                        if disp_ok:
                            new_order.insert(hit_pos, sp)
                            prior_in_step.append(ui)
                            rung4_resolved += 1
                            changed_step = True
                            swapped_clean = True
            if not swapped_clean:
                if ui in grouped_members:
                    new_order.append(sp)
                    prior_in_step.append(ui)
                    rung4_skips.append(f"{sp.part_no}: keep-together constraint prevents splitting sibling conflict")
                else:
                    # Prefer deferring conflicting earlier sibling(s) after `sp` when none holds `ui`
                    blk_siblings = [x for x in new_order if _u_idx_for_part(x) in intra_blks]
                    blk_uids = {_u_idx_for_part(x) for x in blk_siblings if _u_idx_for_part(x) is not None}
                    can_defer_blks = (
                        bool(blk_siblings)
                        and not (holders[ui] & blk_uids)
                        and not any((holds[bu] & step_indices) or (bu in grouped_members) for bu in blk_uids)
                    )
                    if can_defer_blks:
                        new_order = [x for x in new_order if x not in blk_siblings]
                        prior_in_step = [x_ui for x_ui in prior_in_step if x_ui not in blk_uids]
                        new_order.append(sp)
                        prior_in_step.append(ui)
                        split_out.extend(blk_siblings)
                        rung4_resolved += 1
                        changed_step = True
                    elif not (holds[ui] & step_indices):
                        split_out.append(sp)
                        rung4_resolved += 1
                        changed_step = True
                    else:
                        new_order.append(sp)
                        prior_in_step.append(ui)
                        rung4_skips.append(f"{sp.part_no}: sibling support prevented automatic step split")

        st.parts = new_order
        if split_out:
            next_unlocked = s_i + 1 if (s_i + 1 < len(work_steps) and not work_steps[s_i + 1].locked) else None
            if next_unlocked is not None:
                work_steps[next_unlocked].parts = split_out + work_steps[next_unlocked].parts
            else:
                first_ui = _u_idx_for_part(split_out[0])
                work_steps.insert(s_i + 1, _make_extra_step(split_out, tiers[first_ui] if first_ui is not None else TIER_INNER))
        if changed_step:
            work_steps = [ws for ws in work_steps if len(ws.parts) > 0]
        for sp in st.parts:
            ui = _u_idx_for_part(sp)
            if ui is not None:
                placed_r4.add(ui)
        s_i += 1

    if rung4_resolved > 0:
        r4_after = _count_phys_issues(work_steps)
        r4_intra_after = _count_intra_issues(work_steps)
        if r4_after > r4_before or (r4_after == r4_before and r4_intra_after >= r4_intra_before):
            work_steps = r4_snapshot
            rung4_skips.append(f"Rolled back {rung4_resolved} intra-step change(s) because issues did not decrease ({r4_before} -> {r4_after}, intra {r4_intra_before} -> {r4_intra_after})")
            rung4_resolved = 0

    # Re-run fast vector heal after Rungs 3-4 before checking Rung 5
    h_post, _ = _heal_directions(work_steps)
    fixed_directions += h_post

    # Rung 7: 2-segment / angled escape route hints (`manual_reason`) for remaining blocked parts
    if include_two_segment:
        placed_r5: set[int] = set()
        for st in work_steps:
            prior_in_step: set[int] = set()
            step_indices = {ui for sp in st.parts for ui in [_u_idx_for_part(sp)] if ui is not None}
            if not st.locked:
                for p_i, sp in enumerate(st.parts):
                    if cancel_check and cancel_check():
                        raise RuntimeError("Auto-fix cancelled by user.")
                    ui = _u_idx_for_part(sp)
                    if ui is None:
                        continue
                    if not sp.collision_free and not sp.manual_insertion:
                        hint = _find_two_segment_escape(
                            ui,
                            placed_r5 | prior_in_step,
                            pts_list,
                            unit_leaf_records,
                            boxes,
                            geom.model_diag,
                            eff_tol,
                            mesh_cache,
                            intersector_cache,
                        )
                        if hint and hint != sp.manual_reason:
                            st.parts[p_i] = sp.model_copy(update={"manual_reason": hint})
                            rung5_proposed += 1
                    prior_in_step.add(ui)
            placed_r5.update(step_indices)

    # Refresh step numbers, titles (if unlocked auto-inserted), BOM counts, and safe explode distances
    placed_boxes_all: list[tuple[np.ndarray, np.ndarray]] = []
    for idx_st, st in enumerate(work_steps, start=1):
        st.step_number = idx_st
        if not st.locked and st.title and " - " in st.title and st.title.startswith("Step "):
            suffix_t = st.title.split(" - ", 1)[1]
            st.title = f"Step {idx_st} - {suffix_t}"

        bom_map: dict[tuple[str, str], dict] = {}
        group = []
        for sp in st.parts:
            ui = _u_idx_for_part(sp)
            u_node = units_ordered[ui] if ui is not None else None
            key = (sp.part_no or sp.step_name, sp.step_name)
            if key not in bom_map:
                bom_map[key] = {
                    "part_no": sp.part_no or sp.step_name,
                    "qty": 0,
                    "step_name": sp.step_name,
                    "node_type": "subassembly" if (sp.node_type == "subassembly") else "part",
                    "volume_mm3": round(float(u_node.volume_mm3), 3) if u_node is not None else 0.0,
                }
            bom_map[key]["qty"] += 1
            if ui is not None:
                group.append((ui, np.array(sp.remove_dir or [0.0, 1.0, 0.0], dtype=np.float64), bool(sp.collision_free)))

        if not st.locked:
            from ..models import BomLine as _BomLine
            st.bom = [_BomLine(**v) for v in bom_map.values()]
        if not st.locked and len(group) == len(st.parts) and len(group) > 0:
            new_dists = _compute_step_explode_distances(group, boxes, placed_boxes_all, geom.model_diag, eff_tol)
            for p_i, dist in enumerate(new_dists):
                if not st.parts[p_i].explode_override:
                    st.parts[p_i].explode_dist = dist
        for sp in st.parts:
            ui = _u_idx_for_part(sp)
            if ui is not None:
                placed_boxes_all.append(boxes[ui])

    val = _get_val(work_steps)
    if _sequence_signature(work_steps) != _sequence_signature(safe_steps_before_generic):
        if repair_iterations >= MAX_REPAIR_ITERS:
            iteration_cap_hit = True
            rung3_skips.append(
                f"Repair iteration limit ({MAX_REPAIR_ITERS}) reached; final candidate was not committed."
            )
            work_steps = safe_steps_before_generic
            val = _get_val(work_steps)
        else:
            try:
                from ..simulator import compute_step_state_hash, simulate_sequence

                effective_settings = settings or ProjectSettings()
                candidate_locked_snapshot = [
                    json.dumps(st.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
                    for st in work_steps
                    if st.locked
                ]
                if candidate_locked_snapshot != locked_step_snapshot:
                    locked_titles = [
                        st.title or f"Step {st.step_number}"
                        for st in work_steps
                        if st.locked
                    ]
                    blocked_locked_steps.update(locked_titles)
                    rung3_skips.append(
                        f"Final repair blocked because locked step {', '.join(locked_titles[:2]) or '(unnamed)'} changed."
                    )
                    work_steps = safe_steps_before_generic
                    val = _get_val(work_steps)
                else:
                    baseline_hash = compute_step_state_hash(tree, safe_steps_before_generic, effective_settings)
                    baseline_report = cur_repair_report
                    if baseline_report is None or baseline_report.step_state_hash != baseline_hash:
                        baseline_report = simulate_sequence(
                            tree,
                            cache_dir,
                            file_hash,
                            glb_files,
                            safe_steps_before_generic,
                            settings=effective_settings,
                            state_source="live_request",
                            cancel_check=cancel_check,
                        )
                    candidate_report = simulate_sequence(
                        tree,
                        cache_dir,
                        file_hash,
                        glb_files,
                        work_steps,
                        settings=effective_settings,
                        state_source="live_request",
                        cancel_check=cancel_check,
                    )
                    baseline_validation = _get_val(safe_steps_before_generic)
                    if (
                        baseline_report.step_state_hash != baseline_hash
                        or candidate_report.step_state_hash
                        != compute_step_state_hash(tree, work_steps, effective_settings)
                        or not _repair_quality_is_acceptable(
                            int(baseline_report.red_count),
                            int(baseline_report.amber_count),
                            int(baseline_validation.get("unresolved_count", 0)),
                            int(candidate_report.red_count),
                            int(candidate_report.amber_count),
                            int(val.get("unresolved_count", 0)),
                        )
                    ):
                        msg = (
                            "Final repair rolled back after simulation: Red, Amber, or unresolved root issues did not meet the safe-improvement rule."
                        )
                        rung3_skips.append(msg)
                        if int(candidate_report.amber_count) > int(baseline_report.amber_count):
                            rejected_amber_repairs.append(
                                f"final_repair: amber {int(baseline_report.amber_count)}->{int(candidate_report.amber_count)}"
                            )
                        work_steps = safe_steps_before_generic
                        val = _get_val(work_steps)
                    else:
                        cur_repair_report = candidate_report
                        repair_iterations += 1
            except Exception as exc:
                if cancel_check and cancel_check():
                    raise
                rung3_skips.append(f"Final repair rolled back because simulation could not verify it: {exc}")
                work_steps = safe_steps_before_generic
                val = _get_val(work_steps)

    # Rung 6: Build transparent escalation summary covering every rung that ran
    rung_summary: list[str] = [
        f"Rung 1 (Vector heal): updated {fixed_directions} vector(s)"
        + (f" ({locked_blk_cnt} in locked steps skipped)" if locked_blk_cnt else "."),
        f"Rung 2 (Support repair): moved {rung2_moved} part(s)"
        + (f" — {'; '.join(dict.fromkeys(rung2_skips[:2]))}" if rung2_skips else "."),
        f"Rung 3 (Defer blockers): deferred {rung3_deferred} closing blocker(s)"
        + (f" — {'; '.join(dict.fromkeys(rung3_skips[:2]))}" if rung3_skips else "."),
        f"Rung 4 (Intra-step split): resolved {rung4_resolved} same-step conflict(s)"
        + (f" — {'; '.join(dict.fromkeys(rung4_skips[:2]))}" if rung4_skips else "."),
        f"Rung 5 (2-segment paths): proposed {rung5_proposed} angled fit route(s).",
    ]
    rem_unres = int(val.get("unresolved_count", 0))
    acc_manual = int(val.get("accepted_manual_count", 0))
    if rem_unres == 0:
        rung_summary.append(
            f"Rung 6 (Complete): 0 unresolved root issues"
            + (f" ({acc_manual} manual insertion(s) accepted)." if acc_manual else ".")
        )
    else:
        rung_summary.append(
            f"Rung 6 (Review needed): {rem_unres} unresolved root issue(s) remain — inspect in 3D, edit order, or click Accept Manual."
        )
    if iteration_cap_hit:
        rung_summary.append(
            f"Auto-Fix stopped at the {MAX_REPAIR_ITERS}-repair verification cap; remaining candidates need review."
        )
    if blocked_locked_steps:
        rung_summary.append(
            f"Repairs blocked by locked step(s): {', '.join(sorted(blocked_locked_steps))}."
        )
    if rung3_skips:
        rung_summary.append("Review: " + "; ".join(dict.fromkeys(rung3_skips[:3])))
    if rejected_amber_repairs:
        rung_summary.append(
            f"Rejected {len(rejected_amber_repairs)} repair(s) under Amber budget (cap={MAX_ADDED_AMBER_FINDINGS}): "
            + "; ".join(dict.fromkeys(rejected_amber_repairs[:3]))
        )

    return {
        "steps": val["steps"],
        "fixed_directions": fixed_directions,
        "reordered_parts": reordered_parts,
        "support_warnings": val["support_warnings"],
        "interlock_warnings": val["interlock_warnings"],
        "reachable_next_unit_ids": val["reachable_next_unit_ids"],
        "diagnostics": val["diagnostics"],
        "raw_warnings_count": val["raw_warnings_count"],
        "accepted_manual_count": val["accepted_manual_count"],
        "unresolved_count": val["unresolved_count"],
        "repair_iterations": repair_iterations,
        "iteration_cap_hit": iteration_cap_hit,
        "rejected_amber_repairs": rejected_amber_repairs,
        "blocked_locked_steps": sorted(blocked_locked_steps),
        "rung_summary": rung_summary,
        "joints": val.get("joints", []),
        "joints_confirmed_count": val.get("joints_confirmed_count", 0),
        "joints_total_count": val.get("joints_total_count", 0),
        "effort_metrics": val.get("effort_metrics", {}),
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
    allow_empty_obstacles: bool = False,
) -> dict:
    """Fast real-time collision check for a single unit vector used by the 3D Explode Arrow Gizmo (prior + same-step)."""
    eff_tol = float(settings.tolerance_mm) if settings else 2.0
    eff_up = up_axis or (settings.up_axis if settings else "+Y")
    suppressed = set(settings.suppressed_leaf_ids) if settings else set()
    all_units = [u for u in tree.children if not ({l.id for l in _collect_leaves(u)}.issubset(suppressed))]
    top_ids = {u.id for u in all_units}
    if unit_id not in top_ids:
        leaf_units = [l for l in _collect_leaves(tree) if l.id not in suppressed]
        if any(l.id == unit_id for l in leaf_units):
            all_units = leaf_units
    if not all_units:
        all_units = list(tree.children)

    units_ordered, ctx = _get_cached_solver_context(
        all_units, cache_dir, file_hash, glb_files, eff_tol, eff_up
    )
    mesh_cache, intersector_cache, boxes, _c, geom, _adj, _eb, _en, pts_list, unit_leaf_records, _pax = ctx
    idx_by_unit_id = {u.id: i for i, u in enumerate(units_ordered)}
    u_idx = idx_by_unit_id.get(unit_id)
    if u_idx is None:
        return {"collision_free": True, "blocking_part_nos": [], "blocking_unit_ids": []}

    rdir = np.array(remove_dir or [0.0, 1.0, 0.0], dtype=np.float64)
    rn = float(np.linalg.norm(rdir))
    rdir = (rdir / rn) if rn > 1e-8 else _up_vector(eff_up)

    if obstacle_unit_ids:
        obs_set = {idx_by_unit_id[oid] for oid in obstacle_unit_ids if oid in idx_by_unit_id and oid != unit_id}
    elif allow_empty_obstacles:
        return {"collision_free": True, "blocking_part_nos": [], "blocking_unit_ids": []}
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
        "blocking_unit_ids": [units_ordered[b].id for b in blockers],
    }

