"""Interactive 3D PDF exporter: embeds ECMA-363 U3D + preset step views + poster fallback."""

from __future__ import annotations

import io
import time
from datetime import date
from pathlib import Path
from typing import Callable, Literal, Optional

import numpy as np

from .browser_utils import launch_chromium_browser
from .models import AssemblyNode, ImportResult
from .pdf_exporter import _build_export_provenance_lines, _build_part_no_resolver, _resolve_steps_for_export, export_interactive_html, export_pdf_and_pngs
from .u3d_writer import QualityTier, build_u3d_bytes


def _collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    for c in node.children:
        out.extend(_collect_leaves(c))
    return out


def _model_bounds(result: ImportResult) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    leaves = _collect_leaves(result.tree)
    mins, maxs = [], []
    for l in leaves:
        if l.bbox:
            mins.append(l.bbox.min)
            maxs.append(l.bbox.max)
    if not mins:
        bmin = np.array([-100.0, -100.0, -100.0])
        bmax = np.array([100.0, 100.0, 100.0])
        return bmin, bmax, np.zeros(3), 346.0
    bmin = np.min(mins, axis=0)
    bmax = np.max(maxs, axis=0)
    center = 0.5 * (bmin + bmax)
    diag = max(50.0, float(np.linalg.norm(bmax - bmin)))
    return bmin, bmax, center, diag


def _c2w_matrix(center: np.ndarray, view_dir: np.ndarray, dist: float) -> tuple[list[float], float]:
    """Compute PDF 3DView /C2W 12-float camera-to-world matrix and /CO orbit distance."""
    forward = -view_dir / np.linalg.norm(view_dir)  # camera looks along -forward in view space
    up_hint = np.array([0.0, 0.0, 1.0]) if abs(forward[1]) > 0.92 else np.array([0.0, 1.0, 0.0])
    right = np.cross(forward, up_hint)
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0.0, 0.0])
    right = right / np.linalg.norm(right)
    up = np.cross(right, forward)
    up = up / np.linalg.norm(up)

    cam_pos = center + (view_dir / np.linalg.norm(view_dir)) * dist
    # PDF /C2W: [rx, ry, rz, ux, uy, uz, -fx, -fy, -fz, tx, ty, tz]
    z_axis = -forward
    c2w = [
        float(right[0]), float(right[1]), float(right[2]),
        float(up[0]), float(up[1]), float(up[2]),
        float(z_axis[0]), float(z_axis[1]), float(z_axis[2]),
        float(cam_pos[0]), float(cam_pos[1]), float(cam_pos[2]),
    ]
    return c2w, float(dist)


def _make_3d_view(
    name: str,
    c2w: list[float],
    co: float,
    node_states: Optional[list[dict]] = None,
):
    from pypdf.generic import (
        ArrayObject,
        BooleanObject,
        DictionaryObject,
        FloatObject,
        NameObject,
        TextStringObject,
    )

    v = DictionaryObject()
    v[NameObject("/Type")] = NameObject("/3DView")
    v[NameObject("/XN")] = TextStringObject(name)
    v[NameObject("/IN")] = TextStringObject(name)
    v[NameObject("/MS")] = NameObject("/M")
    v[NameObject("/C2W")] = ArrayObject([FloatObject(round(x, 5)) for x in c2w])
    v[NameObject("/CO")] = FloatObject(round(co, 3))

    proj = DictionaryObject()
    proj[NameObject("/Subtype")] = NameObject("/O")  # Orthographic
    proj[NameObject("/OS")] = FloatObject(1.0)
    proj[NameObject("/OB")] = NameObject("/Min")
    v[NameObject("/P")] = proj

    bg = DictionaryObject()
    bg[NameObject("/Type")] = NameObject("/3DBG")
    bg[NameObject("/C")] = ArrayObject([FloatObject(1.0), FloatObject(1.0), FloatObject(1.0)])
    v[NameObject("/BG")] = bg

    if node_states is not None:
        v[NameObject("/NR")] = BooleanObject(True)
        sa = ArrayObject()
        for ns in node_states:
            nd = DictionaryObject()
            nd[NameObject("/Type")] = NameObject("/3DNode")
            nd[NameObject("/N")] = TextStringObject(ns["name"])
            nd[NameObject("/V")] = BooleanObject(ns["visible"])
            nd[NameObject("/O")] = FloatObject(ns.get("opacity", 1.0))
            if ns.get("matrix"):
                nd[NameObject("/M")] = ArrayObject([FloatObject(round(x, 4)) for x in ns["matrix"]])
            sa.append(nd)
        v[NameObject("/SA")] = sa
    return v


def _render_poster_png(
    result: ImportResult,
    base_url: str,
    cache_dir: Path,
) -> Optional[bytes]:
    """Render a crisp isometric poster PNG for non-3D PDF viewers."""
    try:
        from playwright.sync_api import sync_playwright
        from .pdf_exporter import build_sheet_specs

        spec = build_sheet_specs(result)[0]
        with sync_playwright() as p:
            browser = launch_chromium_browser(p)
            page = browser.new_page(viewport={"width": 1200, "height": 900})
            page.goto(f"{base_url}/sheet-renderer/sheet_renderer.html", wait_until="networkidle")
            page.evaluate("async (g) => await window.preloadMeshes(g)", result.glb_files)
            page.evaluate("async (s) => await window.renderSheet(s)", spec)
            # Capture only the 3D viewport area
            png_bytes = page.locator("#viewImg").screenshot(type="png")
            browser.close()
        return png_bytes
    except Exception:
        return None


def _build_cover_pdf_bytes(
    result: ImportResult,
    poster_png: Optional[bytes],
    include_step_list: bool,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    cache_dir: Optional[Path] = None,
) -> bytes:
    """Build A3 landscape Page 1 with title, BOM table, optional step list, and poster fallback."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import Table, TableStyle

    buf = io.BytesIO()
    w, h = landscape(A3)  # 1190.55 x 841.89 pt
    c = rl_canvas.Canvas(buf, pagesize=(w, h))

    # Outer border (1.5mm inset)
    m = 4.25
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(1.2)
    c.rect(m, m, w - 2 * m, h - 2 * m)

    # 3D Viewport / Poster box on left (~65%)
    vx, vy, vw, vh = 14, 52, 760, h - 72
    if poster_png:
        c.drawImage(ImageReader(io.BytesIO(poster_png)), vx, vy + 24, width=vw, height=vh - 30, preserveAspectRatio=True, anchor="c")

    # Notice for viewers that only display the poster
    c.setFillColorRGB(0.25, 0.28, 0.35)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(
        vx + 8,
        vy + 6,
        "Open in Adobe Acrobat or Reader to rotate the 3D model. An interactive HTML version is in the same folder.",
    )

    # Right panel: Title, subtitle, BOM table
    rx = 794
    rw = w - rx - 16
    c.setFillColorRGB(0, 0, 0)
    title_str = f"{result.assembly_name} - Interactive 3D"
    c.setFont("Helvetica-Bold", 17 if len(title_str) < 34 else 14)
    c.drawString(rx, h - 36, title_str)
    c.setFont("Helvetica", 9.5)
    c.drawString(rx, h - 52, "Click 3D model to activate rotation, model tree & step views")

    # BOM table
    resolve_part_no = _build_part_no_resolver(result)
    bom_rows = [["Part No.", "Qty", "STEP name"]]
    for b in result.top_level_bom[:36]:
        pno = resolve_part_no(b.part_no, b.step_name)
        bom_rows.append([pno[:22], str(b.qty), b.step_name[:32]])
    if len(result.top_level_bom) > 36:
        bom_rows.append(["...", f"+{len(result.top_level_bom) - 36}", "See full BOM export"])

    row_h = 12 if len(bom_rows) > 22 else 15
    fs = 6.8 if len(bom_rows) > 22 else 8.0
    tbl = Table(bom_rows, colWidths=[rw * 0.34, rw * 0.12, rw * 0.54], rowHeights=[15] + [row_h] * (len(bom_rows) - 1))
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B2A4A")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), fs),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#888888")),
                ("ALIGN", (1, 0), (1, -1), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    tw, th = tbl.wrapOn(c, rw, h - 180)
    tbl.drawOn(c, rx, h - 64 - th)

    cover_steps, _ = _resolve_steps_for_export(result, sequence_source)
    prov_lines = _build_export_provenance_lines(result, cache_dir, sequence_source, cover_steps)
    if include_step_list and cover_steps:
        sy = max(116, h - 82 - th)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(rx, sy, f"3D Preset Step Views ({len(cover_steps)} steps):")
        c.setFont("Helvetica", 7.5)
        for idx, s in enumerate(cover_steps[:10]):
            if sy - 12 - idx * 10 < 106:
                break
            c.drawString(rx, sy - 12 - idx * 10, s.title[:58])
    if prov_lines:
        py = 96
        c.setFont("Helvetica-Bold", 7.5)
        for pline in prov_lines[:4]:
            if py < 64:
                break
            c.drawString(rx, py, pline[:86])
            c.setFont("Helvetica", 7.0)
            py -= 9

    # Bottom-left legend (accurate for PDF 1.7 /3DNode visibility + exploded states)
    c.setFillColorRGB(0.33, 0.33, 0.33)
    c.setFont("Helvetica", 8)
    c.drawString(16, 20, "3D PDF Colors: Light Blue = assembly parts (use Acrobat Views menu for step visibility & exploded views)")

    # Bottom-right title block (aligned with sheet_renderer.html fields)
    tb_w, tb_h = 430, 56
    tb_x, tb_y = w - m - tb_w, m
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(1.0)
    c.rect(tb_x, tb_y, tb_w, tb_h)
    c.line(tb_x, tb_y + 25, tb_x + tb_w, tb_y + 25)
    c.line(tb_x + 195, tb_y, tb_x + 195, tb_y + tb_h)
    c.line(tb_x + 330, tb_y, tb_x + 330, tb_y + tb_h)
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica", 6.5)
    c.drawString(tb_x + 6, tb_y + 45, "ASSEMBLY")
    c.drawString(tb_x + 201, tb_y + 45, "SOURCE")
    c.drawString(tb_x + 336, tb_y + 45, "SHEET")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(tb_x + 6, tb_y + 31, result.assembly_name[:22])
    c.drawString(tb_x + 336, tb_y + 31, "3D COVER")
    c.setFont("Helvetica", 8.5)
    c.drawString(tb_x + 201, tb_y + 31, result.filename[:22])
    c.setFont("Helvetica-Bold", 8.0)
    org_lbl = f"{result.settings.company_name} — 3D ASSEMBLY" if result.settings.company_name else "INTERACTIVE 3D ASSEMBLY"
    c.drawString(tb_x + 6, tb_y + 9, org_lbl[:34])
    c.setFont("Helvetica", 8.5)
    c.drawString(tb_x + 201, tb_y + 9, f"DATE  {date.today().isoformat()}")
    c.drawString(tb_x + 336, tb_y + 9, f"UNITS  {result.units}")

    c.showPage()
    c.save()
    return buf.getvalue()


def export_3d_pdf(
    result: ImportResult,
    base_url: str,
    cache_dir: Path,
    output_dir: Path,
    quality: QualityTier = "medium",
    scope: Literal["whole", "step", "all_steps"] = "all_steps",
    selected_step_number: Optional[int] = None,
    include_instruction_pages: bool = False,
    include_exploded_views: bool = True,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    include_subassemblies: Optional[bool] = None,
    included_subassembly_ids: Optional[list[str]] = None,
    filename: Optional[str] = None,
    warnings_acknowledged: bool = False,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """
    Export <ModelName>_3D.pdf with embedded U3D 3D annotation, preset step views,
    poster fallback, and companion <ModelName>_3D_Interactive.html.
    """
    t0 = time.perf_counter()
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf_name = filename or f"{result.assembly_name}_3D.pdf"
    if not pdf_name.lower().endswith(".pdf"):
        pdf_name += ".pdf"
    pdf_path = output_dir / pdf_name

    if progress_cb:
        progress_cb(10.0, "Generating standalone interactive 3D HTML")
    html_path = export_interactive_html(result, cache_dir, output_dir, sequence_source=sequence_source)

    if cancel_check and cancel_check():
        raise RuntimeError("Export cancelled by user.")

    if progress_cb:
        progress_cb(25.0, "Rendering poster preview image")
    poster_png = _render_poster_png(result, base_url, cache_dir)

    if cancel_check and cancel_check():
        raise RuntimeError("Export cancelled by user.")

    if progress_cb:
        progress_cb(45.0, f"Building U3D 3D model ({quality} quality)")

    u3d_bytes: Optional[bytes] = None
    node_map: dict[str, str] = {}
    fallback_reason: Optional[str] = None
    try:
        u3d_bytes, node_map = build_u3d_bytes(result, cache_dir, quality=quality)
        if not u3d_bytes or len(u3d_bytes) < 48:
            raise ValueError("Generated U3D stream was empty.")
    except Exception as exc:
        fallback_reason = str(exc)
        u3d_bytes = None

    if cancel_check and cancel_check():
        raise RuntimeError("Export cancelled by user.")

    if progress_cb:
        progress_cb(70.0, "Assembling PDF 3D annotation & step views")

    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import (
        ArrayObject,
        BooleanObject,
        DecodedStreamObject,
        DictionaryObject,
        FloatObject,
        NameObject,
        NumberObject,
    )

    cover_bytes = _build_cover_pdf_bytes(
        result,
        poster_png,
        include_step_list=(scope != "whole"),
        sequence_source=sequence_source,
        cache_dir=cache_dir,
    )
    reader = PdfReader(io.BytesIO(cover_bytes))
    writer = PdfWriter()
    writer.append_pages_from_reader(reader)
    writer._header = b"%PDF-1.7"

    views_count = 0
    if u3d_bytes is not None:
        _, _, center, diag = _model_bounds(result)
        dist = diag * 2.1

        # Standard camera views
        std_views = [
            ("Isometric", np.array([-0.65, 0.45, 0.72])),
            ("Front", np.array([0.0, 0.0, 1.0])),
            ("Rear", np.array([0.0, 0.0, -1.0])),
            ("Left", np.array([-1.0, 0.0, 0.0])),
            ("Right", np.array([1.0, 0.0, 0.0])),
            ("Top", np.array([0.0, 1.0, 0.01])),
        ]
        view_objs: list[DictionaryObject] = []
        for vname, vdir in std_views:
            c2w, co = _c2w_matrix(center, vdir, dist)
            view_objs.append(_make_3d_view(vname, c2w, co))

        # Per-step preset views
        all_leaves = _collect_leaves(result.tree)
        all_leaf_ids = [l.id for l in all_leaves]
        leaf_transform_by_id = {l.id: l.transform for l in all_leaves}
        iso_c2w, iso_co = _c2w_matrix(center, np.array([-0.65, 0.45, 0.72]), dist)

        active_steps, src_label = _resolve_steps_for_export(result, sequence_source)
        steps_to_emit = active_steps
        if scope == "whole":
            steps_to_emit = []
        elif scope == "step" and selected_step_number is not None:
            steps_to_emit = [s for s in active_steps if s.step_number == selected_step_number]

        installed_so_far: set[str] = set()
        for s in active_steps:
            cur_new: dict[str, tuple[list[float], float]] = {}
            for sp in s.parts:
                for lid in sp.leaf_ids:
                    cur_new[lid] = (sp.remove_dir, sp.explode_dist)

            if s in steps_to_emit:
                # Assembled step view
                states = []
                for lid in all_leaf_ids:
                    uname = node_map.get(lid)
                    if not uname:
                        continue
                    vis = (lid in cur_new) or (lid in installed_so_far)
                    states.append({"name": uname, "visible": vis, "opacity": 1.0})
                view_objs.append(_make_3d_view(s.title, iso_c2w, iso_co, states))

                # Optional exploded step view (compose offset onto node's world transform)
                if include_exploded_views:
                    exp_states = []
                    for lid in all_leaf_ids:
                        uname = node_map.get(lid)
                        if not uname:
                            continue
                        vis = (lid in cur_new) or (lid in installed_so_far)
                        mat12 = None
                        if lid in cur_new:
                            rdir, edist = cur_new[lid]
                            dx, dy, dz = (v * float(edist) for v in rdir)
                            base_t = leaf_transform_by_id.get(lid)
                            if base_t and len(base_t) == 16:
                                m = np.array(base_t, dtype=np.float64).reshape(4, 4)
                                mat12 = [
                                    float(m[0, 0]), float(m[1, 0]), float(m[2, 0]),
                                    float(m[0, 1]), float(m[1, 1]), float(m[2, 1]),
                                    float(m[0, 2]), float(m[1, 2]), float(m[2, 2]),
                                    float(m[0, 3]) + dx, float(m[1, 3]) + dy, float(m[2, 3]) + dz,
                                ]
                            else:
                                mat12 = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, dx, dy, dz]
                        exp_states.append({"name": uname, "visible": vis, "opacity": 1.0, "matrix": mat12})
                    view_objs.append(_make_3d_view(f"{s.title} (Exploded)", iso_c2w, iso_co, exp_states))

            installed_so_far.update(cur_new.keys())

        views_count = len(view_objs)

        # Build /3DD U3D stream (FlateDecode)
        u3d_stream = DecodedStreamObject()
        u3d_stream.set_data(u3d_bytes)
        u3d_stream[NameObject("/Type")] = NameObject("/3D")
        u3d_stream[NameObject("/Subtype")] = NameObject("/U3D")
        u3d_stream[NameObject("/VA")] = ArrayObject([writer._add_object(v) for v in view_objs])
        u3d_stream[NameObject("/DV")] = NumberObject(0)
        u3d_ref = writer._add_object(u3d_stream.flate_encode())

        # Activation dictionary /3DA
        act = DictionaryObject()
        act[NameObject("/A")] = NameObject("/PO")   # Activate on Page Open
        act[NameObject("/DIS")] = NameObject("/I")  # Interactive
        act[NameObject("/TB")] = BooleanObject(True)
        act[NameObject("/NP")] = BooleanObject(True)

        annot = DictionaryObject()
        annot[NameObject("/Type")] = NameObject("/Annot")
        annot[NameObject("/Subtype")] = NameObject("/3D")
        annot[NameObject("/Rect")] = ArrayObject([FloatObject(14), FloatObject(76), FloatObject(774), FloatObject(818)])
        annot[NameObject("/F")] = NumberObject(4)  # Print flag
        annot[NameObject("/3DD")] = u3d_ref
        annot[NameObject("/3DA")] = act
        annot[NameObject("/3DV")] = view_objs[0]
        annot_ref = writer._add_object(annot)

        page0 = writer.pages[0]
        if NameObject("/Annots") not in page0:
            page0[NameObject("/Annots")] = ArrayObject()
        page0[NameObject("/Annots")].append(annot_ref)

    if include_instruction_pages:
        if progress_cb:
            progress_cb(85.0, "Appending static instruction sheets")
        static_pdf, _ = export_pdf_and_pngs(
            result,
            base_url=base_url,
            cache_dir=cache_dir,
            export_pngs=False,
            sequence_source=sequence_source,
            include_subassemblies=include_subassemblies,
            included_subassembly_ids=included_subassembly_ids,
            warnings_acknowledged=warnings_acknowledged,
        )
        static_reader = PdfReader(str(static_pdf))
        for p in static_reader.pages:
            writer.add_page(p)

    _, src_label_meta = _resolve_steps_for_export(result, sequence_source)
    ack_suffix = "; Warnings acknowledged by operator" if warnings_acknowledged else ""
    writer.add_metadata(
        {
            "/Title": f"{result.assembly_name} - Interactive 3D",
            "/Subject": f"Sequence source: {src_label_meta}{ack_suffix}",
            "/Keywords": f"STEP-to-Assembly, Sequence source: {src_label_meta}" + (", WarningsAcknowledged" if warnings_acknowledged else ""),
        }
    )

    with pdf_path.open("wb") as f:
        writer.write(f)

    elapsed = round(time.perf_counter() - t0, 2)
    size_mb = round(pdf_path.stat().st_size / (1024 * 1024), 2)

    if progress_cb:
        progress_cb(100.0, f"Saved {pdf_path.name}")

    return {
        "pdf_path": str(pdf_path),
        "html_path": str(html_path),
        "size_mb": size_mb,
        "elapsed_sec": elapsed,
        "views_count": views_count,
        "has_3d_annotation": u3d_bytes is not None,
        "fallback_reason": fallback_reason,
    }
