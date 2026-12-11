"""Unified sheet layout planner, A3/A4 vector PDF, interactive HTML, PNG, and BOM exporters."""

from __future__ import annotations

import base64
import csv
import io
import json
import re
import zipfile
from datetime import date
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np

from .browser_utils import launch_chromium_browser
from .i18n.translator import get_strings, tr
from .models import AssemblyNode, ImportResult, SubassemblySpec
from .project_migration import recompute_step_boms
from .simulator import compute_simulation_badge, load_simulation_report


def _collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    for c in node.children:
        out.extend(_collect_leaves(c))
    return out


def _translate_matrix(mat_list: list[float], dx: float, dy: float, dz: float) -> list[float]:
    m = np.array(mat_list, dtype=np.float64).reshape(4, 4)
    m[0, 3] += dx
    m[1, 3] += dy
    m[2, 3] += dz
    return m.ravel().tolist()


def _resolve_steps_for_export(
    result: ImportResult,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
):
    """Return (active_steps, source_label) for PDF/HTML export."""
    if (
        sequence_source == "recorded"
        and result.recorded_sequence is not None
        and len(result.recorded_sequence.steps) > 0
    ):
        from .models import AssemblyStep

        resolved: list[AssemblyStep] = []
        for idx, st in enumerate(result.recorded_sequence.steps, start=1):
            title = (st.title or "").strip()
            if not title:
                pns = ", ".join(list(dict.fromkeys(p.part_no for p in st.parts))[:3])
                title = f"Step {idx} - {pns or 'Assembly'}"
            notes = st.notes or f"PRELIMINARY: Install {', '.join(dict.fromkeys(p.part_no for p in st.parts))}."
            resolved.append(
                st.model_copy(
                    update={
                        "step_number": idx,
                        "title": title,
                        "notes": notes,
                    }
                )
            )
        return recompute_step_boms(resolved, result.tree), "My clicked sequence"
    return result.steps, "Automatic"


def _subassembly_key(sub: SubassemblySpec) -> str:
    return sub.subassembly_id or sub.representative_id or sub.part_no


def filter_subassemblies(
    result: ImportResult,
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[list[str]] = None,
) -> list[SubassemblySpec]:
    """Filter sub-assemblies according to toggle + explicit ID selection."""
    inc = result.settings.include_subassemblies if include_subassemblies is None else include_subassemblies
    if not inc:
        return []
    ids = result.settings.included_subassembly_ids if included_subassembly_ids is None else included_subassembly_ids
    if ids is None:
        return list(result.subassemblies)
    allowed = set(ids)
    return [s for s in result.subassemblies if _subassembly_key(s) in allowed]


def _assign_stable_item_numbers(result: ImportResult, active_steps) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    """
    Assign deterministic 1-based Item # persisted by stable unit/instance key first,
    then shared consistently per (part_no, step_name) BOM group across all sheets.
    """
    item_map = dict(result.settings.item_numbers or {})
    next_num = (max(item_map.values()) + 1) if item_map else 1
    bom_item_map: dict[tuple[str, str], int] = {}

    def _alloc(unit_key: str, part_no: str, step_name: str) -> int:
        nonlocal next_num
        bkey = (part_no, step_name)
        bkey_str = f"{part_no}::{step_name}"
        if bkey in bom_item_map:
            val = bom_item_map[bkey]
            if unit_key and unit_key not in item_map:
                item_map[unit_key] = val
            return val
        existing = item_map.get(unit_key) if unit_key else None
        if existing is None:
            existing = item_map.get(bkey_str)
        if existing is None:
            existing = next_num
            next_num += 1
        bom_item_map[bkey] = existing
        item_map[bkey_str] = existing
        if unit_key:
            item_map[unit_key] = existing
        return existing

    for st in active_steps:
        for sp in st.parts:
            ukey = sp.instance_path or sp.unit_id
            _alloc(ukey, sp.part_no, sp.step_name)

    for b in result.top_level_bom:
        _alloc("", b.part_no, b.step_name)

    return item_map, bom_item_map


def _build_part_no_resolver(result: ImportResult):
    """Resolve UI part_no_overrides saved by leaf.id, unit_id, instance_path, or part_no."""
    overrides = result.settings.part_no_overrides or {}
    bom_key_map: dict[tuple[str, str], str] = {}
    if overrides:
        for leaf in _collect_leaves(result.tree):
            ov = overrides.get(leaf.id) or (
                overrides.get(leaf.instance_path) if leaf.instance_path else None
            )
            if ov:
                bom_key_map[(leaf.part_no or leaf.step_name, leaf.step_name)] = ov

    def _resolve(
        part_no: str,
        step_name: str = "",
        *,
        unit_id: str = "",
        leaf_ids: Optional[list[str]] = None,
        instance_path: str = "",
    ) -> str:
        if not overrides:
            return part_no
        if leaf_ids:
            for lid in leaf_ids:
                if lid in overrides:
                    return overrides[lid]
        if unit_id and unit_id in overrides:
            return overrides[unit_id]
        if instance_path and instance_path in overrides:
            return overrides[instance_path]
        if part_no in overrides:
            return overrides[part_no]
        if step_name and (part_no, step_name) in bom_key_map:
            return bom_key_map[(part_no, step_name)]
        return part_no

    return _resolve


def _build_export_provenance_lines(
    result: ImportResult,
    cache_dir: Optional[Path],
    sequence_source: Literal["automatic", "recorded"],
    active_steps,
) -> list[str]:
    """Build RunSpec, simulation badge, and itemized unchecked list lines for exports."""
    lines: list[str] = []
    prov = result.recorded_sequence.provenance if (sequence_source == "recorded" and result.recorded_sequence) else None
    if prov is not None:
        rs = prov.run_spec
        strat_str = (
            f"{rs.requested_strategy}->{rs.resolved_strategy or rs.requested_strategy}"
            if rs is not None
            else "unknown"
        )
        prof_str = rs.profile if rs is not None else result.settings.category_profile
        fast_str = rs.fastener_order if rs is not None else result.settings.fastener_order
        lines.append(
            f"RunSpec: strategy={strat_str}, profile={prof_str}, fasteners={fast_str}, "
            f"conformance={prov.strategy_conformance}, physical={prov.physical_status}."
        )
    if cache_dir is not None:
        sim_rep = load_simulation_report(cache_dir, result.file_hash)
        badge = compute_simulation_badge(result.tree, active_steps, result.settings, sim_rep)
        lines.append(f"Simulation: {badge.label} ({badge.step_state_hash or badge.saved_state_hash}).")
        unchecked_items = getattr(sim_rep, "unchecked_items", []) if sim_rep else []
        for item in unchecked_items[:20]:
            uid = item.get("unit_id", "")
            reason = item.get("reason", "unchecked")
            lines.append(f"Unchecked: {uid} ({reason})")
        if len(unchecked_items) > 20:
            lines.append(f"Unchecked: +{len(unchecked_items) - 20} more item(s) omitted.")
    return lines


def plan_sheets(
    result: ImportResult,
    lock_camera: bool = False,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[list[str]] = None,
    cache_dir: Optional[Path] = None,
) -> list[dict]:
    """
    Single canonical sheet layout planner consumed by 2D PDF, 3D cover/instruction pages,
    PNG export, and Live Export Preview.
    """
    suppressed_set = set(result.settings.suppressed_leaf_ids or [])
    all_leaves = [l for l in _collect_leaves(result.tree) if l.id not in suppressed_set]
    leaf_by_id = {l.id: l for l in all_leaves}
    today_str = date.today().isoformat()
    active_steps, _ = _resolve_steps_for_export(result, sequence_source)
    active_subs = filter_subassemblies(result, include_subassemblies, included_subassembly_ids)
    item_map, bom_item_map = _assign_stable_item_numbers(result, active_steps)
    resolve_part_no = _build_part_no_resolver(result)
    page_size = result.settings.page_size
    company_name = result.settings.company_name or ""
    lang = result.settings.export_language or "en"
    strings = get_strings(lang)
    brand_ctx = {
        "doc_number": result.settings.doc_number or "",
        "revision": result.settings.revision or "",
        "logo_data_uri": result.settings.logo_data_uri or "",
        "monochrome_print": bool(result.settings.monochrome_print),
        "strings": strings,
        "item_numbers": item_map,
    }

    def _enrich_bom_row(b):
        pno = resolve_part_no(b.part_no, b.step_name)
        ino = b.item_no if b.item_no is not None else bom_item_map.get((b.part_no, b.step_name))
        return b.model_copy(update={"part_no": pno, "item_no": ino})

    # Sheet 1: Overview — order top-level BOM by installation sequence (BOM invariant across sub toggle)
    bom_by_key = {(b.part_no, b.step_name): _enrich_bom_row(b) for b in result.top_level_bom}
    ordered_bom = []
    seen_bom_keys = set()
    for st in active_steps:
        for sp in st.parts:
            k = (sp.part_no, sp.step_name)
            if k in bom_by_key and k not in seen_bom_keys:
                seen_bom_keys.add(k)
                ordered_bom.append(bom_by_key[k])
    for b in result.top_level_bom:
        k = (b.part_no, b.step_name)
        if k not in seen_bom_keys:
            seen_bom_keys.add(k)
            ordered_bom.append(bom_by_key.get(k, _enrich_bom_row(b)))

    base_overview_rows = 24 if page_size == "A4" else 38
    max_cont_rows = 34 if page_size == "A4" else 52
    # Reserve space for extra duplicate/subassembly notes so BOM never pushes notes over title block
    max_overview_rows = max(14, base_overview_rows)
    if len(result.checks.duplicates) + len(result.checks.single_part_subassemblies) > 2:
        extra_lines = len(result.checks.duplicates) + (1 if result.checks.single_part_subassemblies else 0)
        max_overview_rows = max(14, base_overview_rows - extra_lines * 2)
    overview_bom = ordered_bom[:max_overview_rows]
    overflow_bom = ordered_bom[max_overview_rows:]
    cont_chunks = [
        overflow_bom[i : i + max_cont_rows] for i in range(0, len(overflow_bom), max_cont_rows)
    ]

    sub_start = 2 + len(cont_chunks)
    sub_end = sub_start + len(active_subs) - 1

    overview_notes: list[str] = []
    if len(active_subs) > 0:
        overview_notes.append(
            f"Build order: sub-assemblies (sheets {sub_start}-{sub_end}), then main steps 1-{len(active_steps)}."
        )
    else:
        overview_notes.append(f"Build order: main assembly steps 1-{len(active_steps)}.")

    if cont_chunks:
        overview_notes.append(
            f"Top-level BOM continued on sheet{'s' if len(cont_chunks) > 1 else ''} 2"
            + (f"-{1 + len(cont_chunks)}" if len(cont_chunks) > 1 else "")
            + "."
        )
    if result.checks.single_part_subassemblies and len(active_subs) > 0:
        overview_notes.append(
            "Single-part sub-assemblies (no exploded sheet): "
            + ", ".join(result.checks.single_part_subassemblies)
            + "."
        )
    for d in result.checks.duplicates:
        overview_notes.append(d.message)
    overview_notes.extend(
        _build_export_provenance_lines(result, cache_dir, sequence_source, active_steps)
    )

    specs: list[dict] = []

    overview_title = f"{result.assembly_name} - {tr(lang, 'overview_title')}"
    specs.append(
        {
            "kind": "overview",
            "sheet_num": 1,
            "total_sheets": 0,
            "title": overview_title,
            "subtitle": "Top-level bill of materials (sub-assemblies count as one line)",
            "assembly_name": result.assembly_name,
            "company_name": company_name,
            "filename": result.filename,
            "date_str": today_str,
            "units": result.units,
            "page_size": page_size,
            "bom": [b.model_dump() for b in overview_bom],
            "notes": overview_notes,
            "fixed_quadrant": 0,
            "auto_quadrant": False,
            **brand_ctx,
            "instances": [
                {
                    "mesh_id": l.mesh_id,
                    "transform": l.transform,
                    "role": "overview",
                    "label_id": 0,
                    "part_no": l.part_no,
                }
                for l in all_leaves
                if l.mesh_id
            ],
            "arrows": [],
        }
    )

    for c_idx, chunk in enumerate(cont_chunks, start=1):
        cont_title = tr(lang, "bom_cont_title", cur=c_idx, total=len(cont_chunks))
        specs.append(
            {
                "kind": "bom_cont",
                "sheet_num": 0,
                "total_sheets": 0,
                "title": f"{result.assembly_name} - {cont_title}",
                "subtitle": "Continued bill of materials from Assembly Overview",
                "assembly_name": result.assembly_name,
                "company_name": company_name,
                "filename": result.filename,
                "date_str": today_str,
                "units": result.units,
                "page_size": page_size,
                "bom": [b.model_dump() for b in chunk],
                "notes": ["See Sheet 1 for full assembly overview."],
                "fixed_quadrant": 0,
                "auto_quadrant": False,
                **brand_ctx,
                "instances": [],
                "arrows": [],
            }
        )

    # Multi-part sub-assemblies (only when included)
    sub_cams = result.settings.subassembly_cameras or {}
    for sub in active_subs:
        sub_instances = []
        sub_arrows = []
        label_counter = 1
        for sp in sub.parts:
            leaf = leaf_by_id.get(sp.node_id)
            if not leaf or not leaf.mesh_id:
                continue
            if sp.is_base:
                tr_mat = leaf.transform
                role = "overview"
            else:
                dx, dy, dz = (v * sp.explode_dist for v in sp.explode_dir)
                tr_mat = _translate_matrix(leaf.transform, dx, dy, dz)
                role = "new"
                if leaf.bbox:
                    c = [0.5 * (leaf.bbox.min[i] + leaf.bbox.max[i]) for i in range(3)]
                    sub_arrows.append({"start": [c[0] + dx, c[1] + dy, c[2] + dz], "end": c})
            sub_instances.append(
                {
                    "mesh_id": leaf.mesh_id,
                    "transform": tr_mat,
                    "role": role,
                    "label_id": label_counter,
                    "item_no": bom_item_map.get((sp.part_no, sp.step_name), label_counter),
                    "part_no": resolve_part_no(sp.part_no, sp.step_name, unit_id=sp.node_id, leaf_ids=[sp.node_id]),
                }
            )
            label_counter += 1

        skey = _subassembly_key(sub)
        scam = sub_cams.get(skey)
        sub_bom_rows = [
            b.model_copy(
                update={
                    "part_no": resolve_part_no(b.part_no, b.step_name),
                    "item_no": bom_item_map.get((b.part_no, b.step_name), idx_b),
                }
            ).model_dump()
            for idx_b, b in enumerate(sub.bom, start=1)
        ]
        specs.append(
            {
                "kind": "subassembly",
                "subassembly_id": skey,
                "sheet_num": 0,
                "total_sheets": 0,
                "title": f"Sub-assembly {sub.part_no}" if lang == "en" else tr(lang, "sub_prefix", part_no=sub.part_no, qty=sub.qty_per_top_level),
                "subtitle": f"STEP name: {sub.step_name}  |  quantity per {result.assembly_name}: {sub.qty_per_top_level}",
                "assembly_name": result.assembly_name,
                "company_name": company_name,
                "filename": result.filename,
                "date_str": today_str,
                "units": result.units,
                "page_size": page_size,
                "bom": sub_bom_rows,
                "notes": sub.notes,
                "fixed_quadrant": 0,
                "auto_quadrant": not lock_camera and scam is None,
                "custom_camera": scam.model_dump() if scam is not None else None,
                **brand_ctx,
                "instances": sub_instances,
                "arrows": sub_arrows,
            }
        )

    # Main Steps 1..M (single source of truth for explode_dist & remove_dir)
    prev_leaf_ids: set[str] = set()
    for step in active_steps:
        step_instances = []
        step_arrows = []
        new_leaf_map = {}
        label_counter = 1

        for sp in step.parts:
            active_sp_lids = [lid for lid in sp.leaf_ids if lid not in suppressed_set]
            if not active_sp_lids:
                continue
            rdir = list(sp.remove_dir)
            eff_dist = float(sp.explode_dist)
            dx, dy, dz = (v * eff_dist for v in rdir)
            c = sp.center
            if eff_dist > 10.0:
                step_arrows.append({"start": [c[0] + dx, c[1] + dy, c[2] + dz], "end": c})
            lid_id = label_counter
            label_counter += 1
            sp_ino = sp.item_no if sp.item_no is not None else (
                item_map.get(sp.instance_path or sp.unit_id)
                or bom_item_map.get((sp.part_no, sp.step_name))
                or lid_id
            )
            for lid in active_sp_lids:
                new_leaf_map[lid] = (sp, (dx, dy, dz), lid_id, sp_ino)

        for l in all_leaves:
            if not l.mesh_id:
                continue
            if l.id in new_leaf_map:
                sp, (dx, dy, dz), lid_id, sp_ino = new_leaf_map[l.id]
                step_instances.append(
                    {
                        "mesh_id": l.mesh_id,
                        "transform": _translate_matrix(l.transform, dx, dy, dz),
                        "role": "new",
                        "label_id": lid_id,
                        "item_no": sp_ino,
                        "part_no": resolve_part_no(
                            sp.part_no,
                            sp.step_name,
                            unit_id=sp.unit_id,
                            leaf_ids=[l.id],
                            instance_path=sp.instance_path or l.instance_path,
                        ),
                    }
                )
            elif l.id in prev_leaf_ids:
                step_instances.append(
                    {
                        "mesh_id": l.mesh_id,
                        "transform": l.transform,
                        "role": "prev",
                        "label_id": 0,
                        "part_no": resolve_part_no(
                            l.part_no,
                            l.step_name,
                            unit_id=l.id,
                            leaf_ids=[l.id],
                            instance_path=l.instance_path,
                        ),
                    }
                )

        step_meta = {
            "tools_required": list(step.tools_required or []),
            "torque_spec": step.torque_spec or "",
            "safety_warning": step.safety_warning or "",
            "estimated_minutes": step.estimated_minutes,
            "operation": getattr(step, "operation", "place") or "place",
            "station": getattr(step, "station", None) or "",
            "joint_state": getattr(step, "joint_state", None) or "",
            "gate_check": getattr(step, "gate_check", None) or "",
        }
        step_notes = [step.notes] if step.notes else []
        is_manual_step = getattr(step, "source", "auto") == "manual"
        op_bits: list[str] = []
        if getattr(step, "station", None):
            st_lbl = step.station if is_manual_step else f"Suggested station: {step.station}"
            op_bits.append(st_lbl if not is_manual_step else f"Station: {st_lbl}")
        if getattr(step, "operation", "place") != "place":
            op_bits.append(f"Op: {step.operation}")
        if getattr(step, "joint_state", None):
            op_bits.append(f"Joints: {step.joint_state}")
        if getattr(step, "gate_check", None):
            gt_lbl = step.gate_check if is_manual_step else f"Suggested gate: {step.gate_check}"
            op_bits.append(gt_lbl if not is_manual_step else f"Gate: {gt_lbl}")
        if op_bits:
            step_notes.append(" | ".join(op_bits))
        if getattr(step, "reason", None):
            step_notes.append(f"Build reason: {step.reason}")
        if getattr(step, "requires_loose_fit", False) or any(getattr(sp, "requires_loose_fit", False) for sp in step.parts):
            step_notes.append("Requires loose fit: keep adjacent joints loose until frame closes.")
        for sp in step.parts:
            if getattr(sp, "manual_insertion", False):
                disp_pno = resolve_part_no(
                    sp.part_no,
                    sp.step_name,
                    unit_id=sp.unit_id,
                    leaf_ids=list(sp.leaf_ids),
                    instance_path=sp.instance_path,
                )
                reason = (sp.manual_reason or "angled / 2-segment installation").strip()
                note_line = f"Manual insertion: {disp_pno} — {reason}"
                if note_line not in step_notes:
                    step_notes.append(note_line)

        specs.append(
            {
                "kind": "step",
                "step_number": step.step_number,
                "sheet_num": 0,
                "total_sheets": 0,
                "title": step.title,
                "subtitle": f"Main assembly step {step.step_number} of {len(active_steps)}",
                "assembly_name": result.assembly_name,
                "company_name": company_name,
                "filename": result.filename,
                "date_str": today_str,
                "units": result.units,
                "page_size": page_size,
                "bom": [_enrich_bom_row(b).model_dump() for b in step.bom],
                "notes": step_notes,
                "step_meta": step_meta,
                "fixed_quadrant": 0,
                "auto_quadrant": not lock_camera and step.camera is None,
                "custom_camera": step.camera.model_dump() if step.camera is not None else None,
                **brand_ctx,
                "instances": step_instances,
                "arrows": step_arrows,
            }
        )
        prev_leaf_ids.update(new_leaf_map.keys())

    # Final sheet: Completed Assembly (rear view)
    rear_title = tr(lang, "rear_title")
    specs.append(
        {
            "kind": "rear",
            "sheet_num": 0,
            "total_sheets": 0,
            "title": f"{result.assembly_name} - {rear_title}",
            "subtitle": "",
            "assembly_name": result.assembly_name,
            "company_name": company_name,
            "filename": result.filename,
            "date_str": today_str,
            "units": result.units,
            "page_size": page_size,
            "bom": [],
            "notes": [
                tr(lang, "front_ref"),
                "Check all fasteners tight, doors aligned, panels flush.",
            ],
            "fixed_quadrant": 2,
            "auto_quadrant": False,
            **brand_ctx,
            "instances": [
                {
                    "mesh_id": l.mesh_id,
                    "transform": l.transform,
                    "role": "overview",
                    "label_id": 0,
                    "part_no": l.part_no,
                }
                for l in all_leaves
                if l.mesh_id
            ],
            "arrows": [],
        }
    )

    total_sheets = len(specs)
    for idx, sp in enumerate(specs, start=1):
        sp["sheet_num"] = idx
        sp["total_sheets"] = total_sheets
    return specs


def summarize_sheet_plan(
    result: ImportResult,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[list[str]] = None,
) -> dict:
    """Return lightweight sheet count breakdown for Live Export Preview."""
    specs = plan_sheets(
        result,
        sequence_source=sequence_source,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=included_subassembly_ids,
    )
    counts = {"overview": 0, "bom_cont": 0, "subassembly": 0, "step": 0, "rear": 0}
    for s in specs:
        k = s.get("kind", "step")
        if k in counts:
            counts[k] += 1
    parts_txt = ["overview"]
    if counts["bom_cont"] > 0:
        parts_txt.append(f"{counts['bom_cont']} BOM cont.")
    if counts["subassembly"] > 0:
        parts_txt.append(f"{counts['subassembly']} sub-assembl{'y' if counts['subassembly'] == 1 else 'ies'}")
    parts_txt.append(f"{counts['step']} step{'' if counts['step'] == 1 else 's'}")
    parts_txt.append("rear")
    return {
        "total_sheets": len(specs),
        "counts": counts,
        "summary_text": f"{len(specs)} sheets: {', '.join(parts_txt)}",
    }


def build_sheet_specs(
    result: ImportResult,
    lock_camera: bool = False,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[list[str]] = None,
) -> list[dict]:
    """Alias for canonical `plan_sheets`."""
    return plan_sheets(
        result,
        lock_camera=lock_camera,
        sequence_source=sequence_source,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=included_subassembly_ids,
    )


def parse_page_range(page_range: Optional[str], total_sheets: int) -> set[int]:
    if not page_range or page_range.strip().lower() in ("all", "*"):
        return set(range(1, total_sheets + 1))
    selected: set[int] = set()
    for part in page_range.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            if not (a.strip().isdigit() and b.strip().isdigit()):
                raise ValueError(f"Invalid page range segment '{part}'. Use e.g. '1-5, 8'.")
            lo, hi = int(a), int(b)
            if lo > hi:
                lo, hi = hi, lo
            lo, hi = max(1, lo), min(total_sheets, hi)
            if lo <= hi:
                selected.update(range(lo, hi + 1))
        elif part.isdigit():
            v = int(part)
            if 1 <= v <= total_sheets:
                selected.add(v)
        else:
            raise ValueError(f"Invalid page number '{part}'. Use numbers or ranges like '1-5, 8'.")
    if not selected:
        raise ValueError(f"No valid sheets matched range '{page_range}' (total {total_sheets} sheets).")
    return selected


def _parse_page_range(page_range: Optional[str], total_sheets: int) -> set[int]:
    return parse_page_range(page_range, total_sheets)


def export_pdf_and_pngs(
    result: ImportResult,
    base_url: str,
    cache_dir: Path,
    export_pngs: bool = False,
    lock_camera: bool = False,
    output_dir: Optional[Path] = None,
    filename: Optional[str] = None,
    page_range: Optional[str] = None,
    step_number: Optional[int] = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[list[str]] = None,
    warnings_acknowledged: bool = False,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> tuple[Path, Optional[Path]]:
    """Render selected sheets via headless Chromium + Three.js into A3/A4 vector PDF."""
    from pypdf import PdfReader, PdfWriter
    from playwright.sync_api import sync_playwright

    out_dir = output_dir if output_dir is not None else (cache_dir / result.file_hash / "exports")
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_asm = re.sub(r"[^\w.\- ()]", "_", result.assembly_name or "").strip() or "assembly"
    raw_name = Path(filename).name if filename else f"{safe_asm}_Assembly_Steps.pdf"
    pdf_name = re.sub(r"[^\w.\- ()]", "_", raw_name).strip() or f"{safe_asm}_Assembly_Steps.pdf"
    if not pdf_name.lower().endswith(".pdf"):
        pdf_name += ".pdf"
    pdf_path = out_dir / pdf_name
    png_zip_path = out_dir / f"{safe_asm}_Sheets_PNG.zip" if export_pngs else None

    all_specs = plan_sheets(
        result,
        lock_camera=lock_camera,
        sequence_source=sequence_source,
        include_subassemblies=include_subassemblies,
        included_subassembly_ids=included_subassembly_ids,
        cache_dir=cache_dir,
    )
    _, src_label = _resolve_steps_for_export(result, sequence_source)
    if step_number is not None:
        specs = [s for s in all_specs if s.get("step_number") == step_number]
    else:
        allowed = _parse_page_range(page_range, len(all_specs))
        specs = [s for s in all_specs if s["sheet_num"] in allowed]

    if not specs:
        specs = all_specs

    is_a4 = result.settings.page_size == "A4"
    page_w = "297mm" if is_a4 else "420mm"
    page_h = "210mm" if is_a4 else "297mm"
    vp_w, vp_h = (1123, 794) if is_a4 else (1587, 1123)

    writer = PdfWriter()
    png_files: list[tuple[str, bytes]] = []

    if progress_cb:
        progress_cb(5.0, "Starting headless renderer")

    with sync_playwright() as p:
        browser = launch_chromium_browser(p)
        page = browser.new_page(viewport={"width": vp_w, "height": vp_h})
        page.goto(f"{base_url}/sheet-renderer/sheet_renderer.html", wait_until="networkidle")
        if progress_cb:
            progress_cb(15.0, "Preloading 3D meshes")
        page.evaluate("async (glbFiles) => await window.preloadMeshes(glbFiles)", result.glb_files)

        total = len(specs)
        for idx, spec in enumerate(specs):
            if cancel_check and cancel_check():
                browser.close()
                raise RuntimeError("PDF export cancelled by user.")
            page.evaluate("async (s) => await window.renderSheet(s)", spec)
            page_pdf_bytes = page.pdf(
                width=page_w,
                height=page_h,
                print_background=True,
                margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
            )
            sub_reader = PdfReader(io.BytesIO(page_pdf_bytes))
            for pdf_page in sub_reader.pages:
                writer.add_page(pdf_page)

            if export_pngs:
                png_bytes = page.screenshot(type="png")
                png_files.append((f"sheet_{spec['sheet_num']:02d}.png", png_bytes))
            if progress_cb:
                pct = 20.0 + 75.0 * ((idx + 1) / total)
                progress_cb(pct, f"Rendered sheet {spec['sheet_num']} ({idx + 1}/{total})")

        browser.close()

    ack_suffix = "; Warnings acknowledged by operator" if warnings_acknowledged else ""
    writer.add_metadata(
        {
            "/Title": f"{result.assembly_name} - Assembly Sequence",
            "/Subject": f"Sequence source: {src_label}{ack_suffix}",
            "/Keywords": f"STEP-to-Assembly, Sequence source: {src_label}" + (", WarningsAcknowledged" if warnings_acknowledged else ""),
            "/Creator": "STEP-to-Assembly",
        }
    )
    with pdf_path.open("wb") as f:
        writer.write(f)

    if export_pngs and png_zip_path is not None:
        with zipfile.ZipFile(png_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname, data in png_files:
                zf.writestr(fname, data)

    if progress_cb:
        progress_cb(100.0, f"Saved {pdf_path.name}")
    return pdf_path, png_zip_path


def _find_three_module_path() -> Optional[Path]:
    root = Path(__file__).resolve().parents[2]
    candidates = [
        root / "three" / "build" / "three.module.min.js",
        root / "frontend" / "node_modules" / "three" / "build" / "three.module.min.js",
        root / "three" / "build" / "three.module.js",
        root / "frontend" / "node_modules" / "three" / "build" / "three.module.js",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def export_interactive_html(
    result: ImportResult,
    cache_dir: Path,
    out_dir: Path,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
) -> Path:
    """Export standalone offline interactive 3D HTML with pan/orbit/touch, edges, and active sequence."""
    import html as html_lib
    import trimesh

    out_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^\w.\- ()]", "_", result.assembly_name or "").strip() or "assembly"
    html_path = out_dir / f"{safe_stem}_3D_Interactive.html"

    active_steps, src_label = _resolve_steps_for_export(result, sequence_source)

    mesh_dir = cache_dir / result.file_hash / "meshes"
    meshes_json: dict[str, dict] = {}
    for mid in result.glb_files:
        p = mesh_dir / f"{mid}.glb"
        if p.exists():
            m = trimesh.load(str(p), force="mesh")
            if isinstance(m, trimesh.Trimesh):
                meshes_json[mid] = {
                    "v": np.round(m.vertices, 2).ravel().tolist(),
                    "f": m.faces.ravel().tolist(),
                }

    leaves = _collect_leaves(result.tree)
    instances = [
        {"id": l.id, "part_no": l.part_no, "step_name": l.step_name, "mesh_id": l.mesh_id, "transform": l.transform}
        for l in leaves
        if l.mesh_id in meshes_json
    ]
    payload = {
        "assembly_name": result.assembly_name,
        "sequence_source": src_label,
        "meshes": meshes_json,
        "instances": instances,
        "steps": [s.model_dump() for s in active_steps],
        "part_metadata": {k: v.model_dump() for k, v in (result.settings.part_metadata or {}).items()},
        "doc_number": result.settings.doc_number or "",
        "revision": result.settings.revision or "",
    }
    safe_payload_json = (
        json.dumps(payload)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )

    three_path = _find_three_module_path()
    three_b64 = base64.b64encode(three_path.read_bytes()).decode("ascii") if three_path else ""
    safe_title = html_lib.escape(result.assembly_name)
    sim_badge = compute_simulation_badge(
        result.tree,
        active_steps,
        result.settings,
        load_simulation_report(cache_dir, result.file_hash),
    )
    badge_cls = "badge" if sim_badge.status == "passed" else "badge warn"
    badge_hash = sim_badge.step_state_hash or sim_badge.saved_state_hash
    badge_title = html_lib.escape(" | ".join(sim_badge.assumptions) if sim_badge.assumptions else sim_badge.label)
    badge_html = (
        f'<div class="{badge_cls}" title="{badge_title}" data-sim-status="{html_lib.escape(sim_badge.status)}">'
        f'{html_lib.escape(sim_badge.label)} ({html_lib.escape(badge_hash)})</div>'
    )
    prov_lines = _build_export_provenance_lines(result, cache_dir, sequence_source, active_steps)
    prov_html = (
        f'<div class="badge" style="display:block;white-space:normal;">{html_lib.escape(prov_lines[0])}</div>'
        if (sequence_source == "recorded" and result.recorded_sequence and result.recorded_sequence.provenance and prov_lines)
        else ""
    )
    sim_report = load_simulation_report(cache_dir, result.file_hash)
    unchecked_items = getattr(sim_report, "unchecked_items", []) if sim_report else []
    unchecked_html = ""
    if unchecked_items:
        rows = "".join(
            "<li>"
            f"{html_lib.escape(str(item.get('unit_id', '')))}: "
            f"{html_lib.escape(str(item.get('reason', 'unchecked')))}"
            "</li>"
            for item in unchecked_items
        )
        unchecked_html = f"<div class='unchecked'><strong>Unchecked items</strong><ul>{rows}</ul></div>"

    html = f"""<!doctype html>
<html lang="{html_lib.escape(result.settings.export_language or 'en')}">
<head>
  <meta charset="UTF-8" />
  <title>{safe_title} — Interactive 3D SOP</title>
  <style>
    * {{ box-sizing: border-box; font-family: Inter, Segoe UI, Arial, sans-serif; }}
    body {{ margin: 0; display: flex; flex-direction: column; height: 100vh; overflow: hidden; background: #f8fafc; }}
    header {{ background: #0B2A4A; color: #fff; padding: 10px 16px; display: flex; justify-content: space-between; align-items: center; font-size: 13px; font-weight: 700; }}
    #main {{ flex: 1; display: flex; min-height: 0; }}
    #wrap {{ flex: 1; position: relative; touch-action: none; background: #fff; }}
    #sopPanel {{ width: 320px; border-left: 1px solid #cbd5e1; background: #fff; padding: 12px; overflow: auto; font-size: 12px; display: flex; flex-direction: column; gap: 10px; }}
    .badge {{ display: inline-block; padding: 2px 6px; border: 1px solid #0B2A4A; border-radius: 4px; background: #f1f5f9; font-size: 10px; font-weight: 700; color: #0B2A4A; margin: 2px 4px 2px 0; }}
    .badge.warn {{ border-color: #991b1b; background: #fef2f2; color: #991b1b; }}
    .unchecked {{ margin: 6px 0; padding: 6px; border: 1px solid #d97706; background: #fffbeb; border-radius: 4px; font-size: 10px; }}
    .unchecked ul {{ margin: 4px 0 0 16px; padding: 0; }}
    table.bom {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
    table.bom th {{ background: #0B2A4A; color: #fff; text-align: left; padding: 4px 6px; }}
    table.bom td {{ border-bottom: 1px solid #e2e8f0; padding: 4px 6px; }}
    canvas {{ width: 100%; height: 100%; display: block; }}
    #bar {{ background: #f8fafc; border-top: 1px solid #cbd5e1; padding: 8px 14px; display: flex; gap: 6px; overflow-x: auto; align-items: center; }}
    button {{ padding: 5px 10px; border: 1px solid #cbd5e1; background: #fff; border-radius: 4px; cursor: pointer; font-size: 12px; font-weight: 600; }}
    button.active {{ background: #3F7CCB; color: #fff; border-color: #3F7CCB; }}
    #info {{ position: absolute; top: 12px; left: 12px; background: rgba(255,255,255,0.95); border: 1px solid #0B2A4A; border-radius: 6px; padding: 8px 12px; font-size: 12px; max-width: 360px; }}
    #resetBtn {{ position: absolute; top: 12px; right: 12px; background: rgba(255,255,255,0.95); border: 1px solid #cbd5e1; color: #0B2A4A; }}
    .ctrl-group {{ display: flex; align-items: center; gap: 6px; font-size: 11px; margin-left: auto; }}
  </style>
</head>
<body>
  <header><span id="hdrTitle">{safe_title} — Interactive 3D SOP</span><span>Drag: Orbit • Right/Shift+Drag: Pan • Scroll: Zoom</span></header>
  <div id="main">
    <div id="wrap"><div id="info">Overview — {len(instances)} parts</div><button id="resetBtn">Reset View</button></div>
    <aside id="sopPanel">
      {badge_html}
      {prov_html}
      {unchecked_html}
      <div><strong id="sopTitle">Assembly Overview</strong><div id="sopMeta" style="margin-top:4px;"></div></div>
      <div id="sopNotes" style="color:#334155;"></div>
      <table class="bom"><thead><tr><th>Part No.</th><th>Qty</th><th>Material/Spec</th></tr></thead><tbody id="sopBom"></tbody></table>
    </aside>
  </div>
  <div id="bar">
    <button id="playBtn">Play</button>
    <button class="active" data-step="-1">Overview</button>
    <span class="ctrl-group">Explode <input id="explodeSlider" type="range" min="0" max="1" step="0.05" value="1" /></span>
  </div>
  <script type="module">
    import * as THREE from "data:text/javascript;base64,{three_b64}";
    const DATA = {safe_payload_json};
    const wrap = document.getElementById('wrap');
    const renderer = new THREE.WebGLRenderer({{ antialias: true }});
    renderer.setSize(wrap.clientWidth, wrap.clientHeight);
    renderer.setClearColor(0xffffff, 1);
    wrap.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.add(new THREE.AmbientLight(0xffffff, 0.75));
    const dl = new THREE.DirectionalLight(0xffffff, 0.85); dl.position.set(1200, 1800, 1500); scene.add(dl);
    const dl2 = new THREE.DirectionalLight(0xffffff, 0.35); dl2.position.set(-1200, -800, -1000); scene.add(dl2);

    const geoms = new Map();
    for (const [mid, m] of Object.entries(DATA.meshes)) {{
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(m.v, 3));
      g.setIndex(m.f);
      g.computeVertexNormals();
      geoms.set(mid, {{ geom: g, edges: new THREE.EdgesGeometry(g, 24) }});
    }}

    const group = new THREE.Group();
    scene.add(group);
    const meshById = new Map();
    const bounds = new THREE.Box3();
    for (const inst of DATA.instances) {{
      const asset = geoms.get(inst.mesh_id); if (!asset) continue;
      const mat = new THREE.MeshStandardMaterial({{ color: 0x8FA9D0, roughness: 0.55, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }});
      const mesh = new THREE.Mesh(asset.geom, mat);
      const m4 = new THREE.Matrix4().fromArray(inst.transform).transpose();
      m4.decompose(mesh.position, mesh.quaternion, mesh.scale);
      const edge = new THREE.LineSegments(asset.edges, new THREE.LineBasicMaterial({{ color: 0x0B2A4A }}));
      mesh.add(edge);
      mesh.userData = {{ origPos: mesh.position.clone() }};
      group.add(mesh);
      meshById.set(inst.id, mesh);
      bounds.expandByObject(mesh);
    }}

    const baseCenter = new THREE.Vector3(); const size = new THREE.Vector3();
    bounds.getCenter(baseCenter); bounds.getSize(size);
    const maxDim = Math.max(size.x, size.y, size.z, 100);
    const camera = new THREE.PerspectiveCamera(35, wrap.clientWidth / wrap.clientHeight, 1, maxDim * 20);
    let target = baseCenter.clone(), theta = -0.7, phi = 1.1, radius = maxDim * 2.1;
    function updateCam() {{
      camera.position.set(
        target.x + radius * Math.sin(phi) * Math.sin(theta),
        target.y + radius * Math.cos(phi),
        target.z + radius * Math.sin(phi) * Math.cos(theta)
      );
      camera.lookAt(target);
    }}
    updateCam();

    document.getElementById('resetBtn').onclick = () => {{
      target.copy(baseCenter); theta = -0.7; phi = 1.1; radius = maxDim * 2.1; updateCam();
    }};
    window.addEventListener('resize', () => {{
      camera.aspect = wrap.clientWidth / Math.max(1, wrap.clientHeight);
      camera.updateProjectionMatrix();
      renderer.setSize(wrap.clientWidth, wrap.clientHeight);
    }});

    let dragMode = null, lx = 0, ly = 0;
    renderer.domElement.addEventListener('contextmenu', e => e.preventDefault());
    renderer.domElement.addEventListener('pointerdown', e => {{
      dragMode = (e.button === 2 || e.shiftKey) ? 'pan' : 'orbit';
      lx = e.clientX; ly = e.clientY;
    }});
    window.addEventListener('pointerup', () => dragMode = null);
    window.addEventListener('pointermove', e => {{
      if (!dragMode) return;
      const dx = e.clientX - lx, dy = e.clientY - ly;
      if (dragMode === 'orbit') {{
        theta -= dx * 0.008;
        phi = Math.max(0.15, Math.min(Math.PI - 0.15, phi - dy * 0.008));
      }} else {{
        const panScale = radius * 0.0012;
        const right = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 0);
        const up = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1);
        target.addScaledVector(right, -dx * panScale).addScaledVector(up, dy * panScale);
      }}
      lx = e.clientX; ly = e.clientY; updateCam();
    }});
    renderer.domElement.addEventListener('wheel', e => {{
      e.preventDefault();
      radius = Math.max(maxDim * 0.4, Math.min(maxDim * 6, radius * (1 + e.deltaY * 0.001)));
      updateCam();
    }}, {{ passive: false }});

    let currentIdx = -1;
    let explodeFactor = 1.0;
    let playTimer = null;

    function showStep(idx) {{
      currentIdx = idx;
      document.querySelectorAll('#bar button[data-step]').forEach(b => b.classList.toggle('active', parseInt(b.dataset.step) === idx));
      const infoEl = document.getElementById('info');
      const sopTitle = document.getElementById('sopTitle');
      const sopMeta = document.getElementById('sopMeta');
      const sopNotes = document.getElementById('sopNotes');
      const sopBom = document.getElementById('sopBom');
      infoEl.textContent = '';
      sopMeta.textContent = '';
      sopBom.textContent = '';

      if (idx < 0) {{
        infoEl.textContent = `Overview — ${{DATA.instances.length}} parts (${{DATA.sequence_source}})`;
        sopTitle.textContent = `${{DATA.assembly_name}} — Overview`;
        sopNotes.textContent = DATA.doc_number ? `Doc: ${{DATA.doc_number}} ${{DATA.revision || ''}}` : '';
        for (const m of meshById.values()) {{ m.visible = true; m.material.color.setHex(0x8FA9D0); m.position.copy(m.userData.origPos); }}
        return;
      }}
      const s = DATA.steps[idx];
      const stTitle = document.createElement('strong'); stTitle.textContent = s.title;
      const br = document.createElement('br');
      const stNotes = document.createTextNode(s.notes || '');
      infoEl.appendChild(stTitle); infoEl.appendChild(br); infoEl.appendChild(stNotes);

      sopTitle.textContent = s.title;
      sopNotes.textContent = s.notes || '';
      const addBadge = (txt, warn) => {{
        const sp = document.createElement('span');
        sp.className = 'badge' + (warn ? ' warn' : '');
        sp.textContent = txt;
        sopMeta.appendChild(sp);
      }};
      if (s.tools_required && s.tools_required.length) addBadge('Tools: ' + s.tools_required.join(', '), false);
      if (s.torque_spec) addBadge('Torque: ' + s.torque_spec, false);
      if (s.estimated_minutes) addBadge(s.estimated_minutes + ' min', false);
      if (s.safety_warning) addBadge('Safety: ' + s.safety_warning, true);

      for (const b of (s.bom || [])) {{
        const tr = document.createElement('tr');
        const td1 = document.createElement('td'); td1.textContent = b.part_no;
        const td2 = document.createElement('td'); td2.textContent = String(b.qty);
        const pm = (DATA.part_metadata || {{}})[b.part_no] || {{}};
        const td3 = document.createElement('td'); td3.textContent = [pm.material, pm.finish, pm.vendor].filter(Boolean).join(' / ') || '-';
        tr.appendChild(td1); tr.appendChild(td2); tr.appendChild(td3);
        sopBom.appendChild(tr);
      }}

      const prev = new Set();
      for (let i = 0; i < idx; i++) for (const p of DATA.steps[i].parts) for (const lid of p.leaf_ids) prev.add(lid);
      const curMap = new Map();
      for (const p of s.parts) for (const lid of p.leaf_ids) curMap.set(lid, p);
      for (const [id, m] of meshById.entries()) {{
        if (curMap.has(id)) {{
          const sp = curMap.get(id);
          m.visible = true; m.material.color.setHex(0x3F7CCB);
          m.position.copy(m.userData.origPos).add(new THREE.Vector3(...sp.remove_dir).multiplyScalar(sp.explode_dist * explodeFactor));
        }} else if (prev.has(id)) {{
          m.visible = true; m.material.color.setHex(0xB9BCC1); m.position.copy(m.userData.origPos);
        }} else {{
          m.visible = false;
        }}
      }}
    }}

    const bar = document.getElementById('bar');
    const slider = document.getElementById('explodeSlider');
    bar.querySelector('button[data-step="-1"]').onclick = () => showStep(-1);
    DATA.steps.forEach((s, i) => {{
      const b = document.createElement('button');
      b.dataset.step = i; b.textContent = `S${{s.step_number}}`;
      b.onclick = () => showStep(i);
      bar.insertBefore(b, slider.parentElement);
    }});
    slider.oninput = (e) => {{
      explodeFactor = parseFloat(e.target.value) || 0;
      if (currentIdx >= 0) showStep(currentIdx);
    }};
    const playBtn = document.getElementById('playBtn');
    playBtn.onclick = () => {{
      if (playTimer) {{
        clearInterval(playTimer); playTimer = null; playBtn.textContent = 'Play'; return;
      }}
      if (currentIdx < 0) showStep(0);
      playBtn.textContent = 'Pause';
      playTimer = setInterval(() => {{
        const nxt = currentIdx + 1;
        if (nxt >= DATA.steps.length) {{
          clearInterval(playTimer); playTimer = null; playBtn.textContent = 'Play'; return;
        }}
        showStep(nxt);
      }}, 1600);
    }};

    (function animate() {{ requestAnimationFrame(animate); renderer.render(scene, camera); }})();
  </script>
</body>
</html>"""
    html_path.write_text(html, encoding="utf-8")
    return html_path


def _safe_csv_cell(val: object) -> str:
    s = str(val or "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def export_bom_csv_bytes(result: ImportResult) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    meta_map = result.settings.part_metadata or {}
    resolve_part_no = _build_part_no_resolver(result)
    active_steps, _ = _resolve_steps_for_export(
        result, "recorded" if (result.recorded_sequence and result.recorded_sequence.steps) else "automatic"
    )
    _, bom_item_map = _assign_stable_item_numbers(result, active_steps)
    writer.writerow(["Item", "Part No.", "Qty", "STEP name", "Type", "Material", "Finish", "Vendor", "Source"])
    for idx_b, b in enumerate(result.top_level_bom, start=1):
        pm = meta_map.get(b.part_no)
        ino = b.item_no if b.item_no is not None else bom_item_map.get((b.part_no, b.step_name), idx_b)
        writer.writerow([
            ino,
            _safe_csv_cell(resolve_part_no(b.part_no, b.step_name)),
            b.qty,
            _safe_csv_cell(b.step_name),
            b.node_type,
            _safe_csv_cell(pm.material if pm else ""),
            _safe_csv_cell(pm.finish if pm else ""),
            _safe_csv_cell(pm.vendor if pm else ""),
            _safe_csv_cell(pm.make_or_buy if pm else ""),
        ])
    return buf.getvalue().encode("utf-8")


def export_bom_xlsx_bytes(result: ImportResult) -> bytes:
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Top-Level BOM"
    headers = ["Item", "Part No.", "Qty", "STEP name", "Type", "Material", "Finish", "Vendor", "Source"]
    ws.append(headers)
    fill = PatternFill(start_color="0B2A4A", end_color="0B2A4A", fill_type="solid")
    font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
    meta_map = result.settings.part_metadata or {}
    resolve_part_no = _build_part_no_resolver(result)
    active_steps, _ = _resolve_steps_for_export(
        result, "recorded" if (result.recorded_sequence and result.recorded_sequence.steps) else "automatic"
    )
    _, bom_item_map = _assign_stable_item_numbers(result, active_steps)
    for idx_b, b in enumerate(result.top_level_bom, start=1):
        pm = meta_map.get(b.part_no)
        ino = b.item_no if b.item_no is not None else bom_item_map.get((b.part_no, b.step_name), idx_b)
        ws.append([
            ino,
            _safe_csv_cell(resolve_part_no(b.part_no, b.step_name)),
            b.qty,
            _safe_csv_cell(b.step_name),
            b.node_type,
            _safe_csv_cell(pm.material if pm else ""),
            _safe_csv_cell(pm.finish if pm else ""),
            _safe_csv_cell(pm.vendor if pm else ""),
            _safe_csv_cell(pm.make_or_buy if pm else ""),
        ])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
