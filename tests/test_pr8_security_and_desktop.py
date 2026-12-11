"""Tests for PR 8 security guards (/api/open-path containment, filename sanitization) and desktop packaging config."""

from __future__ import annotations

import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import CACHE_DIR, OUTPUT_DIR, _sanitize_export_filename, app, process_step_sync  # noqa: E402

THIN_BOX_STEP = ROOT / "tests" / "fixtures" / "thin_panel_box.step"


def test_sanitize_export_filename_strips_traversal():
    assert _sanitize_export_filename("../../etc/passwd") == "passwd"
    assert _sanitize_export_filename("..\\..\\evil:name*?.pdf") == "evil_name__.pdf"
    assert _sanitize_export_filename("  ") is None
    assert _sanitize_export_filename(None) is None


def test_open_path_rejects_outside_approved_roots(tmp_path):
    client = TestClient(app)

    # Arbitrary path outside cache/uploads/exports and OUTPUT_DIR must be rejected with 403
    evil_file = tmp_path / "secret.txt"
    evil_file.write_text("secret", encoding="utf-8")
    r_bad = client.post("/api/open-path", json={"path": str(evil_file)})
    assert r_bad.status_code == 403

    # Path in OUTPUT_DIR but folder contains no app-created exports -> 403 (not 404)
    # New security model: only folders containing app-created export files can be opened
    r_missing_dir = client.post("/api/open-path", json={"path": str(OUTPUT_DIR / "nonexistent_file_12345.pdf")})
    assert r_missing_dir.status_code == 403


def test_desktop_package_omits_samples_and_has_electron_wiring():
    pkg = json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))
    extra = pkg.get("build", {}).get("extraResources", [])
    sources = [str(item.get("from", "")) for item in extra]
    assert not any("sample" in s.lower() for s in sources)
    assert any("backend" in s for s in sources)
    assert any("sheet-renderer" in s for s in sources)

    main_js = (ROOT / "desktop" / "main.js").read_text(encoding="utf-8")
    assert "findFreePort" in main_js
    assert "resolvePythonExecutable" in main_js
    assert "STEP_CACHE_DIR" in main_js
    assert "taskkill" in main_js


def test_sheet_plan_endpoint_reports_filtered_counts():
    res = process_step_sync(THIN_BOX_STEP)
    client = TestClient(app)
    r = client.get(f"/api/export/{res.file_hash}/sheet-plan", params={"include_subassemblies": "false"})
    assert r.status_code == 200
    data = r.json()
    assert data["counts"]["subassembly"] == 0
    assert data["total_sheets"] >= 3


def test_bom_headers_sanitized_and_invalid_page_range_returns_400():
    res = process_step_sync(THIN_BOX_STEP)
    client = TestClient(app)

    rbom = client.get(f"/api/export/{res.file_hash}/bom.csv")
    assert rbom.status_code == 200
    disp = rbom.headers.get("content-disposition", "")
    assert "attachment;" in disp and ".." not in disp

    rbad = client.post(
        f"/api/export/{res.file_hash}/pdf-job",
        json={"page_range": "abc", "sequence_source": "automatic"},
    )
    assert rbad.status_code == 400
    assert "Invalid page" in rbad.json()["detail"]
