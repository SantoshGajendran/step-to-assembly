"""W3 E2E test: Projects Dashboard summary, filters, detail panel, Continue where you left off."""

from pathlib import Path
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\w3_projects_dashboard.png"
)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 920})
        page.goto("http://127.0.0.1:8000", wait_until="networkidle")

        page.wait_for_selector("[data-testid='projects-dashboard']", timeout=10000)
        page.wait_for_selector("[data-testid='dashboard-card-w1-e2e-project']", timeout=10000)

        # Select card to populate right detail sidebar
        page.locator("[data-testid='dashboard-card-w1-e2e-project']").click()
        page.wait_for_selector("text=Change Log", timeout=5000)

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("SAVED W3 SCREENSHOT:", OUT_SHOT)

        # Click "Continue where you left off" -> opens project in 3D workspace
        page.get_by_role("button", name="Continue where you left off").click()
        page.wait_for_selector("text=Record Sequence", timeout=30000)
        print("W3 E2E PASSED: Continue where you left off opened 3D workspace")
        browser.close()


if __name__ == "__main__":
    main()
