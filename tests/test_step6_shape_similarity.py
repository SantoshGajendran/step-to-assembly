"""Step 6 tests: transform-invariant shape similarity retrieval with confirmed-only + margin gating."""

from __future__ import annotations

import numpy as np
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

from backend.app.cad.brep_features import clear_brep_feature_cache, compute_shape_fingerprint, extract_brep_features
from backend.app.part_classifier import suggest_role_by_shape_similarity


def test_shape_similarity_suggests_for_renamed_part_and_respects_gates():
    clear_brep_feature_cache()
    box = BRepPrimAPI_MakeBox(40.0, 40.0, 10.0).Shape()
    hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20.0, 20.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 4.0, 10.0).Shape()
    plate = BRepAlgoAPI_Cut(box, hole).Shape()
    lbox = (np.array([0.0, 0.0, 0.0]), np.array([40.0, 40.0, 10.0]))

    f_plate = extract_brep_features(plate, "ref_plate", volume_mm3=40 * 40 * 10 - np.pi * 16 * 10, local_bbox=lbox)
    fp_plate = compute_shape_fingerprint(f_plate, local_bbox=lbox)

    # Unconfirmed reference must be ignored
    unconfirmed_refs = [
        {"part_no": "UNCONFIRMED", "assembly_role": "panel", "part_type": "panel", "confirmed": False, "fingerprint": fp_plate}
    ]
    assert suggest_role_by_shape_similarity(fp_plate, unconfirmed_refs) is None

    # Confirmed reference matches renamed query as suggestion (confirmed=False)
    confirmed_refs = [
        {"part_no": "MOUNT_PLATE_A", "assembly_role": "deck", "part_type": "mounting_plate", "confirmed": True, "fingerprint": fp_plate}
    ]
    sug = suggest_role_by_shape_similarity(fp_plate, confirmed_refs)
    assert sug is not None
    assert sug["assembly_role"] == "deck"
    assert sug["part_type"] == "mounting_plate"
    assert sug["source"] == "shape_similarity"
    assert sug["confirmed"] is False

    # Ambiguous near-tie between two distinct confirmed roles must be rejected by min_margin
    ambig_refs = [
        {"part_no": "A", "assembly_role": "deck", "part_type": "plate", "confirmed": True, "fingerprint": fp_plate},
        {"part_no": "B", "assembly_role": "panel", "part_type": "cover", "confirmed": True, "fingerprint": fp_plate},
    ]
    assert suggest_role_by_shape_similarity(fp_plate, ambig_refs, min_margin=0.05) is None
