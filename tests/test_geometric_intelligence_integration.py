"""End-to-end integration tests for Geometric Intelligence wiring (Steps 1-6)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from backend.app.cad.brep_features import (
    clear_brep_feature_cache,
    extract_brep_features,
    get_cached_brep_features,
)
from backend.app.export.bom_exporter import export_bom_csv_bytes
from backend.app.export.interactive_html import export_interactive_html
from backend.app.main import app
from backend.app.models import (
    AssemblyNode,
    BomLine,
    BoundingBox,
    ExtractedMetadata,
    ImportResult,
    ModelChecks,
    PartMeta,
    ProjectSettings,
)
from backend.app.part_classifier import classify_part_with_evidence
from backend.app.sequence_engine import _get_cached_solver_context
from backend.app.sequencing.classifiers import _detect_joints_from_geometry, _identify_fastener_hosts

_IDENT = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _make_plate_with_hole(r: float = 5.0):
    box = BRepPrimAPI_MakeBox(60.0, 60.0, 10.0).Shape()
    cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(30.0, 30.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), r, 10.0).Shape()
    return BRepAlgoAPI_Cut(box, cyl).Shape()


def _make_pin(r: float = 4.9, length: float = 20.0):
    return BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(30.0, 30.0, -5.0), gp_Dir(0.0, 0.0, 1.0)), r, length).Shape()


def test_step2_xcaf_metadata_fallback_in_bom_and_html_without_overwriting(tmp_path: Path):
    leaf = AssemblyNode(
        id="n1",
        instance_name="BRACKET_01",
        step_name="BRACKET_01",
        part_no="BRACKET_01",
        node_type="part",
        transform=_IDENT,
        volume_mm3=1000.0,
        bbox=BoundingBox(min=[0.0, 0.0, 0.0], max=[10.0, 10.0, 10.0]),
        mesh_id="m_bracket",
        extracted_metadata=ExtractedMetadata(
            product_name="BRACKET_01",
            material="Steel_304",
            revision="Rev-C",
            source="step_xcaf",
        ),
    )
    root = AssemblyNode(
        id="root",
        instance_name="ASM",
        step_name="ASM",
        part_no="ASM",
        node_type="assembly",
        transform=_IDENT,
        extracted_metadata=ExtractedMetadata(product_name="ASM", revision="Rev-C", source="step_xcaf"),
        children=[leaf],
    )
    result = ImportResult(
        file_hash="h_xcaf",
        filename="asm.step",
        assembly_name="ASM",
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=root,
        top_level_bom=[BomLine(part_no="BRACKET_01", qty=1, step_name="BRACKET_01", node_type="part", volume_mm3=1000.0)],
        flat_bom=[BomLine(part_no="BRACKET_01", qty=1, step_name="BRACKET_01", node_type="part", volume_mm3=1000.0)],
        checks=ModelChecks(),
        glb_files={},
        settings=ProjectSettings(),
    )

    csv_text = export_bom_csv_bytes(result).decode("utf-8")
    assert "Steel_304" in csv_text

    html_path = export_interactive_html(result, tmp_path, tmp_path)
    html_text = html_path.read_text(encoding="utf-8")
    assert "Steel_304" in html_text
    assert "Rev-C" in html_text

    # Engineer-confirmed PartMeta & revision must never be overwritten
    result.settings.part_metadata["BRACKET_01"] = PartMeta(material="Custom_Titanium")
    result.settings.revision = "Rev-User"
    csv_override = export_bom_csv_bytes(result).decode("utf-8")
    assert "Custom_Titanium" in csv_override
    assert "Steel_304" not in csv_override

    html_override = export_interactive_html(result, tmp_path, tmp_path).read_text(encoding="utf-8")
    assert "Custom_Titanium" in html_override
    assert "Rev-User" in html_override


def test_step4_and_step5_brep_disk_cache_works_across_processes(tmp_path: Path):
    clear_brep_feature_cache()
    plate_shape = _make_plate_with_hole(5.0)
    pin_shape = _make_pin(4.9, 20.0)

    extract_brep_features(
        plate_shape,
        "mesh_plate_disk",
        volume_mm3=35200.0,
        cache_dir=tmp_path,
    )
    extract_brep_features(
        pin_shape,
        "mesh_pin_disk",
        volume_mm3=1500.0,
        cache_dir=tmp_path,
    )

    # Simulate fresh main server process after parse_worker subprocess exits
    clear_brep_feature_cache()
    assert get_cached_brep_features("mesh_plate_disk", cache_dir=tmp_path) is not None
    clear_brep_feature_cache()

    plate = AssemblyNode(
        id="n_plate",
        instance_name="PLATE_01",
        step_name="PLATE_01",
        part_no="PLATE_01",
        node_type="part",
        transform=_IDENT,
        volume_mm3=35200.0,
        bbox=BoundingBox(min=[0.0, 0.0, 0.0], max=[60.0, 60.0, 10.0]),
        mesh_id="mesh_plate_disk",
    )
    pin = AssemblyNode(
        id="n_pin",
        instance_name="DIN912_M10x20",
        step_name="DIN912_M10x20",
        part_no="DIN912_M10x20",
        node_type="part",
        transform=_IDENT,
        volume_mm3=1500.0,
        bbox=BoundingBox(min=[25.1, 25.1, -5.0], max=[34.9, 34.9, 15.0]),
        mesh_id="mesh_pin_disk",
    )
    units = [plate, pin]
    units, ctx = _get_cached_solver_context(units, tmp_path, "deadbeef0001", {}, 2.0, "+Y")
    fasteners, _ = _identify_fastener_hosts(units, ctx[4], ctx[5])
    assert 1 in fasteners  # DIN912 recognized via standard designation integration

    with patch("backend.app.main.CACHE_DIR", tmp_path):
        joints = _detect_joints_from_geometry(units, ctx, [])
    assert len(joints) == 1
    assert joints[0].confirmed is False
    assert "coaxial_internal_external" in joints[0].evidence


def test_step3_and_step6_part_classifications_endpoint(tmp_path: Path):
    clear_brep_feature_cache()
    # XCAF fallback in classifier without overwriting explicit overrides
    res = classify_part_with_evidence(
        "PART_01",
        "PART_01",
        extracted_metadata=ExtractedMetadata(product_name="DIN912_M6x20", description="Socket screw"),
    )
    assert res["assembly_role"] == "fastener"
    assert "xcaf_metadata_fallback" in res["evidence"]

    # Confirmed pin vs unnamed identical pin -> shape_similarity suggestion
    pin_shape = _make_pin(4.9, 20.0)
    extract_brep_features(pin_shape, "m_ref_pin", volume_mm3=1500.0, cache_dir=tmp_path)
    extract_brep_features(pin_shape, "m_unk_pin", volume_mm3=1500.0, cache_dir=tmp_path)
    clear_brep_feature_cache()

    ref_node = AssemblyNode(
        id="n_ref",
        instance_name="CONFIRMED_PIN",
        step_name="CONFIRMED_PIN",
        part_no="CONFIRMED_PIN",
        node_type="part",
        transform=_IDENT,
        volume_mm3=1500.0,
        bbox=BoundingBox(min=[0.0, 0.0, 0.0], max=[9.8, 9.8, 20.0]),
        mesh_id="m_ref_pin",
    )
    unk_node = AssemblyNode(
        id="n_unk",
        instance_name="PART_999",
        step_name="PART_999",
        part_no="PART_999",
        node_type="part",
        transform=_IDENT,
        volume_mm3=1500.0,
        bbox=BoundingBox(min=[0.0, 0.0, 0.0], max=[9.8, 9.8, 20.0]),
        mesh_id="m_unk_pin",
    )
    root = AssemblyNode(
        id="root",
        instance_name="ASM",
        step_name="ASM",
        part_no="ASM",
        node_type="assembly",
        transform=_IDENT,
        children=[ref_node, unk_node],
    )
    fake_result = ImportResult(
        file_hash="deadbeef1234",
        filename="asm.step",
        assembly_name="ASM",
        total_instances=2,
        unique_parts=2,
        subassembly_count=0,
        tree=root,
        top_level_bom=[
            BomLine(part_no="CONFIRMED_PIN", qty=1, step_name="CONFIRMED_PIN", node_type="part", volume_mm3=1500.0),
            BomLine(part_no="PART_999", qty=1, step_name="PART_999", node_type="part", volume_mm3=1500.0),
        ],
        flat_bom=[],
        checks=ModelChecks(),
        glb_files={},
        settings=ProjectSettings(role_overrides={"CONFIRMED_PIN": "fastener"}),
    )

    client = TestClient(app)
    with patch("backend.app.main.CACHE_DIR", tmp_path), patch(
        "backend.app.main._load_cached_result", return_value=fake_result
    ):
        resp = client.get("/api/project/deadbeef1234/part-classifications")
    assert resp.status_code == 200
    parts = {p["part_no"]: p for p in resp.json()["parts"]}
    assert parts["CONFIRMED_PIN"]["confirmed"] is True
    assert parts["CONFIRMED_PIN"]["assembly_role"] == "fastener"
    assert parts["PART_999"]["confirmed"] is False
    sim = parts["PART_999"]["similarity_suggestion"]
    assert sim is not None
    assert sim["source"] == "shape_similarity"
    assert sim["confirmed"] is False
    assert sim["assembly_role"] == "fastener"
