"""Regression tests for part_classifier.py (all 8 bugs fixed; formerly strict xfails)."""

from __future__ import annotations

from types import SimpleNamespace

from backend.app.part_classifier import classify_part_with_evidence


def _feat(area: float, vol: float, fc: dict[str, int], cyls=(), holes=()):
    return SimpleNamespace(
        surface_area_mm2=area,
        volume_mm3=vol,
        face_counts=fc,
        cylinders=list(cyls),
        hole_diameters_mm=list(holes),
    )


def test_flat_plate_repeated_6x_must_not_be_fastener_candidate():
    cyl_ext = SimpleNamespace(surface_sense="external")
    res = classify_part_with_evidence(
        "RL2545_2",
        "RL2545_2",
        brep_features=_feat(7800.0, 10600.0, {"plane": 6, "cylinder": 8}, cyls=[cyl_ext], holes=[6.0, 6.0, 6.0, 6.0]),
        bbox_dims=(3.0, 50.8, 69.9),
        volume_mm3=10600.0,
        instance_count=6,
    )
    assert res["part_type"] != "fastener_candidate", f"Got {res}"


def test_washer_20x20x3_must_be_ring_or_washer():
    cyl_int = SimpleNamespace(surface_sense="internal")
    cyl_ext = SimpleNamespace(surface_sense="external")
    res = classify_part_with_evidence(
        "W_01",
        "W_01",
        brep_features=_feat(900.0, 750.0, {"plane": 2, "cylinder": 2}, cyls=[cyl_int, cyl_ext], holes=[8.0]),
        bbox_dims=(20.0, 20.0, 3.0),
        volume_mm3=750.0,
        instance_count=1,
    )
    assert res["part_type"] in {"washer_or_collar", "flange_or_ring"}, f"Got {res}"


def test_long_bar_with_hole_must_not_be_flange_or_ring():
    cyl_int = SimpleNamespace(surface_sense="internal")
    cyl_ext = SimpleNamespace(surface_sense="external")
    res = classify_part_with_evidence(
        "V02-0009_2",
        "V02-0009_2",
        brep_features=_feat(12000.0, 55000.0, {"plane": 2, "cylinder": 2}, cyls=[cyl_int, cyl_ext], holes=[10.0]),
        bbox_dims=(23.4, 23.7, 126.0),
        volume_mm3=55000.0,
        instance_count=6,
    )
    assert res["part_type"] != "flange_or_ring", f"Got {res}"


def test_motor_mount_must_not_be_motor():
    res = classify_part_with_evidence("Motor Mount", "Motor Mount")
    assert res["part_type"] != "motor", f"Got {res}"


def test_bearing_cover_6205_must_not_be_bearing():
    res = classify_part_with_evidence("Bearing 6205 Cover", "Bearing 6205 Cover")
    assert res["part_type"] != "bearing", f"Got {res}"


def test_door_hinge_pin_must_not_be_single_first_match():
    res = classify_part_with_evidence("Door Hinge Pin", "Door Hinge Pin")
    assert res["part_type"] not in {"door", "pin", "fastener"} or res["source"] != "token_keyword", f"Got {res}"


def test_part_type_override_wins_over_designation_and_keyword():
    r_des = classify_part_with_evidence("DIN912 M6x20", "DIN912 M6x20", part_type_overrides={"DIN912 M6x20": "custom_stud"})
    assert r_des["part_type"] == "custom_stud", f"designation beat override: {r_des}"
    r_kw = classify_part_with_evidence("Side Panel", "Side Panel", part_type_overrides={"Side Panel": "baffle"})
    assert r_kw["part_type"] == "baffle", f"keyword beat override: {r_kw}"
    r_pref = classify_part_with_evidence(
        "BRK_1", "BRK_1", role_overrides={"BRK": "upright"}, part_type_overrides={"BRK_1": "gusset"}
    )
    assert r_pref["part_type"] == "gusset", f"prefix role beat part_type_override: {r_pref}"


def test_six_flat_faces_low_fill_non_bracket_must_not_be_bent_bracket():
    res = classify_part_with_evidence(
        "PART_HSG_1",
        "PART_HSG_1",
        brep_features=_feat(10000.0, 100000.0, {"plane": 6, "cylinder": 4}),
        bbox_dims=(100.0, 100.0, 100.0),
        volume_mm3=100000.0,
        instance_count=1,
    )
    assert res["part_type"] != "bent_bracket", f"Got {res}"


def test_weak_evidence_returns_unknown():
    res = classify_part_with_evidence("PART_XYZ_01", "PART_XYZ_01")
    assert res["part_type"] == "unknown"
    assert res["confidence"] == 0.0
    assert res["confirmed"] is False
