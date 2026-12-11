from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_browser_smoke_locate_state_badges_and_mounting_tree(tmp_path: Path):
    playwright_sync = pytest.importorskip("playwright.sync_api")
    sync_playwright = playwright_sync.sync_playwright

    step_file = ROOT / "samples" / "Gearbox_Assembly.step"
    assert step_file.exists(), "samples/Gearbox_Assembly.step missing"
    dist_index = ROOT / "frontend" / "dist" / "index.html"
    assert dist_index.exists(), "Run frontend build before running browser smoke tests"

    port = _free_port()
    env = os.environ.copy()
    env["STEP_CACHE_DIR"] = str(tmp_path / "cache")
    env["STEP_OUTPUT_DIR"] = str(tmp_path / "output")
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
    try:
        base_url = f"http://127.0.0.1:{port}"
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

        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda err: page_errors.append(str(err)))

            page.goto(base_url, wait_until="networkidle", timeout=30000)

            # Upload Gearbox_Assembly.step via hidden file input
            file_input = page.locator('input[type="file"][accept*=".step"]').first
            file_input.set_input_files(str(step_file))

            # Wait for model import to finish and Simulate + sim-state-badge to render
            sim_badge = page.get_by_test_id("sim-state-badge")
            sim_badge.wait_for(state="visible", timeout=60000)
            assert "Not simulated" in sim_badge.inner_text()

            # Enter Record mode and verify provenance + auto-record mounting tree generation
            record_btn = page.get_by_test_id("canvas-mode-record")
            record_btn.click()
            record_mode_button = record_btn
            assert record_mode_button.get_attribute("aria-pressed") == "true"
            page.get_by_test_id("workspace-nav-steps").click()
            assert record_mode_button.get_attribute("aria-pressed") == "true"

            auto_rec_btn = page.locator('button:has-text("Auto-Record")').first
            auto_rec_btn.wait_for(state="visible", timeout=10000)
            auto_rec_btn.click()

            # Wait for Auto-Record completion (Provenance strip + Sequence count > 0)
            prov_strip = page.get_by_test_id("provenance-status-strip")
            prov_strip.wait_for(state="visible", timeout=45000)
            page.wait_for_function(
                "() => document.querySelector('[data-testid=\"provenance-status-strip\"]')?.innerText?.includes('Strategy:')",
                timeout=45000,
            )
            prov_text = prov_strip.inner_text()
            assert "State:" in prov_text
            assert "Strategy:" in prov_text
            assert "Physical:" in prov_text
            page.get_by_test_id("steps-workspace").wait_for(state="visible", timeout=10000)

            # Smoke 1: Read-only Mounting Tree tab
            mounting_btn = page.locator('button:has-text("Mounting")').first
            mounting_btn.click()
            page.wait_for_timeout(300)
            workspace_text = page.get_by_test_id("steps-workspace").inner_text()
            assert "Root:" in workspace_text or "Mounting Tree" in workspace_text or "parent" in workspace_text.lower()

            # Smoke 2: Locate interaction in Tree tab
            page.get_by_test_id("workspace-nav-steps").click()
            tree_btn = page.get_by_test_id("steps-workspace").locator('button:has-text("Tree (")').first
            tree_btn.click()
            locate_btn = page.locator('button[title="Locate in 3D"]').first
            locate_btn.wait_for(state="visible", timeout=10000)
            locate_btn.click()
            page.wait_for_timeout(300)
            assert page.locator("canvas").count() >= 1

            # Smoke 3: 3-state Simulation Badge transitions: Not simulated -> Passed(/with unchecked) -> Stale
            sim_btn = page.locator('button[title*="full-resolution kinematic"]').first
            sim_btn.click()
            page.wait_for_function(
                "() => {"
                " const el = document.querySelector('[data-testid=\"sim-state-badge\"]');"
                " return el && (el.textContent.includes('Passed') || el.textContent.includes('Failed'));"
                "}",
                timeout=45000,
            )
            badge_after_sim = sim_badge.inner_text()
            assert ("Passed" in badge_after_sim) or ("Failed" in badge_after_sim)

            # Trigger a sequence edit (start a new step or switch to Steps and rename) -> Stale badge
            seq_tab_btn = page.get_by_test_id("workspace-nav-steps")
            seq_tab_btn.click()
            page.get_by_test_id("steps-workspace").locator('button:has-text("Sequence (")').click()
            new_step_btn = page.locator('button:has-text("Start new step")').first
            new_step_btn.click()
            page.wait_for_function(
                "() => {"
                " const el = document.querySelector('[data-testid=\"sim-state-badge\"]');"
                " return el && el.textContent.includes('Stale');"
                "}",
                timeout=10000,
            )
            assert "Stale" in sim_badge.inner_text()
            assert page_errors == [], f"Uncaught page errors: {page_errors}"

            page.set_viewport_size({"width": 1280, "height": 800})
            page.wait_for_timeout(200)
            assert page.locator("header.app-header").evaluate("(el) => el.getBoundingClientRect().height <= 60")
            assert page.locator(".context-sidebar").count() == 0
            assert page.locator(".steps-workspace-panel").evaluate(
                "(el) => el.getBoundingClientRect().width >= 280 && el.getBoundingClientRect().width <= 460"
            )
            assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")

            page.set_viewport_size({"width": 1024, "height": 768})
            page.get_by_test_id("stage-sequence").click()
            page.get_by_test_id("workspace-nav-steps").click()
            page.get_by_test_id("steps-workspace").wait_for(state="visible", timeout=5000)
            assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")

            page.set_viewport_size({"width": 768, "height": 1024})
            page.get_by_test_id("stage-review").click()
            page.get_by_test_id("stage-workspace").wait_for(state="visible", timeout=5000)
            assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
