"""Milestone C3 tests: Sequence source in PDF export, metadata stamp, E2E record -> playback -> PDF."""

from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import fitz
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import CACHE_DIR, OUTPUT_DIR, app, process_step_sync  # noqa: E402
from app.models import AssemblyStep, RecordedSequence  # noqa: E402
from app.pdf_exporter import _resolve_steps_for_export, build_sheet_specs, export_pdf_and_pngs  # noqa: E402


def test_c3_resolve_steps_and_blank_title_autoname():
    res = process_step_sync(ROOT / "samples" / "MD3400-1-V2.STEP")
    p1 = res.steps[0].parts[0]
    p2 = res.steps[0].parts[1]
    res_copy = res.model_copy(
        update={
            "recorded_sequence": RecordedSequence(
                steps=[
                    AssemblyStep(step_number=1, title="", notes="", bom=[], parts=[p1]),
                    AssemblyStep(step_number=2, title="My Custom Step 2", notes="Custom note", bom=[], parts=[p2]),
                ]
            )
        }
    )

    steps, label = _resolve_steps_for_export(res_copy, "recorded")
    assert label == "My clicked sequence"
    assert len(steps) == 2
    assert steps[0].title.startswith("Step 1 - ") and p1.part_no in steps[0].title
    assert steps[1].title == "My Custom Step 2"

    specs = build_sheet_specs(res_copy, sequence_source="recorded")
    assert len(specs) == 1 + len(res.subassemblies) + 2 + 1
    assert specs[6]["total_sheets"] == len(specs)


def test_c3_e2e_record_playback_export_and_second_step():
    step1 = ROOT / "samples" / "MD3400-1-V2.STEP"
    proj1 = step1.with_suffix(".project.json")
    if proj1.exists():
        proj1.unlink()

    proc = subprocess.Popen(
        ["python", "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8780"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = TestClient(app)
    res1 = process_step_sync(step1)
    res2 = process_step_sync(ROOT / "samples" / "Gearbox_Assembly.step")

    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8780/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        # 1. E2E in browser: Record -> Save -> Playback -> Export PDF with "My clicked sequence"
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True, args=["--enable-webgl", "--use-gl=angle"])
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto("http://127.0.0.1:8780/?autoload=1&record=1")
            page.wait_for_selector("canvas", timeout=20000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=30000)

            page.locator("button:has-text('Confirm FR1359')").click()
            page.locator("button:has-text('Start new step')").click()
            box = page.locator("canvas").bounding_box()
            page.mouse.click(box["x"] + box["width"] * 0.55, box["y"] + box["height"] * 0.50)
            page.locator("button:has-text('Auto-fill the rest')").click()
            page.wait_for_selector("text=94 of 94 parts sequenced", timeout=10000)
            page.locator("button:has-text('Save Edits')").click()
            page.wait_for_selector("text=Saved", timeout=10000)

            # Play Build Playback from empty to completed
            page.locator("button:has-text('Build Playback')").click()
            page.locator("button[title='Skip to completed model']").click()
            assert page.locator("text=Part 94/94").is_visible()

            # Open Export dialog, choose 1. Assembly instruction PDF + My clicked sequence
            page.locator("button:has-text('Export PDF')").click()
            page.locator("button:has-text('1. Assembly instruction PDF')").click()
            page.locator("button:has-text('My clicked sequence')").click()
            page.fill("input[value*='_Assembly_Steps.pdf']", "MD3400_Clicked_Test.pdf")
            page.locator("button:has-text('Generate Instruction PDF')").click()
            page.wait_for_selector("text=Export complete", timeout=150000)
            browser.close()

        out_pdf = OUTPUT_DIR / "MD3400_Clicked_Test.pdf"
        assert out_pdf.exists()
        doc = fitz.open(str(out_pdf))
        # 1 overview + 5 sub-assemblies + 3 recorded steps + 1 rear view = 10 sheets
        assert len(doc) == 10
        assert "My clicked sequence" in (doc.metadata.get("subject", "") + doc.metadata.get("keywords", ""))
        assert "FR1359" in doc[6].get_text()
        assert "7 OF 10" in doc[6].get_text()
        doc.close()

        # 2. Second STEP file (Gearbox_Assembly.step) with recorded sequence -> PDF
        g_p1 = res2.steps[0].parts[0]
        g_rest = [p for st in res2.steps for p in st.parts if p.unit_id != g_p1.unit_id]
        res2_rec = res2.model_copy(
            update={
                "recorded_sequence": RecordedSequence(
                    steps=[
                        AssemblyStep(step_number=1, title="Step 1 - Gearbox Base", notes="Base.", bom=[], parts=[g_p1]),
                        AssemblyStep(step_number=2, title="Step 2 - Remaining", notes="Rest.", bom=[], parts=g_rest),
                    ]
                )
            }
        )
        g_pdf, _ = export_pdf_and_pngs(
            res2_rec,
            base_url="http://127.0.0.1:8780",
            cache_dir=CACHE_DIR,
            output_dir=OUTPUT_DIR,
            filename="Gearbox_Clicked_Test.pdf",
            sequence_source="recorded",
        )
        gdoc = fitz.open(str(g_pdf))
        assert len(gdoc) == 1 + len(res2.subassemblies) + 2 + 1
        assert "My clicked sequence" in gdoc.metadata.get("subject", "")
        assert "Step 1 - Gearbox Base" in gdoc[2].get_text()
        gdoc.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        client.post(f"/api/project/{res1.file_hash}/reset")
        if proj1.exists():
            proj1.unlink()
