from __future__ import annotations

from pathlib import Path
import sys
import time

from fastapi.testclient import TestClient
import numpy as np
import pytest
import trimesh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.models import (  # noqa: E402
    AssemblyNode,
    AssemblyStep,
    BoundingBox,
    ModelChecks,
    ProjectSettings,
    RecordedSequence,
    RunSpec,
    StepPart,
)
from app.pdf_exporter import export_interactive_html, plan_sheets  # noqa: E402
from app.pdf3d_exporter import _build_cover_pdf_bytes  # noqa: E402
from app.sequence_engine import (  # noqa: E402
    _compute_kendall_tau_distance,
    _get_cached_solver_context,
    _solve_forward_strategy,
    build_precedence_dag,
    compute_manual_correction_diff,
    generate_auto_recorded_sequence,
    replay_strategy_conformance,
)
from app.simulator import simulate_sequence  # noqa: E402


def _box_node(uid: str, part_no: str, bmin: list[float], bmax: list[float]) -> AssemblyNode:
    cx = 0.5 * (bmin[0] + bmax[0])
    cy = 0.5 * (bmin[1] + bmax[1])
    cz = 0.5 * (bmin[2] + bmax[2])
    vol = max(1.0, (bmax[0] - bmin[0]) * (bmax[1] - bmin[1]) * (bmax[2] - bmin[2]))
    return AssemblyNode(
        id=uid,
        instance_name=part_no,
        step_name=part_no,
        part_no=part_no,
        instance_path=f"Asm/{part_no}",
        node_type="part",
        transform=[1, 0, 0, cx, 0, 1, 0, cy, 0, 0, 1, cz, 0, 0, 0, 1],
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=vol,
        children=[],
    )


def _step(num: int, parts: list[tuple[str, str, list[float], float]]) -> AssemblyStep:
    return AssemblyStep(
        step_number=num,
        title=f"Step {num}",
        notes="",
        bom=[],
        parts=[
            StepPart(
                unit_id=uid,
                leaf_ids=[uid],
                part_no=pno,
                step_name=pno,
                instance_path=f"Asm/{pno}",
                node_type="part",
                center=[0.0, 0.0, 0.0],
                remove_dir=rdir,
                explode_dist=edist,
                collision_checked=True,
                collision_free=True,
            )
            for uid, pno, rdir, edist in parts
        ],
    )


def _root_tree(nodes: list[AssemblyNode]) -> AssemblyNode:
    return AssemblyNode(
        id="root_p1",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-200, -200, -200], max=[200, 200, 200]),
        volume_mm3=1e6,
        children=nodes,
    )


def test_replay_strategy_conformance_honored_modified_reverted_and_diff(tmp_path: Path):
    base = _box_node("u0", "BasePlate", [0, 0, 0], [100, 10, 100])
    low = _box_node("u1", "LowBlock", [10, 10, 10], [30, 30, 30])
    high = _box_node("u2", "HighBlock", [60, 40, 60], [80, 60, 80])
    units = [base, low, high]
    _, ctx = _get_cached_solver_context(units, tmp_path, "replay_1", {}, 2.0, "+Y")
    holders = [set(), {0}, {0}]
    holds = [{1, 2}, set(), set()]
    dag = build_precedence_dag(units, holders, holds)
    settings = ProjectSettings(sequence_strategy="axial_stack")

    raw = [
        _step(1, [("u0", "BasePlate", [0, 1, 0], 40.0)]),
        _step(2, [("u1", "LowBlock", [0, 1, 0], 40.0)]),
        _step(3, [("u2", "HighBlock", [0, 1, 0], 40.0)]),
    ]
    conf0, issues0 = replay_strategy_conformance("axial_stack", raw, raw, dag, units=units, ctx=ctx, holders=holders, settings=settings)
    assert conf0 == "honored"
    assert issues0 == []

    # Manual edit swaps HighBlock ahead of LowBlock -> modified with primary-key violation
    edited = [raw[0], _step(2, [("u2", "HighBlock", [0, 1, 0], 40.0)]), _step(3, [("u1", "LowBlock", [0, 1, 0], 40.0)])]
    conf_mod, issues_mod = replay_strategy_conformance(
        "axial_stack", raw, edited, dag, units=units, ctx=ctx, holders=holders, settings=settings, is_manual_edit=True
    )
    assert conf_mod == "modified"
    assert issues_mod[0]["primary_key_violations"]
    diff = compute_manual_correction_diff(raw, edited)
    assert diff["parts_moved"] == 2
    assert diff["corrected_steps_count"] == 2

    # Reverted edit back to raw -> returns to honored
    conf_rev, _ = replay_strategy_conformance(
        "axial_stack", raw, [s.model_copy(deep=True) for s in raw], dag, units=units, ctx=ctx, holders=holders, settings=settings, is_manual_edit=True
    )
    assert conf_rev == "honored"

    # Auto-Fix altering order against primary key -> repaired_not_honored
    conf_rep, _ = replay_strategy_conformance(
        "axial_stack", raw, edited, dag, units=units, ctx=ctx, holders=holders, settings=settings, is_manual_edit=False
    )
    assert conf_rep == "repaired_not_honored"


def test_simulator_4_missing_fixtures_open_shell_perforated_nested_coplanar(tmp_path: Path):
    # 1) Open shell: hollow box open at +Y top; pin enters from +Y cleanly inside cavity
    floor = trimesh.creation.box(bounds=[[0, 0, 0], [100, 5, 100]])
    w1 = trimesh.creation.box(bounds=[[0, 5, 0], [5, 60, 100]])
    w2 = trimesh.creation.box(bounds=[[95, 5, 0], [100, 60, 100]])
    w3 = trimesh.creation.box(bounds=[[5, 5, 0], [95, 60, 5]])
    w4 = trimesh.creation.box(bounds=[[5, 5, 95], [95, 60, 100]])
    shell_mesh = trimesh.util.concatenate([floor, w1, w2, w3, w4])
    pin_mesh = trimesh.creation.box(bounds=[[40, 10, 40], [60, 45, 60]])
    shell_node = _box_node("shell", "OpenShell", [0, 0, 0], [100, 60, 100])
    pin_node = _box_node("pin", "CenterPin", [40, 10, 40], [60, 45, 60])
    rep_shell = simulate_sequence(
        _root_tree([shell_node, pin_node]),
        tmp_path,
        "fix_shell",
        {},
        [_step(1, [("shell", "OpenShell", [0, 1, 0], 50.0)]), _step(2, [("pin", "CenterPin", [0, 1, 0], 80.0)])],
        unit_meshes_override={"shell": shell_mesh, "pin": pin_mesh},
    )
    assert rep_shell.steps[1].parts[0].verdict == "green"

    # 2) Perforated sheet: 4 frame strips leaving [35..65, 35..65] hole; pin passes through hole
    p1 = trimesh.creation.box(bounds=[[0, 20, 0], [35, 24, 100]])
    p2 = trimesh.creation.box(bounds=[[65, 20, 0], [100, 24, 100]])
    p3 = trimesh.creation.box(bounds=[[35, 20, 0], [65, 24, 35]])
    p4 = trimesh.creation.box(bounds=[[35, 20, 65], [65, 24, 100]])
    perf_mesh = trimesh.util.concatenate([p1, p2, p3, p4])
    bolt_mesh = trimesh.creation.box(bounds=[[45, 0, 45], [55, 30, 55]])
    perf_node = _box_node("perf", "PerfSheet", [0, 20, 0], [100, 24, 100])
    bolt_node = _box_node("bolt", "ThruPin", [45, 0, 45], [55, 30, 55])
    rep_perf = simulate_sequence(
        _root_tree([perf_node, bolt_node]),
        tmp_path,
        "fix_perf",
        {},
        [_step(1, [("perf", "PerfSheet", [0, 1, 0], 50.0)]), _step(2, [("bolt", "ThruPin", [0, 1, 0], 50.0)])],
        unit_meshes_override={"perf": perf_mesh, "bolt": bolt_mesh},
    )
    assert rep_perf.steps[1].parts[0].verdict == "green"

    # 3) Part inside part: closed outer box blocks inner core when outer box placed first
    outer_box = trimesh.creation.box(bounds=[[0, 0, 0], [100, 100, 100]])
    inner_core = trimesh.creation.box(bounds=[[35, 35, 35], [65, 65, 65]])
    outer_node = _box_node("outer", "ClosedOuter", [0, 0, 0], [100, 100, 100])
    inner_node = _box_node("inner", "InnerCore", [35, 35, 35], [65, 65, 65])
    rep_nested = simulate_sequence(
        _root_tree([outer_node, inner_node]),
        tmp_path,
        "fix_nested",
        {},
        [_step(1, [("outer", "ClosedOuter", [0, 1, 0], 50.0)]), _step(2, [("inner", "InnerCore", [0, 1, 0], 150.0)])],
        unit_meshes_override={"outer": outer_box, "inner": inner_core},
    )
    assert rep_nested.steps[1].parts[0].verdict == "red"

    # 4) Coplanar sliding: rail at x=[0..40, y=0..10], flush plate sliding along -X overlaps coplanar face
    rail_mesh = trimesh.creation.box(bounds=[[0, 0, 0], [40, 10, 40]])
    slider_mesh = trimesh.creation.box(bounds=[[0, 10, 0], [40, 15, 40]])
    rail_node = _box_node("rail", "BaseRail", [0, 0, 0], [40, 10, 40])
    slider_node = _box_node("slider", "SlidePlate", [0, 10, 0], [40, 15, 40])
    rep_coplanar = simulate_sequence(
        _root_tree([rail_node, slider_node]),
        tmp_path,
        "fix_coplanar",
        {},
        [_step(1, [("rail", "BaseRail", [0, 1, 0], 40.0)]), _step(2, [("slider", "SlidePlate", [0, 1, 0], 40.0)])],
        unit_meshes_override={"rail": rail_mesh, "slider": slider_mesh},
    )
    assert rep_coplanar.steps[1].parts[0].verdict == "green"


def test_500_part_full_sequencing_and_simulation_scaling(tmp_path: Path):
    nodes: list[AssemblyNode] = []
    meshes: dict[str, trimesh.Trimesh] = {}
    # 500 spaced blocks in a 10x10x5 grid so solver + full simulator both run cleanly
    for i in range(500):
        gx = (i % 10) * 30.0
        gz = ((i // 10) % 10) * 30.0
        gy = (i // 100) * 15.0
        bmin = [gx, gy, gz]
        bmax = [gx + 10.0, gy + 10.0, gz + 10.0]
        uid = f"u500_{i}"
        nodes.append(_box_node(uid, f"Part_{i}", bmin, bmax))
        meshes[uid] = trimesh.creation.box(bounds=[bmin, bmax])

    tree = _root_tree(nodes)
    t0 = time.perf_counter()
    units, ctx = _get_cached_solver_context(nodes, tmp_path, "scale_500", {}, 2.0, "+Y")
    raw_steps_dicts = _solve_forward_strategy("bottom_up", units, ctx, tolerance_mm=2.0)
    seq_elapsed = time.perf_counter() - t0
    steps = [AssemblyStep(**s) for s in raw_steps_dicts]
    assert sum(len(s.parts) for s in steps) == 500

    t1 = time.perf_counter()
    rep = simulate_sequence(tree, tmp_path, "scale_500", {}, steps, unit_meshes_override=meshes)
    sim_elapsed = time.perf_counter() - t1
    assert rep.sequence_complete is True
    assert seq_elapsed < 15.0
    assert sim_elapsed < 20.0


def test_runspec_provenance_and_unchecked_items_in_exports_and_validation(tmp_path: Path):
    u0 = _box_node("u0", "Base", [0, 0, 0], [100, 10, 100])
    u1 = _box_node("u1", "BlockLow", [10, 10, 10], [30, 20, 30])
    u2 = _box_node("u2", "BlockHigh", [60, 10, 60], [80, 40, 80])
    tree = _root_tree([u0, u1, u2])
    settings = ProjectSettings(
        sequence_strategy="axial_stack",
        geometry_exemptions={"u1": "purchased_subassembly"},
        solver_rule_version=3,
    )
    steps = [
        _step(1, [("u0", "Base", [0, 1, 0], 50.0)]),
        _step(2, [("u1", "BlockLow", [0, 1, 0], 50.0)]),
        _step(3, [("u2", "BlockHigh", [0, 1, 0], 50.0)]),
    ]
    run_spec = RunSpec(
        request_id="rec_test1",
        requested_strategy="axial_stack",
        resolved_strategy="axial_stack",
        profile="generic",
        fastener_order="after_host",
        granularity="units",
        mode="full",
    )
    fhash = "abcdef0123456789"
    cdir = app_main.CACHE_DIR / fhash
    cdir.mkdir(parents=True, exist_ok=True)
    res = app_main.ImportResult(
        file_hash=fhash,
        filename="exp_prov.step",
        assembly_name="ExpProv",
        total_instances=2,
        unique_parts=2,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[],
        flat_bom=[],
        subassemblies=[],
        steps=steps,
        recorded_sequence=RecordedSequence(
            steps=steps,
            raw_steps=steps,
            provenance=app_main.SequenceProvenance(
                run_spec=run_spec,
                strategy_conformance="honored",
                physical_status="clean",
                generation_state="valid",
            ),
        ),
        settings=settings,
        checks=ModelChecks(),
        glb_files={},
    )
    (cdir / "import_result.json").write_text(res.model_dump_json(), encoding="utf-8")
    pf = app_main.ProjectFile(
        schema_version=2,
        file_hash=fhash,
        filename="exp_prov.step",
        steps=steps,
        recorded_sequence=res.recorded_sequence,
        settings=settings,
    )
    (cdir / "project.json").write_text(pf.model_dump_json(), encoding="utf-8")

    # Simulate with exemption for u1 -> unchecked_items populated
    from app.simulator import save_simulation_report

    rep = simulate_sequence(
        tree,
        app_main.CACHE_DIR,
        fhash,
        {},
        steps,
        settings=settings,
        unit_meshes_override={
            "u0": trimesh.creation.box(bounds=[[0, 0, 0], [100, 10, 100]]),
            "u2": trimesh.creation.box(bounds=[[60, 10, 60], [80, 40, 80]]),
        },
    )
    save_simulation_report(app_main.CACHE_DIR, fhash, rep)

    # Vector PDF sheet plan overview notes include RunSpec + Unchecked items
    specs = plan_sheets(res, sequence_source="recorded", cache_dir=app_main.CACHE_DIR)
    overview_notes = "\n".join(specs[0]["notes"])
    assert "RunSpec: strategy=axial_stack->axial_stack" in overview_notes
    assert "Unchecked: u1 (explicit_user_geometry_exemption)" in overview_notes

    # Interactive HTML includes RunSpec + Unchecked items
    html_path = export_interactive_html(res, app_main.CACHE_DIR, tmp_path, sequence_source="recorded")
    html_text = html_path.read_text(encoding="utf-8")
    assert "RunSpec: strategy=axial_stack-&gt;axial_stack" in html_text or "RunSpec: strategy=axial_stack->axial_stack" in html_text
    assert "explicit_user_geometry_exemption" in html_text

    # 3D PDF cover bytes build cleanly with provenance + unchecked lines
    pdf_bytes = _build_cover_pdf_bytes(res, None, True, sequence_source="recorded", cache_dir=app_main.CACHE_DIR)
    assert pdf_bytes.startswith(b"%PDF")

    # validate-sequence returns updated provenance
    client = TestClient(app_main.app)
    val_resp = client.post(
        f"/api/project/{fhash}/validate-sequence",
        json={"steps": [s.model_dump() for s in steps], "settings": settings.model_dump()},
    )
    assert val_resp.status_code == 200
    assert val_resp.json()["provenance"]["strategy_conformance"] == "honored"

    # Manual edit swaps u2 ahead of u1 -> modified, reverted -> honored
    swapped = [steps[0], steps[2].model_copy(update={"step_number": 2}), steps[1].model_copy(update={"step_number": 3})]
    mod_resp = client.post(
        f"/api/project/{fhash}/validate-sequence",
        json={"steps": [s.model_dump() for s in swapped], "settings": settings.model_dump(), "is_manual_edit": True},
    )
    assert mod_resp.status_code == 200
    assert mod_resp.json()["provenance"]["strategy_conformance"] == "modified"
    rev_resp = client.post(
        f"/api/project/{fhash}/validate-sequence",
        json={"steps": [s.model_dump() for s in steps], "settings": settings.model_dump(), "is_manual_edit": True},
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["provenance"]["strategy_conformance"] == "honored"

    # stop-use-best endpoint registers cleanly
    stop_resp = client.post("/api/jobs/rec_test1/stop-use-best")
    assert stop_resp.status_code == 200
    assert stop_resp.json()["use_best"] is True


def test_gearbox_benchmark_and_reference_tau_proxy_cost():
    t0 = time.perf_counter()
    res = app_main.process_step_sync(app_main.SAMPLES_DIR / "Gearbox_Assembly.step")
    import_elapsed = time.perf_counter() - t0
    # Hand-authored reference order for Gearbox_Assembly (base -> internals -> sides -> cover)
    ref_groups = [
        ["HS100-BASE"],
        ["GR401-LARGE", "GR402-SMALL", "SH300-MAIN"],
        ["HS101-SIDE_1", "HS101-SIDE_2"],
        ["SUB_COVER_1"],
    ]
    ref_flat = [pno for g in ref_groups for pno in g]
    ref_step_of = {pno: s_i for s_i, g in enumerate(ref_groups, start=1) for pno in g}
    actual_flat = [p.part_no for st in res.steps for p in st.parts]
    tau = _compute_kendall_tau_distance(ref_flat, actual_flat, reference_step_of=ref_step_of)
    assert 0.0 <= tau["normalized"] <= 1.0
    assert len(res.steps) >= 2
    assert import_elapsed < 30.0
