"""Milestone M4 tests: A3 vector PDF export, BOM CSV/XLSX, and defect fixes."""

from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import fitz

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import CACHE_DIR, process_step_sync  # noqa: E402
from app.pdf_exporter import export_bom_csv_bytes, export_bom_xlsx_bytes, export_pdf_and_pngs  # noqa: E402


def test_bom_csv_and_xlsx():
    step_path = ROOT / "samples" / "MD3400-1-V2.STEP"
    result = process_step_sync(step_path)

    csv_data = export_bom_csv_bytes(result).decode("utf-8")
    assert "Part No.,Qty,STEP name,Type" in csv_data
    assert "FR1359,1,FR1359,part" in csv_data

    xlsx_data = export_bom_xlsx_bytes(result)
    assert len(xlsx_data) > 1000


def test_a3_vector_pdf_export_and_defects_fixed():
    step_path = ROOT / "samples" / "MD3400-1-V2.STEP"
    result = process_step_sync(step_path)
    expected_pages = 1 + len(result.subassemblies) + len(result.steps) + 1

    proc = subprocess.Popen(
        ["python", "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8770"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8770/", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        pdf_path, _ = export_pdf_and_pngs(
            result,
            base_url="http://127.0.0.1:8770",
            cache_dir=CACHE_DIR,
            export_pngs=False,
        )
        assert pdf_path.exists() and pdf_path.stat().st_size > 100_000

        doc = fitz.open(str(pdf_path))
        assert len(doc) == expected_pages

        # A3 landscape: ~420 x 297 mm (1190.5 x 841.9 pt)
        r0 = doc[0].rect
        w_mm = r0.width * 25.4 / 72
        h_mm = r0.height * 25.4 / 72
        assert abs(w_mm - 420.0) < 2.0
        assert abs(h_mm - 297.0) < 2.0

        # Check Sheet 1 & Final sheet title defects fixed (no dropped closing ')')
        p1_text = doc[0].get_text()
        assert "MD3400-1-V2 - Assembly Overview" in p1_text
        assert "PL3599-1 has 3 instances" in p1_text

        last_text = doc[-1].get_text()
        assert "Completed Assembly (rear view)" in last_text
        assert "Front view: see sheet 1." in last_text
        doc.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
