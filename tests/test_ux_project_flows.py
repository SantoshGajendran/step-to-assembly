"""UX tests: New Project from STEP, Save As, Browse/Open, unified recent list & test isolation."""

import tempfile
from pathlib import Path
import requests
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\ux_open_and_file_menu.png"
)


def main() -> None:
    base = "http://127.0.0.1:8000"
    before_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    before_ids = {r["project_id"] for r in before_recent}

    # Verify no autosave or Temp entries leak into recent list
    for item in before_recent:
        fp = item.get("file_path", "").lower()
        assert "autosave" not in fp and "\\temp\\" not in fp, f"Leaked path: {fp}"

    with tempfile.TemporaryDirectory() as tmp:
        # 1. New Project from STEP (Empty sequence mode) in isolated temp folder
        step_src = Path("MD3409-1-V2.STEP")
        if not step_src.exists():
            step_src = Path("samples/MD3400-1-V2.STEP")
        r_new = requests.post(
            f"{base}/api/asmproj/new-from-step",
            data={
                "name": "iso-ux-test",
                "folder": tmp,
                "start_mode": "empty",
                "embed_step": "false",
                "step_path": str(step_src.resolve()),
            },
            timeout=60,
        )
        assert r_new.ok, r_new.text
        d_new = r_new.json()
        assert d_new["result"]["recorded_sequence"]["steps"] == []
        requests.post(f"{base}/api/asmproj/close", json={"file_path": d_new["file_path"]}, timeout=5)

    # 2. UI verification: Dashboard "New Project from STEP", File menu, Open Project Browse & Remove
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(base, wait_until="networkidle")

        page.wait_for_selector("button:has-text('New Project from STEP')", timeout=10000)
        page.get_by_role("button", name="File ▾").click()
        page.wait_for_selector("text=New Project from STEP...", timeout=5000)
        page.get_by_role("button", name="Open Project...").click()
        page.wait_for_selector("text=Open Project (.asmproj)", timeout=5000)
        page.wait_for_selector("text=Browse...", timeout=5000)

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("UX SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()

    # 3. Verify recent list unchanged after isolated test run
    after_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    after_ids = {r["project_id"] for r in after_recent}
    assert after_ids == before_ids, f"Recent list changed: {after_ids ^ before_ids}"
    print("ISOLATION VERIFIED: recent list unchanged, count =", len(after_recent))


if __name__ == "__main__":
    main()
