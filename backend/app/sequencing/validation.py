"""Manual sequence validation, physical feasibility checks, root-cause triage, and single-part path checking."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import numpy as np
import trimesh

from ..models import (
    AssemblyNode,
    AssemblyStep,
    JointSpec,
    ProjectSettings,
    StepPart,
    UpAxisChoice,
)
from ..sequence_scorer import score_candidate
from .classifiers import _classify_all_units, _detect_joints_from_geometry, _identify_fastener_hosts, _select_base_anchor
from .core import (
    _AssemblyGeomSummary,
    _collect_leaves,
    _compute_anchored_units,
    _compute_effort_metrics,
    _find_blocking_obstacles_for_dir,
    _get_cached_solver_context,
    _manual_insertion_fingerprint,
    _resolve_units_for_steps,
    _sequence_coverage,
    _up_vector,
)
from .dag import (
    _apply_constraints_safe,
    _build_blocking_graph,
    _build_support_dag,
    build_precedence_dag,
    topological_linearize_dag,
)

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
    joint_by_fastener_uid: dict[str, JointSpec] = {}
    for j in joints:
        for fid in [j.fastener_unit_id, *list(getattr(j, "fastener_unit_ids", []) or [])]:
            if fid and fid not in joint_by_fastener_uid:
                joint_by_fastener_uid[fid] = j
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

        working_pairs = raw_pairs if st.locked else _order_step_parts_if_valid(raw_pairs, step_indices)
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
                    required_hosts = [h for h in [jnt.host_unit_id, *list(jnt.mate_unit_ids or [])] if h]
                    missing_joint_hosts = [
                        h for h in required_hosts
                        if (h_idx := idx_by_unit_id.get(h)) is not None and h_idx not in (placed_indices | prior_in_step)
                    ]
                    if missing_joint_hosts:
                        raw_diags.append({
                            "severity": "error" if jnt.confirmed else "info",
                            "step_number": st_num,
                            "unit_id": sp.unit_id,
                            "part_no": sp.part_no,
                            "kind": "joint",
                            "confidence": "confirmed" if jnt.confirmed else "guessed",
                            "blocked_by": [jnt.host_part_no or missing_joint_hosts[0]],
                            "blocked_by_ids": missing_joint_hosts,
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

