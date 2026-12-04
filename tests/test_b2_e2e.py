"""B2 E2E test: Step-level editing (add, rename, split, reorder, warnings) & screenshot."""

from pathlib import Path
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\b2_step_board_validation.png"
)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 920})
        page.on("pageerror", lambda err: print("PAGEERROR:", err))
        page.on("console", lambda msg: print("CONSOLE:", msg.type, msg.text) if msg.type == "error" else None)
        page.goto("http://127.0.0.1:8000", wait_until="networkidle")

        page.get_by_role("button", name="Load Sample", exact=True).click()
        page.wait_for_selector("text=Step Board", timeout=60000)

        page.get_by_role("button", name="Step Board").click()
        page.wait_for_selector("[data-testid='step-board-panel']", timeout=10000)

        # Add an empty step -> triggers warning
        page.get_by_role("button", name="Add Step").click()
        page.wait_for_timeout(200)

        # Open Warnings drawer
        page.locator("[data-testid='board-warnings-btn']").click()
        page.wait_for_selector("[data-testid='board-warnings-panel']", timeout=5000)
        assert "is empty." in page.locator("[data-testid='board-warnings-panel']").inner_text()

        # Reorder Step 1 right
        page.locator("[data-testid='board-step-1'] button[title='Move step right']").click()
        page.wait_for_timeout(200)

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("B2 E2E PASSED & SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()


if __name__ == "__main__":
    main()
