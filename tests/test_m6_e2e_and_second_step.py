"""Milestone M6 end-to-end test: second STEP assembly (CadQuery-generated), caching perf, PDF & 3D HTML."""

from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import cadquery as cq
import pytest
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import CACHE_DIR, OUTPUT_DIR, process_step_sync  # noqa: E402
from app.pdf_exporter import export_interactive_html, export_pdf_and_pngs  # noqa: E402


def _ensure_second_step(path: Path) -> Path:
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    # Build a multi-part gearbox-style assembly with 1 sub-assembly + 6 top-level parts
    base = cq.Workplane("XY").box(220, 140, 20)
    wall_l = cq.Workplane("XY").box(18, 140, 90)
    wall_r = cq.Workplane("XY").box(18, 140, 90)
    shaft = cq.Workplane("YZ").circle(14).extrude(240)
    gear_a = cq.Workplane("YZ").circle(42).extrude(22)
    gear_b = cq.Workplane("YZ").circle(28).extrude(22)
    lid_plate = cq.Workplane("XY").box(220, 140, 12)
    lid_handle = cq.Workplane("XY").box(60, 18, 18)

    lid_sub = cq.Assembly(name="SUB_COVER_1")
    lid_sub.add(lid_plate, name="CV200-1", loc=cq.Location((0, 0, 0)))
    lid_sub.add(lid_handle, name="HD200-1", loc=cq.Location((0, 0, 15)))

    asm = cq.Assembly(name="Gearbox_Assembly")
    asm.add(base, name="HS100-BASE", loc=cq.Location((0, 0, 10)))
    asm.add(wall_l, name="HS101-SIDE_1", loc=cq.Location((-101, 0, 65)))
    asm.add(wall_r, name="HS101-SIDE_2", loc=cq.Location((101, 0, 65)))
    asm.add(shaft, name="SH300-MAIN", loc=cq.Location((-120, 0, 65)))
    asm.add(gear_a, name="GR401-LARGE", loc=cq.Location((-40, 0, 65)))
    asm.add(gear_b, name="GR402-SMALL", loc=cq.Location((30, 0, 65)))
    asm.add(lid_sub, name="SUB_COVER_1", loc=cq.Location((0, 0, 116)))
    asm.save(str(path))
    return path


@pytest.mark.slow
def test_second_step_e2e_pdf_html_and_cache_perf():
    step_path = _ensure_second_step(ROOT / "samples" / "Gearbox_Assembly.step")
    assert step_path.exists()

    # First run (or cached)
    res = process_step_sync(step_path)
    assert res.subassembly_count == 1
    assert res.subassemblies[0].base_part_no == "CV200-1"
    assert len(res.steps) >= 1
    assert sum(len(s.parts) for s in res.steps) == 7  # 6 parts + 1 subassembly

    # Second run must hit hash cache in < 1.0s
    t0 = time.perf_counter()
    res_cached = process_step_sync(step_path)
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0
    assert res_cached.file_hash == res.file_hash

    # Interactive 3D HTML export
    html_path = export_interactive_html(res, CACHE_DIR, OUTPUT_DIR)
    assert html_path.exists() and html_path.stat().st_size > 100_000

    # Full PDF + page-range PDF export
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8773"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8773/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        full_pdf, _ = export_pdf_and_pngs(
            res,
            base_url="http://127.0.0.1:8773",
            cache_dir=CACHE_DIR,
            output_dir=OUTPUT_DIR,
        )
        assert full_pdf.exists()
        reader = PdfReader(str(full_pdf))
        expected_pages = 1 + len(res.subassemblies) + len(res.steps) + 1
        assert len(reader.pages) == expected_pages
        assert "HS100-BASE" in (reader.pages[0].extract_text() or "")

        # Page range test (pages 1-2)
        range_pdf, _ = export_pdf_and_pngs(
            res,
            base_url="http://127.0.0.1:8773",
            cache_dir=CACHE_DIR,
            output_dir=OUTPUT_DIR,
            filename="Gearbox_Range.pdf",
            page_range="1-2",
        )
        r_reader = PdfReader(str(range_pdf))
        assert len(r_reader.pages) == 2
    finally:
        proc.terminate()
        proc.wait(timeout=5)
