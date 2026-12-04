"""Tests for Interactive 3D PDF export (U3D writer, STEP node names, per-step views, E2E on 2 STEP files)."""

from pathlib import Path
import struct
import subprocess
import sys
import time
import urllib.request

import pytest
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import CACHE_DIR, OUTPUT_DIR, process_step_sync  # noqa: E402
from app.pdf3d_exporter import export_3d_pdf  # noqa: E402
from app.u3d_writer import build_u3d_bytes, estimate_3d_pdf_metrics  # noqa: E402


def test_u3d_writer_and_quality_tiers():
    step_path = ROOT / "samples" / "MD3400-1-V2.STEP"
    res = process_step_sync(step_path)

    est_low = estimate_3d_pdf_metrics(res, CACHE_DIR, quality="low")
    est_med = estimate_3d_pdf_metrics(res, CACHE_DIR, quality="medium")
    est_high = estimate_3d_pdf_metrics(res, CACHE_DIR, quality="high")
    assert est_low["unique_triangles"] <= est_med["unique_triangles"] <= est_high["unique_triangles"]

    u3d_bytes, node_map = build_u3d_bytes(res, CACHE_DIR, quality="low")
    block_type = struct.unpack("<I", u3d_bytes[:4])[0]
    assert block_type == 0x00443355  # ECMA-363 U3D File Header
    assert len(u3d_bytes) > 10_000
    names_joined = " ".join(node_map.values())
    assert "FR1359" in names_joined
    assert "APL1278-1" in names_joined
    assert "V02-0008" in names_joined


def _verify_3d_pdf(pdf_path: Path, expected_views: int, expected_names: list[str]):
    reader = PdfReader(str(pdf_path))
    page0 = reader.pages[0]
    annots = page0["/Annots"]
    annot_3d = None
    for a in annots:
        obj = a.get_object()
        if obj.get("/Subtype") == "/3D":
            annot_3d = obj
            break
    assert annot_3d is not None, "Missing /Subtype /3D annotation"

    u3d_stream = annot_3d["/3DD"].get_object()
    assert u3d_stream["/Type"] == "/3D"
    assert u3d_stream["/Subtype"] == "/U3D"
    assert len(u3d_stream.get_data()) > 10_000

    views = u3d_stream["/VA"]
    assert len(views) == expected_views
    view_names = [str(v.get_object()["/XN"]) for v in views]
    assert "Isometric" in view_names
    assert "Front" in view_names
    assert any("Step 1" in vn for vn in view_names)

    # Check STEP part names appear in /SA 3DNode array of a step view
    step_view = next(v.get_object() for v in views if "Step 1" in str(v.get_object()["/XN"]))
    sa_names = " ".join(str(nd.get_object()["/N"]) for nd in step_view["/SA"])
    for nm in expected_names:
        assert nm in sa_names


@pytest.mark.slow
def test_3d_pdf_e2e_both_step_files():
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8775"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8775/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        # 1. MD3400-1-V2.STEP (medium quality, all steps + exploded views)
        res1 = process_step_sync(ROOT / "samples" / "MD3400-1-V2.STEP")
        meta1 = export_3d_pdf(
            res1,
            base_url="http://127.0.0.1:8775",
            cache_dir=CACHE_DIR,
            output_dir=OUTPUT_DIR,
            quality="medium",
            scope="all_steps",
            include_exploded_views=True,
        )
        assert meta1["has_3d_annotation"] is True
        expected_v1 = 6 + 2 * len(res1.steps)
        _verify_3d_pdf(Path(meta1["pdf_path"]), expected_v1, ["FR1359", "PL3753-1"])
        assert Path(meta1["html_path"]).exists()
        print(f"\n[MD3400-1-V2_3D.pdf] size={meta1['size_mb']} MB, time={meta1['elapsed_sec']}s, views={meta1['views_count']}")

        # 2. Gearbox_Assembly.step (second STEP file, zero code changes)
        res2 = process_step_sync(ROOT / "samples" / "Gearbox_Assembly.step")
        meta2 = export_3d_pdf(
            res2,
            base_url="http://127.0.0.1:8775",
            cache_dir=CACHE_DIR,
            output_dir=OUTPUT_DIR,
            quality="medium",
            scope="all_steps",
            include_exploded_views=True,
        )
        assert meta2["has_3d_annotation"] is True
        expected_v2 = 6 + 2 * len(res2.steps)
        _verify_3d_pdf(Path(meta2["pdf_path"]), expected_v2, ["HS100-BASE", "CV200-1"])
        assert Path(meta2["html_path"]).exists()
        print(f"[Gearbox_Assembly_3D.pdf] size={meta2['size_mb']} MB, time={meta2['elapsed_sec']}s, views={meta2['views_count']}")
    finally:
        proc.terminate()
        proc.wait(timeout=5)
