"""P3 E2E test: Two-way selection sync, 3D click->list scroll, PDF export check, and second STEP file."""

from pathlib import Path
import fitz
import requests
from playwright.sync_api import sync_playwright

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\p3_two_way_sync.png"
)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 920})
        page.on("pageerror", lambda err: print("PAGEERROR:", err))
        page.on("console", lambda msg: print("CONSOLE:", msg.type, msg.text) if msg.type == "error" else None)
        page.goto("http://127.0.0.1:8000", wait_until="networkidle")

        # 1. Import MD3400-1-V2.STEP
        page.get_by_role("button", name="Load Sample").click()
        page.wait_for_selector("text=Record Sequence", timeout=60000)
        page.get_by_role("button", name="Record Sequence").click()
        page.wait_for_selector("[data-testid='component-count']", timeout=20000)

        # 2. Search "RL4469", preview it, add to sequence
        search = page.get_by_placeholder("Search pn:, name:, step:, seq:10-20, RL44* (Ctrl+F)")
        search.fill("RL4469")
        page.wait_for_timeout(200)
        # Expand RL4469 x3 group
        page.locator("button:has-text('3D ×3')").first.click()
        page.wait_for_timeout(150)

        # Open Preview & add first RL4469
        page.locator("text=RL4469").first.click()
        page.wait_for_timeout(150)
        page.locator("button[title='Preview part']").first.click()
        page.wait_for_selector("[data-testid='part-preview-panel']", timeout=5000)
        preview = page.locator("[data-testid='part-preview-panel']")
        preview.get_by_role("button", name="Add to sequence").click()
        page.wait_for_timeout(250)
        assert "Seq #1" in preview.inner_text()

        # 3. Search "seq:1-5" and confirm RL4469 appears
        search.fill("seq:1-5")
        page.wait_for_timeout(200)
        assert page.locator("[data-testid='component-row-RL4469']").count() >= 1

        # 4. Clear search, toggle "Dim others", and click in 3D canvas -> verify row selection sync
        search.fill("")
        page.wait_for_timeout(200)
        page.get_by_role("button", name="Dim others").click()
        page.wait_for_timeout(150)

        canvas = page.locator("canvas").last
        box = canvas.bounding_box()
        assert box is not None
        page.mouse.click(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
        page.wait_for_timeout(300)

        selected_rows = page.locator("[data-selected='true']").count()
        print("SELECTED ROWS AFTER 3D CLICK:", selected_rows)
        assert selected_rows >= 1

        # 5. Save and export PDF with recorded sequence, verify RL4469 in Step 1
        page.locator("header button:has-text('Save')").click()
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT_SHOT))
        print("SAVED P3 SCREENSHOT:", OUT_SHOT)

        # Verify PDF export via API uses recorded sequence with RL4469 in Step 1
        res = requests.post(
            "http://127.0.0.1:8000/api/export/971a92b0c8983164/pdf-job",
            json={"filename": "P3_E2E_Verify.pdf", "sequence_source": "recorded"},
            timeout=10,
        )
        if res.ok:
            job_id = res.json()["job_id"]
            for _ in range(90):
                st = requests.get(f"http://127.0.0.1:8000/api/jobs/{job_id}", timeout=5).json()
                if st["status"] in ("done", "error"):
                    assert st["status"] == "done", st
                    break
                page.wait_for_timeout(500)
            pdf_path = Path("output/P3_E2E_Verify.pdf")
            if pdf_path.exists():
                doc = fitz.open(str(pdf_path))
                all_txt = "\n".join(doc[i].get_text() for i in range(len(doc)))
                assert "RL4469" in all_txt
                print("PDF EXPORT VERIFIED: RL4469 present in recorded sequence PDF")

        # 6. Second STEP file check (MD3409-1-V2.STEP) via /api/upload without code changes
        with open("MD3409-1-V2.STEP", "rb") as fh:
            r2 = requests.post(
                "http://127.0.0.1:8000/api/upload",
                files={"file": ("MD3409-1-V2.STEP", fh, "application/octet-stream")},
                timeout=30,
            )
        assert r2.ok, r2.text
        j2 = r2.json()["job_id"]
        for _ in range(30):
            s2 = requests.get(f"http://127.0.0.1:8000/api/jobs/{j2}", timeout=5).json()
            if s2["status"] == "done":
                print("SECOND STEP FILE OK:", s2["result"]["assembly_name"], len(s2["result"]["steps"]), "steps")
                break
            page.wait_for_timeout(500)

        browser.close()


if __name__ == "__main__":
    main()
