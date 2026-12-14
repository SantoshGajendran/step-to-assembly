from __future__ import annotations

import math
from pathlib import Path
import sys

import numpy as np
import trimesh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app.models import (  # noqa: E402
    AssemblyNode,
    AssemblyStep,
    BoundingBox,
    JointSpec,
    ProjectSettings,
    StepPart,
)
from app.sequence_engine import (  # noqa: E402
    _detect_assembly_patterns,
    _get_cached_solver_context,
    _infer_category_profile,
    _materialize_steps_from_order,
    _patterns_to_constraints,
    build_mounting_tree,
    diagnose_and_fix_sequence,
    extract_reorder_pairs,
    generate_auto_recorded_sequence,
    learn_rules_from_correction,
    solve_mounting_tree_sequence,
)
from app.sequencing.mounting_tree import extract_hierarchical_subassembly_plans  # noqa: E402


_ID4 = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _node(uid: str, name: str, bmin: list[float], bmax: list[float], path: str | None = None, mesh_id: str | None = None) -> AssemblyNode:
    cx = 0.5 * (bmin[0] + bmax[0])
    cy = 0.5 * (bmin[1] + bmax[1])
    cz = 0.5 * (bmin[2] + bmax[2])
    vol = max(1.0, (bmax[0] - bmin[0]) * (bmax[1] - bmin[1]) * (bmax[2] - bmin[2]))
    return AssemblyNode(
        id=uid,
        instance_name=name,
        step_name=name,
        part_no=name,
        instance_path=path or f"Asm/{name}",
        node_type="part",
        mesh_id=mesh_id,
        transform=[1.0, 0.0, 0.0, cx, 0.0, 1.0, 0.0, cy, 0.0, 0.0, 1.0, cz, 0.0, 0.0, 0.0, 1.0],
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=vol,
        children=[],
    )


def _write_box_glb(cache_dir: Path, fhash: str, mid: str, bmin: list[float], bmax: list[float]) -> None:
    mdir = cache_dir / fhash / "meshes"
    mdir.mkdir(parents=True, exist_ok=True)
    ext = [max(0.5, bmax[i] - bmin[i]) for i in range(3)]
    ctr = [0.5 * (bmin[i] + bmax[i]) for i in range(3)]
    m = trimesh.creation.box(extents=ext)
    m.apply_translation(ctr)
    m.export(str(mdir / f"{mid}.glb"))


def test_bolt_circle_star_torque_and_step_enrichment(tmp_path: Path):
    base = _node("host", "Flange_Base", [-60, 0, -60], [60, 10, 60])
    # 4 M8 bolts arranged around R=40mm on Y=10..22
    angles = [0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi]
    bolts = []
    joints = []
    for k, ang in enumerate(angles):
        bx = 40.0 * math.cos(ang)
        bz = 40.0 * math.sin(ang)
        uid = f"b{k}"
        bolts.append(_node(uid, "M8_Bolt", [bx - 3, 10, bz - 3], [bx + 3, 24, bz + 3], path=f"Asm/Bolt_{k}"))
        joints.append(
            JointSpec(
                joint_id=f"j_{uid}",
                kind="bolt",
                fastener_unit_id=uid,
                part_no="M8_Bolt",
                host_unit_id="host",
                host_part_no="Flange_Base",
                tool_access_dir=[0.0, 1.0, 0.0],
            )
        )
    units = [base, *bolts]
    units_ord, ctx = _get_cached_solver_context(units, tmp_path, "bc_hash", {}, 2.0, "+Y")
    patterns = _detect_assembly_patterns(units_ord, ctx, joints=joints)
    assert len(patterns["bolt_circle"]) == 1
    bc = patterns["bolt_circle"][0]
    assert bc["pattern"] == "star"
    assert len(bc["torque_order_ids"]) == 4
    # Consecutive bolts in star order should alternate across ~180 deg (0<->2 and 1<->3)
    idx_order = [int(uid[1:]) for uid in bc["torque_order_ids"]]
    assert abs(idx_order[0] - idx_order[1]) == 2
    assert abs(idx_order[2] - idx_order[3]) == 2

    idx_by_id = {u.id: i for i, u in enumerate(units_ord)}
    order = [(idx_by_id[u.id], np.array([0.0, 1.0, 0.0]), True) for u in [base, *bolts]]
    steps = _materialize_steps_from_order(
        order,
        units_ord,
        ctx,
        tiers=[0] + [3] * 4,
        confs=[0.9] * 5,
        fixed=set(),
        min_parts_per_step=1,
        max_parts_per_step=8,
        tolerance_mm=2.0,
        grouped_units=[{idx_by_id[f"b{k}"] for k in range(4)}],
        start_step_num=1,
        step_source="auto",
        patterns=patterns,
        joints=joints,
    )
    torque_step = next(s for s in steps if s.get("operation") == "torque")
    assert torque_step["working_part_order"] == bc["torque_order_ids"]
    assert torque_step["gate_check"] == "Star-pattern torque check"
    assert len(torque_step["joint_ids"]) == 4


def test_bearing_shaft_door_hinge_weldment_and_profile_inference(tmp_path: Path):
    # Frame weldment (2 members, 0 fasteners) + shaft + bearing + door + 2 hinges
    base = _node("frame_a", "Weldment_Base", [-100, 0, -60], [100, 10, 60])
    upright = _node("frame_b", "Weldment_Post", [-100, 10, -60], [-85, 90, 60])
    frame_r = _node("frame_r", "Weldment_Right", [85, 10, -60], [98, 90, -25])
    shaft = _node("shaft_1", "Main_Shaft", [-40, 35, -5], [60, 45, 5])
    bearing = _node("brg_1", "Ball_Bearing", [-5, 25, -15], [5, 55, 15])
    door = _node("door_1", "Front_Door", [96, 10, -55], [102, 85, 55])
    hinge_top = _node("h_top", "Door_Hinge", [92, 70, -58], [104, 78, -50], path="Asm/Hinge_Top")
    hinge_bot = _node("h_bot", "Door_Hinge", [92, 15, -58], [104, 23, -50], path="Asm/Hinge_Bot")

    units = [base, upright, frame_r, shaft, bearing, door, hinge_top, hinge_bot]
    units_ord, ctx = _get_cached_solver_context(units, tmp_path, "pat_hash", {}, 2.0, "+Y")
    uid_to_ord = {u.id: i for i, u in enumerate(units_ord)}
    tiers_by_id = {"frame_a": 0, "frame_b": 1, "frame_r": 1, "shaft_1": 3, "brg_1": 3, "door_1": 5, "h_top": 3, "h_bot": 3}
    tiers = [tiers_by_id[u.id] for u in units_ord]
    patterns = _detect_assembly_patterns(units_ord, ctx, joints=[], tiers=tiers, anchor_idx=uid_to_ord["frame_a"])
    assert len(patterns["bearing_shaft"]) >= 1
    assert patterns["bearing_shaft"][0]["bearing_id"] == "brg_1"
    assert patterns["bearing_shaft"][0]["shaft_id"] == "shaft_1"
    assert len(patterns["door_hinge"]) == 1
    assert set(patterns["door_hinge"][0]["hinge_ids"]) == {"h_top", "h_bot"}
    assert len(patterns["weldment"]) >= 1

    profile = _infer_category_profile(units_ord, ctx[4], ctx[5], tiers, patterns)
    assert profile == "mechanical_frame"

    constraints = _patterns_to_constraints(units_ord, patterns, tiers, anchor_idx=uid_to_ord["frame_a"])
    before_pairs = {(c.a_part_or_unit, c.b_part_or_unit) for c in constraints if c.kind == "before"}
    assert ("h_top", "door_1") in before_pairs
    assert ("h_bot", "door_1") in before_pairs


def test_hierarchical_mounting_tree_subassembly_plan(tmp_path: Path):
    base = _node("base", "Main_Chassis", [-120, 0, -80], [120, 10, 80])
    sub_root = _node("sub_brkt", "Sub_Bracket", [-40, 10, -20], [40, 40, 20])
    sub_bolt1 = _node("sub_b1", "M6_Screw", [-30, 40, -10], [-24, 52, -4], path="Asm/Sub/B1")
    sub_bolt2 = _node("sub_b2", "M6_Screw", [24, 40, -10], [30, 52, -4], path="Asm/Sub/B2")
    door = _node("door", "Access_Door", [-120, 10, 76], [120, 90, 82])
    units = [base, sub_root, sub_bolt1, sub_bolt2, door]
    joints = [
        JointSpec(joint_id="j1", kind="bolt", fastener_unit_id="sub_b1", part_no="M6_Screw", host_unit_id="sub_brkt"),
        JointSpec(joint_id="j2", kind="bolt", fastener_unit_id="sub_b2", part_no="M6_Screw", host_unit_id="sub_brkt"),
    ]
    units_ord, ctx = _get_cached_solver_context(units, tmp_path, "mt_sub_hash", {}, 2.0, "+Y")
    id_to_idx = {u.id: i for i, u in enumerate(units_ord)}
    holders = [set() for _ in units_ord]
    holders[id_to_idx["sub_brkt"]] = {id_to_idx["base"]}
    holders[id_to_idx["sub_b1"]] = {id_to_idx["sub_brkt"]}
    holders[id_to_idx["sub_b2"]] = {id_to_idx["sub_brkt"]}
    holders[id_to_idx["door"]] = {id_to_idx["base"]}
    tiers = [0] * len(units_ord)
    tiers[id_to_idx["sub_brkt"]] = 2
    tiers[id_to_idx["sub_b1"]] = 3
    tiers[id_to_idx["sub_b2"]] = 3
    tiers[id_to_idx["door"]] = 5

    mt = build_mounting_tree(units_ord, ctx, id_to_idx["base"], holders, joints=joints)
    plans, stations = extract_hierarchical_subassembly_plans(units_ord, ctx, mt, tiers, joints=joints)
    assert len(plans) == 1
    assert set(plans[0]["unit_ids"]) == {"sub_brkt", "sub_b1", "sub_b2"}
    assert stations[id_to_idx["sub_brkt"]] == "Subassembly bench"
    assert stations[id_to_idx["door"]] == "Final assembly"

    steps = solve_mounting_tree_sequence("mounting_tree_dfs", units_ord, ctx, mt, holders, joints=joints)
    assert any(st.get("station") == "Subassembly bench" for st in steps)


def test_simulation_auto_repair_in_auto_record_and_floating_flag(tmp_path: Path):
    fhash = "sim_loop_01"
    base = _node("base", "BasePlate", [-50, 0, -50], [50, 10, 50], mesh_id="base")
    # Floating upper block (no support at all) + grounded block
    block = _node("blk", "CoreBlock", [-20, 10, -20], [20, 30, 20], mesh_id="blk")
    floater = _node("flt", "FloatingPart", [-10, 80, -10], [10, 95, 10], mesh_id="flt")
    nodes = [base, block, floater]
    glbs = {}
    for nd in nodes:
        glbs[nd.id] = f"{nd.id}.glb"
        _write_box_glb(tmp_path, fhash, nd.id, nd.bbox.min, nd.bbox.max)

    tree = AssemblyNode(
        id="root",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="subassembly",
        transform=list(_ID4),
        children=nodes,
    )
    out = generate_auto_recorded_sequence(
        tree,
        tmp_path,
        fhash,
        glbs,
        existing_steps=[],
        mode="full",
        min_parts_per_step=1,
        max_parts_per_step=2,
        settings=ProjectSettings(sequence_strategy="bottom_up"),
        strategy="bottom_up",
    )
    assert out["steps"]
    # Verify floating part flagged for fixture/temporary support when no physical support exists
    flt_steps = [st for st in out["steps"] if any(sp["unit_id"] == "flt" for sp in st["parts"])]
    assert flt_steps
    assert flt_steps[0].get("requires_loose_fit") is True or "support" in (flt_steps[0].get("gate_check") or "").lower()


def test_one_shot_learning_generalizes_only_when_three_or_more_matches(tmp_path: Path):
    # 3 bearing-shaft pairs across a linear frame
    nodes = [_node("base", "Base", [-200, 0, -80], [200, 10, 80])]
    for i in range(3):
        x0 = -120 + i * 100
        nodes.append(_node(f"sh_{i}", "Drive_Shaft", [x0 - 30, 20, -5], [x0 + 30, 30, 5], path=f"Asm/S{i}"))
        nodes.append(_node(f"br_{i}", "Roller_Bearing", [x0 - 5, 10, -15], [x0 + 5, 40, 15], path=f"Asm/B{i}"))
    units_ord, ctx = _get_cached_solver_context(nodes, tmp_path, "learn_hash", {}, 2.0, "+Y")

    # Raw had shafts before bearings; user manually moves br_0 before sh_0
    def _sp(uid: str, pno: str) -> StepPart:
        return StepPart(
            unit_id=uid, leaf_ids=[uid], part_no=pno, step_name=pno, node_type="part",
            center=[0, 0, 0], remove_dir=[0, 1, 0], explode_dist=30.0,
        )

    raw_steps = [
        AssemblyStep(step_number=1, title="S1", notes="", bom=[], parts=[_sp("base", "Base")]),
        AssemblyStep(step_number=2, title="S2", notes="", bom=[], parts=[_sp("sh_0", "Drive_Shaft"), _sp("sh_1", "Drive_Shaft"), _sp("sh_2", "Drive_Shaft")]),
        AssemblyStep(step_number=3, title="S3", notes="", bom=[], parts=[_sp("br_0", "Roller_Bearing"), _sp("br_1", "Roller_Bearing"), _sp("br_2", "Roller_Bearing")]),
    ]
    final_steps = [
        AssemblyStep(step_number=1, title="S1", notes="", bom=[], parts=[_sp("base", "Base")]),
        AssemblyStep(step_number=2, title="S2", notes="", bom=[], parts=[_sp("br_0", "Roller_Bearing")]),
        AssemblyStep(step_number=3, title="S3", notes="", bom=[], parts=[_sp("sh_0", "Drive_Shaft"), _sp("sh_1", "Drive_Shaft"), _sp("sh_2", "Drive_Shaft")]),
        AssemblyStep(step_number=4, title="S4", notes="", bom=[], parts=[_sp("br_1", "Roller_Bearing"), _sp("br_2", "Roller_Bearing")]),
    ]
    flips = extract_reorder_pairs(raw_steps, final_steps)
    assert ("br_0", "sh_0") in flips

    rules = learn_rules_from_correction(
        raw_steps,
        final_steps,
        units_ord,
        ctx,
        settings=ProjectSettings(),
        min_matches=3,
        cache_dir=tmp_path,
    )
    learned_pairs = {(r.a_part_or_unit, r.b_part_or_unit) for r in rules}
    assert ("br_0", "sh_0") in learned_pairs
    assert ("br_1", "sh_1") in learned_pairs
    assert ("br_2", "sh_2") in learned_pairs

    # Threshold guard: with min_matches=4, 3 pairs must NOT trigger generalization
    none_rules = learn_rules_from_correction(
        raw_steps,
        final_steps,
        units_ord,
        ctx,
        settings=ProjectSettings(),
        min_matches=4,
    )
    assert none_rules == []


def test_cancel_aborts_auto_record_and_auto_fix_immediately(tmp_path: Path):
    import pytest
    import time

    nodes = [_node("base", "Base", [0, 0, 0], [120, 10, 120])]
    for i in range(12):
        nodes.append(_node(f"p_{i}", f"Part_{i}", [10 + (i % 4) * 25, 10, 10 + (i // 4) * 25], [25 + (i % 4) * 25, 30, 25 + (i // 4) * 25]))
    tree = AssemblyNode(
        id="root", instance_name="Root", step_name="Root", part_no="Root",
        instance_path="Root", node_type="subassembly", transform=list(_ID4), children=nodes,
    )

    calls = {"n": 0}

    def _cancel_after_few() -> bool:
        calls["n"] += 1
        return calls["n"] >= 4

    t0 = time.perf_counter()
    with pytest.raises(RuntimeError, match="(?i)cancel"):
        generate_auto_recorded_sequence(
            tree, tmp_path, "cancel_rec", {}, existing_steps=[], mode="full",
            settings=ProjectSettings(sequence_strategy="auto"),
            cancel_check=_cancel_after_few,
        )
    assert (time.perf_counter() - t0) < 2.0

    steps = [
        AssemblyStep(
            step_number=1, title="S1", notes="", bom=[],
            parts=[
                StepPart(
                    unit_id=nd.id, leaf_ids=[nd.id], part_no=nd.part_no, step_name=nd.step_name,
                    node_type="part", center=[0, 0, 0], remove_dir=[0, 1, 0], explode_dist=30.0,
                )
                for nd in nodes
            ],
        )
    ]
    fix_calls = {"n": 0}

    def _cancel_fix() -> bool:
        fix_calls["n"] += 1
        return fix_calls["n"] >= 3

    t1 = time.perf_counter()
    with pytest.raises(RuntimeError, match="(?i)cancel"):
        diagnose_and_fix_sequence(
            tree, tmp_path, "cancel_fix", {}, steps,
            settings=ProjectSettings(), cancel_check=_cancel_fix,
        )
    assert (time.perf_counter() - t1) < 2.0


def test_auto_fix_job_endpoint_returns_result(tmp_path: Path, monkeypatch):
    import time
    from fastapi.testclient import TestClient
    import app.main as app_main
    from app.models import ImportResult, ModelChecks

    fhash = "fixjob_000001"
    base = _node("base", "Base", [0, 0, 0], [100, 10, 100])
    top = _node("top", "Top", [20, 10, 20], [40, 30, 40])
    tree = AssemblyNode(
        id="root", instance_name="Root", step_name="Root", part_no="Root",
        instance_path="Root", node_type="subassembly", transform=list(_ID4), children=[base, top],
    )
    steps = [
        AssemblyStep(
            step_number=1, title="S1", notes="", bom=[],
            parts=[
                StepPart(unit_id="base", leaf_ids=["base"], part_no="Base", step_name="Base", node_type="part", center=[50, 5, 50], remove_dir=[0, -1, 0], explode_dist=30.0),
                StepPart(unit_id="top", leaf_ids=["top"], part_no="Top", step_name="Top", node_type="part", center=[30, 20, 30], remove_dir=[0, -1, 0], explode_dist=30.0),
            ],
        )
    ]
    fake_res = ImportResult(
        file_hash=fhash, filename="fix.step", assembly_name="Fix", total_instances=2, unique_parts=2,
        subassembly_count=0, tree=tree, top_level_bom=[], flat_bom=[], subassemblies=[], steps=steps,
        settings=ProjectSettings(), checks=ModelChecks(), glb_files={},
    )
    monkeypatch.setattr(app_main, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(app_main, "_load_raw_cached_result", lambda _fh: fake_res)
    monkeypatch.setattr(app_main, "_load_cached_result", lambda _fh: fake_res)
    monkeypatch.setattr(app_main, "_hydrate_project_result", lambda raw, _p: raw)

    client = TestClient(app_main.app)
    resp = client.post(f"/api/project/{fhash}/auto-fix-job", json={"steps": [s.model_dump() for s in steps]})
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    for _ in range(40):
        jr = client.get(f"/api/jobs/{job_id}").json()
        if jr["status"] == "done":
            break
        time.sleep(0.05)
    assert jr["status"] == "done"
    res_out = client.get(f"/api/jobs/{job_id}/auto-fix-result")
    assert res_out.status_code == 200
    assert "steps" in res_out.json()

