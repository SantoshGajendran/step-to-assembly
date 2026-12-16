"""Step 1 tests: B-Rep, solid, shell-closure, edge, and transform validation."""

from __future__ import annotations

from pathlib import Path
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_Sewing
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from backend.app.model_checks import run_model_checks
from backend.app.models import AssemblyNode, BoundingBox, ModelChecks
from backend.app.step_parser import ParsedStep, PrototypeShape, _validate_prototype_shape, parse_step_file


def _identity() -> list[float]:
    return [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def test_valid_closed_solid_has_no_geometry_issues():
    box = BRepPrimAPI_MakeBox(10.0, 20.0, 30.0).Shape()
    issues = _validate_prototype_shape(box)
    assert issues == []


def test_open_shell_reports_warning_not_error():
    f1 = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 0.0, 10.0, 0.0, 10.0).Shape()
    f2 = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 1.0, 0.0)), 0.0, 10.0, 0.0, 10.0).Shape()
    sew = BRepBuilderAPI_Sewing()
    sew.Add(f1)
    sew.Add(f2)
    sew.Perform()
    open_shell = sew.SewedShape()

    issues = _validate_prototype_shape(open_shell)
    shell_issues = [i for i in issues if i["check_type"] == "shell_closure"]
    assert len(shell_issues) == 1
    assert shell_issues[0]["severity"] == "warning"
    assert not any(i["check_type"] == "brep_validity" for i in issues)


def test_transform_validation_catches_bad_matrices():
    reflected = [
        -1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    non_ortho = [
        2.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    bad_bottom = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 2.0,
    ]
    nan_mat = [float("nan")] + _identity()[1:]

    bbox = BoundingBox(min=[0.0, 0.0, 0.0], max=[10.0, 10.0, 10.0])
    leaves = [
        AssemblyNode(id="n1", instance_name="p1", step_name="p1", part_no="P1", node_type="part", transform=reflected, volume_mm3=100.0, bbox=bbox, mesh_id="m1"),
        AssemblyNode(id="n2", instance_name="p2", step_name="p2", part_no="P2", node_type="part", transform=non_ortho, volume_mm3=100.0, bbox=bbox, mesh_id="m1"),
        AssemblyNode(id="n3", instance_name="p3", step_name="p3", part_no="P3", node_type="part", transform=bad_bottom, volume_mm3=100.0, bbox=bbox, mesh_id="m1"),
        AssemblyNode(id="n4", instance_name="p4", step_name="p4", part_no="P4", node_type="part", transform=nan_mat, volume_mm3=100.0, bbox=bbox, mesh_id="m1"),
    ]
    root = AssemblyNode(id="root", instance_name="asm", step_name="asm", part_no="ASM", node_type="assembly", transform=_identity(), children=leaves)
    parsed = ParsedStep(file_hash="abc", filename="test.step", assembly_name="ASM", tree=root, prototypes={}, leaf_instances=leaves)
    checks = run_model_checks(parsed)
    joined = "\n".join(checks.transform_warnings)
    assert "determinant" in joined
    assert "non-orthogonal" in joined
    assert "bottom row" in joined
    assert "non-finite" in joined


def test_model_checks_backward_compatibility_and_fixtures():
    legacy = ModelChecks()
    assert legacy.geometry_warnings == []
    assert legacy.transform_warnings == []

    for fp in sorted(Path("tests/fixtures").glob("*.step")):
        parsed = parse_step_file(fp)
        checks = run_model_checks(parsed)
        assert checks.transform_warnings == []
        assert not any(w.severity == "error" for w in checks.geometry_warnings)
