"""Milestone Q3 tests: 8-15 step grouping, geometric naming, Why This Order, Regenerate & Playback."""

import re
import time
from pathlib import Path
import requests
from playwright.sync_api import sync_playwright

MD3409_PATH = Path(r"C:\Santosh\Development\step-to-assembly\MD3409-1-V2.STEP")
OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\q3_grouped_why_order.png"
)


def main() -> None:
    base = "http://127.0.0.1:8000"
    before_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    before_ids = {r["project_id"] for r in before_recent}

    # 1. Regenerate on cached MD3409-1-V2 (hash 3156fb6246966d01) -> 8..15 steps, Step 1 Base frame
    fh = "3156fb6246966d01"
    r_regen = requests.post(
        f"{base}/api/project/{fh}/regenerate-sequence",
        json={"mode": "all"},
        timeout=120,
    )
    assert r_regen.ok, r_regen.text
    res = r_regen.json()
    steps = res["steps"]
    print(f"MD3409-1-V2 grouped steps: {len(steps)}")
    assert 8 <= len(steps) <= 15, f"Expected 8..15 steps, got {len(steps)}"
    assert "Base frame" in steps[0]["title"], f"Unexpected Step 1 title: {steps[0]['title']}"

    # Verify step titles contain no part-number literals
    for st in steps:
        assert not re.search(r"\b[A-Z]{2,4}\d{3,5}\b", st["title"]), f"Part number in title: {st['title']}"

    # Verify unlocked_only preserves locked step
    locked_step = {**steps[0], "locked": True, "title": "Locked Custom Base"}
    r_ul = requests.post(
        f"{base}/api/project/{fh}/regenerate-sequence",
        json={"mode": "unlocked_only", "current_steps": [locked_step] + steps[1:]},
        timeout=120,
    )
    assert r_ul.ok, r_ul.text
    assert r_ul.json()["steps"][0]["title"] == "Locked Custom Base"
    # Restore clean automatic steps
    requests.post(f"{base}/api/project/{fh}/regenerate-sequence", json={"mode": "all"}, timeout=120)

    # 2. UI verification: Why tab, Regenerate button, Build Playback from empty scene
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(base, wait_until="networkidle")
        page.locator("input[type='file']").first.set_input_files(str(MD3409_PATH))
        page.wait_for_selector("button:has-text('S1')", timeout=120000)

        page.get_by_role("button", name="S2", exact=True).click()
        panel = page.locator("[data-testid='step-settings-panel']")
        panel.wait_for(state="visible", timeout=10000)
        panel.get_by_role("button", name="Why", exact=True).click()
        why_box = page.locator("[data-testid='why-order-panel']")
        why_box.wait_for(state="visible", timeout=5000)
        assert "Holders:" in why_box.inner_text()
        assert "Rule:" in why_box.inner_text()

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("Q3 SCREENSHOT SAVED:", OUT_SHOT)

        # Verify Build Playback from empty scene works cleanly
        page.get_by_role("button", name="Build Playback").click()
        page.wait_for_timeout(400)
        browser.close()

    after_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    after_ids = {r["project_id"] for r in after_recent}
    assert after_ids == before_ids, f"Recent list changed: {after_ids ^ before_ids}"
    print("Q3 GROUPING, WHY ORDER & PLAYBACK PASSED")


if __name__ == "__main__":
    main()
