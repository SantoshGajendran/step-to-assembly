"""Step 3 tests: standard designation parsing and explainable classification."""

from __future__ import annotations

from backend.app.part_classifier import classify_part_with_evidence, predict_role_token_baseline


def test_standard_designations_separate_part_type_and_assembly_role():
    res_bolt = classify_part_with_evidence("DIN912_M6x20")
    assert res_bolt["part_type"] == "socket_head_cap_screw"
    assert res_bolt["assembly_role"] == "fastener"
    assert res_bolt["source"] == "standard_designation"
    assert res_bolt["confidence_tier"] == "high"
    assert res_bolt["confirmed"] is False
    assert res_bolt["evidence"]

    res_brg = classify_part_with_evidence("BRG_6205")
    assert res_brg["part_type"] == "bearing"
    assert res_brg["assembly_role"] == "inner"
    assert res_brg["confidence_tier"] == "high"
    assert res_brg["confirmed"] is False

    res_shaft = classify_part_with_evidence("SHAFT_001")
    assert res_shaft["part_type"] == "shaft"
    assert res_shaft["assembly_role"] == "inner"
    assert res_shaft["confidence_tier"] == "medium"


def test_ambiguous_numeric_code_not_blindly_treated_as_high_confidence_bearing():
    bare = classify_part_with_evidence("6205")
    assert bare["part_type"] == "bearing"
    assert bare["confidence_tier"] == "low"

    ambig = classify_part_with_evidence("PART_6205")
    assert ambig["part_type"] == "unknown"
    assert ambig["assembly_role"] == "inner"
    assert ambig["confidence_tier"] == "none"


def test_explicit_override_always_takes_precedence():
    res = classify_part_with_evidence(
        "DIN912_M6x20",
        role_overrides={"DIN912_M6x20": "panel"},
    )
    assert res["assembly_role"] == "panel"
    assert res["source"] == "explicit_exact"
    assert res["confirmed"] is True

    role, src = predict_role_token_baseline("DIN912_M6x20")
    assert role == "fastener"
    assert src == "standard_designation"
