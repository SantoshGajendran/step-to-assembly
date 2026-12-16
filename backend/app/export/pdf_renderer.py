"""Playwright Chromium sheet renderer for A3/A4 vector PDF and PNG exports."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Callable, Literal, Optional

from ..browser_utils import launch_chromium_browser
from ..core.io_utils import atomic_write_bytes, sanitize_export_filename
from ..models import ImportResult
from .sheet_planner import _parse_page_range, _resolve_steps_for_export, plan_sheets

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
    safe_asm = sanitize_export_filename(result.assembly_name) or "assembly"
    pdf_name = sanitize_export_filename(filename) or f"{safe_asm}_Assembly_Steps.pdf"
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
        if not specs:
            raise ValueError(f"Step {step_number} was not found in the export sheet plan.")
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
        try:
            page = browser.new_page(viewport={"width": vp_w, "height": vp_h})
            page.goto(f"{base_url}/sheet-renderer/sheet_renderer.html", wait_until="networkidle")
            if progress_cb:
                progress_cb(15.0, "Preloading 3D meshes")
            page.evaluate("async (glbFiles) => await window.preloadMeshes(glbFiles)", result.glb_files)
            if cancel_check and cancel_check():
                raise RuntimeError("PDF export cancelled by user.")

            total = len(specs)
            for idx, spec in enumerate(specs):
                if cancel_check and cancel_check():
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
        finally:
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
    pdf_buf = io.BytesIO()
    writer.write(pdf_buf)
    atomic_write_bytes(pdf_path, pdf_buf.getvalue())

    if export_pngs and png_zip_path is not None:
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname, data in png_files:
                zf.writestr(fname, data)
        atomic_write_bytes(png_zip_path, zip_buf.getvalue())

    if progress_cb:
        progress_cb(100.0, f"Saved {pdf_path.name}")
    return pdf_path, png_zip_path


