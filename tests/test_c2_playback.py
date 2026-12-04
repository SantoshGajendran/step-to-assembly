"""Milestone C2 tests: Build-From-Scratch Playback (empty start, step/part modes, completed state)."""

from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.browser_utils import launch_chromium_browser  # noqa: E402
from app.main import SAMPLES_DIR, process_step_sync  # noqa: E402


@pytest.mark.slow
def test_c2_build_from_scratch_playback_e2e():
    step_path = SAMPLES_DIR / "MD3400-1-V2.STEP"
    step_path.with_suffix(".project.json").unlink(missing_ok=True)
    res = process_step_sync(step_path)
    total_steps = len(res.steps)
    total_parts = sum(len(s.parts) for s in res.steps)
    # Mechanical invariants: valid step range, base frame first, every top-level unit covered once
    assert 5 <= total_steps <= 30
    assert total_parts == len(res.tree.children)
    assert any(p.part_no == "FR1359" for p in res.steps[0].parts)
    seen_uids = [p.unit_id for st in res.steps for p in st.parts]
    assert len(seen_uids) == len(set(seen_uids)) == total_parts

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8778"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8778/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        with sync_playwright() as p:
            browser = launch_chromium_browser(p)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto("http://127.0.0.1:8778/?autoload=1&playback=1")
            page.wait_for_selector("canvas", timeout=20000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=30000)

            # Starts at Step 1/N — Part 1/M (auto-wait cleanly)
            page.wait_for_selector(f"text=Step 1/{total_steps} — Part 1/{total_parts}", timeout=15000)

            # Switch to Step-by-step mode, advance 5 steps, verify counter updates
            page.locator("button:has-text('Step by step')").click()
            for _ in range(5):
                page.locator("button[title='Next step']").click()
            page.wait_for_selector(f"text=Step 6/{total_steps}", timeout=10000)

            # Skip to completed model
            page.locator("button[title='Skip to completed model']").click()
            page.wait_for_selector(f"text=Part {total_parts}/{total_parts}", timeout=10000)
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
