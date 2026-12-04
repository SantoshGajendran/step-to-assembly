"""Milestone X2 tests: single-step PDF export, preview match, naming/collision, caching & isolation."""

import base64
import sys
import tempfile
import time
from pathlib import Path
import fitz
import requests
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models import AssemblyStep, BomLine, StepConfig, StepPart
from app.pdf_exporter import (
    build_step_pdf_filename,
    compute_step_content_hash,
    export_step_csv_bytes,
    resolve_collision_path,
    sanitise_filename,
)

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\x2_export_preview.png"
)


def test_unit_naming_collision_hash_csv() -> None:
    assert sanitise_filename('Step 1: Base / Frame *?"<>|') == "Step_1_Base_Frame"
    fn = build_step_pdf_filename("MD3400-1-V2", 3, "Upper / Frame: Weld")
    assert fn == "MD3400-1-V2_Step03_Upper_Frame_Weld.pdf"

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        p1 = d / fn
        p1.write_bytes(b"%PDF-1.4")
        p2 = resolve_collision_path(d, fn, "revision")
        assert p2.name == "MD3400-1-V2_Step03_Upper_Frame_Weld_rev2.pdf"
        try:
            resolve_collision_path(d, fn, "ask")
            assert False, "Expected FileExistsError"
        except FileExistsError:
            pass

    st = AssemblyStep(
        step_id="s-1",
        step_number=1,
        title="Install Bracket",
        notes="Torque bolts.",
        bom=[BomLine(part_no="B-10", qty=2, step_name="Bracket", node_type="part")],
        parts=[
            StepPart(
                unit_id="u1",
                leaf_ids=["l1"],
                part_no="B-10",
                step_name="Bracket",
                node_type="part",
                center=[0.0, 0.0, 0.0],
                remove_dir=[0.0, 1.0, 0.0],
                explode_dist=100.0,
            )
        ],
        config=StepConfig(sheet_numbering="standalone", table_columns=["part_no", "qty"]),
    )
    h1 = compute_step_content_hash(st)
    st_mod = st.model_copy(update={"title": "Install Bracket Revised"})
    h2 = compute_step_content_hash(st_mod)
    assert h1 != h2

    csv_text = export_step_csv_bytes(st).decode("utf-8")
    assert "B-10" in csv_text and "Bracket" in csv_text
    print("X2 UNIT TESTS PASSED")


def test_e2e_preview_export_and_reorder() -> None:
    base = "http://127.0.0.1:8000"
    before_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    before_ids = {r["project_id"] for r in before_recent}

    # Import sample via API
    imp = requests.post(f"{base}/api/import-sample", timeout=30).json()
    job_id = imp["job_id"]
    res_data = None
    for _ in range(120):
        jd = requests.get(f"{base}/api/jobs/{job_id}", timeout=10).json()
        if jd["status"] == "done":
            res_data = jd["result"]
            break
        time.sleep(0.5)
    assert res_data is not None, "Sample import timed out"
    fh = res_data["file_hash"]

    # Ensure step_id on first step
    step0 = res_data["steps"][0]
    step0_id = step0.get("step_id")
    assert step0_id, "Step 0 missing step_id"

    # Update step0 title & config
    custom_title = "X2 Verified Step"
    step0["title"] = custom_title
    step0["notes"] = "Verify X2 single step PDF export."
    step0["config"] = {
        **(step0.get("config") or {}),
        "previous_parts_mode": "transparent",
        "paper_size": "A4",
        "orientation": "landscape",
        "sheet_numbering": "standalone",
    }
    requests.put(
        f"{base}/api/project/{fh}",
        json={
            "file_hash": fh,
            "filename": res_data["filename"],
            "steps": res_data["steps"],
            "settings": res_data["settings"],
        },
        timeout=10,
    ).raise_for_status()

    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp) / "exports"
        # 1. Preview
        prev = requests.post(
            f"{base}/api/export/{fh}/step-preview",
            json={"step_id": step0_id, "sequence_source": "automatic"},
            timeout=60,
        )
        assert prev.ok, prev.text
        prev_json = prev.json()
        assert prev_json["step_id"] == step0_id
        assert prev_json["sheet_label"] == "1 OF 1"
        assert len(base64.b64decode(prev_json["png_base64"])) > 1000

        # 2. Export single step + PNG + SVG + CSV
        job = requests.post(
            f"{base}/api/export/{fh}/steps-job",
            json={
                "output_dir": str(out_dir),
                "step_id": step0_id,
                "export_png": True,
                "export_svg": True,
                "export_csv": True,
                "sequence_source": "automatic",
            },
            timeout=10,
        ).json()
        info = None
        for _ in range(120):
            jd = requests.get(f"{base}/api/jobs/{job['job_id']}", timeout=10).json()
            if jd["status"] == "done":
                info = jd["export_info"]
                break
            assert jd["status"] != "error", jd.get("error")
            time.sleep(0.3)
        assert info is not None
        pdf_path = Path(info["pdf_path"])
        assert pdf_path.exists()
        assert f"_Step01_{sanitise_filename(custom_title)}.pdf" in pdf_path.name

        doc = fitz.open(str(pdf_path))
        assert doc.page_count == 1
        page_text = doc[0].get_text()
        assert custom_title in page_text
        assert "Verify X2 single step PDF export." in page_text
        assert "1 OF 1" in page_text
        doc.close()

        assert any(p.endswith(".png") for p in info["extra_files"])
        assert any(p.endswith(".svg") for p in info["extra_files"])
        assert any(p.endswith(".csv") for p in info["extra_files"])

        # 3. Reorder step0 to index 1, export by SAME step_id -> still exports X2 Verified Step!
        reordered = [res_data["steps"][1], res_data["steps"][0]] + res_data["steps"][2:]
        requests.put(
            f"{base}/api/project/{fh}",
            json={
                "file_hash": fh,
                "filename": res_data["filename"],
                "steps": reordered,
                "settings": res_data["settings"],
            },
            timeout=10,
        ).raise_for_status()
        job2 = requests.post(
            f"{base}/api/export/{fh}/steps-job",
            json={
                "output_dir": str(out_dir),
                "step_id": step0_id,
                "sequence_source": "automatic",
            },
            timeout=10,
        ).json()
        info2 = None
        for _ in range(120):
            jd = requests.get(f"{base}/api/jobs/{job2['job_id']}", timeout=10).json()
            if jd["status"] == "done":
                info2 = jd["export_info"]
                break
            time.sleep(0.3)
        assert info2 is not None
        doc2 = fitz.open(info2["pdf_path"])
        assert doc2.page_count == 1
        assert custom_title in doc2[0].get_text()
        doc2.close()

    # 4. UI Preview Screenshot
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(f"{base}/?autoload=1", wait_until="networkidle")
        page.wait_for_selector("button:has-text('S1')", timeout=60000)
        page.get_by_role("button", name="S1", exact=True).click()
        panel = page.locator("[data-testid='step-settings-panel']")
        panel.wait_for(state="visible", timeout=10000)
        panel.get_by_role("button", name="Export", exact=True).click()
        page.wait_for_selector("text=Sheet Preview", timeout=10000)
        page.wait_for_selector("img[alt='Sheet preview']", timeout=30000)
        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("X2 SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()

    after_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    after_ids = {r["project_id"] for r in after_recent}
    assert after_ids == before_ids, f"Recent list changed: {after_ids ^ before_ids}"
    print("X2 E2E & ISOLATION PASSED")


if __name__ == "__main__":
    test_unit_naming_collision_hash_csv()
    test_e2e_preview_export_and_reorder()
