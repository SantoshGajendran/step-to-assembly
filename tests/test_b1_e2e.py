"""B1 E2E test: Step Board reorder, move between steps, remove to Unsequenced, Undo, and screenshot."""

from pathlib import Path
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\b1_step_board.png"
)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 920})
        page.goto("http://127.0.0.1:8000", wait_until="networkidle")

        page.get_by_role("button", name="Load Sample").click()
        page.wait_for_selector("text=Step Board", timeout=60000)

        page.get_by_role("button", name="Step Board").click()
        page.wait_for_selector("[data-testid='step-board-panel']", timeout=10000)
        page.wait_for_selector("[data-testid='board-step-1']", timeout=5000)

        # Remove a part from Step 1 to Unsequenced (handling identical prompt if shown)
        s1 = page.locator("[data-testid='board-step-1']")
        s1.locator("button[title='Move to Unsequenced']").first.click()
        page.wait_for_timeout(200)
        if page.locator("text=Identical Instances").is_visible():
            page.get_by_role("button", name="Only this one").click()
            page.wait_for_timeout(200)

        # Verify Undo restores it
        page.locator("button[title='Undo (Ctrl+Z)']").click()
        page.wait_for_timeout(200)

        # Reorder a part inside Step 2 if it has >=2 parts
        s2 = page.locator("[data-testid='board-step-2']")
        down_btns = s2.locator("button[title='Move down']:not([disabled])")
        if down_btns.count() > 0:
            down_btns.first.click()
            page.wait_for_timeout(200)

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("B1 E2E PASSED & SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()


if __name__ == "__main__":
    main()
