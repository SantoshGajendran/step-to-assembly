"""Playwright end-to-end tests for critical WP4 editing, variant, lock, and playback flows."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_app_server(tmp_path_factory: pytest.TempPathFactory):
    step_file = ROOT / "samples" / "Gearbox_Assembly.step"
    assert step_file.exists(), "samples/Gearbox_Assembly.step missing"
    dist_index = ROOT / "frontend" / "dist" / "index.html"
    assert dist_index.exists(), "Run frontend build before running Playwright UI tests"

    tmp_dir = tmp_path_factory.mktemp("ui_critical")
    port = _free_port()
    env = os.environ.copy()
    env["STEP_CACHE_DIR"] = str(tmp_dir / "cache")
    env["STEP_OUTPUT_DIR"] = str(tmp_dir / "output")
    env["STEP_SAMPLES_DIR"] = str(ROOT / "samples")

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--app-dir",
            str(ROOT / "backend"),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        ready = False
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"{base_url}/api/health", timeout=1.0) as resp:
                    if resp.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.25)
        assert ready, "Backend server did not start cleanly"
        yield base_url, step_file
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def _import_gearbox(page, base_url: str, step_file: Path):
    page.goto(base_url, wait_until="networkidle", timeout=30000)
    file_input = page.locator('input[type="file"][accept*=".step"]').first
    file_input.set_input_files(str(step_file))
    page.get_by_test_id("sim-state-badge").wait_for(state="visible", timeout=60000)
    page.get_by_test_id("steps-workspace").wait_for(state="visible", timeout=15000)
    page.locator('button[title="Assembly Steps"]').click()
    page.locator('button[aria-label="Lock step 1"]').wait_for(state="visible", timeout=15000)


def test_gizmo_drag_undo_redo_and_escape_rollback(live_app_server):
    playwright_sync = pytest.importorskip("playwright.sync_api")
    base_url, step_file = live_app_server
    with playwright_sync.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        try:
            _import_gearbox(page, base_url, step_file)

            # Open Step 1 in Step Inspector
            page.locator('button[aria-label="Lock step 1"]').wait_for(state="visible", timeout=10000)
            page.locator('text=/^S1$/').first.click()
            title_input = page.locator('input[aria-label="Step title"]').first
            title_input.wait_for(state="visible", timeout=10000)
            orig_title = title_input.input_value()

            # Enable 3D gizmo on first part, then edit title and vector + undo/redo cleanly
            gizmo_btn = page.locator('button:has-text("Drag 3D Arrow")').first
            if gizmo_btn.count() > 0:
                gizmo_btn.click()
                assert page.locator('button:has-text("3D Gizmo On")').count() >= 1

            # Trigger pointerdown + Escape inside canvas (verifies Escape never breaks undo stack)
            canvas = page.locator("canvas").first
            box = canvas.bounding_box()
            assert box is not None
            page.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
            page.mouse.down()
            page.keyboard.press("Escape")
            page.mouse.up()

            # Edit an axis button inside Step 1 Inspector -> Global Undo restores, Redo re-applies
            plus_z = page.locator('button:has-text("+Z")').first
            plus_z.click()
            page.locator('input[aria-label="Step title"]').first.fill("Edited Gizmo Step")

            undo_btn = page.locator('button[aria-label="Global Undo"]').first
            assert not undo_btn.is_disabled()
            undo_btn.click()
            assert title_input.input_value() == orig_title

            redo_btn = page.locator('button[aria-label="Global Redo"]').first
            assert not redo_btn.is_disabled()
            redo_btn.click()
            assert title_input.input_value() == "Edited Gizmo Step"
            assert page_errors == [], f"Uncaught page errors: {page_errors}"
        finally:
            browser.close()


def test_dirty_variant_switch_preserves_unsaved_edits(live_app_server):
    playwright_sync = pytest.importorskip("playwright.sync_api")
    base_url, step_file = live_app_server
    with playwright_sync.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        try:
            _import_gearbox(page, base_url, step_file)

            # Create a custom variant B
            page.get_by_test_id("create-build-variant").click()
            page.locator('input[aria-label="Build variant name"]').fill("Variant B")
            page.locator('button[type="submit"]:has-text("Create")').click()
            page.wait_for_timeout(400)

            selector = page.get_by_test_id("variant-selector")
            options = selector.locator("option").all_inner_texts()
            assert any("Variant B" in o for o in options)
            baseline_val = selector.locator("option").first.get_attribute("value")
            variant_b_val = selector.input_value()
            assert baseline_val and variant_b_val and baseline_val != variant_b_val

            # Switch to Steps tab and edit Step 1 title in Variant B without saving (dirty=true)
            page.get_by_test_id("workspace-nav-steps").click()
            page.locator('text=/^S1$/').first.click()
            title_input = page.locator('input[aria-label="Step title"]').first
            title_input.wait_for(state="visible", timeout=10000)
            title_input.fill("Unsaved Variant B Title")

            # Switch to Baseline and immediately back to Variant B while dirty
            selector.select_option(baseline_val)
            page.wait_for_timeout(300)
            selector.select_option(variant_b_val)
            page.wait_for_timeout(300)

            page.locator('text=/^S1$/').first.click()
            assert page.locator('input[aria-label="Step title"]').first.input_value() == "Unsaved Variant B Title"
            assert page_errors == [], f"Uncaught page errors: {page_errors}"
        finally:
            browser.close()


def test_locked_step_blocks_edits_in_inspector_and_record_mode(live_app_server):
    playwright_sync = pytest.importorskip("playwright.sync_api")
    base_url, step_file = live_app_server
    with playwright_sync.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        try:
            _import_gearbox(page, base_url, step_file)

            # Lock Step 1 and open it in Inspector
            page.locator('button[aria-label="Lock step 1"]').click()
            page.locator('button[aria-label="Unlock step 1"]').wait_for(state="visible", timeout=5000)
            page.locator('text=/^S1$/').first.click()

            assert page.locator('input[aria-label="Step title"]').first.is_disabled()
            assert page.locator('textarea[aria-label="Step notes"]').first.is_disabled()
            drag_btn = page.locator('button:has-text("Drag 3D Arrow"), button:has-text("3D Gizmo On")').first
            assert drag_btn.is_disabled()

            # Switch to Record mode -> locked Step 1 still blocks edits, merge/move/split, and inspector inputs
            page.get_by_test_id("canvas-mode-record").click()
            page.locator('button[title="Move step down"]').first.wait_for(state="visible", timeout=5000)
            assert page.locator('button[title="Move step down"]').first.is_disabled()
            assert page.locator('button[title="Merge with next step"]').first.is_disabled()
            assert page.locator('input[aria-label="Step title"]').first.is_disabled()
            assert page.locator('button[title="Remove from step"]').count() == 0
            assert page_errors == [], f"Uncaught page errors: {page_errors}"
        finally:
            browser.close()


def test_playback_pause_on_violation_resumes_past_warning(live_app_server):
    playwright_sync = pytest.importorskip("playwright.sync_api")
    base_url, step_file = live_app_server
    with playwright_sync.sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page_errors: list[str] = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        # Wrap /simulate-report so Step 1 deterministically has a 'red' violation for Pause on Violation
        def _inject_step1_violation(route):
            resp = route.fetch()
            body = json.loads(resp.text())
            if body.get("steps"):
                body["verdict"] = "red"
                body["red_count"] = max(1, body.get("red_count", 0))
                body["steps"][0]["verdict"] = "red"
                for pr in body["steps"][0].get("parts", []):
                    pr["verdict"] = "red"
                    pr["reason"] = "Injected test violation on Step 1"
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

        page.route("**/api/jobs/*/simulate-report", _inject_step1_violation)
        try:
            _import_gearbox(page, base_url, step_file)

            # Switch to Check & Simulate stage and run Simulate to populate simReport with Step 1 red violation
            page.locator('button[title="Check & Simulate"]').click()
            sim_btn = page.locator('button[title*="full-resolution kinematic"]').first
            sim_btn.wait_for(state="visible", timeout=10000)
            sim_btn.click()
            # Wait case-insensitively for simulation badge update ('Sim passed', 'Failed', 'Sim ·', or blocking fail)
            page.wait_for_function(
                "() => {"
                " const el = document.querySelector('[data-testid=\"sim-state-badge\"]');"
                " const txt = (el?.textContent || '').toLowerCase();"
                " return txt.length > 0 && txt !== 'not simulated' && txt !== 'sim stale';"
                "}",
                timeout=60000,
            )

            # Enter Animate playback mode and switch to Step by step mode so Step 1 completes quickly
            page.locator('button:has-text("Animate")').first.click()
            page.locator('button:has-text("Step by step")').first.click()
            page.locator('select[aria-label="Playback speed"]').select_option("2")

            play_btn = page.locator('button[title="Play"]').first
            play_btn.wait_for(state="visible", timeout=5000)
            play_btn.click()

            # Wait for auto-pause when Step 1 violation completes (Play button reappears with title="Play")
            page.wait_for_function(
                "() => !!document.querySelector('button[title=\"Play\"]')",
                timeout=15000,
            )
            paused_range = page.locator('input[aria-label="Playback scrub"]').first
            paused_val = float(paused_range.input_value())
            assert 0.5 <= paused_val < 1.05

            # Clicking Play again MUST resume past the paused Step 1 warning without getting stuck
            page.locator('button[title="Play"]').first.click()
            page.wait_for_timeout(1800)
            resumed_val = float(paused_range.input_value())
            assert resumed_val > 1.05
            assert page_errors == [], f"Uncaught page errors: {page_errors}"
        finally:
            browser.close()
