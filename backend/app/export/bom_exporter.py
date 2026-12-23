"""BOM CSV and XLSX exporters sharing one tabular row builder."""

from __future__ import annotations

import csv
import io

from ..cad.brep_features import get_cached_brep_features
from ..cad.geometry_utils import collect_extracted_metadata_by_part_no, collect_leaves, resolve_effective_part_meta
from ..models import ImportResult
from ..part_classifier import classify_part_with_evidence
from .sheet_planner import (
    _assign_stable_item_numbers,
    _build_part_no_resolver,
    _resolve_steps_for_export,
)

BOM_HEADERS = ["Item", "Part No.", "Qty", "STEP name", "Type", "Material", "Finish", "Vendor", "Source"]
BOM_HEADERS_WITH_ESTIMATED = [
    "Item",
    "Part No.",
    "Qty",
    "STEP name",
    "Type",
    "Identified Form (estimated)",
    "Assembly Role (estimated)",
    "Material",
    "Finish",
    "Vendor",
    "Source",
]


def _safe_csv_cell(val: object) -> str:
    s = str(val or "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _build_bom_rows(
    result: ImportResult,
    sequence_source: str | None = None,
    include_estimated_identification: bool = False,
) -> list[list]:
    meta_map = result.settings.part_metadata or {}
    extracted_map = collect_extracted_metadata_by_part_no(result.tree)
    resolve_part_no = _build_part_no_resolver(result)
    eff_src = sequence_source or (
        "recorded" if (result.recorded_sequence and result.recorded_sequence.steps) else "automatic"
    )
    active_steps, _ = _resolve_steps_for_export(result, eff_src)
    _, bom_item_map = _assign_stable_item_numbers(result, active_steps)

    suppressed = set(result.settings.suppressed_leaf_ids or [])
    leaves = [lf for lf in collect_leaves(result.tree) if lf.id not in suppressed]
    rep_by_part = {}
    count_by_part: dict[str, int] = {}
    for lf in leaves:
        if lf.part_no:
            count_by_part[lf.part_no] = count_by_part.get(lf.part_no, 0) + 1
            rep_by_part.setdefault(lf.part_no, lf)

    rows: list[list] = []
    for idx_b, b in enumerate(result.top_level_bom, start=1):
        if suppressed and b.node_type == "part" and count_by_part.get(b.part_no, 0) == 0:
            continue
        eff = resolve_effective_part_meta(b.part_no, meta_map, extracted_map)
        ino = b.item_no if b.item_no is not None else bom_item_map.get((b.part_no, b.step_name), idx_b)
        if include_estimated_identification:
            rep = rep_by_part.get(b.part_no)
            feat = get_cached_brep_features(rep.mesh_id) if (rep and rep.mesh_id) else None
            local_bbox = (rep.bbox.min, rep.bbox.max) if (rep and rep.bbox is not None) else None
            bbox_dims = (
                (
                    abs(float(local_bbox[1][0]) - float(local_bbox[0][0])),
                    abs(float(local_bbox[1][1]) - float(local_bbox[0][1])),
                    abs(float(local_bbox[1][2]) - float(local_bbox[0][2])),
                )
                if local_bbox is not None
                else None
            )
            cls_res = classify_part_with_evidence(
                b.part_no,
                b.step_name,
                role_overrides=result.settings.role_overrides,
                extracted_metadata=rep.extracted_metadata if rep else None,
                part_type_overrides=getattr(result.settings, "part_type_overrides", None),
                brep_features=feat,
                bbox_dims=bbox_dims,
                volume_mm3=float(rep.volume_mm3 or 0.0) if rep else 0.0,
                instance_count=max(int(b.qty or 1), int(count_by_part.get(b.part_no, 1))),
            )
            rows.append([
                ino,
                _safe_csv_cell(resolve_part_no(b.part_no, b.step_name)),
                b.qty,
                _safe_csv_cell(b.step_name),
                b.node_type,
                _safe_csv_cell(cls_res.get("part_type", "unknown")),
                _safe_csv_cell(cls_res.get("assembly_role", "inner")),
                _safe_csv_cell(eff["material"]),
                _safe_csv_cell(eff["finish"]),
                _safe_csv_cell(eff["vendor"]),
                _safe_csv_cell(eff["make_or_buy"]),
            ])
        else:
            rows.append([
                ino,
                _safe_csv_cell(resolve_part_no(b.part_no, b.step_name)),
                b.qty,
                _safe_csv_cell(b.step_name),
                b.node_type,
                _safe_csv_cell(eff["material"]),
                _safe_csv_cell(eff["finish"]),
                _safe_csv_cell(eff["vendor"]),
                _safe_csv_cell(eff["make_or_buy"]),
            ])
    return rows


def export_bom_csv_bytes(
    result: ImportResult,
    sequence_source: str | None = None,
    include_estimated_identification: bool = False,
) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(BOM_HEADERS_WITH_ESTIMATED if include_estimated_identification else BOM_HEADERS)
    for row in _build_bom_rows(
        result,
        sequence_source=sequence_source,
        include_estimated_identification=include_estimated_identification,
    ):
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


def export_bom_xlsx_bytes(
    result: ImportResult,
    sequence_source: str | None = None,
    include_estimated_identification: bool = False,
) -> bytes:
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    try:
        ws = wb.active
        ws.title = "Top-Level BOM"
        ws.append(BOM_HEADERS_WITH_ESTIMATED if include_estimated_identification else BOM_HEADERS)
        fill = PatternFill(start_color="0B2A4A", end_color="0B2A4A", fill_type="solid")
        font = Font(color="FFFFFF", bold=True)
        for cell in ws[1]:
            cell.fill = fill
            cell.font = font
        for row in _build_bom_rows(
            result,
            sequence_source=sequence_source,
            include_estimated_identification=include_estimated_identification,
        ):
            ws.append(row)
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()
    finally:
        wb.close()
