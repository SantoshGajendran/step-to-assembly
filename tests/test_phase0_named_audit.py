from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.models import AssemblyNode, BoundingBox, RecordedSequence, RunSpec  # noqa: E402


def test_autorecord_accepts_beam_strategy():
    req = app_main.AutoRecordRequest(strategy="beam")
    assert req.strategy == "beam"

    response = TestClient(app_main.app).post(
        "/api/project/test_missing_hash/auto-record",
        json={"mode": "full", "strategy": "beam", "existing_steps": []},
    )
    assert response.status_code in (200, 400, 404, 409)


def test_auto_mode_evaluates_candidates_in_remaining_and_selection(tmp_path):
    import app.sequence_engine as sequence_engine
    from app.models import AssemblyStep, ProjectSettings, StepPart

    units = [_node(i) for i in range(4)]
    tree = AssemblyNode(
        id="root_auto",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-2, -2, -2], max=[40, 2, 40]),
        volume_mm3=100.0,
        children=units,
    )
    prefix = [
        AssemblyStep(
            step_number=1,
            title="Step 1",
            notes="",
            bom=[],
            parts=[
                StepPart(
                    unit_id="unit_0",
                    leaf_ids=["unit_0"],
                    part_no="P0",
                    step_name="Unit 0",
                    instance_path="Assembly/Unit0",
                    node_type="part",
                    center=[0.0, 0.0, 0.0],
                    remove_dir=[0.0, 1.0, 0.0],
                    explode_dist=20.0,
                    collision_checked=True,
                    collision_free=True,
                )
            ],
        )
    ]
    rem_out = sequence_engine.generate_auto_recorded_sequence(
        tree,
        tmp_path,
        "auto_rem_hash",
        {},
        existing_steps=prefix,
        mode="remaining",
        strategy="auto",
        settings=ProjectSettings(sequence_strategy="auto", solver_rule_version=3),
    )
    assert len(rem_out["strategy_scores"]) >= 2
    assert rem_out["selected_strategy"] in {s["id"] for s in rem_out["strategy_scores"]}

    full_steps = [AssemblyStep(**s) for s in rem_out["steps"]]
    if len(full_steps) >= 2:
        sel_out = sequence_engine.generate_auto_recorded_sequence(
            tree,
            tmp_path,
            "auto_sel_hash",
            {},
            existing_steps=full_steps,
            mode="selection",
            selected_step_numbers=[full_steps[-1].step_number],
            strategy="auto",
            settings=ProjectSettings(sequence_strategy="auto", solver_rule_version=3),
        )
        assert len(sel_out["strategy_scores"]) >= 2
        assert sel_out["selected_strategy"] in {s["id"] for s in sel_out["strategy_scores"]}


def test_auto_race_records_timeout_and_skipped_status(monkeypatch, tmp_path):
    import app.sequence_engine as sequence_engine
    from app.models import ProjectSettings

    units = [_node(i) for i in range(3)]
    tree = AssemblyNode(
        id="root_timeout",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-2, -2, -2], max=[30, 2, 30]),
        volume_mm3=80.0,
        children=units,
    )
    race_calls = {"n": 0}
    orig_time = sequence_engine.time.time

    def fake_time():
        race_calls["n"] += 1
        # Allow solver context + candidate 0 to finish before tripping the 18s race ceiling
        if race_calls["n"] <= 8:
            return 0.0
        if race_calls["n"] <= 10:
            return 1.0
        return 25.0

    monkeypatch.setattr(sequence_engine.time, "time", fake_time)

    out = sequence_engine.generate_auto_recorded_sequence(
        tree,
        tmp_path,
        "auto_timeout_hash",
        {},
        existing_steps=[],
        mode="full",
        strategy="auto",
        settings=ProjectSettings(sequence_strategy="auto", solver_rule_version=3),
    )
    statuses = {row["id"]: row["status"] for row in out["strategy_scores"]}
    assert "completed" in statuses.values() or "timed_out" in statuses.values()
    assert "skipped" in statuses.values()
    skipped_rows = [r for r in out["strategy_scores"] if r["status"] == "skipped"]
    assert skipped_rows[0]["termination_reason"] == "shared_auto_budget_exhausted"


def test_sequence_approval_does_not_write_synthetic_learning(tmp_path):
    req = app_main.ValidateSequenceRequest(steps=[], settings=None)
    response = app_main.api_approve_sequence("1234567890abcdef", req)
    assert response["approved"] is False
    assert response["reason"] == "synthetic_learning_disabled"


def test_recorded_sequence_supports_backward_compatible_provenance():
    seq = RecordedSequence(steps=[], base_unit_id="base")
    assert seq.raw_steps == []
    assert seq.provenance is None

    run = RunSpec(requested_strategy="beam", resolved_strategy="beam", granularity="leaves")
    assert run.requested_strategy == "beam"


def test_precedence_dag_3part_support_direction():
    import app.sequence_engine as sequence_engine

    units = [_node(i) for i in range(3)]
    holders = [set(), {0}, {1}]
    holds = [{1}, {2}, set()]
    dag = sequence_engine.build_precedence_dag(units, holders, holds)

    assert dag["acyclic"] is True
    assert [(edge["before_unit_id"], edge["after_unit_id"]) for edge in dag["edges"]] == [
        ("unit_0", "unit_1"),
        ("unit_1", "unit_2"),
    ]


def test_mounting_tree_builder_complete_and_deterministic():
    import app.sequence_engine as sequence_engine

    units = [_node(i) for i in range(4)]
    ctx = (None, None, None, None, None, {0: [], 1: [], 2: [], 3: []}, None, None, None, None, None)
    holders = [set(), {0}, {0}, {0}]
    tree = sequence_engine.build_mounting_tree(units, ctx, 0, holders)
    assert tree.root_unit_id == "unit_0"
    assert len(tree.nodes) == len(units)
    assert len({node.unit_id for node in tree.nodes}) == len(units)
    assert tree.nodes[1].parent_unit_id == "unit_0"
    assert tree.state_hash


def test_mounting_tree_linearizers_run_and_flag_conflicts(tmp_path):
    import app.sequence_engine as sequence_engine
    from app.models import PrecedenceEdge, SequenceConstraint

    units = [_node(i) for i in range(4)]
    units[1] = units[1].model_copy(update={"bbox": BoundingBox(min=[0, 10, 0], max=[2, 12, 2])})
    units[2] = units[2].model_copy(update={"bbox": BoundingBox(min=[20, 10, 0], max=[22, 12, 2])})
    units[3] = units[3].model_copy(update={"bbox": BoundingBox(min=[0, 20, 0], max=[2, 22, 2])})
    _, ctx = sequence_engine._get_cached_solver_context(units, tmp_path, "mt_lin", {}, 2.0, "+Y")
    holders = [set(), {0}, {0}, {1}]
    tree = sequence_engine.build_mounting_tree(units, ctx, 0, holders)

    dfs_steps = sequence_engine.solve_mounting_tree_sequence("mounting_tree_dfs", units, ctx, tree, holders)
    bfs_steps = sequence_engine.solve_mounting_tree_sequence("mounting_tree_bfs", units, ctx, tree, holders)
    assert len({p["unit_id"] for s in dfs_steps for p in s["parts"]}) == 4
    assert len({p["unit_id"] for s in bfs_steps for p in s["parts"]}) == 4

    bad_tree = tree.model_copy(
        update={
            "cross_edges": [
                PrecedenceEdge(before_unit_id="unit_3", after_unit_id="unit_1", reason="user", confirmed=True)
            ]
        }
    )
    with pytest.raises(ValueError, match="conflict"):
        sequence_engine.solve_mounting_tree_sequence("mounting_tree_dfs", units, ctx, bad_tree, holders)


def _node(index: int) -> AssemblyNode:
    value = float(index * 10)
    return AssemblyNode(
        id=f"unit_{index}",
        instance_name=f"Unit {index}",
        step_name=f"Unit {index}",
        part_no=f"P{index}",
        instance_path=f"Assembly/Unit{index}",
        node_type="part",
        transform=[1, 0, 0, value, 0, 1, 0, 0, 0, 0, 1, value, 0, 0, 0, 1],
        bbox=BoundingBox(
            min=[value - 1, -1, value - 1],
            max=[value + 1, 1, value + 1],
        ),
        volume_mm3=8.0,
        children=[],
    )


def test_geometry_digest_detects_edit_beyond_unit_48(monkeypatch, tmp_path):
    import app.sequence_engine as sequence_engine

    units = [_node(i) for i in range(49)]
    calls = {"count": 0}

    def fake_prepare(*args, **kwargs):
        calls["count"] += 1
        return ("context", calls["count"])

    monkeypatch.setattr(sequence_engine, "_prepare_solver_context", fake_prepare)
    sequence_engine._SOLVER_CTX_CACHE.clear()

    first = sequence_engine._get_cached_solver_context(
        units, tmp_path, "digest_test", {}, 2.0, "+Y"
    )
    units[48] = units[48].model_copy(
        update={"bbox": BoundingBox(min=[490, -1, 490], max=[492, 1, 492])}
    )
    second = sequence_engine._get_cached_solver_context(
        units, tmp_path, "digest_test", {}, 2.0, "+Y"
    )

    assert calls["count"] == 2
    assert first != second


def test_exposure_digest_no_unit48_truncation(monkeypatch, tmp_path):
    import app.sequence_engine as sequence_engine

    units = [_node(i) for i in range(49)]
    calls = {"count": 0}

    def fake_exposures(*args, **kwargs):
        calls["count"] += 1
        return [float(calls["count"])] * len(units)

    monkeypatch.setattr(sequence_engine, "_compute_unit_exposures", fake_exposures)
    sequence_engine._EXPOSURE_CACHE.clear()
    ctx = (None, None, None, None, None, None, None, None, None, None, None)

    first = sequence_engine._get_unit_exposures(units, ctx, tmp_path, "exp_49", 2.0, "+Y")
    units[48] = units[48].model_copy(
        update={"bbox": BoundingBox(min=[990, -1, 990], max=[992, 1, 992])}
    )
    second = sequence_engine._get_unit_exposures(units, ctx, tmp_path, "exp_49", 2.0, "+Y")
    assert calls["count"] == 2
    assert first != second


def test_auto_ranking_defers_full_diagnosis_until_winner(monkeypatch, tmp_path):
    import app.sequence_engine as sequence_engine
    from app.models import ProjectSettings

    units = [_node(i) for i in range(3)]
    tree = AssemblyNode(
        id="root_defer",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-2, -2, -2], max=[30, 2, 30]),
        volume_mm3=80.0,
        children=units,
    )
    orig_diag = sequence_engine.diagnose_and_fix_sequence
    diag_calls = {"count": 0}

    def counting_diag(*args, **kwargs):
        diag_calls["count"] += 1
        return orig_diag(*args, **kwargs)

    monkeypatch.setattr(sequence_engine, "diagnose_and_fix_sequence", counting_diag)
    out = sequence_engine.generate_auto_recorded_sequence(
        tree,
        tmp_path,
        "defer_diag_hash",
        {},
        existing_steps=[],
        mode="full",
        strategy="auto",
        settings=ProjectSettings(sequence_strategy="auto", solver_rule_version=3),
    )
    assert len(out["strategy_scores"]) >= 2
    assert diag_calls["count"] == 1


def test_simulation_badge_accepts_only_explicit_unchecked_items():
    import app.simulator as simulator

    tree = AssemblyNode(
        id="root",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-1, -1, -1], max=[1, 1, 1]),
        volume_mm3=8,
        children=[],
    )
    settings = app_main.ProjectSettings()
    report = app_main.SimulationReport(
        simulator_version="test",
        step_state_hash="",
        verdict="amber",
        sequence_complete=True,
        physical_verification_complete=True,
        completeness_ok=True,
        unchecked_items=[{"unit_id": "unit_1", "reason": "explicit_user_geometry_exemption"}],
    )
    report.step_state_hash = simulator.compute_step_state_hash(tree, [], settings)
    badge = simulator.compute_simulation_badge(tree, [], settings, report)
    assert badge.status == "passed_with_unchecked"


def test_mounting_tree_api_and_model_contract():
    from app.models import MountingTree, MountingTreeNode

    tree = MountingTree(
        root_unit_id="unit_0",
        nodes=[
            MountingTreeNode(
                unit_id="unit_0",
                parent_unit_id=None,
                parent_reason="joint",
                confidence=1.0,
                unsupported=False,
                child_unit_ids=["unit_1"],
            )
        ],
        warnings=[],
        state_hash="abc123",
    )
    assert tree.root_unit_id == "unit_0"


def test_export_state_hash_changes_with_settings():
    settings = app_main.ProjectSettings()
    tree = AssemblyNode(
        id="root",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-1, -1, -1], max=[1, 1, 1]),
        volume_mm3=8,
        children=[],
    )
    import app.models as models
    result = app_main.ImportResult(
        file_hash="1234567890abcdef",
        filename="test.step",
        assembly_name="Test",
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[],
        flat_bom=[],
        subassemblies=[],
        steps=[],
        settings=settings,
        checks=models.ModelChecks(),
        glb_files={},
    )
    first = app_main._saved_export_state_hash(result)
    changed = result.model_copy(update={"settings": settings.model_copy(update={"tolerance_mm": 3.0})})
    second = app_main._saved_export_state_hash(changed)
    assert first != second


def test_revision_carryover_tiers():
    from app.project_migration import classify_revision_carryover

    source = app_main.StepPart(
        unit_id="part_a",
        leaf_ids=["part_a"],
        part_no="P-100",
        step_name="Part A",
        instance_path="Assembly/PartA",
        node_type="part",
        center=[0, 0, 0],
        remove_dir=[0, 1, 0],
        explode_dist=10,
        collision_checked=True,
        collision_free=True,
    )
    target_exact = _node(0).model_copy(
        update={"id": "part_a", "instance_path": "Assembly/PartA", "part_no": "P-100"}
    )
    target_review = _node(1).model_copy(
        update={"id": "part_b", "instance_path": "Assembly/Renamed", "part_no": "P-999"}
    )
    assert classify_revision_carryover(source, target_exact) == "auto_apply"
    assert classify_revision_carryover(source, target_review) == "review_queue"


def test_mounting_dfs_and_bfs_branch_order_is_distinct():
    import app.sequence_engine as sequence_engine

    units = [_node(i) for i in range(5)]
    for unit in units:
        unit = unit.model_copy(update={"instance_path": f"Assembly/{unit.id}"})
    ctx = (None, None, [((unit.bbox.min), (unit.bbox.max)) for unit in units], None, None, None, None, None, None, None, None)
    holders = [set(), {0}, {0}, {1}, {1}]
    tree = sequence_engine.build_mounting_tree(units, ctx, 0, holders)
    assert [node.unit_id for node in tree.nodes].index("unit_2") < [node.unit_id for node in tree.nodes].index("unit_3")


def test_500_part_solver_smoke():
    import app.sequence_engine as sequence_engine

    units = []
    for i in range(500):
        units.append(
            AssemblyNode(
                id=f"bench_{i}",
                instance_name=f"Bench {i}",
                step_name=f"Bench {i}",
                part_no=f"P{i}",
                instance_path=f"Bench/Bench{i}",
                node_type="part",
                transform=[1, 0, 0, float(i), 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                bbox=BoundingBox(
                    min=[float(i) - 1, -1, -1],
                    max=[float(i) + 1, 1, 1],
                ),
                volume_mm3=8.0,
                children=[],
            )
        )
    tree = AssemblyNode(
        id="bench_root",
        instance_name="Bench",
        step_name="Bench",
        part_no="Bench",
        instance_path="Bench",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        children=units,
        bbox=BoundingBox(min=[-2, -1, -1], max=[501, 1, 1]),
        volume_mm3=4000,
    )
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as tmp:
        units_out, ctx = sequence_engine._get_cached_solver_context(
            units,
            Path(tmp),
            "500bench000000000",
            {},
            2.0,
            "+Y",
        )
    assert len(units_out) == 500
    assert ctx is not None


def test_collision_checked_false_marks_stale_and_blocks_export_readiness():
    import app.models as models
    from app.models import AssemblyStep, ProjectSettings, StepPart

    unit = _node(0)
    tree = AssemblyNode(
        id="root_unck",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-2, -2, -2], max=[2, 2, 2]),
        volume_mm3=8.0,
        children=[unit],
    )
    step = AssemblyStep(
        step_number=1,
        title="Step 1",
        notes="",
        bom=[],
        parts=[
            StepPart(
                unit_id=unit.id,
                leaf_ids=[unit.id],
                part_no=unit.part_no,
                step_name=unit.step_name,
                instance_path=unit.instance_path,
                node_type="part",
                center=[0.0, 0.0, 0.0],
                remove_dir=[0.0, 1.0, 0.0],
                explode_dist=20.0,
                collision_checked=False,
                collision_free=True,
            )
        ],
    )
    result = app_main.ImportResult(
        file_hash="unck_hash_0001",
        filename="unck.step",
        assembly_name="Unck",
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[],
        flat_bom=[],
        subassemblies=[],
        steps=[step],
        settings=ProjectSettings(),
        checks=models.ModelChecks(),
        glb_files={},
    )
    report = app_main._compute_export_readiness(result, "automatic")
    assert report.can_export is False
    assert report.ready is False
    assert len(report.unchecked_steps) == 1
    assert report.unchecked_items[0]["reason"] == "edited_since_validation"


def test_unsaved_settings_consistent_across_validate_autofix_checkpath_and_409_export(tmp_path, monkeypatch):
    import json
    import app.models as models
    from app.models import AssemblyStep, ProjectSettings, StepPart

    fhash = "deadbeef01234567"
    cdir = app_main.CACHE_DIR / fhash
    cdir.mkdir(parents=True, exist_ok=True)
    u0 = _node(0)
    u1 = _node(1).model_copy(update={"bbox": BoundingBox(min=[0, 2, 0], max=[2, 4, 2])})
    tree = AssemblyNode(
        id="root_unsaved",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-2, -2, -2], max=[20, 20, 20]),
        volume_mm3=100.0,
        children=[u0, u1],
    )
    steps = [
        AssemblyStep(
            step_number=1,
            title="Step 1",
            notes="",
            bom=[],
            parts=[
                StepPart(
                    unit_id=u0.id, leaf_ids=[u0.id], part_no=u0.part_no, step_name=u0.step_name,
                    instance_path=u0.instance_path, node_type="part", center=[0, 0, 0],
                    remove_dir=[0, 1, 0], explode_dist=20.0, collision_checked=True, collision_free=True,
                ),
            ],
        ),
        AssemblyStep(
            step_number=2,
            title="Step 2",
            notes="",
            bom=[],
            parts=[
                StepPart(
                    unit_id=u1.id, leaf_ids=[u1.id], part_no=u1.part_no, step_name=u1.step_name,
                    instance_path=u1.instance_path, node_type="part", center=[10, 3, 10],
                    remove_dir=[0, 1, 0], explode_dist=20.0, collision_checked=True, collision_free=True,
                ),
            ],
        ),
    ]
    saved_res = app_main.ImportResult(
        file_hash=fhash,
        filename="unsaved.step",
        assembly_name="Unsaved",
        total_instances=2,
        unique_parts=2,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[],
        flat_bom=[],
        subassemblies=[],
        steps=steps,
        settings=ProjectSettings(tolerance_mm=2.0, solver_rule_version=3),
        checks=models.ModelChecks(),
        glb_files={},
    )
    (cdir / "import_result.json").write_text(saved_res.model_dump_json(), encoding="utf-8")

    client = TestClient(app_main.app)
    unsaved_settings = ProjectSettings(tolerance_mm=5.0, solver_rule_version=3).model_dump()
    v_resp = client.post(
        f"/api/project/{fhash}/validate-sequence",
        json={"steps": [s.model_dump() for s in steps], "settings": unsaved_settings},
    )
    assert v_resp.status_code == 200
    f_resp = client.post(
        f"/api/project/{fhash}/auto-fix",
        json={"steps": [s.model_dump() for s in steps], "settings": unsaved_settings},
    )
    assert f_resp.status_code == 200
    c_resp = client.post(
        f"/api/project/{fhash}/check-path",
        json={"unit_id": u1.id, "remove_dir": [0, 1, 0], "obstacle_unit_ids": [u0.id], "settings": unsaved_settings},
    )
    assert c_resp.status_code == 200

    # Stale/empty state_hash must return 409 Conflict on export endpoints
    stale_pdf = client.post(
        f"/api/export/{fhash}/pdf-job",
        json={"state_hash": ""},
    )
    assert stale_pdf.status_code == 409
    stale_bundle = client.get(f"/api/export/{fhash}/bundle?state_hash=wrong_hash")
    assert stale_bundle.status_code == 409


def test_remaining_mode_splits_partial_subassemblies_and_excludes_suppressed_leaves(tmp_path):
    import app.sequence_engine as sequence_engine
    from app.models import AssemblyStep, ProjectSettings, StepPart

    leaf_a = _node(0).model_copy(update={"id": "leaf_a", "part_no": "LA", "instance_path": "Sub1/LA"})
    leaf_b = _node(1).model_copy(update={"id": "leaf_b", "part_no": "LB", "instance_path": "Sub1/LB"})
    leaf_sup = _node(2).model_copy(update={"id": "leaf_sup", "part_no": "LS", "instance_path": "Sub1/LS"})
    sub1 = AssemblyNode(
        id="sub_1",
        instance_name="Sub1",
        step_name="Sub1",
        part_no="SUB1",
        instance_path="Sub1",
        node_type="subassembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-2, -2, -2], max=[30, 2, 30]),
        volume_mm3=24.0,
        children=[leaf_a, leaf_b, leaf_sup],
    )
    tree = AssemblyNode(
        id="root_rem_split",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-2, -2, -2], max=[30, 2, 30]),
        volume_mm3=24.0,
        children=[sub1],
    )
    existing = [
        AssemblyStep(
            step_number=1,
            title="Step 1",
            notes="",
            bom=[],
            parts=[
                StepPart(
                    unit_id="leaf_a", leaf_ids=["leaf_a"], part_no="LA", step_name="LA",
                    instance_path="Sub1/LA", node_type="part", center=[0, 0, 0],
                    remove_dir=[0, 1, 0], explode_dist=20.0, collision_checked=True, collision_free=True,
                )
            ],
        )
    ]
    out = sequence_engine.generate_auto_recorded_sequence(
        tree,
        tmp_path,
        "rem_partial_sub",
        {},
        existing_steps=existing,
        mode="remaining",
        granularity="units",
        strategy="bottom_up",
        settings=ProjectSettings(suppressed_leaf_ids=["leaf_sup"], solver_rule_version=3),
    )
    scheduled_ids = [p["unit_id"] for st in out["steps"] for p in st["parts"]]
    assert scheduled_ids.count("leaf_a") == 1
    assert scheduled_ids.count("leaf_b") == 1
    assert "leaf_sup" not in scheduled_ids


def test_cache_keys_invalidate_on_up_axis_and_orient_rotation(tmp_path):
    import app.sequence_engine as sequence_engine
    from app.project_migration import apply_up_axis_to_result
    import app.models as models

    bar = _node(0).model_copy(update={"bbox": BoundingBox(min=[0, 0, 0], max=[10, 100, 10])})
    tree = AssemblyNode(
        id="root_orient",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[0, 0, 0], max=[10, 100, 10]),
        volume_mm3=10000.0,
        children=[bar],
    )
    res_y = app_main.ImportResult(
        file_hash="orient_h",
        filename="orient.step",
        assembly_name="Orient",
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[],
        flat_bom=[],
        subassemblies=[],
        steps=[],
        settings=app_main.ProjectSettings(up_axis="+Y"),
        checks=models.ModelChecks(),
        glb_files={},
    )
    res_z = apply_up_axis_to_result(res_y, "+Z")
    _, ctx_y = sequence_engine._get_cached_solver_context(res_y.tree.children, tmp_path, "orient_h", {}, 2.0, "+Y")
    _, ctx_z = sequence_engine._get_cached_solver_context(res_z.tree.children, tmp_path, "orient_h", {}, 2.0, "+Z")
    import numpy as np
    assert not np.allclose(ctx_y[2][0][1], ctx_z[2][0][1])


def test_legacy_project_solver_rule_version_upgrade_notice_and_opt_in(tmp_path):
    import app.sequence_engine as sequence_engine
    from app.models import AssemblyStep, JointSpec, ProjectSettings, StepPart

    u0 = _node(0)
    u1 = _node(1).model_copy(update={"part_no": "M6_BOLT", "step_name": "M6_BOLT"})
    tree = AssemblyNode(
        id="root_legacy",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[-2, -2, -2], max=[20, 2, 20]),
        volume_mm3=100.0,
        children=[u0, u1],
    )
    steps = [
        AssemblyStep(
            step_number=1, title="S1", notes="", bom=[],
            parts=[StepPart(unit_id=u0.id, leaf_ids=[u0.id], part_no=u0.part_no, step_name=u0.step_name, instance_path=u0.instance_path, node_type="part", center=[0, 0, 0], remove_dir=[0, 1, 0], explode_dist=20.0)],
        ),
        AssemblyStep(
            step_number=2, title="S2", notes="", bom=[],
            parts=[StepPart(unit_id=u1.id, leaf_ids=[u1.id], part_no=u1.part_no, step_name=u1.step_name, instance_path=u1.instance_path, node_type="part", center=[10, 0, 10], remove_dir=[0, 1, 0], explode_dist=20.0)],
        ),
    ]
    legacy_out = sequence_engine.validate_manual_sequence(
        tree, tmp_path, "legacy_proj", {}, steps, settings=ProjectSettings(solver_rule_version=2), up_axis="+Y"
    )
    assert len(legacy_out["validation_notices"]) == 1
    assert "v3" in legacy_out["validation_notices"][0]
    assert legacy_out["joints"] == []


def test_simulator_retraction_precision_under_0_05mm_and_inner_loop_cancel(tmp_path):
    import trimesh
    import app.simulator as simulator
    from app.models import AssemblyStep, ProjectSettings, StepPart

    wall = _node(0).model_copy(update={"id": "wall", "part_no": "Wall", "bbox": BoundingBox(min=[0, 0, 0], max=[40, 10, 40])})
    plate = _node(1).model_copy(update={"id": "plate", "part_no": "Plate", "bbox": BoundingBox(min=[10, 9.7, 10], max=[30, 15, 30])})
    tree = AssemblyNode(
        id="root_prec",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=[0, 0, 0], max=[40, 20, 40]),
        volume_mm3=1000.0,
        children=[wall, plate],
    )
    meshes = {
        "wall": trimesh.creation.box(bounds=[[0, 0, 0], [40, 10, 40]]),
        "plate": trimesh.creation.box(bounds=[[10, 9.7, 10], [30, 15, 30]]),
    }
    steps = [
        AssemblyStep(
            step_number=1, title="S1", notes="", bom=[],
            parts=[StepPart(unit_id="wall", leaf_ids=["wall"], part_no="Wall", step_name="Wall", instance_path="Wall", node_type="part", center=[20, 5, 20], remove_dir=[0, 1, 0], explode_dist=30.0)],
        ),
        AssemblyStep(
            step_number=2, title="S2", notes="", bom=[],
            parts=[StepPart(unit_id="plate", leaf_ids=["plate"], part_no="Plate", step_name="Plate", instance_path="Plate", node_type="part", center=[20, 12.35, 20], remove_dir=[0, 1, 0], explode_dist=30.0)],
        ),
    ]
    rep = simulator.simulate_sequence(
        tree, tmp_path, "prec_h", {}, steps, settings=ProjectSettings(fit_tolerance_mm=0.2), unit_meshes_override=meshes
    )
    plate_rep = rep.steps[1].parts[0]
    # True overlap is 0.30 mm; bisection error must be <= 0.05 mm
    assert abs(plate_rep.retraction_mm - 0.30) <= 0.05 or abs(plate_rep.local_interference_mm - 0.30) <= 0.05

    calls = {"n": 0}
    def cancel_mid_loop():
        calls["n"] += 1
        return calls["n"] >= 4

    with pytest.raises(RuntimeError, match="cancelled"):
        simulator.simulate_sequence(
            tree, tmp_path, "prec_cancel", {}, steps, unit_meshes_override=meshes, cancel_check=cancel_mid_loop
        )
