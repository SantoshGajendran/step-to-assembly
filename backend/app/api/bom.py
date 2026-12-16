"""External BOM CSV/TSV/XLSX import preview and matching routes."""

from __future__ import annotations

import csv
import io

from fastapi import APIRouter, File, HTTPException, UploadFile

from ..part_classifier import normalize_part_no
from ..projects.store import load_cached_result
from ..core.runtime import main_attr
from ..schemas.project import ImportResult
from ..schemas.requests import BomImportPreviewRequest

router = APIRouter()
_MAX_BOM_UPLOAD_BYTES = 16 * 1024 * 1024


def _parse_bom_preview_rows(result: ImportResult, rows: list[dict[str, str]]) -> dict:
    valid_roles = {"base", "upright", "deck", "inner", "panel", "door", "fastener"}
    role_aliases = {
        "structure": "upright",
        "frame": "upright",
        "internal": "inner",
        "cover": "panel",
        "lid": "panel",
        "hardware": "fastener",
    }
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
    proposed_roles: dict[str, str] = {}
    proposed_meta: dict[str, dict] = {}
    for row in rows:
        norm_row = {str(k or "").strip().lower().replace(" ", "_"): str(v or "").strip() for k, v in row.items()}
        raw_pn = (
            norm_row.get("part_no")
            or norm_row.get("part_number")
            or norm_row.get("pn")
            or norm_row.get("item")
            or ""
        )
        if not raw_pn:
            continue
        targets = known_parts.get(normalize_part_no(raw_pn).lower(), [])
        raw_role = (norm_row.get("role") or norm_row.get("category") or "").lower()
        mapped_role = role_aliases.get(raw_role, raw_role)
        role_val = mapped_role if mapped_role in valid_roles else None
        meta_patch = {
            "material": norm_row.get("material") or None,
            "finish": norm_row.get("finish") or None,
            "vendor": norm_row.get("vendor") or None,
            "make_or_buy": (norm_row.get("make_or_buy") or norm_row.get("source") or "").lower()
            if (norm_row.get("make_or_buy") or norm_row.get("source") or "").lower() in {"make", "buy"}
            else "",
        }
        has_meta = any(bool(v) for v in meta_patch.values())
        if not targets:
            unmatched.append({"part_no": raw_pn, "role": role_val, "reason": "No matching part in STEP BOM"})
            continue
        for target_pn in targets:
            if role_val:
                proposed_roles[target_pn] = role_val
            if has_meta:
                proposed_meta[target_pn] = {k: v for k, v in meta_patch.items() if v != "" and v is not None}
            matched.append({
                "csv_part_no": raw_pn,
                "matched_part_no": target_pn,
                "role": role_val,
                "meta": proposed_meta.get(target_pn, {}),
            })
    return {
        "matched": matched,
        "unmatched": unmatched,
        "proposed_role_overrides": proposed_roles,
        "proposed_part_metadata": proposed_meta,
    }


@router.post("/api/project/{file_hash}/bom-import-preview")
def preview_bom_import(file_hash: str, req: BomImportPreviewRequest):
    """Parse BOM CSV/TSV text and return preview matches without mutating settings until confirmed."""
    result = main_attr("_load_cached_result", load_cached_result)(file_hash)
    text = (req.csv_text or "").strip()
    if not text:
        return {"matched": [], "unmatched": [], "proposed_role_overrides": {}, "proposed_part_metadata": {}}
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
            ws = wb.active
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
