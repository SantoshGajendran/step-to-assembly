"""Step 4 tests: prototype-cached B-Rep face and feature analysis."""

from __future__ import annotations

from pathlib import Path
import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from backend.app.cad.brep_features import clear_brep_feature_cache, extract_brep_features
from backend.app.step_parser import parse_step_file


def test_through_hole_vs_blind_hole_vs_shaft(tmp_path: Path):
    clear_brep_feature_cache()
    box = BRepPrimAPI_MakeBox(40.0, 40.0, 20.0).Shape()
    through_cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20.0, 20.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 5.0, 20.0).Shape()
    plate_through = BRepAlgoAPI_Cut(box, through_cyl).Shape()

    feat_through = extract_brep_features(
        plate_through,
        "mesh_through",
        volume_mm3=40 * 40 * 20 - np.pi * 25 * 20,
        local_bbox=(np.array([0.0, 0.0, 0.0]), np.array([40.0, 40.0, 20.0])),
        cache_dir=tmp_path,
    )
    assert feat_through.face_counts["cylinder"] >= 1
    assert feat_through.face_counts["plane"] >= 6
    assert 10.0 in feat_through.hole_diameters_mm
    assert any(c.surface_sense == "internal" and c.through_hole is True for c in feat_through.cylinders)
    assert len(feat_through.principal_inertia) == 3

    # Blind hole (depth 10 in 20mm plate)
    blind_cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20.0, 20.0, 10.0), gp_Dir(0.0, 0.0, 1.0)), 5.0, 10.0).Shape()
    plate_blind = BRepAlgoAPI_Cut(box, blind_cyl).Shape()
    feat_blind = extract_brep_features(
        plate_blind,
        "mesh_blind",
        local_bbox=(np.array([0.0, 0.0, 0.0]), np.array([40.0, 40.0, 20.0])),
    )
    assert any(c.surface_sense == "internal" and c.through_hole is False for c in feat_blind.cylinders)

    # External shaft
    feat_shaft = extract_brep_features(through_cyl, "mesh_shaft")
    assert feat_shaft.hole_diameters_mm == []
    assert any(c.surface_sense == "external" and abs(c.radius_mm - 5.0) < 1e-3 for c in feat_shaft.cylinders)

    # Disk cache reload check
    clear_brep_feature_cache()
    reloaded = extract_brep_features(plate_through, "mesh_through", cache_dir=tmp_path)
    assert reloaded.surface_area_mm2 == feat_through.surface_area_mm2
    assert reloaded.hole_diameters_mm == feat_through.hole_diameters_mm


def test_unit_scale_normalization_and_fixtures():
    clear_brep_feature_cache()
    cyl = BRepPrimAPI_MakeCylinder(1.0, 2.0).Shape()
    f_in = extract_brep_features(cyl, "cyl_inch", volume_mm3=np.pi * 2.0, unit_scale_to_mm=25.4)
    assert abs(f_in.cylinders[0].radius_mm - 25.4) < 1e-2
    assert abs(f_in.cylinders[0].axial_extent_mm - 50.8) < 1e-2

    for fp in sorted(Path("tests/fixtures").glob("*.step")):
        parsed = parse_step_file(fp)
        assert len(parsed.prototypes) > 0
        for proto in parsed.prototypes.values():
            assert proto.brep_features is not None
            assert proto.brep_features.surface_area_mm2 > 0.0
