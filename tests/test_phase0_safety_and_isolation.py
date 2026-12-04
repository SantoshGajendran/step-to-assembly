"""Phase 0 regression tests: workspace isolation, draft backups, save-abort gate, 3D error recovery & readiness."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import time
import urllib.request

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from pypdf import PdfReader
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import main as app_main  # noqa: E402
from app.browser_utils import launch_chromium_browser  # noqa: E402
from app.pdf_exporter import export_pdf_and_pngs  # noqa: E402


def test_workspace_isolation_never_writes_live_dirs():
    live_cache = (ROOT / "cache").resolve()
    live_output = (ROOT / "output").resolve()
    live_samples = (ROOT / "samples").resolve()

    assert app_main.CACHE_DIR.resolve() != live_cache
    assert app_main.OUTPUT_DIR.resolve() != live_output
    assert app_main.SAMPLES_DIR.resolve() != live_samples
    assert app_main._project_json_path(ROOT / "samples" / "MD3400-1-V2.STEP", "0123456789abcdef").parent.parent.resolve() == app_main.CACHE_DIR.resolve()


def test_draft_backup_rotation_and_newer_saved_detection():
    step_path = app_main.SAMPLES_DIR / "Gearbox_Assembly.step"
    res = app_main.process_step_sync(step_path)
    client = TestClient(app_main.app)

    client.delete(f"/api/project/{res.file_hash}/draft?purge_backups=true")
    draft_v1 = {
        "draft_schema_version": 1,
        "file_hash": res.file_hash,
        "saved_at": "2026-01-01T10:00:00+00:00",
        "sequence_source": "automatic",
        "steps": [s.model_dump() for s in res.steps],
        "recorded_steps": [],
        "settings": res.settings.model_dump(),
        "undo_stack": [],
        "redo_stack": [],
    }
    assert client.put(f"/api/project/{res.file_hash}/draft", json=draft_v1).status_code == 200

    draft_v2 = {**draft_v1, "saved_at": "2026-01-01T10:05:00+00:00"}
    assert client.put(f"/api/project/{res.file_hash}/draft", json=draft_v2).status_code == 200

    # Active draft is v2, rolling backup holds v1
    got = client.get(f"/api/project/{res.file_hash}/draft").json()
    assert got["draft"]["saved_at"] == "2026-01-01T10:05:00+00:00"
    assert got["backup_draft"]["saved_at"] == "2026-01-01T10:00:00+00:00"

    # Saving project AFTER draft_v2 rotates draft_v2 to backup and marks any older draft as stale
    put_proj = client.put(
        f"/api/project/{res.file_hash}",
        json={
            "schema_version": 2,
            "file_hash": res.file_hash,
            "filename": res.filename,
            "steps": [s.model_dump() for s in res.steps],
            "settings": res.settings.model_dump(),
        },
    )
    assert put_proj.status_code == 200
    after_save = client.get(f"/api/project/{res.file_hash}/draft").json()
    assert after_save["draft"] is None
    assert after_save["backup_draft"]["saved_at"] == "2026-01-01T10:05:00+00:00"

    # Putting an older draft timestamp flags saved_is_newer=True
    assert client.put(f"/api/project/{res.file_hash}/draft", json=draft_v1).status_code == 200
    stale_check = client.get(f"/api/project/{res.file_hash}/draft").json()
    assert stale_check["saved_is_newer"] is True

    client.post(f"/api/project/{res.file_hash}/reset")
    client.delete(f"/api/project/{res.file_hash}/draft?purge_backups=true")


def test_readiness_blockers_parts_and_warning_acknowledgment_metadata():
    step_path = app_main.SAMPLES_DIR / "Gearbox_Assembly.step"
    res = app_main.process_step_sync(step_path)
    client = TestClient(app_main.app)

    # Empty steps => hard blocker (can_export=False)
    blocked = client.post(
        f"/api/export/{res.file_hash}/readiness",
        json={"sequence_source": "automatic", "steps": []},
    )
    assert blocked.status_code == 200
    bj = blocked.json()
    assert bj["can_export"] is False
    assert len(bj["blockers"]) >= 1

    # Warnings acknowledged recorded inside exported PDF metadata
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8786"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8786/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)
        pdf_path, _ = export_pdf_and_pngs(
            res,
            base_url="http://127.0.0.1:8786",
            cache_dir=app_main.CACHE_DIR,
            output_dir=app_main.OUTPUT_DIR,
            filename="Phase0_Ack_Test.pdf",
            page_range="1",
            warnings_acknowledged=True,
        )
        reader = PdfReader(str(pdf_path))
        assert "WarningsAcknowledged" in str(reader.metadata.get("/Keywords", ""))
        assert "Warnings acknowledged" in str(reader.metadata.get("/Subject", ""))
    finally:
        proc.terminate()
        proc.wait(timeout=5)


@pytest.mark.slow
def test_e2e_save_failure_aborts_export_3d_error_recovers_and_warning_ack_gate():
    step_path = app_main.SAMPLES_DIR / "MD3400-1-V2.STEP"
    app_main.process_step_sync(step_path)

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8787"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8787/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        with sync_playwright() as p:
            browser = launch_chromium_browser(p)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto("http://127.0.0.1:8787/?autoload=1")
            page.wait_for_selector("canvas", timeout=20000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=35000)

            # Make an edit so dirty=true (moves step or opens inspector title edit)
            page.locator("text=Base frame and foundation").first.click()
            page.locator("input[aria-label='Step title']").fill("Step 1 - Edited Base")

            # Open Export modal: MD3400 has collision warnings -> must require single-click acknowledge checkbox
            page.locator("button:has-text('Export PDF')").click()
            page.wait_for_selector("text=Acknowledge warnings and export anyway", timeout=10000)
            gen_btn = page.locator("button:has-text('Generate Instruction PDF')")
            png_btn = page.locator("button[title='Export current 3D camera view as PNG']")
            assert gen_btn.is_disabled()
            assert png_btn.is_disabled()
            page.locator("label:has-text('Acknowledge warnings and export anyway') input[type='checkbox']").check()
            assert not gen_btn.is_disabled()
            assert not png_btn.is_disabled()

            # 1. Fail save -> export must abort before starting /pdf-job
            pdf_job_called = {"hit": False}

            def _track_pdf(route):
                pdf_job_called["hit"] = True
                route.continue_()

            page.route("**/api/export/*/pdf-job", _track_pdf)
            page.route("**/api/project/*", lambda route: route.fulfill(status=500, content_type="application/json", body='{"detail":"Simulated disk failure"}') if route.request.method == "PUT" else route.continue_())
            gen_btn.click()
            page.wait_for_selector("text=/Save failed.*export cancelled/i", timeout=10000)
            assert not pdf_job_called["hit"]

            # Unroute save failure so subsequent save succeeds
            page.unroute("**/api/project/*")
            page.unroute("**/api/export/*/pdf-job")

            # 2. Switch to 3D PDF and fail /pdf3d-job HTTP 500 -> UI must surface error cleanly & not hang
            page.locator("button:has-text('2. Interactive 3D PDF')").click()
            page.route("**/api/export/*/pdf3d-job", lambda route: route.fulfill(status=500, content_type="application/json", body='{"detail":"Simulated U3D error"}'))
            export_3d_btn = page.locator("button:has-text('Export Interactive 3D PDF')")
            export_3d_btn.click()
            page.wait_for_selector("text=Simulated U3D error", timeout=10000)
            assert not export_3d_btn.is_disabled()
            page.unroute("**/api/export/*/pdf3d-job")

            # 3. Polling failure on /api/jobs/* must terminate polling loop cleanly
            page.route("**/api/export/*/pdf3d-job", lambda route: route.fulfill(status=200, content_type="application/json", body='{"job_id":"bad_poll_1","status":"queued","progress":5,"stage":"Queued"}'))
            page.route("**/api/jobs/bad_poll_1", lambda route: route.fulfill(status=500, content_type="application/json", body='{"detail":"Poll crashed"}'))
            export_3d_btn.click()
            page.wait_for_selector("text=Poll crashed", timeout=10000)
            assert not export_3d_btn.is_disabled()

            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
