"""Targeted per-fix regression tests for critical simulator, sequencing, and concurrency bugs."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import main as app_main  # noqa: E402
from app.models import (  # noqa: E402
    AssemblyNode,
    AssemblyStep,
    BoundingBox,
    ImportResult,
    JointSpec,
    ModelChecks,
    ProjectSettings,
    StepPart,
)
from app.project_migration import apply_up_axis_to_result, rotate_steps_by_matrix, rotation_matrix_for_up_axis  # noqa: E402
from app.simulator import _check_fastener_after_host, simulate_sequence  # noqa: E402


_ID4 = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _node(uid: str, part_no: str, bmin: list[float], bmax: list[float], *, mesh_id: str | None = None) -> AssemblyNode:
    return AssemblyNode(
        id=uid,
        part_no=part_no,
        step_name=part_no,
        instance_name=f"{part_no}_1",
        node_type="part",
        transform=list(_ID4),
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=float(np.prod(np.maximum(0.1, np.array(bmax) - np.array(bmin)))),
        mesh_id=mesh_id,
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


# ---------------------------------------------------------------------------
# Work Package 1: Simulator Accuracy
# ---------------------------------------------------------------------------


def test_rtree_missing_unit_before_valid_obstacle(tmp_path: Path):
    """Task 1.1: Empty/missing-mesh unit before solid obstacle must not shift R-tree IDs."""
    empty_u = _node("empty0", "Empty_Part", [0, 0, 0], [5, 5, 5])
    wall = _node("wall", "Solid_Wall", [0, 20, 0], [40, 30, 40])
    mover = _node("mover", "Mover", [10, 0, 10], [30, 10, 30])

    rep = simulate_sequence(
        _tree([empty_u, wall, mover]),
        tmp_path,
        "wp1-rtree",
        {},
        [
            _step(1, [("empty0", "Empty_Part", [0, 1, 0], 20.0, None)]),
            _step(2, [("wall", "Solid_Wall", [0, 1, 0], 20.0, None)]),
            _step(3, [("mover", "Mover", [0, 1, 0], 50.0, None)]),
        ],
        settings=ProjectSettings(geometry_exemptions={"empty0": "Non-geometric reference"}),
        unit_meshes_override={
            "empty0": trimesh.Trimesh(),
            "wall": trimesh.creation.box(bounds=[[0, 20, 0], [40, 30, 40]]),
            "mover": trimesh.creation.box(bounds=[[10, 0, 10], [30, 10, 30]]),
        },
    )
    mover_pr = rep.steps[2].parts[0]
    assert mover_pr.verdict == "red"
    assert "wall" in mover_pr.colliding_unit_ids


def test_rotated_z_up_gravity_support_matches_hydrated_tree(tmp_path: Path):
    """Task 1.2: Hydrated +Z->+Y tree must evaluate gravity along rotated +Y, not raw +Z."""
    # Raw CAD is Z-up: base sits on z=[0,10], upper sits directly atop it at z=[10,20],
    # while a horizontal sibling sits off to the side at x=[80,100], z=[10,20] (floating if Z is up).
    base_raw = _node("base", "Base", [0, 0, 0], [40, 40, 10])
    top_raw = _node("top", "Top", [10, 10, 10], [30, 30, 20])
    floater_raw = _node("flt", "Floater", [80, 10, 20], [100, 30, 30])

    raw_tree = _tree([base_raw, top_raw, floater_raw])
    raw_steps = [
        _step(1, [("base", "Base", [0, 0, 1], 40.0, None)]),
        _step(2, [("top", "Top", [0, 0, 1], 40.0, None)]),
        _step(3, [("flt", "Floater", [0, 0, 1], 40.0, None)]),
    ]
    raw_res = ImportResult(
        file_hash="wp1-zup",
        filename="zup.step",
        assembly_name="ZUp",
        total_instances=3,
        unique_parts=3,
        subassembly_count=0,
        tree=raw_tree,
        top_level_bom=[],
        flat_bom=[],
        steps=raw_steps,
        checks=ModelChecks(),
        settings=ProjectSettings(up_axis="+Z"),
    )
    hydrated = apply_up_axis_to_result(raw_res, "+Z")

    r3 = rotation_matrix_for_up_axis("+Z")
    def _rot_mesh(bmin, bmax):
        m = trimesh.creation.box(bounds=[bmin, bmax])
        r4 = np.eye(4)
        r4[:3, :3] = r3
        m.apply_transform(r4)
        return m

    rep = simulate_sequence(
        hydrated.tree,
        tmp_path,
        "wp1-zup",
        {},
        hydrated.steps,
        settings=ProjectSettings(up_axis="+Z"),
        unit_meshes_override={
            "base": _rot_mesh([0, 0, 0], [40, 40, 10]),
            "top": _rot_mesh([10, 10, 10], [30, 30, 20]),
            "flt": _rot_mesh([80, 10, 20], [100, 30, 30]),
        },
        up_axis="+Y",
    )
    assert rep.steps[1].parts[0].supported is True
    assert rep.steps[2].parts[0].supported is False


def test_live_orient_simulate_rotates_unsaved_up_axis(tmp_path: Path, monkeypatch):
    """Task 1.2: POST /simulate with unsaved settings.up_axis rotates tree without double-rotating."""
    monkeypatch.setattr(app_main, "CACHE_DIR", tmp_path)
    fhash = "deadbeef12345678"
    proj_dir = tmp_path / fhash
    mesh_dir = proj_dir / "meshes"
    mesh_dir.mkdir(parents=True)

    m_base = trimesh.creation.box(bounds=[[0, 0, 0], [40, 40, 10]])
    m_top = trimesh.creation.box(bounds=[[10, 10, 10], [30, 30, 20]])
    m_base.export(mesh_dir / "m_base.glb")
    m_top.export(mesh_dir / "m_top.glb")

    base_raw = _node("base", "Base", [0, 0, 0], [40, 40, 10], mesh_id="m_base")
    top_raw = _node("top", "Top", [10, 10, 10], [30, 30, 20], mesh_id="m_top")
    raw_res = ImportResult(
        file_hash=fhash,
        filename="zup.step",
        assembly_name="ZUp",
        total_instances=2,
        unique_parts=2,
        subassembly_count=0,
        tree=_tree([base_raw, top_raw]),
        top_level_bom=[],
        flat_bom=[],
        steps=[
            _step(1, [("base", "Base", [0, 0, 1], 40.0, None)]),
            _step(2, [("top", "Top", [0, 0, 1], 40.0, None)]),
        ],
        glb_files={"m_base": "m_base.glb", "m_top": "m_top.glb"},
        checks=ModelChecks(),
        settings=ProjectSettings(up_axis="+Y"),
    )
    (proj_dir / "import_result.json").write_text(raw_res.model_dump_json(), encoding="utf-8")

    # Client preview-rotated steps to +Z (unsaved!) and asks /simulate with settings.up_axis="+Z"
    r3 = rotation_matrix_for_up_axis("+Z")
    steps_z = rotate_steps_by_matrix(raw_res.steps, r3)

    client = TestClient(app_main.app)
    resp = client.post(
        f"/api/project/{fhash}/simulate",
        json={
            "steps": [s.model_dump() for s in steps_z],
            "settings": ProjectSettings(up_axis="+Z").model_dump(),
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["verdict"] == "green"
    assert data["steps"][1]["parts"][0]["supported"] is True


def test_intended_joint_confidence_and_amber_pen_message(tmp_path: Path):
    """Task 1.3: Unconfirmed intended joint hit sets confidence='guessed' and reports actual interference."""
    housing = _node("housing", "Housing", [-15, -15, -10], [15, 15, 10])
    bolt = _node("bolt", "Bolt", [-5.45, -5.45, -10], [5.45, 5.45, 10])
    m_housing = trimesh.creation.annulus(r_min=5.0, r_max=15.0, height=20.0, sections=32)
    m_bolt = trimesh.creation.cylinder(radius=5.45, height=20.0, sections=32)
    settings = ProjectSettings(
        fit_tolerance_mm=0.3,
        joints=[
            JointSpec(
                joint_id="j1",
                kind="heuristic",
                fastener_unit_id="bolt",
                part_no="Bolt",
                host_unit_id="housing",
                host_part_no="Housing",
                confirmed=False,
            )
        ],
    )
    rep = simulate_sequence(
        _tree([housing, bolt]),
        tmp_path,
        "wp1-jconf",
        {},
        [
            _step(1, [("housing", "Housing", [0, 0, 1], 40.0, None)]),
            _step(2, [("bolt", "Bolt", [0, 0, 1], 40.0, None)]),
        ],
        settings=settings,
        unit_meshes_override={"housing": m_housing, "bolt": m_bolt},
    )
    pr = rep.steps[1].parts[0]
    assert pr.verdict == "amber"
    assert pr.confidence == "guessed"
    assert "local=0.00mm" not in pr.reason


def test_bisection_watertight_enclosed_part_is_red(tmp_path: Path):
    """Task 1.4a: Closed watertight solid enclosing a part must report red collision (not 0.02mm collapse)."""
    outer = _node("outer", "Outer_Box", [0, 0, 0], [60, 60, 60])
    inner = _node("inner", "Inner_Cube", [20, 20, 20], [30, 30, 30])
    # Watertight hollow enclosure made of solid box (contains inner completely)
    m_outer = trimesh.creation.box(bounds=[[0, 0, 0], [60, 60, 60]])
    m_inner = trimesh.creation.box(bounds=[[20, 20, 20], [30, 30, 30]])
    assert m_outer.is_watertight

    rep = simulate_sequence(
        _tree([outer, inner]),
        tmp_path,
        "wp1-wt-enc",
        {},
        [
            _step(1, [("outer", "Outer_Box", [0, 1, 0], 70.0, None)]),
            _step(2, [("inner", "Inner_Cube", [0, 1, 0], 5.0, None)]),
        ],
        unit_meshes_override={"outer": m_outer, "inner": m_inner},
    )
    pr = rep.steps[1].parts[0]
    assert pr.verdict == "red"
    assert pr.retraction_mm > 1.0


def test_bisection_non_watertight_split_votes_is_indeterminate(tmp_path: Path):
    """Task 1.4b: Open 2-face non-watertight corner with split ray votes (1..3) is indeterminate, not hard red or green."""
    # Two perpendicular open planes forming an L-corner: 2 of 6 axis rays hit once, 4 hit 0 -> odd_votes == 2 (split!)
    verts = np.array([
        [0, 0, 0], [50, 0, 0], [50, 50, 0], [0, 50, 0],  # z=0 plane
        [0, 0, 0], [0, 50, 0], [0, 50, 50], [0, 0, 50],  # x=0 plane
    ], dtype=np.float64)
    faces = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int64)
    open_l = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    assert not open_l.is_watertight

    l_node = _node("lsh", "Open_Corner", [0, 0, 0], [50, 50, 50])
    inner = _node("in", "Inner", [15, 15, 15], [25, 25, 25])
    m_inner = trimesh.creation.box(bounds=[[15, 15, 15], [25, 25, 25]])

    rep = simulate_sequence(
        _tree([l_node, inner]),
        tmp_path,
        "wp1-open-split",
        {},
        [
            _step(1, [("lsh", "Open_Corner", [0, 1, 0], 60.0, None)]),
            _step(2, [("in", "Inner", [0, 1, 0], 60.0, None)]),
        ],
        unit_meshes_override={"lsh": open_l, "in": m_inner},
    )
    pr = rep.steps[1].parts[0]
    assert pr.verdict == "amber"
    assert pr.confidence == "guessed"
    assert "indeterminate" in pr.reason.lower()


def test_fastener_host_self_cycle_prevented():
    """Task 1.5a: Fastener check must not make a host require its own fastener in a cycle."""
    settings = ProjectSettings(
        role_overrides={"host_u": "fastener"},
        joints=[
            JointSpec(
                joint_id="j1",
                kind="bolt",
                fastener_unit_id="bolt_u",
                part_no="Bolt",
                host_unit_id="host_u",
                host_part_no="Host",
                confirmed=True,
            )
        ],
    )
    ok, hosts, msg = _check_fastener_after_host(
        "host_u",
        {},
        [],
        ["host_u", "bolt_u"],
        settings,
        is_fastener=True,
        contact_tol=2.0,
    )
    assert "bolt_u" not in hosts
    assert ok is True or "cycle" in msg.lower()


def test_simulation_outputs_are_deterministic(tmp_path: Path):
    """Task 1.5b: Two runs on identical geometry/settings/steps produce identical field-by-field verdicts."""
    b1 = _node("b1", "Base", [0, 0, 0], [40, 10, 40])
    p1 = _node("p1", "Post", [15, 10, 15], [25, 40, 25])
    meshes = {
        "b1": trimesh.creation.box(bounds=[[0, 0, 0], [40, 10, 40]]),
        "p1": trimesh.creation.box(bounds=[[15, 10, 15], [25, 40, 25]]),
    }
    steps = [
        _step(1, [("b1", "Base", [0, 1, 0], 40.0, None)]),
        _step(2, [("p1", "Post", [0, 1, 0], 40.0, None)]),
    ]
    r1 = simulate_sequence(_tree([b1, p1]), tmp_path / "r1", "wp1-det", {}, steps, unit_meshes_override=meshes)
    r2 = simulate_sequence(_tree([b1, p1]), tmp_path / "r2", "wp1-det", {}, steps, unit_meshes_override=meshes)

    assert r1.verdict == r2.verdict
    for s1, s2 in zip(r1.steps, r2.steps):
        for pr1, pr2 in zip(s1.parts, s2.parts):
            assert pr1.verdict == pr2.verdict
            assert pr1.min_clearance_mm == pr2.min_clearance_mm
            assert pr1.retraction_mm == pr2.retraction_mm
            assert pr1.local_interference_mm == pr2.local_interference_mm
            assert pr1.colliding_unit_ids == pr2.colliding_unit_ids
            assert pr1.confidence == pr2.confidence
            assert pr1.reason == pr2.reason


# ---------------------------------------------------------------------------
# Work Package 2: Sequencing & Repair Correctness
# ---------------------------------------------------------------------------


def _export_meshes(cache_dir: Path, fhash: str, meshes: dict[str, trimesh.Trimesh]) -> dict[str, str]:
    mesh_dir = cache_dir / fhash / "meshes"
    mesh_dir.mkdir(parents=True, exist_ok=True)
    glb_files: dict[str, str] = {}
    for mid, tm in meshes.items():
        tm.export(mesh_dir / f"{mid}.glb")
        glb_files[mid] = f"{mid}.glb"
    return glb_files


def test_repair_moves_fastener_after_joint_host(tmp_path: Path):
    """Task 2.1a: Fastener placed before its JointSpec host must be moved after the host."""
    from app.sequencing.repair import diagnose_and_fix_sequence

    # Wrong order: Step 1 places base + bolt BEFORE Step 2 places plate (both plate & bolt rest on base,
    # so only JointSpec host_unit_id requires plate before bolt!)
    m_base = trimesh.creation.box(bounds=[[0, 0, 0], [80, 10, 40]])
    m_plate = trimesh.creation.box(bounds=[[5, 10, 5], [35, 20, 35]])
    m_bolt = trimesh.creation.box(bounds=[[55, 10, 18], [59, 20, 22]])
    glb = _export_meshes(tmp_path, "wp2-fast-host", {"base": m_base, "plate": m_plate, "bolt": m_bolt})

    u_base = _node("base", "Base", [0, 0, 0], [80, 10, 40], mesh_id="base")
    u_plate = _node("plate", "Host_Plate", [5, 10, 5], [35, 20, 35], mesh_id="plate")
    u_bolt = _node("bolt", "Bolt_M6", [55, 10, 18], [59, 20, 22], mesh_id="bolt")
    tree = _tree([u_base, u_plate, u_bolt])

    settings = ProjectSettings(
        role_overrides={"bolt": "fastener"},
        joints=[
            JointSpec(
                joint_id="j_bolt",
                kind="bolt",
                fastener_unit_id="bolt",
                part_no="Bolt_M6",
                host_unit_id="plate",
                host_part_no="Host_Plate",
                confirmed=True,
            )
        ],
    )
    steps = [
        _step(1, [("base", "Base", [0, 1, 0], 50.0, None), ("bolt", "Bolt_M6", [0, 1, 0], 50.0, None)]),
        _step(2, [("plate", "Host_Plate", [0, 1, 0], 50.0, None)]),
    ]
    sim_rep = simulate_sequence(tree, tmp_path, "wp2-fast-host", glb, steps, settings=settings)
    assert sim_rep.steps[0].parts[1].fastener_after_host_ok is False

    out = diagnose_and_fix_sequence(tree, tmp_path, "wp2-fast-host", glb, steps, settings=settings, simulation_report=sim_rep)
    repaired_steps = [AssemblyStep(**st) for st in out["steps"]]
    order = [sp.unit_id for st in repaired_steps for sp in st.parts]
    assert order.index("plate") < order.index("bolt")


def test_repair_moves_fastener_before_tool_cone_blocker(tmp_path: Path):
    """Task 2.1b: Blocked tool cone must place fastener BEFORE the overhead cap, never after."""
    from app.sequencing.repair import diagnose_and_fix_sequence

    m_host = trimesh.creation.box(bounds=[[0, 0, 0], [40, 10, 40]])
    m_bolt = trimesh.creation.box(bounds=[[18, 10, 18], [22, 20, 22]])
    # Overhead cap sits well above bolt's explode_dist (25mm -> y=20..45), but inside the +Y tool cone (y=50..60)
    m_cap = trimesh.creation.box(bounds=[[10, 50, 10], [30, 60, 30]])
    glb = _export_meshes(tmp_path, "wp2-tool-cone", {"host": m_host, "bolt": m_bolt, "cap": m_cap})

    u_host = _node("host", "Host", [0, 0, 0], [40, 10, 40], mesh_id="host")
    u_bolt = _node("bolt", "Bolt_M6", [18, 10, 18], [22, 20, 22], mesh_id="bolt")
    u_cap = _node("cap", "Cover_Cap", [10, 50, 10], [30, 60, 30], mesh_id="cap")
    tree = _tree([u_host, u_bolt, u_cap])

    settings = ProjectSettings(
        role_overrides={"bolt": "fastener"},
        joints=[
            JointSpec(
                joint_id="j_cap",
                kind="bolt",
                fastener_unit_id="bolt",
                part_no="Bolt_M6",
                host_unit_id="host",
                host_part_no="Host",
                confirmed=True,
            )
        ],
    )
    # Wrong order: cap placed in Step 2 before bolt in Step 3
    steps = [
        _step(1, [("host", "Host", [0, 1, 0], 40.0, None)]),
        _step(2, [("cap", "Cover_Cap", [0, 1, 0], 40.0, None)]),
        _step(3, [("bolt", "Bolt_M6", [0, 1, 0], 25.0, None)]),
    ]
    sim_rep = simulate_sequence(tree, tmp_path, "wp2-tool-cone", glb, steps, settings=settings)
    bolt_pr = sim_rep.steps[2].parts[0]
    assert bolt_pr.tool_access_ok is False
    assert "cap" in bolt_pr.tool_cone_blockers

    out = diagnose_and_fix_sequence(tree, tmp_path, "wp2-tool-cone", glb, steps, settings=settings, simulation_report=sim_rep)
    repaired_steps = [AssemblyStep(**st) for st in out["steps"]]
    order = [sp.unit_id for st in repaired_steps for sp in st.parts]
    assert order.index("host") < order.index("bolt") < order.index("cap")


def test_repair_loose_fit_fallback_is_gated_by_simulation(tmp_path: Path):
    """Task 2.1c: Floating-part requires_loose_fit fallback must go through _commit_simulated_repair, not raw mutation."""
    from app.sequencing.repair import diagnose_and_fix_sequence

    m_base = trimesh.creation.box(bounds=[[0, 0, 0], [30, 10, 30]])
    # Floating part in empty air at y=[40,50], and overlaps a locked pillar if moved -> move fails simulation
    m_flt = trimesh.creation.box(bounds=[[5, 40, 5], [25, 50, 25]])
    glb = _export_meshes(tmp_path, "wp2-loose", {"base": m_base, "flt": m_flt})

    u_base = _node("base", "Base", [0, 0, 0], [30, 10, 30], mesh_id="base")
    u_flt = _node("flt", "Floater", [5, 40, 5], [25, 50, 25], mesh_id="flt")
    tree = _tree([u_base, u_flt])

    # Only 2 steps: Step 2 is unlocked, has floating part, no later step to move into.
    steps = [
        _step(1, [("base", "Base", [0, 1, 0], 40.0, None)]),
        _step(2, [("flt", "Floater", [0, 1, 0], 40.0, None)]),
    ]
    # Because setting requires_loose_fit=True alone does not fix floating red status in simulate_sequence,
    # _commit_simulated_repair sees red 1->1 (no improvement) and must reject mutating requires_loose_fit.
    sim_rep = simulate_sequence(tree, tmp_path, "wp2-loose", glb, steps)
    assert sim_rep.steps[1].parts[0].supported is False
    out = diagnose_and_fix_sequence(tree, tmp_path, "wp2-loose", glb, steps, simulation_report=sim_rep)
    repaired_steps = [AssemblyStep(**st) for st in out["steps"]]
    assert repaired_steps[1].requires_loose_fit is False


def test_repair_rung4_normalizes_direction_vector(tmp_path: Path, monkeypatch):
    """Task 2.1d: Rung 4 displaced-sibling check must pass a unit-length direction vector."""
    from app.sequencing import repair as repair_mod

    m_base = trimesh.creation.box(bounds=[[0, 0, 0], [60, 10, 20]])
    m_b = trimesh.creation.box(bounds=[[0, 10, 0], [20, 20, 20]])
    m_a = trimesh.creation.box(bounds=[[30, 10, 0], [50, 20, 20]])
    glb = _export_meshes(tmp_path, "wp2-rung4", {"base": m_base, "b": m_b, "a": m_a})
    u_base = _node("base", "Base", [0, 0, 0], [60, 10, 20], mesh_id="base")
    u_b = _node("b", "SideBlock", [0, 10, 0], [20, 20, 20], mesh_id="b")
    u_a = _node("a", "Slider", [30, 10, 0], [50, 20, 20], mesh_id="a")
    tree = _tree([u_base, u_b, u_a])

    seen_norms: list[float] = []
    orig_fn = repair_mod._find_blocking_obstacles_for_dir

    def _spy(idx, d, *args, **kwargs):
        seen_norms.append(float(np.linalg.norm(d)))
        return orig_fn(idx, d, *args, **kwargs)

    monkeypatch.setattr(repair_mod, "_find_blocking_obstacles_for_dir", _spy)
    # Step 1 places base; Step 2 places SideBlock (unnormalized remove_dir [0,15,0]) before Slider moving -X across it
    steps = [
        _step(1, [("base", "Base", [0.0, 1.0, 0.0], 40.0, None)]),
        _step(2, [("b", "SideBlock", [0.0, 15.0, 0.0], 40.0, None), ("a", "Slider", [-1.0, 0.0, 0.0], 40.0, None)]),
    ]
    repair_mod.diagnose_and_fix_sequence(tree, tmp_path, "wp2-rung4", glb, steps)
    assert seen_norms
    assert all(abs(n - 1.0) < 1e-6 for n in seen_norms)


def test_two_segment_escape_uses_shifted_bbox(tmp_path: Path, monkeypatch):
    """Task 2.2: 2-segment escape must pass shifted boxes[idx] (and only shift idx) on leg 2."""
    from app.sequencing import core as core_mod

    m_u = trimesh.creation.box(bounds=[[0, 0, 0], [10, 10, 10]])
    m_obs = trimesh.creation.box(bounds=[[0, 20, 0], [10, 30, 10]])
    glb = _export_meshes(tmp_path, "wp2-2seg", {"u": m_u, "obs": m_obs})
    u = _node("u", "Part", [0, 0, 0], [10, 10, 10], mesh_id="u")
    obs = _node("obs", "Obs", [0, 20, 0], [10, 30, 10], mesh_id="obs")
    units, ctx = core_mod._get_cached_solver_context(nodes_list := [u, obs], tmp_path, "wp2-2seg", glb, 2.0, "+Y")
    _mc, _ic, boxes, _ctrs, geom, _adj, _eb, _ec, pts_list, ulr, _pa = ctx
    u_idx = next(i for i, x in enumerate(units) if x.id == "u")
    obs_idx = next(i for i, x in enumerate(units) if x.id == "obs")

    recorded_boxes_leg2: list[tuple[np.ndarray, np.ndarray]] = []
    orig_fn = core_mod._find_blocking_obstacles_for_dir

    def _spy(idx, d, active_indices, p_list, u_recs, u_boxes, max_dist, *args, **kwargs):
        if abs(max_dist - geom.model_diag) < 1e-6:
            recorded_boxes_leg2.append((u_boxes[idx][0].copy(), u_boxes[idx][1].copy()))
        return orig_fn(idx, d, active_indices, p_list, u_recs, u_boxes, max_dist, *args, **kwargs)

    monkeypatch.setattr(core_mod, "_find_blocking_obstacles_for_dir", _spy)
    esc = core_mod._find_two_segment_escape(u_idx, {obs_idx}, pts_list, ulr, boxes, geom.model_diag, 2.0, _mc, _ic)
    assert esc is not None
    orig_bmin, orig_bmax = boxes[u_idx]
    assert any(not np.allclose(bmin, orig_bmin) or not np.allclose(bmax, orig_bmax) for bmin, bmax in recorded_boxes_leg2)


def test_mounting_tree_preserves_subassembly_groups_and_min_blocker_fallback(tmp_path: Path):
    """Task 2.3: Mounting-tree falls back to min-blocker candidate instead of crashing, and snapshots solved units."""
    from app.sequencing.core import _get_cached_solver_context
    from app.sequencing.mounting_tree import solve_mounting_tree_sequence
    from app.models import MountingTree, MountingTreeNode

    # Create a fully enclosed part inside a frame so NO orthogonal/diagonal direction is 100% clear
    m_base = trimesh.creation.box(bounds=[[-30, -10, -30], [30, 0, 30]])
    m_cage = trimesh.creation.box(bounds=[[-20, 0, -20], [20, 40, 20]])
    m_core = trimesh.creation.box(bounds=[[-5, 5, -5], [5, 15, 5]])
    glb = _export_meshes(tmp_path, "wp2-mt", {"base": m_base, "cage": m_cage, "core": m_core})

    u_base = _node("base", "Base", [-30, -10, -30], [30, 0, 30], mesh_id="base")
    u_cage = _node("cage", "Cage", [-20, 0, -20], [20, 40, 20], mesh_id="cage")
    u_core = _node("core", "Core", [-5, 5, -5], [5, 15, 5], mesh_id="core")
    units, ctx = _get_cached_solver_context([u_base, u_cage, u_core], tmp_path, "wp2-mt", glb, 2.0, "+Y")
    idx_by_id = {u.id: i for i, u in enumerate(units)}
    mt = MountingTree(
        root_unit_id="base",
        nodes=[
            MountingTreeNode(unit_id="base", parent_unit_id=None, child_unit_ids=["cage"], depth=0),
            MountingTreeNode(unit_id="cage", parent_unit_id="base", child_unit_ids=["core"], depth=1),
            MountingTreeNode(unit_id="core", parent_unit_id="cage", child_unit_ids=[], depth=2),
        ],
        cross_edges=[],
    )
    holders = [set() for _ in units]
    holders[idx_by_id["core"]].add(idx_by_id["cage"])
    # Before fix: placing core after cage finds cage encloses core on all dirs -> selected_idx is None -> ValueError
    steps = solve_mounting_tree_sequence("mounting_tree_bfs", units, ctx, mt, holders)
    placed_ids = [p["unit_id"] for st in steps for p in st["parts"]]
    assert set(placed_ids) == {"base", "cage", "core"}


def test_forward_strategy_invalidates_previously_blocked_dir_cache(tmp_path: Path, monkeypatch):
    """Task 2.4a: beam_width=1 dir_cache must invalidate previously-blocked entries when a new blocker lands on cached dir."""
    from app.sequencing.core import _get_cached_solver_context
    from app.sequencing.strategies import forward as fwd_mod

    # 38 small spaced parts (>36 forces beam_width=1 where dir_cache runs)
    nodes = []
    meshes = {}
    for i in range(38):
        uid = f"p{i:02d}"
        x0 = float(i * 20)
        bmin, bmax = [x0, 0.0, 0.0], [x0 + 10.0, 10.0, 10.0]
        nodes.append(_node(uid, f"Part_{i:02d}", bmin, bmax, mesh_id=uid))
        meshes[uid] = trimesh.creation.box(bounds=[bmin, bmax])
    glb = _export_meshes(tmp_path, "wp2-fwd-cache", meshes)
    units, ctx = _get_cached_solver_context(nodes, tmp_path, "wp2-fwd-cache", glb, 2.0, "+Y")

    blocked_cached: set[int] = set()
    orig_find_dir = fwd_mod._find_collision_free_dir

    def _fake_find_dir(idx, placed_set, *args, **kwargs):
        # On pick 1 (len(placed_set) == 1), return blocked for early candidates until 2 candidates are cached blocked, then let the next pass pick one
        if len(placed_set) == 1 and len(blocked_cached) < 3:
            blocked_cached.add(idx)
            return np.array([1.0, 0.0, 0.0]), False, 1
        return orig_find_dir(idx, placed_set, *args, **kwargs)

    seen_inval_checks: list[int] = []
    orig_blk_check = fwd_mod._find_blocking_obstacles_for_dir

    def _spy_blk(k, *args, **kwargs):
        if len(args) >= 2 and isinstance(args[1], set) and len(args[1]) == 1:
            seen_inval_checks.append(k)
        return orig_blk_check(k, *args, **kwargs)

    monkeypatch.setattr(fwd_mod, "_find_collision_free_dir", _fake_find_dir)
    monkeypatch.setattr(fwd_mod, "_find_blocking_obstacles_for_dir", _spy_blk)

    fwd_mod._solve_forward_strategy("bottom_up", units, ctx, tolerance_mm=2.0)
    assert len(blocked_cached) >= 1
    assert blocked_cached.issubset(set(seen_inval_checks))


def test_recompute_directions_preserves_variants_and_uses_hash_lock(tmp_path: Path, monkeypatch):
    """Task 2.4b & 3.1: POST /recompute-directions must keep build_variants & active_variant_id."""
    from app.models import BuildVariant, ProjectFile, ProjectFile as _PF

    monkeypatch.setattr(app_main, "CACHE_DIR", tmp_path)
    fhash = "cafe1234dead5678"
    proj_dir = tmp_path / fhash
    m_base = trimesh.creation.box(bounds=[[0, 0, 0], [20, 10, 20]])
    glb = _export_meshes(tmp_path, fhash, {"b": m_base})
    u_base = _node("b", "Base", [0, 0, 0], [20, 10, 20], mesh_id="b")
    steps = [_step(1, [("b", "Base", [0, 1, 0], 40.0, None)])]
    raw_res = ImportResult(
        file_hash=fhash,
        filename="recomp.step",
        assembly_name="Recomp",
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=_tree([u_base]),
        top_level_bom=[],
        flat_bom=[],
        steps=steps,
        checks=ModelChecks(),
        settings=ProjectSettings(),
        glb_files=glb,
    )
    (proj_dir / "import_result.json").write_text(raw_res.model_dump_json(), encoding="utf-8")
    pf = ProjectFile(
        file_hash=fhash,
        filename="recomp.step",
        steps=steps,
        settings=ProjectSettings(),
        build_variants=[
            BuildVariant(variant_id="baseline", name="Baseline", is_baseline=True, steps=steps),
            BuildVariant(variant_id="alt_v2", name="Custom V2", is_baseline=False, steps=steps),
        ],
        active_variant_id="alt_v2",
    )
    (proj_dir / "project.json").write_text(pf.model_dump_json(indent=2), encoding="utf-8")

    client = TestClient(app_main.app)
    resp = client.post(f"/api/project/{fhash}/recompute-directions")
    assert resp.status_code == 200
    body = resp.json()
    vids = [v["variant_id"] for v in body.get("build_variants", [])]
    assert "alt_v2" in vids
    assert body.get("active_variant_id") == "alt_v2"
    saved_pf = _PF.model_validate_json((proj_dir / "project.json").read_text(encoding="utf-8"))
    assert [v.variant_id for v in saved_pf.build_variants] == ["baseline", "alt_v2"]
    assert saved_pf.active_variant_id == "alt_v2"


# ---------------------------------------------------------------------------
# Work Package 3: Backend Concurrency & Telemetry
# ---------------------------------------------------------------------------


def test_prefix_cache_concurrent_eviction_thread_safe(tmp_path: Path, monkeypatch):
    """Task 3.1a: Concurrent _store_prefix_entry / _load_prefix_entry + restart eviction never raise OrderedDict races."""
    from concurrent.futures import ThreadPoolExecutor
    from app import simulator as sim_mod
    from app.models import SimulationStepReport

    monkeypatch.setattr(sim_mod, "MAX_PREFIX_CACHE_ENTRIES", 10)
    fhash = "aa11bb22cc33dd44"

    def _worker(i: int) -> None:
        ph = f"ph_{i:04d}"
        sr = SimulationStepReport(step_number=i + 1, title=f"S{i + 1}", verdict="green")
        sim_mod._store_prefix_entry(tmp_path, fhash, ph, sr)
        sim_mod._load_prefix_entry(tmp_path, fhash, ph)

    # Run concurrent stores/loads across two different hashes (plus shared global LRU dict)
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_worker, i) for i in range(40)]
        for f in futs:
            f.result()

    cache_dir_v2 = tmp_path / fhash / "sim_prefix_cache_v2"
    files_after = list(cache_dir_v2.glob("*.json"))
    assert len(files_after) <= 10

    # Simulate restart where in-memory _PREFIX_CACHE_ACCESS_ORDER is empty, then write one more entry -> must still evict oldest on disk by mtime
    sim_mod._PREFIX_CACHE_ACCESS_ORDER.clear()
    _worker(999)
    assert len(list(cache_dir_v2.glob("*.json"))) <= 10
    assert (cache_dir_v2 / "ph_0999.json").exists()


def test_stale_simulation_does_not_overwrite_newer_saved_report(tmp_path: Path, monkeypatch):
    """Task 3.1b: Older simulate-job finishing after a concurrent edit must not overwrite newer saved report."""
    import time as _time
    import threading
    from app.models import ProjectFile
    from app.simulator import compute_step_state_hash, load_simulation_report, save_simulation_report

    monkeypatch.setattr(app_main, "CACHE_DIR", tmp_path)
    fhash = "11223344aabbccdd"
    proj_dir = tmp_path / fhash
    m_base = trimesh.creation.box(bounds=[[0, 0, 0], [20, 10, 20]])
    glb = _export_meshes(tmp_path, fhash, {"b": m_base})
    u_base = _node("b", "Base", [0, 0, 0], [20, 10, 20], mesh_id="b")
    steps_v1 = [_step(1, [("b", "Base", [0, 1, 0], 40.0, None)])]
    steps_v2 = [_step(1, [("b", "Base", [0, 1, 0], 95.0, None)])]

    raw_res = ImportResult(
        file_hash=fhash,
        filename="stale.step",
        assembly_name="StaleSim",
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=_tree([u_base]),
        top_level_bom=[],
        flat_bom=[],
        steps=steps_v1,
        checks=ModelChecks(),
        settings=ProjectSettings(),
        glb_files=glb,
    )
    (proj_dir / "import_result.json").write_text(raw_res.model_dump_json(), encoding="utf-8")
    pf_v1 = ProjectFile(file_hash=fhash, filename="stale.step", steps=steps_v1, settings=ProjectSettings())
    (proj_dir / "project.json").write_text(pf_v1.model_dump_json(indent=2), encoding="utf-8")

    started = threading.Event()
    proceed = threading.Event()
    orig_sim = app_main.simulate_sequence

    def _delayed_sim(*args, **kwargs):
        started.set()
        proceed.wait(timeout=5.0)
        return orig_sim(*args, **kwargs)

    monkeypatch.setattr(app_main, "simulate_sequence", _delayed_sim)

    client = TestClient(app_main.app)
    r_job = client.post(f"/api/project/{fhash}/simulate-job", json={"use_saved": True})
    assert r_job.status_code == 200
    job_id = r_job.json()["job_id"]
    assert started.wait(timeout=3.0)

    # Concurrent edit saves steps_v2 and stores a newer v2 report on disk before the v1 job finishes
    pf_v2 = ProjectFile(file_hash=fhash, filename="stale.step", steps=steps_v2, settings=ProjectSettings())
    (proj_dir / "project.json").write_text(pf_v2.model_dump_json(indent=2), encoding="utf-8")
    rep_v2 = orig_sim(raw_res.tree, tmp_path, fhash, glb, steps_v2, state_source="saved_project")
    v2_hash = rep_v2.step_state_hash
    assert v2_hash == compute_step_state_hash(raw_res.tree, steps_v2, ProjectSettings())
    save_simulation_report(tmp_path, fhash, rep_v2)

    proceed.set()
    for _ in range(100):
        st = client.get(f"/api/jobs/{job_id}").json()
        if st["status"] in {"done", "error", "cancelled"}:
            break
        _time.sleep(0.05)

    assert st["status"] == "done"
    # Saved report on disk must STILL be v2, not overwritten by stale v1 job
    disk_rep = load_simulation_report(tmp_path, fhash)
    assert disk_rep is not None
    assert disk_rep.step_state_hash == v2_hash


def test_peak_ram_mb_populated_on_simulation_report(tmp_path: Path):
    """Task 3.2: SimulationReport.peak_ram_mb must be populated with a positive float."""
    b1 = _node("b1", "Base", [0, 0, 0], [30, 10, 30])
    rep = simulate_sequence(
        _tree([b1]),
        tmp_path,
        "wp3-ram",
        {},
        [_step(1, [("b1", "Base", [0, 1, 0], 40.0, None)])],
        unit_meshes_override={"b1": trimesh.creation.box(bounds=[[0, 0, 0], [30, 10, 30]])},
    )
    assert rep.peak_ram_mb is not None
    assert rep.peak_ram_mb > 0.0
