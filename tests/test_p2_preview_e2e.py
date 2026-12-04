"""P2 E2E test: Part preview panel, thumbnails, metadata, context & install toggles."""

import time
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\p2_part_preview.png"
)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 920})
        page.on("response", lambda res: print("HTTP 404:", res.url) if res.status == 404 else None)
        page.goto("http://127.0.0.1:8000", wait_until="networkidle")

        page.get_by_role("button", name="Load Sample").click()
        page.wait_for_selector("text=Record Sequence", timeout=60000)
        page.get_by_role("button", name="Record Sequence").click()
        page.wait_for_selector("[data-testid='component-count']", timeout=10000)

        # Wait for background thumbnails to populate
        page.wait_for_selector("img[alt]", timeout=8000)
        thumb_imgs = page.locator("img[alt]").count()
        print("THUMBNAIL IMGS RENDERED:", thumb_imgs)
        assert thumb_imgs > 0, "Expected background thumbnails in component rows"

        # Search RL44* and open Preview
        search = page.get_by_placeholder("Search pn:, name:, step:, seq:10-20, RL44* (Ctrl+F)")
        search.fill("RL44*")
        page.wait_for_timeout(200)

        # Measure actual in-browser preview open latency
        open_ms = page.evaluate(
            """() => new Promise(resolve => {
                const t0 = performance.now();
                const btn = document.querySelector("button[title='Preview part']");
                btn.click();
                const check = () => {
                    if (document.querySelector("[data-testid='part-preview-panel']")) {
                        resolve(performance.now() - t0);
                    } else {
                        requestAnimationFrame(check);
                    }
                };
                requestAnimationFrame(check);
            })"""
        )
        print(f"PREVIEW OPEN TIME: {open_ms:.1f} ms")
        assert open_ms < 500.0, f"Preview took {open_ms:.1f}ms (>= 500ms)"

        preview = page.locator("[data-testid='part-preview-panel']")
        txt = preview.inner_text()
        assert "Dimensions (mm)" in txt
        assert "in)" in txt
        assert "Holes:" in txt
        assert "Position (X, Y, Z mm)" in txt

        # Toggle "Show in context"
        preview.get_by_role("button", name="Show in context").click()
        page.wait_for_timeout(500)

        # Add to sequence directly from Preview
        preview.get_by_role("button", name="Add to sequence").click()
        page.wait_for_timeout(300)
        assert "Seq #1" in preview.inner_text()

        # Step to next result
        preview.locator("button[title='Next result']").click()
        page.wait_for_timeout(400)

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("SAVED P2 SCREENSHOT:", OUT_SHOT)
        browser.close()


if __name__ == "__main__":
    main()
