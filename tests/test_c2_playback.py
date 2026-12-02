"""Milestone C2 tests: Build-From-Scratch Playback (empty start, step/part modes, completed state)."""

from pathlib import Path
import subprocess
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_c2_build_from_scratch_playback_e2e():
    proc = subprocess.Popen(
        ["python", "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8778"],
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
            browser = p.chromium.launch(channel="msedge", headless=True, args=["--enable-webgl", "--use-gl=angle"])
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto("http://127.0.0.1:8778/?autoload=1&playback=1")
            page.wait_for_selector("canvas", timeout=20000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=30000)

            # Starts at Step 1/13 - Part 1/94
            assert page.locator("text=Step 1/13 — Part 1/94").is_visible()

            # Switch to Step-by-step mode, advance 5 steps, verify counter updates
            page.locator("button:has-text('Step by step')").click()
            for _ in range(5):
                page.locator("button[title='Next step']").click()
            assert page.locator("text=Step 6/13").is_visible()

            # Skip to completed model
            page.locator("button[title='Skip to completed model']").click()
            assert page.locator("text=Part 94/94").is_visible()
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
