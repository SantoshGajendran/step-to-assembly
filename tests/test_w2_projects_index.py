"""W2 unit and integration tests for SQLAlchemy ProjectsIndex, derived states, outdated exports & rescan."""

import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models import AssemblyStep, BomLine, RecordedSequence, StepPart
from app.project_bundle import (
    AsmProjManifest,
    AsmProjProjectPayload,
    AsmProjSourceModel,
    AsmProjUiState,
    save_asmproj,
)
from app.projects_index import ProjectsIndex, derive_project_state


def _make_bundle(dest: Path, name: str, *, save_count: int = 1, suggested: bool = False, proj_id: str | None = None) -> str:
    sp = StepPart(
        unit_id="u1",
        leaf_ids=["u1"],
        part_no="PART-A",
        step_name="PART-A_node",
        instance_path="asm/PART-A#0",
        node_type="part",
        center=[0, 0, 0],
        remove_dir=[0, 1, 0],
        explode_dist=100,
        suggested=suggested,
    )
    st = AssemblyStep(
        step_number=1,
        title="Step 1",
        notes="",
        bom=[BomLine(part_no="PART-A", qty=1, step_name="PART-A_node", node_type="part")],
        parts=[sp],
    )
    manifest = AsmProjManifest(
        name=name,
        save_count=save_count,
        source_model=AsmProjSourceModel(
            filename="sample.STEP",
            sha256="deadbeef",
            file_hash="deadbeef",
            embed_mode="linked",
        ),
    )
    if proj_id:
        manifest = manifest.model_copy(update={"project_id": proj_id})
    payload = AsmProjProjectPayload(
        steps=[st],
        recorded_sequence=RecordedSequence(steps=[st]) if save_count > 1 else None,
    )
    save_asmproj(dest, manifest, payload, AsmProjUiState(), create_backup=False)
    return manifest.project_id


def test_state_derivation_matrix() -> None:
    assert derive_project_state(
        file_exists=False, is_archived=False, unresolved_count=0, missing_source=False,
        last_exported_at=None, modified_at="2026-01-01", save_count=1, has_sequence_edits=False
    ) == "Missing"
    assert derive_project_state(
        file_exists=True, is_archived=True, unresolved_count=2, missing_source=False,
        last_exported_at=None, modified_at="2026-01-01", save_count=1, has_sequence_edits=False
    ) == "Archived"
    assert derive_project_state(
        file_exists=True, is_archived=False, unresolved_count=1, missing_source=False,
        last_exported_at=None, modified_at="2026-01-01", save_count=2, has_sequence_edits=True
    ) == "Needs review"
    assert derive_project_state(
        file_exists=True, is_archived=False, unresolved_count=0, missing_source=False,
        last_exported_at="2026-01-02", modified_at="2026-01-01", save_count=2, has_sequence_edits=True
    ) == "Exported"
    assert derive_project_state(
        file_exists=True, is_archived=False, unresolved_count=0, missing_source=False,
        last_exported_at="2026-01-01", modified_at="2026-01-03", save_count=3, has_sequence_edits=True
    ) == "Edited"
    assert derive_project_state(
        file_exists=True, is_archived=False, unresolved_count=0, missing_source=False,
        last_exported_at=None, modified_at="2026-01-01", save_count=1, has_sequence_edits=False
    ) == "New"


def test_index_outdated_export_moved_missing_and_rebuild() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        proj_dir = td / "projects"
        proj_dir.mkdir()
        db_path = td / "projects_index.db"
        idx = ProjectsIndex(db_path, td / "thumbs", default_watch_dir=proj_dir)

        p1 = proj_dir / "alpha.asmproj"
        pid1 = _make_bundle(p1, "Alpha", save_count=1)
        row1 = idx.upsert_from_asmproj(p1, action="created")
        assert row1["state"] == "New"

        # Record export -> state becomes Exported, outdated_export False
        pdf_out = td / "alpha.pdf"
        pdf_out.write_bytes(b"%PDF-1.4")
        idx.record_export(pid1, "deadbeef", "pdf", pdf_out, {"page_size": "A3"})
        det = idx.get_project(pid1)
        assert det is not None
        assert det["state"] == "Exported"
        assert det["outdated_export"] is False

        # Edit project after export -> state Edited, outdated_export True
        _make_bundle(p1, "Alpha", save_count=2, proj_id=pid1)
        row_edited = idx.upsert_from_asmproj(p1, action="saved")
        assert row_edited["state"] == "Edited"
        assert row_edited["outdated_export"] is True

        # Move/rename file -> rescan detects moved project by UUID
        p1_moved = proj_dir / "sub" / "alpha-renamed.asmproj"
        p1_moved.parent.mkdir(parents=True)
        shutil.move(str(p1), str(p1_moved))
        scan_res = idx.rescan_folders()
        assert scan_res["moved"] == 1
        det_moved = idx.get_project(pid1)
        assert det_moved is not None and Path(det_moved["file_path"]) == p1_moved.resolve()

        # Delete DB and rebuild from disk
        idx.rebuild_from_disk()
        items = idx.list_projects()
        assert len(items) == 1 and items[0]["id"] == pid1

        # Remove file -> rescan flags Missing
        p1_moved.unlink()
        scan_missing = idx.rescan_folders()
        assert scan_missing["missing"] == 1
        assert idx.get_project(pid1)["state"] == "Missing"
        idx.close()
