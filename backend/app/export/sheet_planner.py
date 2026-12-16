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

from ..cad.geometry_utils import collect_leaves as _collect_leaves
from ..i18n.translator import get_strings, tr
from ..models import AssemblyNode, ImportResult, SubassemblySpec
from ..project_migration import recompute_step_boms
from ..simulator import compute_simulation_badge, load_simulation_report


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
        from ..models import AssemblyStep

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
            "subtitle": tr(lang, "overview_subtitle"),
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
                "subtitle": tr(lang, "bom_cont_subtitle"),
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
                "subtitle": tr(lang, "main_step_subtitle", step=step.step_number, total=len(active_steps)),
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
                tr(lang, "rear_check_note"),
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


