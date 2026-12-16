"""BOM CSV and XLSX exporters sharing one tabular row builder."""

from __future__ import annotations

import csv
import io

from ..models import ImportResult
from .sheet_planner import (
    _assign_stable_item_numbers,
    _build_part_no_resolver,
    _resolve_steps_for_export,
)

BOM_HEADERS = ["Item", "Part No.", "Qty", "STEP name", "Type", "Material", "Finish", "Vendor", "Source"]


def _safe_csv_cell(val: object) -> str:
    s = str(val or "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _build_bom_rows(result: ImportResult) -> list[list]:
    meta_map = result.settings.part_metadata or {}
    resolve_part_no = _build_part_no_resolver(result)
    active_steps, _ = _resolve_steps_for_export(
        result,
        "recorded" if (result.recorded_sequence and result.recorded_sequence.steps) else "automatic",
    )
    _, bom_item_map = _assign_stable_item_numbers(result, active_steps)
    rows: list[list] = []
    for idx_b, b in enumerate(result.top_level_bom, start=1):
        pm = meta_map.get(b.part_no)
        ino = b.item_no if b.item_no is not None else bom_item_map.get((b.part_no, b.step_name), idx_b)
        rows.append([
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
    return rows


def export_bom_csv_bytes(result: ImportResult) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(BOM_HEADERS)
    for row in _build_bom_rows(result):
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


def export_bom_xlsx_bytes(result: ImportResult) -> bytes:
    import openpyxl
    from openpyxl.styles import Font, PatternFill

    wb = openpyxl.Workbook()
    try:
        ws = wb.active
        ws.title = "Top-Level BOM"
        ws.append(BOM_HEADERS)
        fill = PatternFill(start_color="0B2A4A", end_color="0B2A4A", fill_type="solid")
        font = Font(color="FFFFFF", bold=True)
        for cell in ws[1]:
            cell.fill = fill
            cell.font = font
        for row in _build_bom_rows(result):
            ws.append(row)
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()
    finally:
        wb.close()
