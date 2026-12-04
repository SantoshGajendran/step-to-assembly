"""Milestone C3 tests: Sequence source in PDF export, metadata stamp, E2E record -> playback -> PDF."""

from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.browser_utils import launch_chromium_browser  # noqa: E402
from app.main import CACHE_DIR, OUTPUT_DIR, SAMPLES_DIR, app, process_step_sync  # noqa: E402
from app.models import AssemblyStep, RecordedSequence  # noqa: E402
from app.pdf_exporter import _resolve_steps_for_export, build_sheet_specs, export_pdf_and_pngs, plan_sheets  # noqa: E402


def test_c3_resolve_steps_and_blank_title_autoname():
    res = process_step_sync(SAMPLES_DIR / "MD3400-1-V2.STEP")
    all_parts = [p for st in res.steps for p in st.parts]
    p1 = all_parts[0]
    p2 = all_parts[1]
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
    n_bom_cont = sum(1 for sp in specs if sp["kind"] == "bom_cont")
    assert n_bom_cont == 1
    assert len(specs) == 1 + n_bom_cont + len(res.subassemblies) + 2 + 1
    assert specs[1 + n_bom_cont + len(res.subassemblies)]["total_sheets"] == len(specs)


@pytest.mark.slow
def test_c3_e2e_record_playback_export_and_second_step():
    step1 = SAMPLES_DIR / "MD3400-1-V2.STEP"
    proj1 = step1.with_suffix(".project.json")
    if proj1.exists():
        proj1.unlink()

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8780"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = TestClient(app)
    res1 = process_step_sync(step1)
    res2 = process_step_sync(SAMPLES_DIR / "Gearbox_Assembly.step")

    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8780/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        # 1. E2E in browser: Record -> Save -> Playback -> Export PDF with "My clicked sequence"
        with sync_playwright() as p:
            browser = launch_chromium_browser(p)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto("http://127.0.0.1:8780/?autoload=1&record=1")
            page.wait_for_selector("canvas", timeout=20000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=30000)

            page.locator("button:has-text('Confirm FR1359')").click()
            page.locator("button:has-text('Start new step')").click()
            box = page.locator("canvas").bounding_box()
            page.mouse.click(box["x"] + box["width"] * 0.55, box["y"] + box["height"] * 0.50)
            page.locator("button:has-text('Auto-Record Rest')").click()
            page.wait_for_selector("text=/All .* parts sequenced!/", timeout=90000)
            page.locator("button:has-text('Save Edits')").click()
            page.wait_for_selector("text=Saved", timeout=10000)

            # Play Build Playback from empty to completed
            page.locator("button:has-text('Build Playback')").click()
            page.locator("button[title='Skip to completed model']").click()
            assert page.locator("text=/Step \\d+\\/\\d+ — Part \\d+\\/\\d+/").is_visible()

            # Open Export dialog, choose 1. Assembly instruction PDF + My recorded sequence
            page.locator("button:has-text('Export PDF')").click()
            page.locator("button:has-text('1. Assembly instruction PDF')").click()
            page.locator("button:has-text('My recorded sequence')").click()
            page.fill("input[value*='_Assembly_Steps.pdf']", "MD3400_Clicked_Test.pdf")
            ack_box = page.locator("label:has-text('Acknowledge warnings and export anyway') input[type='checkbox']")
            if ack_box.count() > 0:
                ack_box.check()
            page.locator("button:has-text('Generate Instruction PDF')").click()
            page.wait_for_selector("text=Export complete", timeout=150000)
            browser.close()

        out_pdf = OUTPUT_DIR / "MD3400_Clicked_Test.pdf"
        assert out_pdf.exists()
        reader = PdfReader(str(out_pdf))
        # 1 overview + bom_cont + 5 sub-assemblies + >=2 recorded steps + 1 rear view
        total_sheets = len(reader.pages)
        n_bom_cont = sum(1 for sp in plan_sheets(res1) if sp["kind"] == "bom_cont")
        assert total_sheets >= 1 + n_bom_cont + len(res1.subassemblies) + 2 + 1
        meta_str = str(reader.metadata.get("/Subject", "")) + str(reader.metadata.get("/Keywords", ""))
        assert "My clicked sequence" in meta_str
        step1_idx = 1 + n_bom_cont + len(res1.subassemblies)
        step1_sheet = step1_idx + 1
        step1_text = reader.pages[step1_idx].extract_text() or ""
        assert "FR1359" in step1_text
        assert f"{step1_sheet} OF {total_sheets}" in step1_text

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
        g_reader = PdfReader(str(g_pdf))
        assert len(g_reader.pages) == 1 + len(res2.subassemblies) + 2 + 1
        assert "My clicked sequence" in str(g_reader.metadata.get("/Subject", ""))
        assert "Step 1 - Gearbox Base" in (g_reader.pages[2].extract_text() or "")
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        client.post(f"/api/project/{res1.file_hash}/reset")
        if proj1.exists():
            proj1.unlink()
