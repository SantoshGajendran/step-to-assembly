"""W1 unit, API, and E2E tests for .asmproj project files, Save/Save As/Open, backup, lock, migration & recovery."""

import json
import sys
import tempfile
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models import AssemblyNode, AssemblyStep, BomLine, ProjectSettings, RecordedSequence, StepPart
from app.project_bundle import (
    CURRENT_FORMAT_VERSION,
    AsmProjManifest,
    AsmProjProjectPayload,
    AsmProjSourceModel,
    AsmProjUiState,
    acquire_lock,
    check_lock,
    diff_assembly_against_project,
    migrate_legacy_project_json,
    read_asmproj_raw,
    release_lock,
    save_asmproj,
)

OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\w1_project_files.png"
)


def _sample_part(uid: str, pn: str, ipath: str) -> StepPart:
    return StepPart(
        unit_id=uid,
        leaf_ids=[uid],
        part_no=pn,
        step_name=f"{pn}_node",
        instance_path=ipath,
        node_type="part",
        center=[10.0, 20.0, 30.0],
        remove_dir=[0.0, 1.0, 0.0],
        explode_dist=150.0,
    )


def test_asmproj_roundtrip_backup_corruption_and_migrations() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        p_file = td / "test-a.asmproj"
        fake_step = td / "model.STEP"
        fake_step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")

        m = AsmProjManifest(
            name="Test A",
            source_model=AsmProjSourceModel(
                filename="model.STEP",
                sha256="abc123",
                file_hash="abc123",
                size_bytes=fake_step.stat().st_size,
                embed_mode="embedded",
            ),
        )
        rec = RecordedSequence(
            steps=[
                AssemblyStep(
                    step_number=1,
                    title="Step 1",
                    notes="Base",
                    bom=[BomLine(part_no="P-100", qty=1, step_name="P-100_node", node_type="part")],
                    parts=[_sample_part("u1", "P-100", "asm/P-100#0")],
                )
            ],
            base_unit_id="u1",
            base_instance_path="asm/P-100#0",
        )
        payload = AsmProjProjectPayload(
            steps=rec.steps,
            recorded_sequence=rec,
            settings=ProjectSettings(up_axis="+Z", language="de", autosave_interval_sec=45),
        )
        ui = AsmProjUiState(selected_step=1, search_text="P-100", camera={"pos": [1, 2, 3]})

        # 1. Save + round-trip
        save_asmproj(p_file, m, payload, ui, step_source_path=fake_step)
        m2, pl2, ui2, _, ext_step, mig, newer_ro = read_asmproj_raw(
            p_file, extract_source_dir=td / "ext"
        )
        assert m2.project_id == m.project_id
        assert pl2.recorded_sequence is not None
        assert pl2.recorded_sequence.steps[0].parts[0].part_no == "P-100"
        assert pl2.settings.up_axis == "+Z"
        assert ui2.search_text == "P-100"
        assert ext_step is not None and ext_step.exists()
        assert mig is None and not newer_ro

        # 2. Second save creates .bak; corrupt primary and verify refusal + .bak fallback
        m_v2 = m.model_copy(update={"save_count": 2, "name": "Test A v2"})
        save_asmproj(p_file, m_v2, payload, ui, step_source_path=fake_step)
        bak_file = td / "test-a.asmproj.bak"
        assert bak_file.exists()

        p_file.write_bytes(b"CORRUPTED_BYTES")
        corrupted_refused = False
        try:
            read_asmproj_raw(p_file)
        except Exception:
            corrupted_refused = True
        assert corrupted_refused
        m_bak, _, _, _, _, _, _ = read_asmproj_raw(bak_file)
        assert m_bak.save_count == 1

        # 3. Format versioning: older v0 migrates; newer v99 opens read-only
        v0_file = td / "older.asmproj"
        save_asmproj(v0_file, m.model_copy(update={"format_version": 0}), payload, ui, create_backup=False)
        m_mig, _, _, _, _, mig_ver, ro_mig = read_asmproj_raw(v0_file)
        assert mig_ver == 0 and m_mig.format_version == CURRENT_FORMAT_VERSION and not ro_mig

        v99_file = td / "newer.asmproj"
        save_asmproj(v99_file, m.model_copy(update={"format_version": 99}), payload, ui, create_backup=False)
        _, _, _, _, _, _, ro_newer = read_asmproj_raw(v99_file)
        assert ro_newer is True

        # 4. Lock check
        acquire_lock(v0_file)
        assert check_lock(v0_file) is None  # same PID
        release_lock(v0_file)

        # 5. Diff against updated STEP tree by part_no + instance_path
        updated_tree = AssemblyNode(
            id="root",
            instance_name="root",
            step_name="root",
            part_no="root",
            node_type="assembly",
            transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
            children=[
                AssemblyNode(
                    id="u1_new",
                    instance_name="P-100",
                    step_name="P-100_node",
                    part_no="P-100",
                    instance_path="asm/P-100#0",
                    node_type="part",
                    transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                ),
                AssemblyNode(
                    id="u2_new",
                    instance_name="P-200",
                    step_name="P-200_node",
                    part_no="P-200",
                    instance_path="asm/P-200#0",
                    node_type="part",
                    transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                ),
            ],
        )
        diff = diff_assembly_against_project(updated_tree, rec, rec.steps)
        assert diff.matched_count == 1
        assert len(diff.new_parts) == 1
        assert len(diff.removed_parts) == 0


def test_legacy_project_json_migration() -> None:
    legacy = Path("samples/MD3400-1-V2.project.json")
    if not legacy.exists():
        return
    with tempfile.TemporaryDirectory() as tmp:
        out_p = Path(tmp) / "migrated.asmproj"
        migrate_legacy_project_json(legacy, out_p, embed_step=False)
        assert out_p.exists()
        m, pl, _, _, _, _, _ = read_asmproj_raw(out_p)
        assert len(pl.steps) > 0
        assert m.name == "migrated"


def test_w1_e2e_ui_save_as_and_open() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto("http://127.0.0.1:8000", wait_until="networkidle")

        page.get_by_role("button", name="Load Sample").click()
        page.wait_for_selector("text=Record Sequence", timeout=60000)

        # Open Project menu -> Save As...
        page.get_by_role("button", name="Project ▾").click()
        page.get_by_role("button", name="Save As...").click()
        page.wait_for_selector("text=Save Project As", timeout=5000)
        page.locator("input[type='text']:visible").first.fill("w1-e2e-project")
        page.screenshot(path=str(OUT_SHOT))
        page.get_by_role("button", name="Save Project").click()
        page.wait_for_selector("text=Save Project As", state="detached", timeout=20000)
        page.wait_for_selector("text=w1-e2e-project", timeout=5000)

        # Close and reopen via Open Project modal
        page.get_by_role("button", name="Project ▾").click()
        page.get_by_role("button", name="Close Project").click()
        page.wait_for_timeout(200)

        page.get_by_role("button", name="Project ▾").click()
        page.get_by_role("button", name="Open Project...").click()
        page.wait_for_selector("text=w1-e2e-project", timeout=5000)
        page.locator("div.fixed button:has-text('Open'):not([disabled])").first.click()
        page.wait_for_selector("text=w1-e2e-project", timeout=30000)
        print("W1 E2E PASSED & SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()


if __name__ == "__main__":
    test_asmproj_roundtrip_backup_corruption_and_migrations()
    test_legacy_project_json_migration()
    test_w1_e2e_ui_save_as_and_open()
