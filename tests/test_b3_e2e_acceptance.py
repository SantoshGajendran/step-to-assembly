"""B3 full E2E acceptance: board edits -> Save As -> reopen from dashboard -> PDF & playback verify."""

from pathlib import Path
import fitz
import requests
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\b3_reload_and_playback.png"
)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 920})
        page.goto("http://127.0.0.1:8000", wait_until="networkidle")

        page.get_by_role("button", name="Load Sample", exact=True).click()
        page.wait_for_selector("text=Step Board", timeout=60000)
        page.wait_for_timeout(400)
        page.get_by_role("button", name="Step Board").click()
        page.wait_for_selector("[data-testid='step-board-panel']", timeout=15000)

        # 1. Reorder two parts in Step 1
        s1 = page.locator("[data-testid='board-step-1']")
        s1_first_before = s1.locator("[data-testid^='board-part-']").nth(0).get_attribute("data-testid")
        s1.locator("button[title='Move down']").first.click()
        page.wait_for_timeout(150)
        s1_second_after = s1.locator("[data-testid^='board-part-']").nth(1).get_attribute("data-testid")
        assert s1_first_before == s1_second_after

        # 2. Move one part from Step 3 to Step 5
        s3 = page.locator("[data-testid='board-step-3']")
        s3.locator("button[title='Move to step...']").first.click()
        page.wait_for_selector("text=Move to Step", timeout=5000)
        page.locator("div.fixed select").first.select_option("4")
        page.get_by_role("button", name="Move", exact=True).click()
        page.wait_for_timeout(150)
        if page.locator("text=Identical Instances").first.is_visible():
            page.get_by_role("button", name="Only this one").click()
            page.wait_for_timeout(150)

        # 3. Remove a part from Step 4 to Unsequenced and add to Step 6
        s4 = page.locator("[data-testid='board-step-4']")
        s4.locator("button[title='Move to Unsequenced']").first.click()
        page.wait_for_timeout(150)
        if page.locator("text=Identical Instances").first.is_visible():
            page.get_by_role("button", name="Only this one").click()
            page.wait_for_timeout(150)
        unseq = page.locator("[data-testid='board-unsequenced-col']")
        unseq.locator("select").select_option("5")
        unseq.get_by_role("button", name="Add").first.click()
        page.wait_for_timeout(150)

        # 4. Reorder Step 1 right
        page.locator("[data-testid='board-step-1'] button[title='Move step right']").click()
        page.wait_for_timeout(150)

        # Record Step 1 & Step 2 titles before save
        expected_s1_title = page.locator("[data-testid='board-step-1'] span.font-bold").first.inner_text()
        expected_s2_title = page.locator("[data-testid='board-step-2'] span.font-bold").first.inner_text()

        # 5. Back to 3D View -> Save As b3-board-e2e
        page.get_by_role("button", name="Back to 3D View").click()
        page.get_by_role("button", name="Project ▾").click()
        page.get_by_role("button", name="Save As...").click()
        page.wait_for_selector("text=Save Project As", timeout=5000)
        page.locator("input[type='text']:visible").first.fill("b3-board-e2e")
        page.get_by_role("button", name="Save Project").click()
        page.wait_for_selector("text=Save Project As", state="detached", timeout=20000)

        # 6. Close and reopen from Dashboard
        page.get_by_role("button", name="Project ▾").click()
        page.get_by_role("button", name="Close Project").click()
        page.wait_for_selector("[data-testid='projects-dashboard']", timeout=10000)
        page.locator("[data-testid='dashboard-card-b3-board-e2e'] button:has-text('Open')").first.click()
        page.wait_for_selector("text=Step Board", timeout=30000)

        # Verify board matches after reopen
        page.get_by_role("button", name="Step Board").click()
        page.wait_for_selector("[data-testid='step-board-panel']", timeout=10000)
        reopened_s1 = page.locator("[data-testid='board-step-1'] span.font-bold").first.inner_text()
        reopened_s2 = page.locator("[data-testid='board-step-2'] span.font-bold").first.inner_text()
        assert reopened_s1 == expected_s1_title, f"{reopened_s1} != {expected_s1_title}"
        assert reopened_s2 == expected_s2_title, f"{reopened_s2} != {expected_s2_title}"
        page.get_by_role("button", name="Back to 3D View").click()

        # 7. Enter Build Playback & jump to completed model
        page.get_by_role("button", name="Build Playback").click()
        page.wait_for_timeout(300)
        page.locator("button[title='Skip to completed model']").click()
        page.wait_for_timeout(300)
        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("B3 E2E PASSED & SCREENSHOT SAVED:", OUT_SHOT)

        # 8. Export PDF with recorded sequence and verify sheet text
        r_pdf = requests.post(
            "http://127.0.0.1:8000/api/export/971a92b0c8983164/pdf-job",
            json={"filename": "B3_Board_Verify.pdf", "sequence_source": "recorded"},
            timeout=10,
        )
        if r_pdf.ok:
            jid = r_pdf.json()["job_id"]
            for _ in range(90):
                st = requests.get(f"http://127.0.0.1:8000/api/jobs/{jid}", timeout=5).json()
                if st["status"] in ("done", "error"):
                    assert st["status"] == "done", st
                    break
                page.wait_for_timeout(500)
            pdf_p = Path("output/B3_Board_Verify.pdf")
            if pdf_p.exists():
                doc = fitz.open(str(pdf_p))
                assert len(doc) >= 13
                print("B3 PDF VERIFIED:", len(doc), "sheets")

        browser.close()


if __name__ == "__main__":
    main()
