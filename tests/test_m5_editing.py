"""Milestone M5 tests: editing persistence (<step>.project.json), re-import, and PDF update."""

import io
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import SAMPLES_DIR, app, process_step_sync  # noqa: E402


@pytest.mark.slow
def test_project_json_persistence_and_pdf_update():
    step_path = SAMPLES_DIR / "MD3400-1-V2.STEP"
    proj_path = step_path.with_suffix(".project.json")
    if proj_path.exists():
        proj_path.unlink()

    client = TestClient(app)
    res = process_step_sync(step_path)
    original_title = res.steps[-1].title

    # Edit last step title, notes, and first part direction
    edited_steps = [s.model_dump() for s in res.steps]
    edited_steps[-1]["title"] = "Step 13 - Front Doors (Custom Edit)"
    edited_steps[-1]["notes"] = "Custom note: verify hinge pin torque and latch alignment."
    edited_steps[-1]["parts"][0]["remove_dir"] = [0.0, 0.0, 1.0]

    put_resp = client.put(
        f"/api/project/{res.file_hash}",
        json={
            "file_hash": res.file_hash,
            "filename": res.filename,
            "steps": edited_steps,
            "settings": res.settings.model_dump(),
        },
    )
    assert put_resp.status_code == 200
    assert proj_path.exists()

    # Re-import re-applies saved edits
    reimported = process_step_sync(step_path)
    assert reimported.steps[-1].title == "Step 13 - Front Doors (Custom Edit)"
    assert "verify hinge pin torque" in reimported.steps[-1].notes
    assert reimported.steps[-1].parts[0].remove_dir == [0.0, 0.0, 1.0]

    # Export PDF reflects edited title & notes
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8771"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8771/", timeout=1)
                break
            except Exception:
                time.sleep(0.5)
        pdf_resp = urllib.request.urlopen(f"http://127.0.0.1:8771/api/export/{res.file_hash}/pdf", timeout=120)
        pdf_bytes = pdf_resp.read()
        reader = PdfReader(io.BytesIO(pdf_bytes))
        page_text = reader.pages[-2].extract_text() or ""  # last main step sheet (before rear view)
        assert "Step 13 - Front Doors (Custom Edit)" in page_text
        assert "verify hinge pin torque" in page_text
    finally:
        proc.terminate()
        proc.wait(timeout=5)

    # Reset restores original sequence and removes .project.json
    reset_resp = client.post(f"/api/project/{res.file_hash}/reset")
    assert reset_resp.status_code == 200
    assert not proj_path.exists()
    assert reset_resp.json()["steps"][-1]["title"] == original_title
