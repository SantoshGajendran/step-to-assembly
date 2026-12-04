"""P1 E2E test: Component finder & search inside Sequence Builder."""

import os
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\p1_components_finder.png"
)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto("http://127.0.0.1:8000", wait_until="networkidle")

        # Load sample STEP file
        page.get_by_role("button", name="Load Sample").click()
        page.wait_for_selector("text=Record Sequence", timeout=60000)

        # Enter Record Sequence mode
        page.get_by_role("button", name="Record Sequence").click()
        page.wait_for_selector("[data-testid='component-count']", timeout=10000)

        total_text = page.locator("[data-testid='component-count']").inner_text()
        print("INITIAL COMPONENT COUNT:", total_text)
        assert " of " in total_text

        # Search by wildcard / part number
        search = page.get_by_placeholder("Search pn:, name:, step:, seq:10-20, RL44* (Ctrl+F)")
        search.fill("RL4469")
        page.wait_for_timeout(200)
        filtered_text = page.locator("[data-testid='component-count']").inner_text()
        print("FILTERED RL4469 COUNT:", filtered_text)
        assert not filtered_text.startswith("0 of")

        # Add from search to sequence
        add_btn = page.locator("button:has-text('Add')").first
        add_btn.click()
        page.wait_for_timeout(200)

        # Clear search and verify seq:1 filter finds the newly sequenced item
        search.fill("seq:1")
        page.wait_for_timeout(200)
        seq_text = page.locator("[data-testid='component-count']").inner_text()
        print("SEQ:1 COUNT:", seq_text)
        assert seq_text.startswith("1 of")

        # Reset search to show full tree + sequence builder for screenshot
        search.fill("RL44*")
        page.wait_for_timeout(250)
        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("SAVED SCREENSHOT:", OUT_SHOT)
        browser.close()


if __name__ == "__main__":
    main()
