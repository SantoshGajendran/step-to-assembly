"""Tests for PR 6 (sub-assembly toggle, sheet planning, A4 size, safe HTML) and PR 7 (decimation guard, 3D PDF exploded transforms)."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
import sys

import numpy as np
import pytest
import trimesh
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import CACHE_DIR, OUTPUT_DIR, process_step_sync  # noqa: E402
from app.pdf3d_exporter import export_3d_pdf  # noqa: E402
from app.pdf_exporter import (  # noqa: E402
    export_interactive_html,
    export_pdf_and_pngs,
    plan_sheets,
    summarize_sheet_plan,
)
from app.u3d_writer import decimate_mesh  # noqa: E402

MD3400_STEP = ROOT / "samples" / "MD3400-1-V2.STEP"
THIN_BOX_STEP = ROOT / "tests" / "fixtures" / "thin_panel_box.step"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_sheet_plan_subassembly_toggle_and_bom_invariance():
    """Toggling include_subassemblies OFF drops sub-assembly sheets & cross-refs while keeping Sheet 1 BOM & step parts identical."""
    res = process_step_sync(MD3400_STEP)
    assert len(res.subassemblies) > 0

    specs_on = plan_sheets(res, include_subassemblies=True)
    specs_off = plan_sheets(res, include_subassemblies=False)

    assert len(specs_off) == len(specs_on) - len(res.subassemblies)
    assert [s["sheet_num"] for s in specs_off] == list(range(1, len(specs_off) + 1))
    assert all(s["total_sheets"] == len(specs_off) for s in specs_off)
    assert not any(s["kind"] == "subassembly" for s in specs_off)

    # Sheet 1 Top-Level BOM and step parts remain identical
    assert specs_on[0]["bom"] == specs_off[0]["bom"]
    notes_on = " ".join(specs_on[0]["notes"]).lower()
    notes_off = " ".join(specs_off[0]["notes"]).lower()
    assert f"-{len(res.subassemblies) + (2 if specs_on[1]['kind'] == 'bom_cont' else 1)}" in notes_on or "sub-assemblies (sheets" in notes_on
    assert "sub-assemblies (sheets" not in notes_off

    steps_on = [s for s in specs_on if s["kind"] == "step"]
    steps_off = [s for s in specs_off if s["kind"] == "step"]
    assert len(steps_on) == len(steps_off)
    for sa, sb in zip(steps_on, steps_off):
        assert sa["instances"] == sb["instances"]
        assert sa["bom"] == sb["bom"]

    # Partial selection keeps only selected sub-assembly IDs
    first_sub = res.subassemblies[0]
    first_key = first_sub.subassembly_id or first_sub.representative_id or first_sub.part_no
    specs_one = plan_sheets(res, include_subassemblies=True, included_subassembly_ids=[first_key])
    assert len([s for s in specs_one if s["kind"] == "subassembly"]) == 1
    summary = summarize_sheet_plan(res, include_subassemblies=False)
    assert summary["total_sheets"] == len(specs_off)
    assert summary["counts"]["subassembly"] == 0


def test_interactive_html_xss_escaping_and_sequence_source():
    """export_interactive_html must escape </script> payloads and embed sequence_source."""
    res = process_step_sync(THIN_BOX_STEP)
    evil = res.model_copy(update={"assembly_name": "</script><img src=x onerror=alert(1)>"})
    out_html = export_interactive_html(evil, CACHE_DIR, OUTPUT_DIR, sequence_source="automatic")
    text = out_html.read_text(encoding="utf-8")
    assert "</script><img" not in text
    assert "\\u003c/script\\u003e" in text or "&lt;/script&gt;" in text
    assert '"sequence_source": "Automatic"' in text


def test_decimate_mesh_thin_wall_thickness_guard():
    """Thin sheets with small min-thickness must not collapse past 65% under low-quality decimation."""
    box = trimesh.creation.box(extents=[100.0, 100.0, 0.8]).subdivide().subdivide().subdivide().subdivide()
    assert len(box.faces) > 1200
    dec = decimate_mesh(box, "low")
    orig_t = float(np.min(box.bounds[1] - box.bounds[0]))
    dec_t = float(np.min(dec.bounds[1] - dec.bounds[0]))
    assert dec_t >= 0.65 * orig_t


def test_3d_pdf_exploded_node_matrix_preserves_base_transform(monkeypatch):
    """Exploded /3DNode /M must compose explode (dx, dy, dz) onto node.transform rather than dropping rotation."""
    import app.pdf3d_exporter as p3d

    monkeypatch.setattr(p3d, "_render_poster_png", lambda *args, **kwargs: b"")
    res = process_step_sync(THIN_BOX_STEP)
    target_step = next((s for s in res.steps if s.parts), res.steps[0])
    target_part = target_step.parts[0]
    target_lid = target_part.leaf_ids[0]

    # Inject a rotated row-major 4x4 base transform (90deg around Z, tx=10, ty=20, tz=30)
    rot90_z = [0.0, -1.0, 0.0, 10.0, 1.0, 0.0, 0.0, 20.0, 0.0, 0.0, 1.0, 30.0, 0.0, 0.0, 0.0, 1.0]

    def _patch_node(n):
        children = [_patch_node(c) for c in n.children]
        if n.id == target_lid:
            return n.model_copy(update={"transform": rot90_z, "children": children})
        return n.model_copy(update={"children": children})

    modified_part = target_part.model_copy(update={"remove_dir": [1.0, 0.0, 0.0], "explode_dist": 50.0})
    modified_step = target_step.model_copy(
        update={"parts": [modified_part if p.unit_id == target_part.unit_id else p for p in target_step.parts]}
    )
    res_mod = res.model_copy(
        update={
            "tree": _patch_node(res.tree),
            "steps": [modified_step if s.step_number == target_step.step_number else s for s in res.steps],
        }
    )

    out = export_3d_pdf(
        res_mod,
        base_url="http://127.0.0.1:0",
        cache_dir=CACHE_DIR,
        output_dir=OUTPUT_DIR,
        filename="PR7_Explode_Matrix_Test.pdf",
        quality="medium",
    )
    out_pdf = Path(out["pdf_path"])
    reader = PdfReader(str(out_pdf))
    assert len(reader.pages) == 1

    # Inspect /VA views on /3D stream for the exploded view's /NR /M matrix
    annots = reader.pages[0]["/Annots"]
    stream3d = annots[0].get_object()["/3DD"].get_object()
    views = [v.get_object() for v in stream3d["/VA"]]
    exp_views = [v for v in views if "(Exploded)" in str(v.get("/XN", ""))]
    assert len(exp_views) >= 1
    found_composed = False
    for v in exp_views:
        na = v.get("/SA")
        if not na:
            continue
        for nr in na:
            nr_obj = nr.get_object()
            if "/M" in nr_obj:
                vals = [float(x) for x in nr_obj["/M"]]
                if len(vals) == 12 and abs(vals[9] - 60.0) < 1e-4 and abs(vals[10] - 20.0) < 1e-4 and abs(vals[11] - 30.0) < 1e-4:
                    # Also verify rotation wasn't reset to identity
                    assert abs(vals[1] - 1.0) < 1e-4 and abs(vals[3] - (-1.0)) < 1e-4
                    found_composed = True
    assert found_composed


@pytest.mark.slow
def test_a4_pdf_export_and_subassembly_off_end_to_end():
    """Verify A4 page size geometry and subassembly OFF export end-to-end with Chromium."""
    res = process_step_sync(THIN_BOX_STEP)
    res_a4 = res.model_copy(
        update={
            "settings": res.settings.model_copy(
                update={"page_size": "A4", "include_subassemblies": False, "company_name": "Acme QA"}
            )
        }
    )

    port = _find_free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT / "backend"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.4)

        pdf_path, _ = export_pdf_and_pngs(
            res_a4,
            base_url=f"http://127.0.0.1:{port}",
            cache_dir=CACHE_DIR,
            output_dir=OUTPUT_DIR,
            filename="PR6_A4_Test.pdf",
            include_subassemblies=False,
        )
        reader = PdfReader(str(pdf_path))
        assert len(reader.pages) == len(plan_sheets(res_a4, include_subassemblies=False))
        box = reader.pages[0].mediabox
        w_mm = float(box.width) * 25.4 / 72.0
        h_mm = float(box.height) * 25.4 / 72.0
        assert 293.0 <= w_mm <= 301.0
        assert 206.0 <= h_mm <= 214.0
        txt = reader.pages[0].extract_text() or ""
        assert "Acme QA" in txt
        assert "sheets 2-" not in txt.lower()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
