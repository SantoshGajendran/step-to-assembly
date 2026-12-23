"""Audit 2 read-only contract tests (does not modify source code)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from backend.app.api.bom import preview_bom_import
from backend.app.api.export import open_path
from backend.app.export.bom_exporter import BOM_HEADERS, export_bom_csv_bytes
from backend.app.export.readiness import require_export_state_hash
from backend.app.job_manager import JobManager
from backend.app.models import (
    AssemblyNode,
    BomLine,
    BoundingBox,
    ImportResult,
    JobStatus,
    ModelChecks,
    ProjectSettings,
)
from backend.app.schemas.requests import BomImportPreviewRequest, OpenPathRequest


def _make_sample_res() -> ImportResult:
    n1 = AssemblyNode(
        id="u1",
        instance_name="P1",
        part_no="042-P-854",
        step_name="042-P-854",
        instance_path="P1",
        node_type="part",
        mesh_id="m1",
        volume_mm3=200000.0,
        bbox=BoundingBox(min=[0, 0, 0], max=[2, 200, 500]),
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        children=[],
    )
    tree = AssemblyNode(
        id="root",
        instance_name="R",
        part_no="R",
        step_name="R",
        instance_path="R",
        node_type="assembly",
        mesh_id=None,
        volume_mm3=200000.0,
        bbox=BoundingBox(min=[0, 0, 0], max=[2, 200, 500]),
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        children=[n1],
    )
    return ImportResult(
        file_hash="a" * 16,
        filename="t.step",
        assembly_name="T",
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[BomLine(part_no="042-P-854", qty=1, step_name="042-P-854", node_type="part")],
        flat_bom=[],
        checks=ModelChecks(),
        steps=[],
        settings=ProjectSettings(),
    )


def test_audit2_missing_state_hash_bypasses_staleness_check():
    """When state_hash is None (omitted from query string), require_export_state_hash skips comparison."""
    res = _make_sample_res()
    res.state_hash = "expected_hash_123"
    with patch(
        "backend.app.export.readiness.main_attr",
        side_effect=lambda name, default: (lambda fh: res) if name == "_load_cached_result" else default,
    ):
        out = require_export_state_hash("a" * 16, None)
        print(f"state_hash=None returned file_hash={out.file_hash} WITHOUT raising 409!")
        assert out.file_hash == "a" * 16


def test_audit2_cancel_before_register_job_is_dropped():
    """With B4.14, calling cancel_job before register_job drops the cancel request."""
    jm = JobManager()
    jm.cancel_job("race_001")
    jm.register_job(JobStatus(job_id="race_001", status="queued", progress=0.0, stage="Queued"))
    is_cancelled = jm.is_job_cancelled("race_001")
    print(f"is_job_cancelled('race_001') after cancel-before-register = {is_cancelled}")
    assert is_cancelled is True, (
        "CONFIRMED REGRESSION (B4.14): cancel_job('race_001') called before register_job was silently dropped!"
    )


def test_audit2_open_path_allows_legitimate_output_folder(tmp_path: Path):
    """Verify /api/open-path still allows opening the legitimate output/ folder for a tracked PDF."""
    out_dir = tmp_path / "output"
    out_dir.mkdir()
    pdf = out_dir / "guide.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    jm = JobManager()
    created = {pdf.resolve(), pdf.parent.resolve()}
    with (
        patch(
            "backend.app.api.export.main_attr",
            side_effect=lambda name, default: jm if name == "_job_manager" else (created if name == "_app_created_paths" else default),
        ),
        patch("backend.app.api.export.subprocess.Popen") as mock_popen,
        patch("backend.app.api.export.os.startfile", create=True) as mock_start,
    ):
        res = open_path(OpenPathRequest(path=str(out_dir.resolve()), reveal_folder=False))
        print(f"open_path legitimate output folder returned: {res}")
        assert res["opened"] == str(out_dir.resolve())


def test_audit2_bom_export_then_import_preview_round_trip():
    """Verify BOM CSV hides estimated columns by default, labels them when opted in, and round-trips into preview_bom_import."""
    res = _make_sample_res()
    csv_default = export_bom_csv_bytes(res).decode("utf-8")
    assert "Identified Form" not in csv_default and "Assembly Role" not in csv_default
    csv_est = export_bom_csv_bytes(res, include_estimated_identification=True).decode("utf-8")
    assert "Identified Form (estimated)" in csv_est and "Assembly Role (estimated)" in csv_est
    with patch(
        "backend.app.api.bom.main_attr",
        side_effect=lambda name, default: (lambda fh: res) if name == "_load_cached_result" else default,
    ):
        preview_def = preview_bom_import("a" * 16, BomImportPreviewRequest(csv_text=csv_default))
        assert len(preview_def["matched"]) == 1, f"Default BOM failed round trip: {preview_def}"
        assert len(preview_def["invalid"]) == 0
        preview_est = preview_bom_import("a" * 16, BomImportPreviewRequest(csv_text=csv_est))
        assert len(preview_est["matched"]) == 1, f"Estimated BOM failed round trip: {preview_est}"
        assert len(preview_est["invalid"]) == 0
