"""Milestone X1 tests: single source of truth by step_id, StepConfig persistence, and UI verification."""

import sys
import tempfile
from pathlib import Path
import requests
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models import AssemblyNode, AssemblyStep, BomLine, RecordedSequence, StepConfig, StepPart
from app.project_bundle import (
    AsmProjManifest,
    AsmProjProjectPayload,
    AsmProjSourceModel,
    AsmProjUiState,
    migrate_project_payload,
    read_asmproj_raw,
    save_asmproj,
)
from app.main import match_recorded_sequence

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\x1_step_settings.png"
)


def test_unit_step_id_and_roundtrip() -> None:
    # 1. Migration assigns step_id to legacy steps
    manifest_raw = {"format_version": 0, "name": "legacy"}
    project_raw = {"steps": [{"step_number": 1, "title": "S1", "notes": "", "bom": [], "parts": []}]}
    _, migrated, ver = migrate_project_payload(manifest_raw, project_raw)
    assert ver == 0
    assert migrated["steps"][0].get("step_id")

    # 2. Save/load round-trip preserves StepConfig and StepPart overrides
    part = StepPart(
        unit_id="u1",
        leaf_ids=["l1"],
        part_no="P-100",
        step_name="Bracket",
        instance_path="root/u1",
        node_type="part",
        center=[10.0, 20.0, 30.0],
        remove_dir=[0.0, 1.0, 0.0],
        explode_dist=150.0,
        custom_dir=[1.0, 0.0, 0.0],
        explode_dist_ratio=0.35,
        move_with_parent_id="u0",
    )
    cfg = StepConfig(
        previous_parts_mode="transparent",
        paper_size="A4",
        orientation="portrait",
        sheet_numbering="standalone",
        stamp="DRAFT",
        table_columns=["part_no", "qty"],
    )
    step = AssemblyStep(
        step_id="stable-step-uuid-1",
        step_number=1,
        title="Custom Step",
        notes="Custom note",
        bom=[BomLine(part_no="P-100", qty=1, step_name="Bracket", node_type="part")],
        parts=[part],
        custom_title=True,
        config=cfg,
    )
    manifest = AsmProjManifest(
        name="x1-unit",
        source_model=AsmProjSourceModel(
            filename="test.step",
            sha256="0" * 64,
            file_hash="abc123",
            embed_mode="linked",
        ),
    )
    payload = AsmProjProjectPayload(
        steps=[step],
        recorded_sequence=RecordedSequence(steps=[step]),
    )
    ui_state = AsmProjUiState(selected_step=0, selected_step_id="stable-step-uuid-1")

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "x1.asmproj"
        save_asmproj(out, manifest, payload, ui_state, create_backup=False)
        _, loaded_payload, loaded_ui, _, _, _, _ = read_asmproj_raw(out)
        assert loaded_ui.selected_step_id == "stable-step-uuid-1"
        ls = loaded_payload.steps[0]
        assert ls.step_id == "stable-step-uuid-1"
        assert ls.config.previous_parts_mode == "transparent"
        assert ls.config.paper_size == "A4"
        assert ls.config.sheet_numbering == "standalone"
        assert ls.parts[0].custom_dir == [1.0, 0.0, 0.0]
        assert ls.parts[0].explode_dist_ratio == 0.35
        assert ls.parts[0].move_with_parent_id == "u0"

    # 3. Re-import matching preserves step_id and StepConfig
    tree = AssemblyNode(
        id="root",
        part_no="ROOT",
        step_name="ROOT",
        instance_name="ROOT",
        instance_path="",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        children=[
            AssemblyNode(
                id="u1-new",
                part_no="P-100",
                step_name="Bracket",
                instance_name="P-100_1",
                instance_path="root/u1",
                node_type="part",
                transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
            )
        ],
    )
    matched, report = match_recorded_sequence(tree, RecordedSequence(steps=[step]))
    assert report.matched_count == 1
    assert matched.steps[0].step_id == "stable-step-uuid-1"
    assert matched.steps[0].config.paper_size == "A4"
    print("UNIT TEST PASSED: step_id, StepConfig roundtrip, and re-import preservation.")


def test_e2e_ui() -> None:
    base = "http://127.0.0.1:8000"
    before_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    before_ids = {r["project_id"] for r in before_recent}

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(f"{base}/?autoload=1", wait_until="networkidle")

        page.wait_for_selector("button:has-text('S1')", timeout=60000)
        page.get_by_role("button", name="S1", exact=True).click()

        panel = page.locator("[data-testid='step-settings-panel']")
        panel.wait_for(state="visible", timeout=10000)
        step_id = panel.get_attribute("data-step-id")
        assert step_id, "Missing data-step-id on StepSettingsPanel"
        assert "step 1 of " in panel.inner_text().lower()

        # Verify matching active step card in StepListEditor has same step_id
        card = page.locator(f"[data-step-id='{step_id}']").first
        assert card.count() == 1

        # Reorder step 1 down -> step_id stays selected and header updates to Step 2 of N
        card.locator("button[title='Move step down']").click()
        page.wait_for_timeout(200)
        assert panel.get_attribute("data-step-id") == step_id
        assert "step 2 of " in panel.inner_text().lower()

        # Edit title & verify Edited badge
        title_input = panel.get_by_label("Step title")
        title_input.fill("Base Frame Configured")
        assert "Edited" in panel.inner_text()

        # Switch through tabs to verify all sections render cleanly
        for tab_name in ["Parts & Explode", "Display", "Camera", "Sheet", "Content"]:
            panel.get_by_role("button", name=tab_name, exact=True).click()
            page.wait_for_timeout(100)

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("X1 SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()

    after_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    after_ids = {r["project_id"] for r in after_recent}
    assert after_ids == before_ids, f"Recent list changed: {after_ids ^ before_ids}"
    print("X1 E2E & ISOLATION PASSED")


if __name__ == "__main__":
    test_unit_step_id_and_roundtrip()
    test_e2e_ui()
