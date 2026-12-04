"""Stage 1 verification tests: Recent Projects API, Thumbnails, Autosave Draft + Undo Cap, Readiness Gate, and E2E."""

from __future__ import annotations

import base64
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.browser_utils import launch_chromium_browser  # noqa: E402
from fixtures.build_fixtures import ensure_all_fixtures  # noqa: E402

# Minimal valid 1x1 transparent PNG bytes for thumbnail validation test
_MINI_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def test_recent_projects_open_thumb_and_delete(tmp_path):
    fixtures = ensure_all_fixtures()
    src = fixtures["thin_panel_box"].read_text(encoding="utf-8", errors="replace")
    probe = tmp_path / "recent_probe.step"
    probe.write_text(src + "\n/* stage1_recent_probe */\n", encoding="utf-8")

    res = app_main.process_step_sync(probe)
    client = TestClient(app_main.app)

    try:
        # Reject invalid thumbnail payloads cleanly
        bad_thumb = client.post(
            f"/api/projects/{res.file_hash}/thumb",
            json={"data_url": "data:text/plain;base64,Zm9v"},
        )
        assert bad_thumb.status_code == 400

        # Valid PNG thumbnail saves and surfaces in GET /api/projects
        good_thumb = client.post(
            f"/api/projects/{res.file_hash}/thumb",
            json={"data_url": f"data:image/png;base64,{_MINI_PNG_B64}"},
        )
        assert good_thumb.status_code == 200
        assert good_thumb.json()["saved"] is True

        png_resp = client.get(f"/api/cache/{res.file_hash}/thumb.png")
        assert png_resp.status_code == 200
        assert png_resp.content.startswith(base64.b64decode(_MINI_PNG_B64)[:8])

        projects = client.get("/api/projects").json()
        entry = next((p for p in projects if p["file_hash"] == res.file_hash), None)
        assert entry is not None
        assert entry["total_instances"] == res.total_instances
        assert entry["thumb_url"] is not None

        opened = client.post(f"/api/projects/{res.file_hash}/open")
        assert opened.status_code == 200
        assert opened.json()["file_hash"] == res.file_hash

        # Reject invalid hash traversal on delete
        bad_del = client.delete("/api/projects/..%2Fbadhash")
        assert bad_del.status_code in (400, 404)

        deleted = client.delete(f"/api/projects/{res.file_hash}")
        assert deleted.status_code == 200 and deleted.json()["deleted"] is True
        assert not (app_main.CACHE_DIR / res.file_hash).exists()
    finally:
        shutil.rmtree(app_main.CACHE_DIR / res.file_hash, ignore_errors=True)
        shutil.rmtree(app_main.CACHE_DIR / "uploads" / res.file_hash, ignore_errors=True)


def test_autosave_draft_persistence_undo_cap_and_save_cleanup():
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["thin_panel_box"])
    client = TestClient(app_main.app)

    try:
        draft_payload = {
            "draft_schema_version": 1,
            "file_hash": res.file_hash,
            "saved_at": "2026-12-04T10:00:00Z",
            "sequence_source": "recorded",
            "steps": [s.model_dump() for s in res.steps],
            "recorded_steps": [res.steps[0].model_dump()],
            "settings": res.settings.model_dump(),
            "undo_stack": [{"recordedSteps": []} for _ in range(32)],
            "redo_stack": [{"recordedSteps": []} for _ in range(28)],
        }
        put_resp = client.put(f"/api/project/{res.file_hash}/draft", json=draft_payload)
        assert put_resp.status_code == 200

        got = client.get(f"/api/project/{res.file_hash}/draft").json()
        assert got["draft"] is not None
        assert got["draft"]["draft_schema_version"] == 1
        assert len(got["draft"]["undo_stack"]) == 25
        assert len(got["draft"]["redo_stack"]) == 25

        # Explicit project save removes pending draft and records updated_at timestamp
        save_resp = client.put(
            f"/api/project/{res.file_hash}",
            json={
                "schema_version": 2,
                "file_hash": res.file_hash,
                "filename": res.filename,
                "steps": [s.model_dump() for s in res.steps],
                "recorded_sequence": None,
                "settings": res.settings.model_dump(),
                "up_axis_at_save": res.settings.up_axis,
            },
        )
        assert save_resp.status_code == 200
        after_save = client.get(f"/api/project/{res.file_hash}/draft").json()
        assert after_save["draft"] is None
        assert after_save["saved_updated_at"] is not None
    finally:
        client.post(f"/api/project/{res.file_hash}/reset")


def test_pre_export_readiness_report_leaf_coverage_and_warnings():
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["thin_panel_box"])
    client = TestClient(app_main.app)

    try:
        # Automatic sequence covers all 6 parts and passes checks -> ready=True
        auto_rep = client.get(f"/api/export/{res.file_hash}/readiness?sequence_source=automatic").json()
        assert auto_rep["ready"] is True
        assert auto_rep["active_leaf_count"] == 6
        assert auto_rep["sequenced_leaf_count"] == 6

        # Save a partial manual recorded step with unchecked part & blank title -> ready=False
        part0 = res.steps[0].parts[0].model_copy(update={"collision_checked": False})
        client.put(
            f"/api/project/{res.file_hash}",
            json={
                "schema_version": 2,
                "file_hash": res.file_hash,
                "filename": res.filename,
                "steps": [s.model_dump() for s in res.steps],
                "recorded_sequence": {
                    "steps": [
                        {
                            "step_number": 1,
                            "title": "",
                            "notes": "",
                            "bom": [],
                            "parts": [part0.model_dump()],
                            "source": "manual",
                        }
                    ]
                },
                "settings": res.settings.model_dump(),
                "up_axis_at_save": res.settings.up_axis,
            },
        )
        rec_rep = client.get(f"/api/export/{res.file_hash}/readiness?sequence_source=recorded").json()
        assert rec_rep["ready"] is False
        assert rec_rep["active_leaf_count"] == 6
        assert rec_rep["sequenced_leaf_count"] == len(part0.leaf_ids)
        assert len(rec_rep["unsequenced_leaf_ids"]) == 6 - len(part0.leaf_ids)
        assert len(rec_rep["unchecked_steps"]) == 1
        assert len(rec_rep["blank_title_steps"]) == 1
    finally:
        client.post(f"/api/project/{res.file_hash}/reset")


@pytest.mark.slow
def test_stage1_browser_e2e_recent_shortcuts_autosave_recovery_and_readiness():
    step1 = ROOT / "samples" / "MD3400-1-V2.STEP"
    res1 = app_main.process_step_sync(step1)
    client = TestClient(app_main.app)
    client.post(f"/api/project/{res1.file_hash}/reset")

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

        with sync_playwright() as p:
            browser = launch_chromium_browser(p)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto("http://127.0.0.1:8786/")
            page.wait_for_selector("text=Recent Cached Projects", timeout=15000)
            # Open MD3400 directly from Recent Projects card
            md_card = page.locator("div.bg-white.border", has_text="MD3400-1-V2").first
            md_card.get_by_role("button", name="Open", exact=True).click()
            page.wait_for_selector("canvas", timeout=20000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=30000)

            # Fit Selected toolbar button + Shortcuts help overlay (?)
            page.keyboard.press("?")
            page.wait_for_selector("text=Keyboard Shortcuts", timeout=5000)
            page.keyboard.press("Escape")

            # Record one base part so project becomes dirty, wait >3s for debounced autosave draft
            page.get_by_role("button", name="Record Sequence", exact=True).click()
            page.locator("button:has-text('Confirm FR1359')").click()
            page.wait_for_selector("text=1 of 129 parts sequenced", timeout=10000)
            time.sleep(3.5)

            # Reload page, re-open MD3400 from Recent Projects, and verify draft recovery bar
            page.reload()
            page.wait_for_selector("text=Recent Cached Projects", timeout=15000)
            md_card2 = page.locator("div.bg-white.border", has_text="MD3400-1-V2").first
            md_card2.get_by_role("button", name="Open", exact=True).click()
            page.wait_for_selector("text=Unsaved draft found", timeout=15000)
            page.get_by_role("button", name="Restore Draft", exact=True).click()
            page.get_by_role("button", name="Record Sequence", exact=True).click()
            page.wait_for_selector("text=1 of 129 parts sequenced", timeout=10000)

            # Export modal displays Pre-Export Readiness report cleanly
            page.get_by_role("button", name="Export PDF", exact=True).click()
            page.locator("button:has-text('My recorded sequence')").click()
            page.wait_for_selector("text=/Pre-Export Check \\(1\\/129 parts sequenced\\)/", timeout=10000)
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        client.post(f"/api/project/{res1.file_hash}/reset")
