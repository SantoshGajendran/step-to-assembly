"""Sequencing submodule: step_builder."""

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

from .core import TIER_BASE, TIER_DOOR, TIER_INNER, _TIER_ROLE_LABELS, _TIER_TITLES, _bbox_corners, _boxes_overlap, _collect_leaves, _find_blocking_obstacles_for_dir


def _auto_step_name_and_notes(
    step_num: int,
    tier: int,
    any_blocked: bool = False,
) -> tuple[str, str]:
    """Generate descriptive step title & notes purely from geometric structural tier."""
    short_title, base_note = _TIER_TITLES.get(tier, _TIER_TITLES[TIER_INNER])
    title = f"Step {step_num} - {short_title}"
    notes = f"PRELIMINARY: {base_note}"
    if any_blocked:
        notes += " [Warning: clearance interlock detected; verify installation path.]"
    return title, notes


def _compute_step_explode_distances(
    group: list[tuple[int, np.ndarray, bool]],
    boxes: list[tuple[np.ndarray, np.ndarray]],
    placed_boxes: list[tuple[np.ndarray, np.ndarray]],
    model_diag: float,
    tolerance_mm: float,
) -> list[float]:
    """
    Compute non-overlapping explode distances for parts in a step so each part clears
    previously placed geometry along `remove_dir` and never overlaps sibling parts in the step.
    """
    base_margin = max(tolerance_mm * 2.0, 0.12 * model_diag)
    placed_corners = (
        np.vstack([_bbox_corners(b0, b1) for b0, b1 in placed_boxes]) if placed_boxes else None
    )
    step_exploded_boxes: list[tuple[np.ndarray, np.ndarray]] = []
    dists: list[float] = []

    for idx, rdir, _ in group:
        bmin, bmax = boxes[idx]
        p_corners = _bbox_corners(bmin, bmax)
        p_proj = p_corners @ rdir
        p_min_p, p_max_p = float(p_proj.min()), float(p_proj.max())

        if placed_corners is None:
            dist = max(tolerance_mm * 2.0, 0.08 * model_diag)
        else:
            env_max = float((placed_corners @ rdir).max())
            clearance = max(0.0, env_max - p_min_p)
            dist = min(clearance + base_margin, 0.45 * model_diag)
            dist = max(dist, base_margin)

        # Shift outward along rdir if this exploded box overlaps any placed or sibling exploded box
        for _ in range(len(step_exploded_boxes) + 2):
            eb0 = bmin + dist * rdir
            eb1 = bmax + dist * rdir
            conflict = None
            for sb0, sb1 in step_exploded_boxes:
                if _boxes_overlap(eb0, eb1, sb0, sb1, tolerance_mm):
                    conflict = (sb0, sb1)
                    break
            if conflict is None:
                for pb0, pb1 in placed_boxes:
                    if _boxes_overlap(eb0, eb1, pb0, pb1, tolerance_mm * 0.5):
                        conflict = (pb0, pb1)
                        break
            if conflict is None:
                break
            c_proj = float((_bbox_corners(conflict[0], conflict[1]) @ rdir).max())
            needed = (c_proj - p_min_p) + tolerance_mm * 2.0
            if needed <= dist + 1e-3:
                dist += max(tolerance_mm * 2.0, (p_max_p - p_min_p) * 0.5 + tolerance_mm)
            else:
                dist = needed

        dist = round(max(tolerance_mm, dist), 1)
        step_exploded_boxes.append((bmin + dist * rdir, bmax + dist * rdir))
        dists.append(dist)

    return dists


def _partition_assembly_steps(
    assembly_order: list[tuple[int, np.ndarray, bool]],
    tiers: list[int],
    min_parts_per_step: int,
    max_parts_per_step: int,
) -> list[list[tuple[int, np.ndarray, bool]]]:
    """
    Partition an ordered assembly sequence into steps that:
      - Preserve strict tier-monotone order with zero backtracking.
      - Respect [min_parts_per_step, max_parts_per_step] whenever total parts permit.
      - Split large tiers balancedly so no tiny 1-2 part tail steps bloat PDF output.
    """
    if not assembly_order:
        return []
    step_max = max(1, int(max_parts_per_step))
    step_min = max(1, min(int(min_parts_per_step), step_max))

    # Build contiguous runs grouped by tier
    runs: list[list[tuple[int, np.ndarray, bool]]] = []
    cur_tier: Optional[int] = None
    for item in assembly_order:
        t = tiers[item[0]]
        if not runs or t != cur_tier:
            runs.append([item])
            cur_tier = t
        else:
            runs[-1].append(item)

    # Coalesce runs smaller than step_min (when total items >= step_min) while preserving order
    if len(assembly_order) >= step_min:
        changed = True
        while changed and len(runs) > 1:
            changed = False
            for idx in range(len(runs)):
                if len(runs[idx]) >= step_min:
                    continue
                need = step_min - len(runs[idx])
                if idx == 0:
                    nxt = runs[1]
                    if len(nxt) >= step_min + need:
                        runs[0].extend(nxt[:need])
                        del nxt[:need]
                    else:
                        runs[0].extend(nxt)
                        runs.pop(1)
                    changed = True
                    break
                if idx == len(runs) - 1:
                    prv = runs[-2]
                    if len(prv) >= step_min + need:
                        runs[-1] = prv[-need:] + runs[-1]
                        del prv[-need:]
                    else:
                        prv.extend(runs[-1])
                        runs.pop()
                    changed = True
                    break
                prv, nxt = runs[idx - 1], runs[idx + 1]
                if len(prv) + len(runs[idx]) <= step_max:
                    prv.extend(runs[idx])
                    runs.pop(idx)
                elif len(runs[idx]) + len(nxt) <= step_max:
                    runs[idx].extend(nxt)
                    runs.pop(idx + 1)
                elif len(nxt) >= step_min + need:
                    runs[idx].extend(nxt[:need])
                    del nxt[:need]
                elif len(prv) >= step_min + need:
                    runs[idx] = prv[-need:] + runs[idx]
                    del prv[-need:]
                else:
                    prv.extend(runs[idx])
                    runs.pop(idx)
                changed = True
                break

    # Balanced split for runs exceeding step_max so every step stays in [step_min, step_max]
    steps_indices: list[list[tuple[int, np.ndarray, bool]]] = []
    for run in runs:
        total = len(run)
        if total <= step_max:
            if total >= step_min * 2:
                pos = 0
                num_chunks = 2
                base_sz, rem = divmod(total, num_chunks)
                for c_idx in range(num_chunks):
                    sz = base_sz + (1 if c_idx < rem else 0)
                    steps_indices.append(run[pos:pos + sz])
                    pos += sz
            else:
                steps_indices.append(run)
            continue
        num_chunks = math.ceil(total / step_max)
        base_sz, rem = divmod(total, num_chunks)
        pos = 0
        for c_idx in range(num_chunks):
            sz = base_sz + (1 if c_idx < rem else 0)
            steps_indices.append(run[pos : pos + sz])
            pos += sz

    return steps_indices


def _coalesce_grouped_steps(
    steps: list[list[tuple[int, np.ndarray, bool]]],
    grouped_units: list[set[int]],
) -> list[list[tuple[int, np.ndarray, bool]]]:
    """Keep constrained units together without changing their solved assembly order."""
    out = steps
    for members in grouped_units:
        positions = [
            idx
            for idx, step in enumerate(out)
            if any(unit_idx in members for unit_idx, _, _ in step)
        ]
        if len(positions) < 2:
            continue
        first, last = positions[0], positions[-1]
        merged = [item for step in out[first : last + 1] for item in step]
        out = out[:first] + [merged] + out[last + 1 :]
    return out


def _split_intra_step_collisions(
    steps_indices: list[list[tuple[int, np.ndarray, bool]]],
    ctx,
    tolerance_mm: float,
    grouped_units: list[set[int]],
) -> list[list[tuple[int, np.ndarray, bool]]]:
    """Split steps whenever a part would collide with an earlier sibling in the same step (unless grouped together)."""
    mesh_cache, intersector_cache, boxes = ctx[0], ctx[1], ctx[2]
    geom, pts_list, unit_leaf_records = ctx[4], ctx[8], ctx[9]
    forced_same_group: dict[int, set[int]] = {}
    for grp in grouped_units:
        for u in grp:
            forced_same_group[u] = grp

    out_steps: list[list[tuple[int, np.ndarray, bool]]] = []
    for group in steps_indices:
        if len(group) <= 1:
            out_steps.append(group)
            continue
        cur_chunk: list[tuple[int, np.ndarray, bool]] = []
        prior_uids: set[int] = set()
        for item in group:
            u_idx, rdir, _ = item
            if prior_uids:
                same_grp = forced_same_group.get(u_idx, set())
                check_uids = prior_uids - same_grp
                if check_uids:
                    blks = _find_blocking_obstacles_for_dir(
                        u_idx,
                        rdir,
                        check_uids,
                        pts_list,
                        unit_leaf_records,
                        boxes,
                        geom.model_diag,
                        tolerance_mm,
                        mesh_cache,
                        intersector_cache,
                        stop_after=1,
                    )
                    if blks:
                        out_steps.append(cur_chunk)
                        cur_chunk = []
                        prior_uids = set()
            cur_chunk.append(item)
            prior_uids.add(u_idx)
        if cur_chunk:
            out_steps.append(cur_chunk)
    return out_steps


def _materialize_steps_from_order(
    assembly_order: list[tuple[int, np.ndarray, bool]],
    units: list[AssemblyNode],
    ctx,
    tiers: list[int],
    confs: list[float],
    fixed: set[int],
    min_parts_per_step: int,
    max_parts_per_step: int,
    tolerance_mm: float,
    grouped_units: list[set[int]],
    start_step_num: int,
    step_source: Literal["auto", "manual"],
    patterns: Optional[dict[str, list[dict]]] = None,
    joints: Optional[list[JointSpec]] = None,
    station_overrides: Optional[dict[int, str]] = None,
) -> list[dict]:
    """Convert solved `(unit_idx, remove_dir, is_free)` assembly order into step dicts."""
    boxes, centers, geom = ctx[2], ctx[3], ctx[4]
    steps_indices = _partition_assembly_steps(
        assembly_order, tiers, min_parts_per_step, max_parts_per_step
    )
    if len(steps_indices) == 1 and len(assembly_order) >= 6:
        split_count = 2
        base_size, remainder = divmod(len(assembly_order), split_count)
        split_indices: list[list[tuple[int, np.ndarray, bool]]] = []
        pos = 0
        for chunk_index in range(split_count):
            chunk_size = base_size + (1 if chunk_index < remainder else 0)
            split_indices.append(assembly_order[pos:pos + chunk_size])
            pos += chunk_size
        steps_indices = split_indices
    steps_indices = _coalesce_grouped_steps(steps_indices, grouped_units)
    steps_indices = _split_intra_step_collisions(steps_indices, ctx, tolerance_mm, grouped_units)

    joint_ids_by_uid: dict[str, list[str]] = {}
    for j in joints or []:
        if j.fastener_unit_id:
            joint_ids_by_uid.setdefault(j.fastener_unit_id, []).append(j.joint_id)
        for fid in j.fastener_unit_ids or []:
            joint_ids_by_uid.setdefault(fid, []).append(j.joint_id)

    bolt_circles = list((patterns or {}).get("bolt_circle", []))
    weldment_units = {
        uidx
        for w in (patterns or {}).get("weldment", [])
        for uidx in w.get("unit_indices", [])
    }
    bearing_units = {
        idx
        for bs in (patterns or {}).get("bearing_shaft", [])
        for idx in (bs.get("bearing_idx"),)
        if idx is not None
    }

    steps: list[dict] = []
    placed_boxes: list[tuple[np.ndarray, np.ndarray]] = [boxes[i] for i in fixed]

    for offset_idx, group in enumerate(steps_indices):
        s_num = start_step_num + offset_idx
        step_units = [units[i] for i, _, _ in group]
        step_indices = [i for i, _, _ in group]
        step_uid_set = {units[i].id for i in step_indices}
        any_blocked = any(not is_free for _, _, is_free in group)

        step_tiers = [tiers[i] for i, _, _ in group]
        dom_tier = (
            min(step_tiers)
            if TIER_BASE in step_tiers
            else max(set(step_tiers), key=lambda t: (step_tiers.count(t), t))
        )
        title, notes = _auto_step_name_and_notes(s_num, dom_tier, any_blocked=any_blocked)

        bom_counts: dict[tuple[str, str], dict] = {}
        for u in step_units:
            key = (u.part_no or u.step_name, u.step_name)
            if key not in bom_counts:
                bom_counts[key] = {
                    "part_no": u.part_no or u.step_name,
                    "qty": 0,
                    "step_name": u.step_name,
                    "node_type": "subassembly" if u.node_type == "subassembly" else "part",
                    "volume_mm3": round(float(u.volume_mm3), 3),
                }
            bom_counts[key]["qty"] += 1

        step_dists = _compute_step_explode_distances(
            group, boxes, placed_boxes, geom.model_diag, tolerance_mm
        )

        step_parts = []
        for (idx, rem_dir, is_free), dist in zip(group, step_dists):
            u = units[idx]
            pno = u.part_no or u.step_name
            rdir = [float(v) for v in rem_dir]
            norm_r = float(np.linalg.norm(rdir))
            if norm_r > 1e-8:
                rdir = [v / norm_r for v in rdir]

            leaf_ids = [l.id for l in _collect_leaves(u)]
            c = centers[idx]
            step_parts.append(
                {
                    "unit_id": u.id,
                    "leaf_ids": leaf_ids,
                    "part_no": pno,
                    "step_name": u.step_name,
                    "instance_path": u.instance_path,
                    "node_type": u.node_type,
                    "center": [round(float(v), 2) for v in c],
                    "remove_dir": [round(float(v), 4) for v in rdir],
                    "explode_dist": dist,
                    "collision_checked": True,
                    "collision_free": is_free,
                    "suggested": False,
                    "role": _TIER_ROLE_LABELS.get(tiers[idx], "Component"),
                    "confidence": round(float(confs[idx]), 2),
                    "explode_override": False,
                    "volume_mm3": round(float(u.volume_mm3), 3),
                    "manual_insertion": False,
                    "manual_reason": None,
                }
            )

        for idx, _, _ in group:
            placed_boxes.append(boxes[idx])

        step_dict: dict = {
            "step_number": s_num,
            "title": title,
            "notes": notes,
            "bom": list(bom_counts.values()),
            "parts": step_parts,
            "source": step_source,
        }

        # Enrich step operations, star-torque working_part_order, joint_ids, and inferred station
        step_jids: list[str] = []
        for uid in step_uid_set:
            for jid in joint_ids_by_uid.get(uid, []):
                if jid not in step_jids:
                    step_jids.append(jid)
        if step_jids:
            step_dict["joint_ids"] = step_jids

        matched_bc = None
        for bc in bolt_circles:
            overlap_ids = [uid for uid in (bc.get("torque_order_ids") or []) if uid in step_uid_set]
            if len(overlap_ids) >= 2:
                matched_bc = (bc, overlap_ids)
                break

        if matched_bc is not None:
            bc, torque_ids = matched_bc
            step_dict["working_part_order"] = torque_ids
            if len(torque_ids) == len(step_parts):
                step_dict["operation"] = "torque"
                step_dict["sub_operations"] = ["finger_tight", "star_torque_pass_1", "star_torque_final"]
                step_dict["joint_state"] = "final"
                step_dict["gate_check"] = "Star-pattern torque check"
            else:
                step_dict["operation"] = "fasten"
                step_dict["sub_operations"] = ["place_hosts", "star_torque_fasteners"]
                step_dict["joint_state"] = "snug"
            step_dict["reason"] = "Detected circular bolt pattern (heuristic star-torque order)"
        elif step_jids and len(step_jids) >= len(step_parts):
            step_dict["operation"] = "fasten"
            step_dict["joint_state"] = "final"
        elif dom_tier == TIER_DOOR or any(tiers[i] == TIER_DOOR for i in step_indices):
            step_dict["operation"] = "close"
            step_dict["joint_state"] = "final"
            step_dict["gate_check"] = "Fit & gap check"

        if station_overrides:
            st_hits = [station_overrides[i] for i in step_indices if i in station_overrides]
            if st_hits:
                step_dict["station"] = max(set(st_hits), key=st_hits.count)
        if not step_dict.get("station") and weldment_units and any(i in weldment_units for i in step_indices):
            step_dict["station"] = "Welding cell"
        elif not step_dict.get("station") and bearing_units and any(i in bearing_units for i in step_indices):
            step_dict["station"] = "Press-fit station"

        # Generate concise, scannable, operator-ready work instructions from verified step data
        # (no filler boilerplate, no duplicate verbs, no fabricated torque values).
        def _human_dir(vec: list[float]) -> str:
            if not vec or len(vec) != 3:
                return ""
            ax_i = max(range(3), key=lambda k: abs(vec[k]))
            if abs(vec[ax_i]) < 0.7:
                return f"angled ({vec[0]:+.2f}, {vec[1]:+.2f}, {vec[2]:+.2f})"
            labels = {
                (0, 1): "from the right (+X)",
                (0, -1): "from the left (-X)",
                (1, 1): "from the top (+Y)",
                (1, -1): "from the bottom (-Y)",
                (2, 1): "from the front (+Z)",
                (2, -1): "from the rear (-Z)",
            }
            return labels.get((ax_i, 1 if vec[ax_i] >= 0 else -1), "")

        op_kind = str(step_dict.get("operation") or "place")
        action_verb = {
            "fasten": "Fasten",
            "torque": "Torque",
            "close": "Close & latch",
        }.get(op_kind, "Place")
        seat_phrase = (
            "tight without cross-threading."
            if op_kind in ("fasten", "torque")
            else "until flush."
        )

        # Preserve order of first appearance grouped by (part_no, direction, role)
        grouped_actions: dict[tuple[str, str, str], dict] = {}
        for sp_d in step_parts:
            pno = str(sp_d["part_no"])
            d_txt = _human_dir(sp_d.get("remove_dir") or [])
            role_txt = str(sp_d.get("role") or "").strip()
            key = (pno, d_txt, role_txt)
            if key in grouped_actions:
                grouped_actions[key]["qty"] += 1
            else:
                grouped_actions[key] = {
                    "part_no": pno,
                    "dir": d_txt,
                    "role": role_txt,
                    "dist": round(float(sp_d.get("explode_dist") or 0.0)),
                    "is_sub": sp_d.get("node_type") == "subassembly",
                    "qty": 1,
                }

        lines: list[str] = []
        for idx_a, it in enumerate(grouped_actions.values(), start=1):
            qty_txt = f"{it['qty']}x " if it["qty"] > 1 else ""
            sub_txt = " sub-assembly" if it["is_sub"] else ""
            role_txt = f" ({it['role']})" if it["role"] else ""
            if it["dir"] and it["dist"] > 0:
                move_txt = f" {it['dir']}, slide in {it['dist']} mm {seat_phrase}"
            elif it["dir"]:
                move_txt = f" {it['dir']}, seat {seat_phrase}"
            else:
                move_txt = f", seat {seat_phrase}"
            lines.append(f"{idx_a}. {action_verb} {qty_txt}{it['part_no']}{sub_txt}{role_txt}{move_txt}")

        if matched_bc is not None:
            lines.append("Sequence: Tighten bolt circle in alternating star pattern (snug pass, then final).")
        if step_dict.get("gate_check"):
            lines.append(f"Check: {step_dict['gate_check']}. Verify flush fit with no visible gap.")
        else:
            lines.append("Check: Verify all parts are seated flush with no visible gap.")
        if any_blocked:
            lines.append("WARNING: Clearance interlock detected — verify path in 3D before assembly.")
        step_dict["notes"] = "\n".join(lines)

        steps.append(step_dict)
    return steps

