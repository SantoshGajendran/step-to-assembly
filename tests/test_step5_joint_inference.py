"""Step 5 tests: evidence-based mate and joint inference."""

from __future__ import annotations

import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from backend.app.cad.brep_features import clear_brep_feature_cache, extract_brep_features, infer_pair_mate_evidence
from backend.app.models import JointSpec


def _identity() -> list[float]:
    return [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _translate(dx: float, dy: float, dz: float) -> list[float]:
    return [1.0, 0.0, 0.0, dx, 0.0, 1.0, 0.0, dy, 0.0, 0.0, 1.0, dz, 0.0, 0.0, 0.0, 1.0]


def test_coaxial_internal_external_and_opposing_planar_mate():
    clear_brep_feature_cache()
    box = BRepPrimAPI_MakeBox(40.0, 40.0, 20.0).Shape()
    hole_cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20.0, 20.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 5.0, 20.0).Shape()
    plate = BRepAlgoAPI_Cut(box, hole_cyl).Shape()

    shaft = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 4.95, 30.0).Shape()

    f_plate = extract_brep_features(plate, "plate_m")
    f_shaft = extract_brep_features(shaft, "shaft_m")

    # Aligned at (20, 20, 20): shaft base sits on plate top (z=20) and axis aligns with hole at (20, 20)
    res_aligned = infer_pair_mate_evidence(f_plate, _identity(), f_shaft, _translate(20.0, 20.0, 20.0), fit_tol_mm=0.5)
    assert res_aligned["coaxial"] is True
    assert res_aligned["coaxial_internal_external"] is True
    assert res_aligned["planar_mate"] is True
    assert "coaxial_internal_external" in res_aligned["evidence"]
    assert "opposing_planar_face" in res_aligned["evidence"]
    assert res_aligned["score"] > 0.5

    # Offset by 10 mm in X -> not coaxial
    res_offset = infer_pair_mate_evidence(f_plate, _identity(), f_shaft, _translate(30.0, 20.0, 20.0), fit_tol_mm=0.5)
    assert res_offset["coaxial"] is False
    assert res_offset["coaxial_internal_external"] is False


def test_joint_spec_backward_compatibility():
    j = JointSpec(
        joint_id="jnt:a:b",
        fastener_unit_id="a",
        part_no="BOLT",
        host_unit_id="b",
    )
    assert j.confirmed is False
    assert j.confidence == 0.0
    assert j.evidence == []
