"""External BOM CSV/TSV/XLSX import preview and matching routes."""

from __future__ import annotations

import csv
import io

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from ..part_classifier import classify_part_with_evidence, normalize_part_no
from ..projects.store import load_cached_result
from ..core.runtime import main_attr
from ..schemas.project import ImportResult
from ..schemas.requests import BomImportPreviewRequest

router = APIRouter()
_MAX_BOM_UPLOAD_BYTES = 16 * 1024 * 1024
_VALID_ROLES = ("base", "upright", "deck", "inner", "panel", "door", "fastener")
_ROLE_ALIASES = {
    "structure": "upright",
    "frame": "upright",
    "internal": "inner",
    "cover": "panel",
    "lid": "panel",
    "hardware": "fastener",
}
_PN_HEADER_ALIASES = ("part_no", "part_number", "pn", "item")
_MAX_META_TEXT_LEN = 120


def _sanitize_excel_cell(val: object) -> object:
    if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{val}"
    return val


def _norm_header(h: object) -> str:
    return str(h or "").strip().lower().replace(" ", "_").rstrip(".")


def _parse_bom_preview_rows(result: ImportResult, rows: list[dict[str, str]]) -> dict:
    valid_roles = set(_VALID_ROLES)
    role_aliases = _ROLE_ALIASES
    if not rows:
        raise HTTPException(
            status_code=400,
            detail="The uploaded file has no data rows. Export the Excel template, fill in at least one row, and try again.",
        )

    sample_headers = {_norm_header(k) for k in rows[0].keys()}
    if not (sample_headers & set(_PN_HEADER_ALIASES)):
        found = ", ".join(sorted(h for h in sample_headers if h)) or "(none)"
        raise HTTPException(
            status_code=400,
            detail=f"Missing required 'part_no' column. Found columns: {found}. Expected: part_no, role, material, finish, vendor, source.",
        )

    known_parts: dict[str, list[str]] = {}
    for line in list(result.top_level_bom or []) + list(result.flat_bom or []):
        pn = (line.part_no or line.step_name or "").strip()
        if not pn:
            continue
        norm = normalize_part_no(pn).lower()
        known_parts.setdefault(norm, [])
        if pn not in known_parts[norm]:
            known_parts[norm].append(pn)

    matched: list[dict] = []
    unmatched: list[dict] = []
    invalid: list[dict] = []
    duplicates: list[dict] = []
    seen_pn_rows: dict[str, int] = {}
    proposed_roles: dict[str, str] = {}
    proposed_meta: dict[str, dict] = {}
    for row_idx, row in enumerate(rows, start=2):
        norm_row = {_norm_header(k): str(v or "").strip() for k, v in row.items()}
        raw_pn = (
            norm_row.get("part_no")
            or norm_row.get("part_number")
            or norm_row.get("pn")
            or norm_row.get("item")
            or ""
        )
        if not raw_pn:
            continue
        norm_pn = normalize_part_no(raw_pn).lower()
        if norm_pn in seen_pn_rows:
            duplicates.append({
                "row": row_idx,
                "first_row": seen_pn_rows[norm_pn],
                "part_no": raw_pn,
                "reason": f"Duplicate part_no (already on row {seen_pn_rows[norm_pn]}). Later row values will override earlier ones.",
            })
        else:
            seen_pn_rows[norm_pn] = row_idx

        targets = known_parts.get(norm_pn, [])
        raw_role = (norm_row.get("role") or norm_row.get("category") or "").lower().strip()
        is_auto_role = raw_role in {"", "auto", "(auto)"} or raw_role.startswith("auto (")
        mapped_role = role_aliases.get(raw_role, raw_role)
        if not is_auto_role and mapped_role not in valid_roles:
            invalid.append({
                "row": row_idx,
                "part_no": raw_pn,
                "field": "role",
                "value": raw_role,
                "reason": f"Invalid role '{raw_role}'. Allowed: auto, {', '.join(_VALID_ROLES)}.",
            })
        role_val = mapped_role if (not is_auto_role and mapped_role in valid_roles) else None

        raw_source = (norm_row.get("make_or_buy") or norm_row.get("source") or "").lower().strip()
        is_empty_source = raw_source in {"", "-", "not set", "unset", "none"}
        if not is_empty_source and raw_source not in {"make", "buy"}:
            invalid.append({
                "row": row_idx,
                "part_no": raw_pn,
                "field": "source",
                "value": raw_source,
                "reason": f"Invalid source '{raw_source}'. Allowed: make, buy (or leave blank).",
            })
        source_val = raw_source if raw_source in {"make", "buy"} else ""

        meta_patch: dict[str, str | None] = {"make_or_buy": source_val}
        for field in ("material", "finish", "vendor"):
            val = norm_row.get(field) or ""
            if len(val) > _MAX_META_TEXT_LEN:
                invalid.append({
                    "row": row_idx,
                    "part_no": raw_pn,
                    "field": field,
                    "value": val[:24] + "...",
                    "reason": f"Value is too long ({len(val)} chars). Max allowed is {_MAX_META_TEXT_LEN}.",
                })
                meta_patch[field] = None
            else:
                meta_patch[field] = val or None

        has_meta = any(bool(v) for v in meta_patch.values())
        if not targets:
            unmatched.append({
                "row": row_idx,
                "part_no": raw_pn,
                "role": role_val,
                "reason": "Part number does not exist in this project.",
            })
            continue
        for target_pn in targets:
            if role_val:
                proposed_roles[target_pn] = role_val
            if has_meta:
                proposed_meta[target_pn] = {k: v for k, v in meta_patch.items() if v != "" and v is not None}
            matched.append({
                "row": row_idx,
                "csv_part_no": raw_pn,
                "matched_part_no": target_pn,
                "role": role_val,
                "meta": proposed_meta.get(target_pn, {}),
            })
    return {
        "matched": matched,
        "unmatched": unmatched,
        "invalid": invalid,
        "duplicates": duplicates,
        "proposed_role_overrides": proposed_roles,
        "proposed_part_metadata": proposed_meta,
    }


@router.get("/api/project/{file_hash}/parts-roles-template.xlsx")
def export_parts_roles_excel(file_hash: str):
    """Export current parts & roles as an editable Excel workbook with dropdown validation."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Parts & Roles"

    headers = [
        ("part_no", 22, False),
        ("step_name", 28, False),
        ("qty", 8, False),
        ("detected_role", 16, False),
        ("role", 16, True),
        ("material", 22, True),
        ("finish", 20, True),
        ("vendor", 22, True),
        ("source", 12, True),
    ]

    header_fill = PatternFill("solid", fgColor="0B2A4A")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    ro_fill = PatternFill("solid", fgColor="F1F5F9")
    edit_fill = PatternFill("solid", fgColor="FFFFFF")
    center = Alignment(horizontal="center", vertical="center")
    left = Alignment(horizontal="left", vertical="center")

    for col_idx, (name, width, _editable) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=name)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center if name in ("qty", "source") else left
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width

    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 24

    role_overrides = result.settings.role_overrides or {}
    part_meta = result.settings.part_metadata or {}

    for row_idx, b in enumerate(result.top_level_bom or [], start=2):
        cls_res = classify_part_with_evidence(
            b.part_no,
            b.step_name,
            role_overrides=role_overrides,
        )
        detected = str(cls_res.get("assembly_role") or cls_res.get("part_type") or "")
        if detected in ("unknown", "generic"):
            detected = ""
        pm = part_meta.get(b.part_no)
        values = [
            _sanitize_excel_cell(b.part_no),
            _sanitize_excel_cell(b.step_name),
            int(b.qty),
            _sanitize_excel_cell(detected),
            _sanitize_excel_cell(role_overrides.get(b.part_no, "")),
            _sanitize_excel_cell(pm.material if pm and pm.material else ""),
            _sanitize_excel_cell(pm.finish if pm and pm.finish else ""),
            _sanitize_excel_cell(pm.vendor if pm and pm.vendor else ""),
            _sanitize_excel_cell(pm.make_or_buy if pm and pm.make_or_buy else ""),
        ]
        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            editable = headers[col_idx - 1][2]
            cell.fill = edit_fill if editable else ro_fill
            cell.alignment = center if headers[col_idx - 1][0] in ("qty", "source") else left

    last_row = max(2, len(result.top_level_bom or []) + 1)
    ws.auto_filter.ref = f"A1:I{last_row}"

    # Real Excel dropdowns for role (col E) and source (col I)
    role_dv = DataValidation(
        type="list",
        formula1=f'"auto,{",".join(_VALID_ROLES)}"',
        allow_blank=True,
    )
    role_dv.promptTitle = "Part Role"
    role_dv.prompt = f"Choose: auto, {', '.join(_VALID_ROLES)}"
    role_dv.errorTitle = "Invalid Role"
    role_dv.error = f"Select one of: auto, {', '.join(_VALID_ROLES)}"
    ws.add_data_validation(role_dv)
    role_dv.add(f"E2:E{last_row + 50}")

    source_dv = DataValidation(
        type="list",
        formula1='"make,buy"',
        allow_blank=True,
    )
    source_dv.promptTitle = "Part Source"
    source_dv.prompt = "Choose: make or buy (or leave blank)"
    source_dv.errorTitle = "Invalid Source"
    source_dv.error = "Select make or buy."
    ws.add_data_validation(source_dv)
    source_dv.add(f"I2:I{last_row + 50}")

    # Instructions sheet
    help_ws = wb.create_sheet("Instructions")
    help_ws.column_dimensions["A"].width = 20
    help_ws.column_dimensions["B"].width = 16
    help_ws.column_dimensions["C"].width = 56
    help_rows = [
        ("Column", "Editable", "Description / Allowed Values"),
        ("part_no", "No", "Part number from the CAD model (used to match rows on import)."),
        ("step_name", "No", "Original name from the STEP file (reference only)."),
        ("qty", "No", "Quantity in the assembly (reference only)."),
        ("detected_role", "No", "Automatic role detected by the app (reference only)."),
        ("role", "Yes (Dropdown)", f"Override step order role: auto, {', '.join(_VALID_ROLES)}."),
        ("material", "Yes", "Optional material name for exported BOM/PDF (max 120 chars)."),
        ("finish", "Yes", "Optional surface finish for exported BOM/PDF (max 120 chars)."),
        ("vendor", "Yes", "Optional supplier name for exported BOM/PDF (max 120 chars)."),
        ("source", "Yes (Dropdown)", "Optional sourcing: make or buy (leave blank for Not set)."),
    ]
    for r_i, row_vals in enumerate(help_rows, start=1):
        for c_i, v in enumerate(row_vals, start=1):
            c = help_ws.cell(row=r_i, column=c_i, value=v)
            if r_i == 1:
                c.fill = header_fill
                c.font = header_font
            elif c_i == 1:
                c.font = Font(bold=True)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in (result.assembly_name or "project"))
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}_parts_roles.xlsx"'},
    )


@router.post("/api/project/{file_hash}/bom-import-preview")
def preview_bom_import(file_hash: str, req: BomImportPreviewRequest):
    """Parse BOM CSV/TSV text and return preview matches without mutating settings until confirmed."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    text = (req.csv_text or "").strip()
    if not text:
        return {"matched": [], "unmatched": [], "invalid": [], "duplicates": [], "proposed_role_overrides": {}, "proposed_part_metadata": {}}
    dialect = csv.excel_tab if ("\t" in text.splitlines()[0] and "," not in text.splitlines()[0]) else csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    return _parse_bom_preview_rows(result, [dict(r) for r in reader])


@router.post("/api/project/{file_hash}/bom-import-preview-file")
def preview_bom_import_file(file_hash: str, file: UploadFile = File(...)):
    """Parse uploaded BOM CSV/TSV/XLSX file and return preview matches for confirmation."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    data = file.file.read(_MAX_BOM_UPLOAD_BYTES + 1)
    if len(data) > _MAX_BOM_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="BOM file exceeds 16 MB limit.")
    fname = (file.filename or "").lower()
    rows: list[dict[str, str]] = []
    if fname.endswith(".xlsx"):
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid XLSX file: {exc}")
        try:
            ws = wb["Parts & Roles"] if "Parts & Roles" in wb.sheetnames else wb.active
            if ws is not None:
                it = ws.iter_rows(values_only=True)
                headers = [str(c or "").strip() for c in next(it, ())]
                for r in it:
                    rows.append(
                        {headers[i]: str(r[i] if i < len(r) and r[i] is not None else "") for i in range(len(headers))}
                    )
        finally:
            wb.close()
    else:
        text = data.decode("utf-8-sig", errors="replace").strip()
        if text:
            dialect = csv.excel_tab if ("\t" in text.splitlines()[0] and "," not in text.splitlines()[0]) else csv.excel
            reader = csv.DictReader(io.StringIO(text), dialect=dialect)
            rows = [dict(r) for r in reader]
    return _parse_bom_preview_rows(result, rows)
