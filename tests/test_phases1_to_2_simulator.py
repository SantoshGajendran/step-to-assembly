"""Known-answer fixture tests for the independent kinematic simulator (Phases 1-2)."""

from __future__ import annotations

import sys
import json
from pathlib import Path

import numpy as np
import trimesh
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import main as app_main  # noqa: E402
from app.models import AssemblyNode, AssemblyStep, BoundingBox, ImportResult, JointSpec, ModelChecks, ProjectSettings, SimulationStepReport, StepPart  # noqa: E402
from app.sequence_engine import _repair_quality_is_acceptable, _sequence_coverage, validate_manual_sequence  # noqa: E402
from app import simulator as simulator_module  # noqa: E402
from app.simulator import _check_tool_cone, compute_step_state_hash, simulate_sequence  # noqa: E402


_ID4 = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _node(uid: str, part_no: str, bmin: list[float], bmax: list[float]) -> AssemblyNode:
    return AssemblyNode(
        id=uid,
        part_no=part_no,
        step_name=part_no,
        instance_name=f"{part_no}_1",
        node_type="part",
        transform=list(_ID4),
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=float(np.prod(np.maximum(0.1, np.array(bmax) - np.array(bmin)))),
    )


def _tree(nodes: list[AssemblyNode]) -> AssemblyNode:
    return AssemblyNode(
        id="root",
        part_no="Root",
        step_name="Root",
        instance_name="Root_1",
        node_type="subassembly",
        transform=list(_ID4),
        children=nodes,
    )


def _step(num: int, items: list[tuple[str, str, list[float], float, str | None]]) -> AssemblyStep:
    parts = [
        StepPart(
            unit_id=uid,
            leaf_ids=[uid],
            part_no=pno,
            step_name=pno,
            node_type="part",
            center=[0.0, 0.0, 0.0],
            remove_dir=rdir,
            explode_dist=edist,
            manual_reason=mreason,
        )
        for uid, pno, rdir, edist, mreason in items
    ]
    return AssemblyStep(step_number=num, title=f"Step {num}", notes="", bom=[], parts=parts)


def test_sequence_coverage_reports_omitted_duplicate_and_unresolved_units():
    base = _node("base", "Base", [0, 0, 0], [1, 1, 1])
    cover = _node("cover", "Cover", [1, 0, 0], [2, 1, 1])
    step = _step(
        1,
        [
            ("base", "Base", [1, 0, 0], 10.0, None),
            ("base", "Base", [1, 0, 0], 10.0, None),
            ("missing", "Unknown", [1, 0, 0], 10.0, None),
        ],
    )

    omitted, duplicates, unresolved, diagnostics = _sequence_coverage([base, cover], [step])

    assert omitted == ["cover"]
    assert duplicates == ["base"]
    assert unresolved == ["missing"]
    assert {issue["issue_id"].split(":")[1] for issue in diagnostics} == {
        "omitted",
        "duplicate",
        "unresolved",
    }


def test_export_readiness_blocks_unchecked_duplicate_and_unresolved_paths():
    base = _node("base", "Base", [0, 0, 0], [1, 1, 1])
    root = _tree([base])
    step = _step(1, [("base", "Base", [1, 0, 0], 10.0, None)])
    unchecked = step.parts[0].model_copy(update={"collision_checked": False})
    step = step.model_copy(
        update={
            "parts": [
                unchecked,
                unchecked.model_copy(),
                unchecked.model_copy(update={"unit_id": "missing", "leaf_ids": ["missing"]}),
            ]
        }
    )
    result = ImportResult(
        file_hash="test-hash",
        filename="fixture.step",
        assembly_name="Fixture",
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=root,
        top_level_bom=[],
        flat_bom=[],
        steps=[step],
        checks=ModelChecks(),
    )

    readiness = app_main._compute_export_readiness(result, "recorded", [step])

    assert readiness.can_export is False
    assert readiness.ready is False
    assert readiness.duplicate_leaf_ids == ["base"]
    assert readiness.unresolved_unit_ids == ["missing"]
    assert any("Fresh sequence validation" in blocker for blocker in readiness.blockers)


def test_validator_emits_omitted_unit_and_legacy_rule_notice(tmp_path):
    base = _node("base", "Base", [0, 0, 0], [1, 1, 1])
    settings = ProjectSettings(solver_rule_version=2)

    report = validate_manual_sequence(_tree([base]), tmp_path, "fixture", {}, [], settings=settings)

    assert report["omitted_unit_ids"] == ["base"]
    assert report["diagnostics"][0]["kind"] == "coverage"
    assert report["diagnostics"][0]["confidence"] == "confirmed"
    assert report["raw_warnings_count"] == 1
    assert any("skips joint and tool-access checks" in notice for notice in report["validation_notices"])


def test_sim_fixture_1_shelf_before_closing_upright(tmp_path):
    """Shelf must enter before closing side upright; reversed order fails Red."""
    base = _node("base", "Base", [0, 0, 0], [100, 10, 100])
    wall_l = _node("wl", "Wall_L", [0, 10, 0], [10, 90, 100])
    wall_r = _node("wr", "Wall_R", [90, 10, 0], [100, 90, 100])
    shelf = _node("shelf", "Shelf", [10.5, 40, 0], [89.5, 50, 100])
    meshes = {
        "base": trimesh.creation.box(bounds=[[0, 0, 0], [100, 10, 100]]),
        "wl": trimesh.creation.box(bounds=[[0, 10, 0], [10, 90, 100]]),
        "wr": trimesh.creation.box(bounds=[[90, 10, 0], [100, 90, 100]]),
        "shelf": trimesh.creation.box(bounds=[[10.5, 40, 0], [89.5, 50, 100]]),
    }
    tree = _tree([base, wall_l, wall_r, shelf])
    # Good: shelf enters along +X before wr closes the right side
    good_steps = [
        _step(1, [("base", "Base", [0, 1, 0], 50.0, None)]),
        _step(2, [("wl", "Wall_L", [0, 1, 0], 50.0, None)]),
        _step(3, [("shelf", "Shelf", [1, 0, 0], 120.0, None)]),
        _step(4, [("wr", "Wall_R", [0, 1, 0], 120.0, None)]),
    ]
    rep_ok = simulate_sequence(tree, tmp_path, "f1", {}, good_steps, unit_meshes_override=meshes)
    assert rep_ok.verdict == "green"

    # Bad: wr placed first, then shelf tries to enter along +X through wr -> RED
    bad_steps = [
        _step(1, [("base", "Base", [0, 1, 0], 50.0, None)]),
        _step(2, [("wl", "Wall_L", [0, 1, 0], 50.0, None)]),
        _step(3, [("wr", "Wall_R", [1, 0, 0], 120.0, None)]),
        _step(4, [("shelf", "Shelf", [1, 0, 0], 120.0, None)]),
    ]
    rep_bad = simulate_sequence(tree, tmp_path, "f1", {}, bad_steps, unit_meshes_override=meshes)
    assert rep_bad.verdict == "red"
    assert rep_bad.steps[3].parts[0].verdict == "red"
    assert "wr" in rep_bad.steps[3].parts[0].colliding_unit_ids


def test_sim_fixture_2_shaft_through_gear_interlock(tmp_path):
    """Shaft with stepped flanges colliding through gear bore is flagged Red."""
    gear = _node("gear", "Gear", [-30, -30, -5], [30, 30, 5])
    shaft = _node("shaft", "Shaft_Flanged", [-12, -12, -20], [12, 12, 20])
    m_gear = trimesh.creation.annulus(r_min=8.0, r_max=30.0, height=10.0, sections=24)
    # Flanged shaft (r=12mm) wider than bore (r=8mm)
    m_shaft = trimesh.creation.cylinder(radius=12.0, height=40.0, sections=24)
    rep = simulate_sequence(
        _tree([gear, shaft]),
        tmp_path,
        "f2",
        {},
        [
            _step(1, [("gear", "Gear", [0, 0, 1], 50.0, None)]),
            _step(2, [("shaft", "Shaft_Flanged", [0, 0, 1], 50.0, None)]),
        ],
        unit_meshes_override={"gear": m_gear, "shaft": m_shaft},
    )
    assert rep.verdict == "red"
    assert rep.steps[1].parts[0].verdict == "red"


def test_sim_fixture_3_thin_2mm_plate_long_1500mm_path_no_tunneling(tmp_path):
    """A 2mm thin plate driven 1,500mm through another 2mm plate must NOT tunnel."""
    obs = _node("obs", "Obstacle_Plate", [-50, 700, -50], [50, 702, 50])
    mov = _node("mov", "Moving_Plate", [-20, 0, -20], [20, 2, 20])
    meshes = {
        "obs": trimesh.creation.box(bounds=[[-50, 700, -50], [50, 702, 50]]),
        "mov": trimesh.creation.box(bounds=[[-20, 0, -20], [20, 2, 20]]),
    }
    rep = simulate_sequence(
        _tree([obs, mov]),
        tmp_path,
        "f3",
        {},
        [
            _step(1, [("obs", "Obstacle_Plate", [0, 1, 0], 50.0, None)]),
            _step(2, [("mov", "Moving_Plate", [0, 1, 0], 1500.0, None)]),
        ],
        unit_meshes_override=meshes,
    )
    assert rep.verdict == "red"
    assert rep.steps[1].parts[0].verdict == "red"
    assert rep.steps[1].parts[0].samples_checked > 40


def test_sim_fixture_4_explode_dist_too_short(tmp_path):
    """If explode_dist starts inside an obstacle, explode_too_short is flagged True."""
    obs = _node("obs", "Block", [0, 0, 0], [50, 50, 50])
    mov = _node("mov", "Inner", [10, 10, 10], [40, 40, 40])
    meshes = {
        "obs": trimesh.creation.box(bounds=[[0, 0, 0], [50, 50, 50]]),
        "mov": trimesh.creation.box(bounds=[[10, 10, 10], [40, 40, 40]]),
    }
    rep = simulate_sequence(
        _tree([obs, mov]),
        tmp_path,
        "f4",
        {},
        [
            _step(1, [("obs", "Block", [0, 1, 0], 50.0, None)]),
            _step(2, [("mov", "Inner", [0, 1, 0], 5.0, None)]),
        ],
        unit_meshes_override=meshes,
    )
    assert rep.verdict == "red"
    assert rep.steps[1].parts[0].explode_too_short is True


def test_sim_fixture_5_crossing_large_flat_plates_exact_triangle(tmp_path):
    """Two 1000x1000x2mm low-vertex plates crossing at 10 deg must be caught as Red."""
    pa = _node("pa", "Plate_A", [-500, -1, -500], [500, 1, 500])
    pb = _node("pb", "Plate_B", [-500, -90, -500], [500, 90, 500])
    ma = trimesh.creation.box(extents=[1000.0, 2.0, 1000.0])
    mb = trimesh.creation.box(extents=[1000.0, 2.0, 1000.0])
    mb.apply_transform(trimesh.transformations.rotation_matrix(np.deg2rad(10.0), [0.0, 0.0, 1.0]))
    rep = simulate_sequence(
        _tree([pa, pb]),
        tmp_path,
        "f5",
        {},
        [
            _step(1, [("pa", "Plate_A", [0, 1, 0], 100.0, None)]),
            _step(2, [("pb", "Plate_B", [0, 1, 0], 250.0, None)]),
        ],
        unit_meshes_override={"pa": ma, "pb": mb},
    )
    assert rep.verdict == "red"
    assert rep.steps[1].parts[0].verdict == "red"


def test_sim_fixture_6_oversized_bolt_in_deep_hole_amber(tmp_path):
    """Bolt 0.15mm oversized radially in 20mm deep hole must read Amber (not Red) under fit_tol=0.3mm."""
    hole = _node("hole", "Block_Hole", [-15, -15, -10], [15, 15, 10])
    bolt = _node("bolt", "Bolt", [-5.15, -5.15, -10], [5.15, 5.15, 10])
    m_hole = trimesh.creation.annulus(r_min=5.0, r_max=15.0, height=20.0, sections=32)
    m_bolt = trimesh.creation.cylinder(radius=5.15, height=20.0, sections=32)
    rep = simulate_sequence(
        _tree([hole, bolt]),
        tmp_path,
        "f6",
        {},
        [
            _step(1, [("hole", "Block_Hole", [0, 0, 1], 40.0, None)]),
            _step(2, [("bolt", "Bolt", [0, 0, 1], 40.0, None)]),
        ],
        settings=ProjectSettings(fit_tolerance_mm=0.3),
        unit_meshes_override={"hole": m_hole, "bolt": m_bolt},
    )
    assert rep.verdict == "amber"
    pr = rep.steps[1].parts[0]
    assert pr.verdict == "amber"
    assert 0.0 < pr.local_interference_mm <= 0.3


def test_confirmed_bolt_host_joint_fit_is_not_false_collision(tmp_path):
    """A confirmed bolt in its host hole is an intended fit, not a Red collision."""
    hole = _node("hole", "Housing", [-15, -15, -10], [15, 15, 10])
    bolt = _node("bolt", "Bolt", [-5.15, -5.15, -10], [5.15, 5.15, 10])
    m_hole = trimesh.creation.annulus(r_min=5.0, r_max=15.0, height=20.0, sections=32)
    m_bolt = trimesh.creation.cylinder(radius=5.15, height=20.0, sections=32)
    settings = ProjectSettings(
        fit_tolerance_mm=0.3,
        joints=[
            JointSpec(
                joint_id="bolt-joint",
                kind="bolt",
                fastener_unit_id="bolt",
                part_no="Bolt",
                host_unit_id="hole",
                host_part_no="Housing",
                confirmed=True,
            )
        ],
    )
    rep = simulate_sequence(
        _tree([hole, bolt]),
        tmp_path,
        "f6-confirmed",
        {},
        [
            _step(1, [("hole", "Housing", [0, 0, 1], 40.0, None)]),
            _step(2, [("bolt", "Bolt", [0, 0, 1], 40.0, None)]),
        ],
        settings=settings,
        unit_meshes_override={"hole": m_hole, "bolt": m_bolt},
    )
    assert rep.verdict == "green"
    pr = rep.steps[1].parts[0]
    assert pr.verdict == "green"
    assert pr.colliding_unit_ids == []
    assert "confirmed bolt fit" in pr.reason


def test_confirmed_two_host_bolt_and_three_host_stack(tmp_path):
    housing = _node("housing", "Housing", [-15, -15, -10], [15, 15, 10])
    gasket = _node("gasket", "Gasket", [-15, -15, 10], [15, 15, 12])
    cover = _node("cover", "Cover", [-15, -15, 12], [15, 15, 22])
    bolt = _node("bolt", "Bolt", [-5.15, -5.15, -12], [5.15, 5.15, 24])

    m_housing = trimesh.creation.annulus(r_min=5.0, r_max=15.0, height=20.0, sections=32)
    m_gasket = trimesh.creation.annulus(r_min=5.0, r_max=15.0, height=2.0, sections=32)
    m_gasket.apply_translation([0.0, 0.0, 11.0])
    m_cover = trimesh.creation.annulus(r_min=5.0, r_max=15.0, height=10.0, sections=32)
    m_cover.apply_translation([0.0, 0.0, 17.0])
    m_bolt = trimesh.creation.cylinder(radius=5.15, height=36.0, sections=32)
    m_bolt.apply_translation([0.0, 0.0, 6.0])

    settings = ProjectSettings(
        fit_tolerance_mm=0.3,
        joints=[
            JointSpec(
                joint_id="two-host",
                kind="bolt",
                fastener_unit_id="bolt",
                part_no="Bolt",
                host_unit_id="housing",
                host_part_no="Housing",
                mate_unit_ids=["cover"],
                confirmed=True,
            ),
            JointSpec(
                joint_id="three-host",
                kind="bolt",
                fastener_unit_id="bolt",
                part_no="Bolt",
                host_unit_id="housing",
                host_part_no="Housing",
                mate_unit_ids=["gasket", "cover"],
                confirmed=True,
            ),
        ],
    )
    rep = simulate_sequence(
        _tree([housing, gasket, cover, bolt]),
        tmp_path,
        "multi-host",
        {},
        [
            _step(1, [("housing", "Housing", [0, 0, 1], 40.0, None)]),
            _step(2, [
                ("gasket", "Gasket", [0, 0, 1], 40.0, None),
                ("cover", "Cover", [0, 0, 1], 40.0, None),
            ]),
            _step(3, [("bolt", "Bolt", [0, 0, 1], 50.0, None)]),
        ],
        settings=settings,
        unit_meshes_override={
            "housing": m_housing,
            "gasket": m_gasket,
            "cover": m_cover,
            "bolt": m_bolt,
        },
    )
    bolt_report = rep.steps[2].parts[0]
    assert bolt_report.verdict == "green"
    assert bolt_report.colliding_unit_ids == []


def test_confirmed_washer_nut_bolt_stack(tmp_path):
    housing = _node("housing", "Housing", [-15, -15, -10], [15, 15, 10])
    washer = _node("washer", "Washer", [-8, -8, 8], [8, 8, 10])
    nut = _node("nut", "Nut", [-7, -7, 10], [7, 7, 15])
    bolt = _node("bolt", "Bolt", [-5.15, -5.15, -12], [5.15, 5.15, 20])

    m_housing = trimesh.creation.annulus(r_min=8.0, r_max=15.0, height=20.0, sections=32)
    m_washer = trimesh.creation.annulus(r_min=5.2, r_max=8.0, height=2.0, sections=32)
    m_washer.apply_translation([0.0, 0.0, 9.0])
    m_nut = trimesh.creation.annulus(r_min=5.2, r_max=7.0, height=5.0, sections=32)
    m_nut.apply_translation([0.0, 0.0, 12.5])
    m_bolt = trimesh.creation.cylinder(radius=5.15, height=32.0, sections=32)
    m_bolt.apply_translation([0.0, 0.0, 4.0])

    settings = ProjectSettings(
        fit_tolerance_mm=0.3,
        joints=[
            JointSpec(
                joint_id="washer-nut-bolt",
                kind="bolt",
                fastener_unit_id="bolt",
                fastener_unit_ids=["washer", "nut"],
                part_no="Bolt",
                host_unit_id="housing",
                host_part_no="Housing",
                confirmed=True,
            )
        ],
    )
    rep = simulate_sequence(
        _tree([housing, washer, nut, bolt]),
        tmp_path,
        "washer-stack",
        {},
        [
            _step(1, [("housing", "Housing", [0, 0, 1], 40.0, None)]),
            _step(2, [
                ("washer", "Washer", [0, 0, 1], 40.0, None),
                ("nut", "Nut", [0, 0, 1], 40.0, None),
                ("bolt", "Bolt", [0, 0, 1], 50.0, None),
            ]),
        ],
        settings=settings,
        unit_meshes_override={
            "housing": m_housing,
            "washer": m_washer,
            "nut": m_nut,
            "bolt": m_bolt,
        },
    )
    assert rep.verdict in {"green", "amber"}, [
        (pr.unit_id, pr.verdict, pr.reason, pr.colliding_part_nos, pr.supported, pr.fastener_after_host_ok, pr.tool_access_ok, pr.endpoint_ok, pr.explode_too_short)
        for st in rep.steps
        for pr in st.parts
    ]
    assert all(pr.colliding_unit_ids == [] for st in rep.steps for pr in st.parts if pr.unit_id in {"bolt", "washer", "nut"})


def test_unconfirmed_joint_is_amber_and_unrelated_collision_remains_red(tmp_path):
    housing = _node("housing", "Housing", [-15, -15, -10], [15, 15, 10])
    bolt = _node("bolt", "Bolt", [-5.15, -5.15, -10], [5.15, 5.15, 10])
    blocker = _node("blocker", "Obstruction", [12, -15, -10], [18, 15, 10])
    m_housing = trimesh.creation.annulus(r_min=5.0, r_max=15.0, height=20.0, sections=32)
    m_bolt = trimesh.creation.cylinder(radius=5.15, height=20.0, sections=32)
    m_blocker = trimesh.creation.box(bounds=[[12, -15, -10], [18, 15, 10]])
    settings = ProjectSettings(
        fit_tolerance_mm=0.3,
        joints=[
            JointSpec(
                joint_id="heuristic-bolt",
                kind="heuristic",
                fastener_unit_id="bolt",
                part_no="Bolt",
                host_unit_id="housing",
                host_part_no="Housing",
                confirmed=False,
            )
        ],
    )
    heuristic_rep = simulate_sequence(
        _tree([housing, bolt]),
        tmp_path,
        "heuristic-only",
        {},
        [
            _step(1, [("housing", "Housing", [0, 0, 1], 40.0, None)]),
            _step(2, [("bolt", "Bolt", [0, 0, 1], 40.0, None)]),
        ],
        settings=settings,
        unit_meshes_override={"housing": m_housing, "bolt": m_bolt},
    )
    assert heuristic_rep.steps[1].parts[0].verdict == "amber"

    rep = simulate_sequence(
        _tree([housing, bolt, blocker]),
        tmp_path,
        "heuristic-joint",
        {},
        [
            _step(1, [
                ("housing", "Housing", [0, 0, 1], 40.0, None),
                ("blocker", "Obstruction", [0, 0, 1], 40.0, None),
            ]),
            _step(2, [("bolt", "Bolt", [1, 0, 0], 40.0, None)]),
        ],
        settings=settings,
        unit_meshes_override={"housing": m_housing, "bolt": m_bolt, "blocker": m_blocker},
    )
    bolt_report = rep.steps[1].parts[0]
    assert bolt_report.verdict == "red"
    assert "Obstruction" in bolt_report.colliding_part_nos


def test_sim_fixture_7_two_segment_path_clears_overhang(tmp_path):
    """Two-segment manual route clears an overhang where straight +Y fails."""
    overhang = _node("ov", "Overhang", [0, 40, 0], [40, 50, 40])
    part = _node("pt", "Part", [10, 0, 10], [30, 20, 30])
    meshes = {
        "ov": trimesh.creation.box(bounds=[[0, 40, 0], [40, 50, 40]]),
        "pt": trimesh.creation.box(bounds=[[10, 0, 10], [30, 20, 30]]),
    }
    tree = _tree([overhang, part])
    rep_straight = simulate_sequence(
        tree, tmp_path, "f7", {},
        [_step(1, [("ov", "Overhang", [0, 1, 0], 50.0, None)]), _step(2, [("pt", "Part", [0, 1, 0], 80.0, None)])],
        unit_meshes_override=meshes,
    )
    assert rep_straight.verdict == "red"

    rep_two_seg = simulate_sequence(
        tree, tmp_path, "f7", {},
        [
            _step(1, [("ov", "Overhang", [0, 1, 0], 50.0, None)]),
            _step(2, [("pt", "Part", [0, 1, 0], 80.0, "Shift +X (~40mm) then install along +Y")]),
        ],
        unit_meshes_override=meshes,
    )
    assert rep_two_seg.verdict == "green"
    assert len(rep_two_seg.steps[1].parts[0].path_segments) == 2


def test_sim_fixture_8_gearbox_endpoint_and_state_hash():
    """POST /api/project/{hash}/simulate returns full SimulationReport & invalidates hash on edit."""
    res = app_main.process_step_sync(app_main.SAMPLES_DIR / "Gearbox_Assembly.step")
    client = TestClient(app_main.app)
    r = client.post(
        f"/api/project/{res.file_hash}/simulate",
        json={"steps": [s.model_dump() for s in res.steps], "settings": res.settings.model_dump()},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["simulator_version"] == "1.1.0"
    assert len(data["assumptions"]) >= 2
    assert data["green_count"] + data["amber_count"] + data["red_count"] > 0

    h1 = compute_step_state_hash(res.tree, res.steps, res.settings)
    edited_steps = [s.model_copy(deep=True) for s in res.steps]
    edited_steps[0].parts[0].explode_dist = (edited_steps[0].parts[0].explode_dist or 50.0) + 15.0
    h2 = compute_step_state_hash(res.tree, edited_steps, res.settings)
    assert h1 != h2


def test_sim_fixture_9_open_shell_containment_and_coplanar_sliding(tmp_path):
    """Non-watertight open-bottom shell catches nested part, and coplanar sliding at 0mm is caught."""
    # Open-bottom shell (5 faces of a box, missing y=0 face -> watertight=False)
    box_full = trimesh.creation.box(bounds=[[0, 0, 0], [50, 50, 50]])
    keep_faces = [i for i, n in enumerate(box_full.face_normals) if n[1] > -0.9]
    open_shell = trimesh.Trimesh(vertices=box_full.vertices, faces=box_full.faces[keep_faces], process=False)
    assert not open_shell.is_watertight

    nested = _node("in", "Nested", [15, 15, 15], [35, 35, 35])
    shell_node = _node("sh", "Open_Shell", [0, 0, 0], [50, 50, 50])
    m_nested = trimesh.creation.box(bounds=[[15, 15, 15], [35, 35, 35]])
    rep_nest = simulate_sequence(
        _tree([shell_node, nested]), tmp_path, "f9a", {},
        [_step(1, [("sh", "Open_Shell", [0, 1, 0], 60.0, None)]), _step(2, [("in", "Nested", [0, 1, 0], 5.0, None)])],
        unit_meshes_override={"sh": open_shell, "in": m_nested},
    )
    assert rep_nest.steps[1].parts[0].explode_too_short is True
    assert rep_nest.verdict == "red"

    # Coplanar sliding: plate B slides along +X with its bottom y=10.0 flush against plate A's top y=10.0
    pa = _node("pa", "Plate_A", [0, 0, 0], [100, 10, 100])
    pb = _node("pb", "Plate_B", [20, 10, 20], [80, 20, 80])
    ma = trimesh.creation.box(bounds=[[0, 0, 0], [100, 10, 100]])
    mb = trimesh.creation.box(bounds=[[20, 10, 20], [80, 20, 80]])
    rep_cop = simulate_sequence(
        _tree([pa, pb]), tmp_path, "f9b", {},
        [_step(1, [("pa", "Plate_A", [0, 1, 0], 50.0, None)]), _step(2, [("pb", "Plate_B", [1, 0, 0], 40.0, None)])],
        unit_meshes_override={"pa": ma, "pb": mb},
    )
    assert rep_cop.verdict == "amber"
    assert "pa" in rep_cop.steps[1].parts[0].colliding_unit_ids


def test_sim_fixture_10_sub_0_3mm_bisection_numeric_and_job_endpoint(tmp_path):
    """Sub-0.02mm bisection separates 0.20mm path retraction (Amber) from 0.45mm (Red), and simulate-job works."""
    obs = _node("obs", "Stop", [0, 0, 0], [50, 10, 50])
    # Moving block overlaps Stop by exactly 0.20mm at t=0.5 (Wait: if moving passes Stop's corner by 0.20mm along path)
    # Place Stop at x=[0,10], y=[20,30], and Moving at x=[9.80, 30], y=[0,10] moving +Y 40mm -> overlaps x=[9.80, 10.0] (0.20mm!)
    stop = _node("st", "Stop_Edge", [0, 20, 0], [10, 30, 50])
    mov = _node("mv", "Slide_Edge", [9.80, 0, 0], [30, 10, 50])
    # Retracting along +Y needs 10mm? No, if it moves along +X (from x=49.80 to x=9.80), backing up +X by 0.20mm clears x=10.0!
    stop2 = _node("st2", "Stop_X", [0, 0, 0], [10, 20, 50])
    mov2 = _node("mv2", "Slide_X", [9.80, 1, 1], [30, 19, 49])
    # At seated x=9.80, local overlap is 0.20mm; along path from x=49.80 -> x=9.80 it hits x=10.0 at the final 0.20mm
    rep_amb = simulate_sequence(
        _tree([stop2, mov2]), tmp_path, "f10a", {},
        [_step(1, [("st2", "Stop_X", [0, 1, 0], 50.0, None)]), _step(2, [("mv2", "Slide_X", [1, 0, 0], 40.0, None)])],
        settings=ProjectSettings(fit_tolerance_mm=0.3),
        unit_meshes_override={
            "st2": trimesh.creation.box(bounds=[[0, 0, 0], [10, 20, 50]]),
            "mv2": trimesh.creation.box(bounds=[[9.80, 1, 1], [30, 19, 49]]),
        },
    )
    pr_a = rep_amb.steps[1].parts[0]
    assert pr_a.verdict == "amber"
    assert 0.15 <= pr_a.local_interference_mm <= 0.25

    # 0.45mm overlap -> Red (> 0.3mm)
    rep_red = simulate_sequence(
        _tree([stop2, mov2]), tmp_path, "f10b", {},
        [_step(1, [("st2", "Stop_X", [0, 1, 0], 50.0, None)]), _step(2, [("mv2", "Slide_X", [1, 0, 0], 40.0, None)])],
        settings=ProjectSettings(fit_tolerance_mm=0.3),
        unit_meshes_override={
            "st2": trimesh.creation.box(bounds=[[0, 0, 0], [10, 20, 50]]),
            "mv2": trimesh.creation.box(bounds=[[9.55, 1, 1], [30, 19, 49]]),
        },
    )
    pr_r = rep_red.steps[1].parts[0]
    assert pr_r.verdict == "red"
    assert pr_r.local_interference_mm >= 0.35

    # Verify /simulate-job background endpoint on Gearbox
    res = app_main.process_step_sync(app_main.SAMPLES_DIR / "Gearbox_Assembly.step")
    client = TestClient(app_main.app)
    init = client.post(f"/api/project/{res.file_hash}/simulate-job", json={"use_saved": True})
    assert init.status_code == 200
    jid = init.json()["job_id"]
    import time
    for _ in range(100):
        jd = client.get(f"/api/jobs/{jid}").json()
        if jd["status"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.1)
    assert jd["status"] == "done"
    rep_j = client.get(f"/api/jobs/{jid}/simulate-report").json()
    assert rep_j["state_source"] == "saved_project"


def test_missing_mesh_fails_closed_and_named_exemption_is_reported(tmp_path):
    base = _node("base", "Base", [0, 0, 0], [20, 2, 20])
    helper = _node("helper", "NonPhysicalHelper", [2, 3, 2], [4, 5, 4])
    tree = _tree([base, helper])
    steps = [
        _step(1, [("base", "Base", [0, 1, 0], 20.0, None)]),
        _step(2, [("helper", "NonPhysicalHelper", [0, 1, 0], 20.0, None)]),
    ]
    meshes = {"base": trimesh.creation.box(bounds=[[0, 0, 0], [20, 2, 20]])}

    report = simulate_sequence(tree, tmp_path, "missing-mesh", {}, steps, unit_meshes_override=meshes)
    assert report.verdict == "red"
    assert report.physical_verification_complete is False
    assert "helper" in report.geometry_unchecked_unit_ids
    assert report.steps[1].parts[0].verdict == "red"
    assert "geometry" in report.steps[1].parts[0].reason.lower()

    settings = ProjectSettings(geometry_exemptions={"helper": "Non-physical reference marker"})
    exempt_report = simulate_sequence(
        tree,
        tmp_path,
        "named-exemption",
        {},
        steps,
        settings=settings,
        unit_meshes_override=meshes,
    )
    assert "helper" in exempt_report.geometry_exempt_unit_ids
    assert any("Non-physical reference marker" in assumption for assumption in exempt_report.assumptions)


def test_state_hash_covers_joint_payload_and_leaf_identity():
    host = _node("host", "Host", [0, 0, 0], [10, 10, 10])
    bolt = _node("bolt", "Bolt", [1, 1, 1], [2, 2, 2])
    tree = _tree([host, bolt])
    steps = [_step(1, [("host", "Host", [0, 1, 0], 20.0, None)])]
    joint = JointSpec(
        joint_id="joint",
        kind="bolt",
        fastener_unit_id="bolt",
        fastener_unit_ids=["washer"],
        part_no="Bolt",
        host_unit_id="host",
        mate_unit_ids=["cover"],
        tool_access_dir=[0.0, 1.0, 0.0],
        confirmed=True,
    )
    base = ProjectSettings(joints=[joint], anchor_instance_path="Root/Host")
    base_hash = compute_step_state_hash(tree, steps, base)

    changes = [
        ProjectSettings(joints=[joint.model_copy(update={"host_unit_id": "other"})], anchor_instance_path="Root/Host"),
        ProjectSettings(joints=[joint.model_copy(update={"mate_unit_ids": ["other"]})], anchor_instance_path="Root/Host"),
        ProjectSettings(joints=[joint.model_copy(update={"fastener_unit_ids": ["other"]})], anchor_instance_path="Root/Host"),
        ProjectSettings(joints=[joint.model_copy(update={"tool_access_dir": [1.0, 0.0, 0.0]})], anchor_instance_path="Root/Host"),
        ProjectSettings(joints=[joint.model_copy(update={"confirmed": False})], anchor_instance_path="Root/Host"),
        ProjectSettings(joints=[joint], anchor_instance_path="Root/Other"),
    ]
    assert all(compute_step_state_hash(tree, steps, changed) != base_hash for changed in changes)

    changed_leaf = _node("bolt", "Bolt", [1, 1, 1], [2, 2, 2])
    changed_leaf.mesh_id = "regenerated-mesh"
    assert compute_step_state_hash(_tree([host, changed_leaf]), steps, base) != base_hash
    changed_steps = [step.model_copy(deep=True) for step in steps]
    changed_steps[0].locked = True
    assert compute_step_state_hash(tree, changed_steps, base) != base_hash


def test_tool_cone_reports_unchecked_when_blocker_has_no_sample_points():
    unit_data = {
        "bolt": {
            "tris": np.ones((1, 3, 3)),
            "bounds": (np.array([-2.0, -2.0, -2.0]), np.array([2.0, 2.0, 2.0])),
            "pts": np.array([[0.0, 0.0, 0.0]]),
        },
        "blocker": {
            "tris": np.ones((1, 3, 3)),
            "bounds": (np.array([-1.0, 20.0, -1.0]), np.array([1.0, 25.0, 1.0])),
            "pts": np.zeros((0, 3)),
        },
    }

    ok, blockers, segment, checked = _check_tool_cone(
        "bolt",
        np.array([0.0, 1.0, 0.0]),
        unit_data,
        ["blocker"],
        [],
    )

    assert ok is None
    assert blockers == []
    assert segment is not None
    assert checked is False


def test_prefix_cache_is_versioned_per_step_and_evicts_lru(tmp_path, monkeypatch):
    base = _node("base", "Base", [0, 0, 0], [20, 2, 20])
    cover = _node("cover", "Cover", [0, 3, 0], [20, 5, 20])
    tree = _tree([base, cover])
    steps = [
        _step(1, [("base", "Base", [0, 1, 0], 20.0, None)]),
        _step(2, [("cover", "Cover", [0, 1, 0], 20.0, None)]),
    ]
    meshes = {
        "base": trimesh.creation.box(bounds=[[0, 0, 0], [20, 2, 20]]),
        "cover": trimesh.creation.box(bounds=[[0, 3, 0], [20, 5, 20]]),
    }
    simulate_sequence(tree, tmp_path, "prefix-cache", {}, steps, unit_meshes_override=meshes)
    cache_dir = tmp_path / "prefix-cache" / "sim_prefix_cache_v2"
    entries = sorted(cache_dir.glob("*.json"))
    assert len(entries) == 2
    assert all(json.loads(entry.read_text(encoding="utf-8"))["schema_version"] == 2 for entry in entries)
    cached_report = simulate_sequence(tree, tmp_path, "prefix-cache", {}, steps, unit_meshes_override=meshes)
    assert cached_report.prefix_cache_hits == 2

    monkeypatch.setattr(simulator_module, "MAX_PREFIX_CACHE_ENTRIES", 2)
    report = SimulationStepReport(step_number=1, verdict="green")
    simulator_module._store_prefix_entry(tmp_path, "lru", "old", report)
    simulator_module._store_prefix_entry(tmp_path, "lru", "recent", report)
    assert simulator_module._load_prefix_entry(tmp_path, "lru", "old") is not None
    simulator_module._store_prefix_entry(tmp_path, "lru", "new", report)
    lru_dir = tmp_path / "lru" / "sim_prefix_cache_v2"
    assert {path.stem for path in lru_dir.glob("*.json")} == {"old", "new"}


def test_autofix_rollback_rejects_red_to_two_amber_trade():
    assert not _repair_quality_is_acceptable(1, 0, 1, 0, 2, 1)
    assert _repair_quality_is_acceptable(1, 0, 1, 0, 1, 1, max_added_amber=1)
    assert not _repair_quality_is_acceptable(1, 0, 1, 0, 0, 2, max_added_amber=1)
    assert not _repair_quality_is_acceptable(1, 0, 1, 2, 0, 1)
