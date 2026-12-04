"""A3 landscape vector PDF, PNG, and BOM CSV/XLSX exporters."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
import re
import zipfile
from datetime import date
from pathlib import Path
from typing import Callable, Literal, Optional

import fitz
import numpy as np
import openpyxl
import trimesh
from openpyxl.styles import Font, PatternFill
from playwright.sync_api import sync_playwright

from .models import AssemblyNode, ImportResult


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


def sanitise_filename(name: str, replacement: str = "_") -> str:
    """Sanitise a filename component for Windows/POSIX filesystems."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', replacement, name.strip())
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("._ ")
    return cleaned or "Untitled"


def build_step_pdf_filename(assembly_name: str, step_index_1based: int, step_title: str) -> str:
    model = sanitise_filename(assembly_name)
    title = sanitise_filename(step_title)
    return f"{model}_Step{step_index_1based:02d}_{title}.pdf"


def resolve_collision_path(
    out_dir: Path,
    filename: str,
    collision_mode: Literal["ask", "overwrite", "revision"] = "revision",
) -> Path:
    """Resolve destination path safely without silent overwrites unless requested."""
    target = out_dir / filename
    if not target.exists() or collision_mode == "overwrite":
        return target
    if collision_mode == "ask":
        raise FileExistsError(f"File already exists: {target}")
    stem = target.stem
    suffix = target.suffix
    rev = 2
    while True:
        cand = out_dir / f"{stem}_rev{rev}{suffix}"
        if not cand.exists():
            return cand
        rev += 1


def compute_step_content_hash(step) -> str:
    """Deterministic hash of step title, notes, parts, order, and StepConfig."""
    payload = {
        "step_id": getattr(step, "step_id", ""),
        "title": step.title,
        "notes": step.notes,
        "parts": [
            {
                "unit_id": p.unit_id,
                "part_no": p.part_no,
                "step_name": p.step_name,
                "remove_dir": p.remove_dir,
                "explode_dist": p.explode_dist,
                "custom_dir": getattr(p, "custom_dir", None),
                "explode_dist_ratio": getattr(p, "explode_dist_ratio", None),
                "move_with_parent_id": getattr(p, "move_with_parent_id", None),
            }
            for p in step.parts
        ],
        "config": step.config.model_dump() if getattr(step, "config", None) else {},
    }
    raw = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _model_diagonal(result: ImportResult) -> float:
    bb = result.tree.bbox
    if not bb:
        return 1000.0
    diag = math.sqrt(
        (bb.max[0] - bb.min[0]) ** 2
        + (bb.max[1] - bb.min[1]) ** 2
        + (bb.max[2] - bb.min[2]) ** 2
    )
    return diag if diag > 1e-3 else 1000.0


def _resolve_steps_for_export(
    result: ImportResult,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
):
    """Return (active_steps, source_label) for PDF export."""
    if (
        sequence_source == "recorded"
        and result.recorded_sequence is not None
        and len(result.recorded_sequence.steps) > 0
    ):
        from .models import BomLine

        resolved = []
        for idx, st in enumerate(result.recorded_sequence.steps, start=1):
            bom_counts: dict[tuple[str, str], dict] = {}
            for p in st.parts:
                key = (p.part_no, p.step_name)
                if key not in bom_counts:
                    bom_counts[key] = {
                        "part_no": p.part_no,
                        "qty": 0,
                        "step_name": p.step_name,
                        "node_type": "subassembly" if p.node_type == "subassembly" else "part",
                        "volume_mm3": 0.0,
                    }
                bom_counts[key]["qty"] += 1
            title = (st.title or "").strip()
            if not title:
                pns = ", ".join(list(dict.fromkeys(p.part_no for p in st.parts))[:3])
                title = f"Step {idx} - {pns or 'Assembly'}"
            resolved.append(
                st.model_copy(
                    update={
                        "step_number": idx,
                        "title": title,
                        "notes": st.notes or f"PRELIMINARY: Install {', '.join(k[0] for k in bom_counts)}.",
                        "bom": [BomLine(**v) for v in bom_counts.values()],
                    }
                )
            )
        return resolved, "My clicked sequence"
    return result.steps, "Automatic"


def build_sheet_specs(
    result: ImportResult,
    lock_camera: bool = False,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
) -> list[dict]:
    """Build ordered sheet specification dicts (Overview, Sub-assemblies, Steps, Rear view)."""
    all_leaves = _collect_leaves(result.tree)
    leaf_by_id = {l.id: l for l in all_leaves}
    today_str = date.today().isoformat()
    active_steps, _ = _resolve_steps_for_export(result, sequence_source)

    total_sheets = 1 + len(result.subassemblies) + len(active_steps) + 1
    specs: list[dict] = []

    # Sheet 1: Overview — order top-level BOM by installation sequence
    bom_by_key = {(b.part_no, b.step_name): b for b in result.top_level_bom}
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
            ordered_bom.append(b)

    overview_notes = [
        f"Build order: sub-assemblies (sheets 2-{1 + len(result.subassemblies)}), then main steps 1-{len(active_steps)}."
    ]
    if result.checks.single_part_subassemblies:
        overview_notes.append(
            "Single-part sub-assemblies (no exploded sheet): "
            + ", ".join(result.checks.single_part_subassemblies)
            + "."
        )
    for d in result.checks.duplicates:
        overview_notes.append(d.message)

    specs.append(
        {
            "sheet_num": 1,
            "total_sheets": total_sheets,
            "title": f"{result.assembly_name} - Assembly Overview",
            "subtitle": "Top-level bill of materials (sub-assemblies count as one line)",
            "assembly_name": result.assembly_name,
            "filename": result.filename,
            "date_str": today_str,
            "units": result.units,
            "bom": [b.model_dump() for b in ordered_bom],
            "notes": overview_notes,
            "fixed_quadrant": 0,
            "auto_quadrant": False,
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

    # Sheets 2..k: Multi-part sub-assemblies
    sheet_idx = 2
    for sub in result.subassemblies:
        sub_instances = []
        sub_arrows = []
        label_counter = 1
        for sp in sub.parts:
            leaf = leaf_by_id.get(sp.node_id)
            if not leaf or not leaf.mesh_id:
                continue
            if sp.is_base:
                tr = leaf.transform
                role = "overview"  # light blue
            else:
                dx, dy, dz = (v * sp.explode_dist * 0.85 for v in sp.explode_dir)
                tr = _translate_matrix(leaf.transform, dx, dy, dz)
                role = "new"  # blue
                if leaf.bbox:
                    c = [0.5 * (leaf.bbox.min[i] + leaf.bbox.max[i]) for i in range(3)]
                    sub_arrows.append(
                        {"start": [c[0] + dx, c[1] + dy, c[2] + dz], "end": c}
                    )
            sub_instances.append(
                {
                    "mesh_id": leaf.mesh_id,
                    "transform": tr,
                    "role": role,
                    "label_id": label_counter,
                    "part_no": sp.part_no,
                }
            )
            label_counter += 1

        specs.append(
            {
                "sheet_num": sheet_idx,
                "total_sheets": total_sheets,
                "title": f"Sub-assembly {sub.part_no}",
                "subtitle": f"STEP name: {sub.step_name}  |  quantity per {result.assembly_name}: {sub.qty_per_top_level}",
                "assembly_name": result.assembly_name,
                "filename": result.filename,
                "date_str": today_str,
                "units": result.units,
                "bom": [b.model_dump() for b in sub.bom],
                "notes": sub.notes,
                "fixed_quadrant": 0,
                "auto_quadrant": not lock_camera,
                "instances": sub_instances,
                "arrows": sub_arrows,
            }
        )
        sheet_idx += 1

    # Main Steps 1..M
    model_diag = _model_diagonal(result)
    prev_leaf_ids: set[str] = set()
    base_leaf_ids: set[str] = set()
    if active_steps:
        for sp in active_steps[0].parts:
            base_leaf_ids.update(sp.leaf_ids)

    quadrant_idx_map = {"iso_nw": 0, "iso_ne": 1, "iso_se": 2, "iso_sw": 3}

    for step_idx_0, step in enumerate(active_steps):
        cfg = getattr(step, "config", None)
        explode_factor = cfg.explode_factor if cfg else 1.0
        auto_spacing = cfg.auto_spacing if cfg else True
        prev_mode = cfg.previous_parts_mode if cfg else "grey"
        base_always = cfg.base_part_always_visible if cfg else True
        new_color = cfg.new_parts_color if cfg else "#1657B4"
        show_arrows = cfg.show_arrows if cfg else True
        show_labels = cfg.show_labels if cfg else True
        show_edges = cfg.show_edges if cfg else True
        quad_str = cfg.quadrant if cfg else "iso_ne"
        cam_state = cfg.camera_state.model_dump() if (cfg and cfg.camera_state) else None
        step_lock_cam = (cfg.lock_camera if cfg else False) or lock_camera
        paper_size = cfg.paper_size if cfg else result.settings.page_size
        orientation = cfg.orientation if cfg else "landscape"
        view_zoom = cfg.view_zoom if cfg else 1.0
        sheet_numbering = cfg.sheet_numbering if cfg else "sequence"
        show_parts_table = cfg.show_parts_table if cfg else True
        show_notes = cfg.show_notes if cfg else True
        show_legend = cfg.show_legend if cfg else True
        show_title_block = cfg.show_title_block if cfg else True
        stamp = cfg.stamp if cfg else "PRELIMINARY"
        table_columns = cfg.table_columns if cfg else ["part_no", "qty", "step_name"]

        step_instances = []
        step_arrows = []
        new_leaf_map = {}
        label_counter = 1

        part_ranks: dict[str, int] = {}
        for sp in step.parts:
            if sp.part_no not in part_ranks:
                part_ranks[sp.part_no] = len(part_ranks)

        part_by_id = {sp.unit_id: sp for sp in step.parts}

        def _part_delta(sp_obj, seen=None):
            if seen is None:
                seen = set()
            if sp_obj.unit_id in seen:
                return (0.0, 0.0, 0.0)
            seen.add(sp_obj.unit_id)
            raw_dir = getattr(sp_obj, "custom_dir", None) or sp_obj.remove_dir
            rdir = list(raw_dir)
            if not getattr(sp_obj, "custom_dir", None) and rdir[1] < -0.25:
                rdir = [rdir[0], abs(rdir[1]), rdir[2]]
            dlen = math.sqrt(rdir[0] ** 2 + rdir[1] ** 2 + rdir[2] ** 2) or 1.0
            rdir = [rdir[0] / dlen, rdir[1] / dlen, rdir[2] / dlen]

            rank = part_ranks[sp_obj.part_no]
            stagger_mult = (
                1.0
                if not auto_spacing
                else (
                    0.0
                    if (step_idx_0 == 0 and rank == 0)
                    else (0.55 + 0.55 * (rank - (1 if step_idx_0 == 0 else 0)))
                )
            )
            ratio = getattr(sp_obj, "explode_dist_ratio", None)
            base_dist = ratio * model_diag if ratio is not None else sp_obj.explode_dist
            eff_dist = base_dist * stagger_mult * explode_factor
            dx, dy, dz = (v * eff_dist for v in rdir)
            parent_id = getattr(sp_obj, "move_with_parent_id", None)
            if parent_id and parent_id in part_by_id:
                pdx, pdy, pdz = _part_delta(part_by_id[parent_id], seen)
                dx, dy, dz = dx + pdx, dy + pdy, dz + pdz
            return (dx, dy, dz)

        for sp in step.parts:
            dx, dy, dz = _part_delta(sp)
            c = sp.center
            if show_arrows and math.sqrt(dx * dx + dy * dy + dz * dz) > 10.0:
                step_arrows.append({"start": [c[0] + dx, c[1] + dy, c[2] + dz], "end": c})
            lid_id = label_counter
            label_counter += 1
            for lid in sp.leaf_ids:
                new_leaf_map[lid] = (sp, (dx, dy, dz), lid_id)

        for l in all_leaves:
            if not l.mesh_id:
                continue
            if l.id in new_leaf_map:
                sp, (dx, dy, dz), lid_id = new_leaf_map[l.id]
                step_instances.append(
                    {
                        "mesh_id": l.mesh_id,
                        "transform": _translate_matrix(l.transform, dx, dy, dz),
                        "role": "new",
                        "label_id": lid_id,
                        "part_no": sp.part_no,
                    }
                )
            elif l.id in prev_leaf_ids:
                is_base = l.id in base_leaf_ids
                if prev_mode == "hidden" and not (base_always and is_base):
                    continue
                step_instances.append(
                    {
                        "mesh_id": l.mesh_id,
                        "transform": l.transform,
                        "role": "prev",
                        "label_id": 0,
                        "part_no": l.part_no,
                    }
                )

        sheet_label = (
            "1 OF 1"
            if sheet_numbering == "standalone"
            else f"{sheet_idx} OF {total_sheets}"
        )

        # Warnings for preview & export report
        step_warnings: list[str] = []
        if len(step.title) > 55:
            step_warnings.append("Step title is long and may wrap or clip in the header.")
        if len(step.notes or "") > 450:
            step_warnings.append("Step notes are long and may clip in the notes panel.")

        specs.append(
            {
                "step_id": getattr(step, "step_id", ""),
                "step_index_1based": step_idx_0 + 1,
                "step_content_hash": compute_step_content_hash(step),
                "sheet_num": sheet_idx,
                "total_sheets": total_sheets,
                "sheet_label": sheet_label,
                "title": step.title,
                "subtitle": f"Main assembly step {step_idx_0 + 1} of {len(active_steps)}",
                "assembly_name": result.assembly_name,
                "filename": result.filename,
                "date_str": today_str,
                "units": result.units,
                "bom": [b.model_dump() for b in step.bom],
                "notes": [step.notes] if step.notes else [],
                "fixed_quadrant": quadrant_idx_map.get(quad_str, 1),
                "auto_quadrant": (quad_str != "custom") and not step_lock_cam and cam_state is None,
                "camera_state": cam_state,
                "paper_size": paper_size,
                "orientation": orientation,
                "view_zoom": view_zoom,
                "new_parts_color": new_color,
                "prev_opacity": 0.25 if prev_mode == "transparent" else 1.0,
                "show_arrows": show_arrows,
                "show_labels": show_labels,
                "show_edges": show_edges,
                "show_parts_table": show_parts_table,
                "show_notes": show_notes,
                "show_legend": show_legend,
                "show_title_block": show_title_block,
                "stamp": stamp,
                "table_columns": table_columns,
                "warnings": step_warnings,
                "instances": step_instances,
                "arrows": step_arrows,
            }
        )
        sheet_idx += 1
        prev_leaf_ids.update(new_leaf_map.keys())

    # Final sheet: Completed Assembly (rear view)
    specs.append(
        {
            "sheet_num": total_sheets,
            "total_sheets": total_sheets,
            "title": f"{result.assembly_name} - Completed Assembly (rear view)",
            "subtitle": "",
            "assembly_name": result.assembly_name,
            "filename": result.filename,
            "date_str": today_str,
            "units": result.units,
            "bom": [],
            "notes": [
                "Front view: see sheet 1.",
                "Check all fasteners tight, doors aligned, panels flush.",
            ],
            "fixed_quadrant": 2,
            "auto_quadrant": False,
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
    return specs


def _parse_page_range(page_range: Optional[str], total_sheets: int) -> set[int]:
    if not page_range or page_range.strip().lower() in ("all", "*"):
        return set(range(1, total_sheets + 1))
    selected: set[int] = set()
    for part in page_range.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = max(1, int(a)), min(total_sheets, int(b))
            selected.update(range(lo, hi + 1))
        elif part.isdigit():
            v = int(part)
            if 1 <= v <= total_sheets:
                selected.add(v)
    return selected or set(range(1, total_sheets + 1))


def _spec_page_dims(spec: dict, default_page_size: str) -> tuple[str, str, int, int]:
    ps = spec.get("paper_size", default_page_size)
    orient = spec.get("orientation", "landscape")
    w_mm = 297 if ps == "A4" else 420
    h_mm = 210 if ps == "A4" else 297
    if orient == "portrait":
        w_mm, h_mm = h_mm, w_mm
    vp_w = int(round(w_mm * 3.7795275591))
    vp_h = int(round(h_mm * 3.7795275591))
    return f"{w_mm}mm", f"{h_mm}mm", vp_w, vp_h


def _spec_cache_key(spec: dict) -> str:
    h = spec.get("step_content_hash") or ""
    if not h:
        return ""
    ps = spec.get("paper_size", "A3")
    orient = spec.get("orientation", "landscape")
    sl = sanitise_filename(spec.get("sheet_label", str(spec.get("sheet_num", 0))))
    return f"{h}_{ps}_{orient}_{sl}"


def _build_sheet_svg(page, spec: dict, vp_w: int, vp_h: int) -> bytes:
    """Export a self-contained SVG of the rendered sheet (3D raster + vector overlay + metadata)."""
    view_src = page.evaluate("() => document.getElementById('viewImg').src") or ""
    overlay_inner = page.evaluate("() => document.getElementById('overlaySvg').innerHTML") or ""
    title = spec.get("title", "")
    sheet_lbl = spec.get("sheet_label", f"{spec.get('sheet_num', 1)} OF {spec.get('total_sheets', 1)}")
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{vp_w}" height="{vp_h}" viewBox="0 0 {vp_w} {vp_h}">'
        f'<rect width="100%" height="100%" fill="#ffffff" stroke="#000000" stroke-width="2"/>'
        f'<image href="{view_src}" x="12" y="12" width="{int(vp_w*0.64)}" height="{int(vp_h*0.9)}" preserveAspectRatio="xMidYMid meet"/>'
        f'<g transform="translate(12,12)">{overlay_inner}</g>'
        f'<text x="{int(vp_w*0.67)}" y="48" font-family="Arial, sans-serif" font-size="22" font-weight="700" fill="#000000">{title}</text>'
        f'<text x="{vp_w - 24}" y="{vp_h - 18}" text-anchor="end" font-family="Arial, sans-serif" font-size="14" font-weight="700" fill="#000000">{sheet_lbl}</text>'
        f"</svg>"
    )
    return svg.encode("utf-8")


def export_step_csv_bytes(step) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Part No.", "Qty", "STEP name", "Type"])
    for b in step.bom:
        writer.writerow([b.part_no, b.qty, b.step_name, b.node_type])
    return buf.getvalue().encode("utf-8")


def render_step_preview(
    result: ImportResult,
    base_url: str,
    cache_dir: Path,
    step_id: str,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    lock_camera: bool = False,
) -> dict:
    """Render a single step sheet PNG preview + warnings + suggested filename using the exact PDF renderer."""
    all_specs = build_sheet_specs(result, lock_camera=lock_camera, sequence_source=sequence_source)
    spec = next((s for s in all_specs if s.get("step_id") == step_id), None)
    if spec is None:
        raise ValueError(f"Step not found: {step_id}")

    cache_key = _spec_cache_key(spec)
    sheet_cache_dir = cache_dir / result.file_hash / "sheet_cache"
    sheet_cache_dir.mkdir(parents=True, exist_ok=True)
    cached_png = sheet_cache_dir / f"{cache_key}.png" if cache_key else None

    if cached_png and cached_png.exists():
        png_bytes = cached_png.read_bytes()
    else:
        _, _, vp_w, vp_h = _spec_page_dims(spec, result.settings.page_size)
        with sync_playwright() as p:
            browser = p.chromium.launch(
                channel="msedge",
                headless=True,
                args=["--enable-webgl", "--use-gl=angle"],
            )
            page = browser.new_page(viewport={"width": vp_w, "height": vp_h})
            page.goto(f"{base_url}/sheet-renderer/sheet_renderer.html", wait_until="networkidle")
            page.evaluate("async (glbFiles) => await window.preloadMeshes(glbFiles)", result.glb_files)
            page.evaluate("async (s) => await window.renderSheet(s)", spec)
            png_bytes = page.screenshot(type="png")
            browser.close()
        if cached_png:
            cached_png.write_bytes(png_bytes)

    suggested_name = build_step_pdf_filename(
        result.assembly_name,
        spec.get("step_index_1based", 1),
        spec.get("title", "Step"),
    )
    return {
        "step_id": step_id,
        "step_index": spec.get("step_index_1based", 1),
        "title": spec.get("title", ""),
        "sheet_label": spec.get("sheet_label", ""),
        "suggested_filename": suggested_name,
        "content_hash": spec.get("step_content_hash", ""),
        "warnings": spec.get("warnings", []),
        "png_base64": base64.b64encode(png_bytes).decode("ascii"),
        "settings_snapshot": {
            "paper_size": spec.get("paper_size"),
            "orientation": spec.get("orientation"),
            "sheet_label": spec.get("sheet_label"),
            "prev_opacity": spec.get("prev_opacity"),
            "stamp": spec.get("stamp"),
            "table_columns": spec.get("table_columns"),
        },
    }


def export_steps_advanced(
    result: ImportResult,
    base_url: str,
    cache_dir: Path,
    *,
    output_dir: Optional[Path] = None,
    filename: Optional[str] = None,
    step_id: Optional[str] = None,
    step_ids: Optional[list[str]] = None,
    page_range: Optional[str] = None,
    step_number: Optional[int] = None,
    separate_files: bool = False,
    collision_mode: Literal["ask", "overwrite", "revision"] = "revision",
    export_png: bool = False,
    export_svg: bool = False,
    export_csv: bool = False,
    lock_camera: bool = False,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """Export single step, selected steps, range, or all steps with caching, cancellation, and extras."""
    out_dir = output_dir if output_dir is not None else (cache_dir / result.file_hash / "exports")
    out_dir.mkdir(parents=True, exist_ok=True)
    all_specs = build_sheet_specs(result, lock_camera=lock_camera, sequence_source=sequence_source)
    active_steps, src_label = _resolve_steps_for_export(result, sequence_source)
    step_by_id = {getattr(st, "step_id", ""): st for st in active_steps}

    if step_id:
        specs = [s for s in all_specs if s.get("step_id") == step_id]
    elif step_ids:
        wanted = set(step_ids)
        specs = [s for s in all_specs if s.get("step_id") in wanted]
    elif step_number is not None:
        target_sheet = 1 + len(result.subassemblies) + step_number
        specs = [s for s in all_specs if s["sheet_num"] == target_sheet]
    else:
        allowed = _parse_page_range(page_range, len(all_specs))
        specs = [s for s in all_specs if s["sheet_num"] in allowed]

    if not specs:
        raise ValueError("No matching steps or sheets found to export.")

    sheet_cache_dir = cache_dir / result.file_hash / "sheet_cache"
    sheet_cache_dir.mkdir(parents=True, exist_ok=True)

    if progress_cb:
        progress_cb(5.0, "Starting headless renderer")

    merged_doc = fitz.open() if not separate_files else None
    step_results: list[dict] = []
    extra_files: list[str] = []
    primary_pdf_path: Optional[Path] = None

    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="msedge",
            headless=True,
            args=["--enable-webgl", "--use-gl=angle"],
        )
        page = browser.new_page(viewport={"width": 1587, "height": 1123})
        page.goto(f"{base_url}/sheet-renderer/sheet_renderer.html", wait_until="networkidle")
        if progress_cb:
            progress_cb(15.0, "Preloading 3D meshes")
        page.evaluate("async (glbFiles) => await window.preloadMeshes(glbFiles)", result.glb_files)

        total = len(specs)
        for idx, spec in enumerate(specs):
            if cancel_check and cancel_check():
                if progress_cb:
                    progress_cb(100.0, "Export cancelled")
                break
            sid = spec.get("step_id") or f"sheet_{spec['sheet_num']}"
            try:
                page_w, page_h, vp_w, vp_h = _spec_page_dims(spec, result.settings.page_size)
                page.set_viewport_size({"width": vp_w, "height": vp_h})
                cache_key = _spec_cache_key(spec)
                cached_pdf = sheet_cache_dir / f"{cache_key}.pdf" if cache_key else None
                cached_png = sheet_cache_dir / f"{cache_key}.png" if cache_key else None

                need_render = (
                    cached_pdf is None
                    or not cached_pdf.exists()
                    or export_svg
                    or (export_png and (cached_png is None or not cached_png.exists()))
                )
                if need_render:
                    page.evaluate("async (s) => await window.renderSheet(s)", spec)
                    page_pdf_bytes = page.pdf(
                        width=page_w,
                        height=page_h,
                        print_background=True,
                        margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
                    )
                    if cached_pdf:
                        cached_pdf.write_bytes(page_pdf_bytes)
                    if cached_png or export_png:
                        png_bytes = page.screenshot(type="png")
                        if cached_png:
                            cached_png.write_bytes(png_bytes)
                else:
                    page_pdf_bytes = cached_pdf.read_bytes()
                    png_bytes = cached_png.read_bytes() if (export_png and cached_png and cached_png.exists()) else b""

                if separate_files or len(specs) == 1:
                    default_name = (
                        filename
                        if (filename and len(specs) == 1)
                        else build_step_pdf_filename(
                            result.assembly_name,
                            spec.get("step_index_1based", spec["sheet_num"]),
                            spec.get("title", "Step"),
                        )
                    )
                    if not default_name.lower().endswith(".pdf"):
                        default_name += ".pdf"
                    dest = resolve_collision_path(out_dir, default_name, collision_mode)
                    if separate_files:
                        sub_doc = fitz.open(stream=page_pdf_bytes, filetype="pdf")
                        sub_doc.save(str(dest))
                        sub_doc.close()
                        if primary_pdf_path is None:
                            primary_pdf_path = dest
                    else:
                        sub_doc = fitz.open(stream=page_pdf_bytes, filetype="pdf")
                        merged_doc.insert_pdf(sub_doc)
                        sub_doc.close()
                        primary_pdf_path = dest
                    stem_base = dest.with_suffix("")
                else:
                    sub_doc = fitz.open(stream=page_pdf_bytes, filetype="pdf")
                    merged_doc.insert_pdf(sub_doc)
                    sub_doc.close()
                    stem_base = out_dir / sanitise_filename(f"{result.assembly_name}_Step{spec.get('step_index_1based', spec['sheet_num']):02d}")

                if export_png and png_bytes:
                    png_out = Path(f"{stem_base}.png")
                    png_out.write_bytes(png_bytes)
                    extra_files.append(str(png_out))
                if export_svg:
                    svg_out = Path(f"{stem_base}.svg")
                    svg_out.write_bytes(_build_sheet_svg(page, spec, vp_w, vp_h))
                    extra_files.append(str(svg_out))
                if export_csv and sid in step_by_id:
                    csv_out = Path(f"{stem_base}.csv")
                    csv_out.write_bytes(export_step_csv_bytes(step_by_id[sid]))
                    extra_files.append(str(csv_out))

                step_results.append(
                    {
                        "step_id": sid,
                        "title": spec.get("title", ""),
                        "status": "ok",
                        "file_path": str(primary_pdf_path or ""),
                        "content_hash": spec.get("step_content_hash", ""),
                        "cached": not need_render,
                    }
                )
            except Exception as exc:
                step_results.append(
                    {
                        "step_id": sid,
                        "title": spec.get("title", ""),
                        "status": "error",
                        "error": str(exc),
                    }
                )

            if progress_cb:
                pct = 20.0 + 75.0 * ((idx + 1) / total)
                progress_cb(pct, f"Rendered sheet {spec['sheet_num']} ({idx + 1}/{total})")

        browser.close()

    if merged_doc is not None and merged_doc.page_count > 0:
        if primary_pdf_path is None:
            pdf_name = filename or f"{sanitise_filename(result.assembly_name)}_Assembly_Steps.pdf"
            if not pdf_name.lower().endswith(".pdf"):
                pdf_name += ".pdf"
            primary_pdf_path = resolve_collision_path(out_dir, pdf_name, collision_mode)
        merged_doc.set_metadata(
            {
                "title": f"{result.assembly_name} - Assembly Sequence",
                "subject": f"Sequence source: {src_label}",
                "keywords": f"STEP-to-Assembly, Sequence source: {src_label}",
                "creator": "STEP-to-Assembly",
            }
        )
        merged_doc.save(str(primary_pdf_path))
        merged_doc.close()
        for r in step_results:
            if r["status"] == "ok" and not r["file_path"]:
                r["file_path"] = str(primary_pdf_path)

    if progress_cb:
        progress_cb(100.0, f"Saved {primary_pdf_path.name if primary_pdf_path else 'export'}")

    return {
        "pdf_path": str(primary_pdf_path) if primary_pdf_path else None,
        "extra_files": extra_files,
        "step_results": step_results,
    }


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
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> tuple[Path, Optional[Path]]:
    """Render selected sheets via headless Chromium/Edge + Three.js into A3 landscape vector PDF."""
    out_dir = output_dir if output_dir is not None else (cache_dir / result.file_hash / "exports")
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_name = filename or f"{result.assembly_name}_Assembly_Steps.pdf"
    if not pdf_name.lower().endswith(".pdf"):
        pdf_name += ".pdf"
    pdf_path = out_dir / pdf_name
    png_zip_path = out_dir / f"{result.assembly_name}_Sheets_PNG.zip" if export_pngs else None

    all_specs = build_sheet_specs(result, lock_camera=lock_camera, sequence_source=sequence_source)
    _, src_label = _resolve_steps_for_export(result, sequence_source)
    if step_number is not None:
        target_sheet = 1 + len(result.subassemblies) + step_number
        specs = [s for s in all_specs if s["sheet_num"] == target_sheet]
    else:
        allowed = _parse_page_range(page_range, len(all_specs))
        specs = [s for s in all_specs if s["sheet_num"] in allowed]

    if not specs:
        specs = all_specs

    merged_doc = fitz.open()
    png_files: list[tuple[str, bytes]] = []

    if progress_cb:
        progress_cb(5.0, "Starting headless renderer")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="msedge",
            headless=True,
            args=["--enable-webgl", "--use-gl=angle"],
        )
        page = browser.new_page(viewport={"width": 1587, "height": 1123})
        page.goto(f"{base_url}/sheet-renderer/sheet_renderer.html", wait_until="networkidle")
        if progress_cb:
            progress_cb(15.0, "Preloading 3D meshes")
        page.evaluate("async (glbFiles) => await window.preloadMeshes(glbFiles)", result.glb_files)

        total = len(specs)
        for idx, spec in enumerate(specs):
            page_w, page_h, vp_w, vp_h = _spec_page_dims(spec, result.settings.page_size)
            page.set_viewport_size({"width": vp_w, "height": vp_h})
            page.evaluate("async (s) => await window.renderSheet(s)", spec)
            page_pdf_bytes = page.pdf(
                width=page_w,
                height=page_h,
                print_background=True,
                margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
            )
            sub_doc = fitz.open(stream=page_pdf_bytes, filetype="pdf")
            merged_doc.insert_pdf(sub_doc)
            sub_doc.close()

            if export_pngs:
                png_bytes = page.screenshot(type="png")
                png_files.append((f"sheet_{spec['sheet_num']:02d}.png", png_bytes))
            if progress_cb:
                pct = 20.0 + 75.0 * ((idx + 1) / total)
                progress_cb(pct, f"Rendered sheet {spec['sheet_num']} ({idx + 1}/{total})")

        browser.close()

    merged_doc.set_metadata(
        {
            "title": f"{result.assembly_name} - Assembly Sequence",
            "subject": f"Sequence source: {src_label}",
            "keywords": f"STEP-to-Assembly, Sequence source: {src_label}",
            "creator": "STEP-to-Assembly",
        }
    )
    merged_doc.save(str(pdf_path))
    merged_doc.close()

    if export_pngs and png_zip_path is not None:
        with zipfile.ZipFile(png_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname, data in png_files:
                zf.writestr(fname, data)

    if progress_cb:
        progress_cb(100.0, f"Saved {pdf_path.name}")
    return pdf_path, png_zip_path


def export_interactive_html(result: ImportResult, cache_dir: Path, out_dir: Path) -> Path:
    """Export a standalone offline interactive 3D HTML file with embedded meshes & steps."""
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / f"{result.assembly_name}_3D_Interactive.html"

    # Embed compact mesh JSON (vertices + faces) per unique mesh_id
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
        "meshes": meshes_json,
        "instances": instances,
        "steps": [s.model_dump() for s in result.steps],
    }

    three_path = Path(__file__).resolve().parents[2] / "frontend" / "node_modules" / "three" / "build" / "three.module.min.js"
    three_b64 = base64.b64encode(three_path.read_bytes()).decode("ascii") if three_path.exists() else ""

    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>{result.assembly_name} — Interactive 3D Assembly</title>
  <style>
    * {{ box-sizing: border-box; font-family: Inter, Segoe UI, Arial, sans-serif; }}
    body {{ margin: 0; display: flex; flex-direction: column; height: 100vh; overflow: hidden; }}
    header {{ background: #0B2A4A; color: #fff; padding: 10px 16px; display: flex; justify-content: space-between; align-items: center; font-size: 13px; font-weight: 700; }}
    #wrap {{ flex: 1; position: relative; }}
    canvas {{ width: 100%; height: 100%; display: block; }}
    #bar {{ background: #f8fafc; border-top: 1px solid #cbd5e1; padding: 8px 14px; display: flex; gap: 6px; overflow-x: auto; align-items: center; }}
    button {{ padding: 5px 10px; border: 1px solid #cbd5e1; background: #fff; border-radius: 4px; cursor: pointer; font-size: 12px; font-weight: 600; }}
    button.active {{ background: #3F7CCB; color: #fff; border-color: #3F7CCB; }}
    #info {{ position: absolute; top: 12px; left: 12px; background: rgba(255,255,255,0.95); border: 1px solid #0B2A4A; border-radius: 6px; padding: 8px 12px; font-size: 12px; max-width: 360px; }}
  </style>
</head>
<body>
  <header><span>{result.assembly_name} — Standalone Interactive 3D</span><span>Drag to Orbit • Scroll to Zoom</span></header>
  <div id="wrap"><div id="info">Overview — {len(instances)} parts</div></div>
  <div id="bar"><button class="active" data-step="-1">Overview</button></div>
  <script type="module">
    import * as THREE from "data:text/javascript;base64,{three_b64}";
    const DATA = {json.dumps(payload)};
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
      geoms.set(mid, g);
    }}

    const group = new THREE.Group();
    scene.add(group);
    const meshById = new Map();
    const bounds = new THREE.Box3();
    for (const inst of DATA.instances) {{
      const g = geoms.get(inst.mesh_id); if (!g) continue;
      const mat = new THREE.MeshStandardMaterial({{ color: 0x8FA9D0, roughness: 0.55 }});
      const mesh = new THREE.Mesh(g, mat);
      const m4 = new THREE.Matrix4().fromArray(inst.transform).transpose();
      m4.decompose(mesh.position, mesh.quaternion, mesh.scale);
      mesh.userData = {{ origPos: mesh.position.clone() }};
      group.add(mesh);
      meshById.set(inst.id, mesh);
      bounds.expandByObject(mesh);
    }}

    const center = new THREE.Vector3(); const size = new THREE.Vector3();
    bounds.getCenter(center); bounds.getSize(size);
    const maxDim = Math.max(size.x, size.y, size.z, 100);
    const camera = new THREE.PerspectiveCamera(35, wrap.clientWidth / wrap.clientHeight, 1, maxDim * 20);
    let theta = -0.7, phi = 1.1, radius = maxDim * 2.1;
    function updateCam() {{
      camera.position.set(
        center.x + radius * Math.sin(phi) * Math.sin(theta),
        center.y + radius * Math.cos(phi),
        center.z + radius * Math.sin(phi) * Math.cos(theta)
      );
      camera.lookAt(center);
    }}
    updateCam();

    let dragging = false, lx = 0, ly = 0;
    renderer.domElement.addEventListener('pointerdown', e => {{ dragging = true; lx = e.clientX; ly = e.clientY; }});
    window.addEventListener('pointerup', () => dragging = false);
    window.addEventListener('pointermove', e => {{
      if (!dragging) return;
      theta -= (e.clientX - lx) * 0.008;
      phi = Math.max(0.15, Math.min(Math.PI - 0.15, phi - (e.clientY - ly) * 0.008));
      lx = e.clientX; ly = e.clientY; updateCam();
    }});
    renderer.domElement.addEventListener('wheel', e => {{ radius = Math.max(maxDim * 0.4, Math.min(maxDim * 6, radius * (1 + e.deltaY * 0.001))); updateCam(); }});

    function showStep(idx) {{
      document.querySelectorAll('#bar button').forEach(b => b.classList.toggle('active', parseInt(b.dataset.step) === idx));
      if (idx < 0) {{
        document.getElementById('info').textContent = `Overview — ${{DATA.instances.length}} parts`;
        for (const m of meshById.values()) {{ m.visible = true; m.material.color.setHex(0x8FA9D0); m.position.copy(m.userData.origPos); }}
        return;
      }}
      const s = DATA.steps[idx];
      document.getElementById('info').innerHTML = `<strong>${{s.title}}</strong><br>${{s.notes}}`;
      const prev = new Set();
      for (let i = 0; i < idx; i++) for (const p of DATA.steps[i].parts) for (const lid of p.leaf_ids) prev.add(lid);
      const curMap = new Map();
      for (const p of s.parts) for (const lid of p.leaf_ids) curMap.set(lid, p);
      for (const [id, m] of meshById.entries()) {{
        if (curMap.has(id)) {{
          const sp = curMap.get(id);
          m.visible = true; m.material.color.setHex(0x3F7CCB);
          m.position.copy(m.userData.origPos).add(new THREE.Vector3(...sp.remove_dir).multiplyScalar(sp.explode_dist * 0.7));
        }} else if (prev.has(id)) {{
          m.visible = true; m.material.color.setHex(0xB9BCC1); m.position.copy(m.userData.origPos);
        }} else {{
          m.visible = false;
        }}
      }}
    }}

    const bar = document.getElementById('bar');
    bar.querySelector('button').onclick = () => showStep(-1);
    DATA.steps.forEach((s, i) => {{
      const b = document.createElement('button');
      b.dataset.step = i; b.textContent = `S${{s.step_number}}`;
      b.onclick = () => showStep(i);
      bar.appendChild(b);
    }});

    (function animate() {{ requestAnimationFrame(animate); renderer.render(scene, camera); }})();
  </script>
</body>
</html>"""
    html_path.write_text(html, encoding="utf-8")
    return html_path



def export_bom_csv_bytes(result: ImportResult) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Part No.", "Qty", "STEP name", "Type"])
    for b in result.top_level_bom:
        writer.writerow([b.part_no, b.qty, b.step_name, b.node_type])
    return buf.getvalue().encode("utf-8")


def export_bom_xlsx_bytes(result: ImportResult) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Top-Level BOM"
    headers = ["Part No.", "Qty", "STEP name", "Type"]
    ws.append(headers)
    fill = PatternFill(start_color="0B2A4A", end_color="0B2A4A", fill_type="solid")
    font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
    for b in result.top_level_bom:
        ws.append([b.part_no, b.qty, b.step_name, b.node_type])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
