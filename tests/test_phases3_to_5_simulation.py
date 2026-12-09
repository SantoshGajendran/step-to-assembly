"""Tests for Phases 3-5: Static/Process Checks, Prefix Cache, and Saved-State Export Badge."""

from __future__ import annotations

import sys
from pathlib import Path

import trimesh

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.models import (
    AssemblyNode,
    AssemblyStep,
    BoundingBox,
    ImportResult,
    JointSpec,
    ProjectSettings,
    StepPart,
)
from app.pdf_exporter import export_interactive_html
from app.simulator import (
    compute_simulation_badge,
    save_simulation_report,
    simulate_sequence,
)


_ID4 = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _node(uid: str, name: str, bmin: list[float], bmax: list[float]) -> AssemblyNode:
    return AssemblyNode(
        id=uid,
        instance_name=f"{name}_1",
        step_name=name,
        part_no=name,
        instance_path=f"Root/{name}_1",
        node_type="part",
        transform=list(_ID4),
        bbox=BoundingBox(min=bmin, max=bmax),
    )


def _tree(children: list[AssemblyNode]) -> AssemblyNode:
    return AssemblyNode(
        id="root",
        instance_name="Root_1",
        step_name="Root",
        part_no="Root",
        instance_path="",
        node_type="subassembly",
        transform=list(_ID4),
        children=children,
    )


def _step(num: int, parts: list[tuple[str, str, list[float], float]], torque: str | None = None, locked: bool = False) -> AssemblyStep:
    return AssemblyStep(
        step_number=num,
        title=f"Step {num}",
        notes="",
        bom=[],
        torque_spec=torque,
        locked=locked,
        parts=[
            StepPart(
                unit_id=uid,
                leaf_ids=[uid],
                part_no=pno,
                step_name=pno,
                node_type="part",
                remove_dir=rdir,
                explode_dist=edist,
                center=[0.0, 0.0, 0.0],
            )
            for uid, pno, rdir, edist in parts
        ],
    )


def test_phase3_floating_part_fails_support(tmp_path: Path):
    base = _node("base", "Base_Plate", [0, 0, 0], [100, 10, 100])
    floater = _node("flt", "Floating_Block", [20, 60, 20], [40, 80, 40])
    meshes = {
        "base": trimesh.creation.box(bounds=[[0, 0, 0], [100, 10, 100]]),
        "flt": trimesh.creation.box(bounds=[[20, 60, 20], [40, 80, 40]]),
    }
    rep = simulate_sequence(
        _tree([base, floater]),
        tmp_path,
        "p3_float",
        {},
        [
            _step(1, [("base", "Base_Plate", [0, 1, 0], 50.0)]),
            _step(2, [("flt", "Floating_Block", [0, 1, 0], 50.0)]),
        ],
        unit_meshes_override=meshes,
    )
    assert rep.verdict == "red"
    assert rep.steps[1].parts[0].supported is False
    assert "flt" in rep.steps[1].floating_unit_ids
    assert rep.steps[1].parts_held_count >= 1
    assert "Estimate only" in rep.steps[1].parts_held_note


def test_phase3_fastener_before_host_and_tool_cone(tmp_path: Path):
    host = _node("host", "Bracket", [0, 0, 0], [50, 20, 50])
    bolt = _node("bolt", "M6_Bolt", [20, 20, 20], [26, 32, 26])
    hood = _node("hood", "Top_Hood", [0, 40, 0], [50, 50, 50])
    meshes = {
        "host": trimesh.creation.box(bounds=[[0, 0, 0], [50, 20, 50]]),
        "bolt": trimesh.creation.box(bounds=[[20, 20, 20], [26, 32, 26]]),
        "hood": trimesh.creation.box(bounds=[[0, 40, 0], [50, 50, 50]]),
    }
    settings = ProjectSettings(
        joints=[
            JointSpec(
                joint_id="j1",
                kind="bolt",
                fastener_unit_id="bolt",
                part_no="M6_Bolt",
                host_unit_id="host",
                host_part_no="Bracket",
                mate_unit_ids=["hood"],
                confirmed=True,
            )
        ]
    )

    # Bad: bolt placed before host
    rep_bad = simulate_sequence(
        _tree([host, bolt, hood]),
        tmp_path,
        "p3_fast_bad",
        {},
        [
            _step(1, [("bolt", "M6_Bolt", [0, 1, 0], 50.0)]),
            _step(2, [("host", "Bracket", [0, 1, 0], 50.0)]),
            _step(3, [("hood", "Top_Hood", [0, 1, 0], 50.0)]),
        ],
        settings=settings,
        unit_meshes_override=meshes,
    )
    assert rep_bad.verdict == "red"
    assert rep_bad.steps[0].parts[0].fastener_after_host_ok is False
    assert len(rep_bad.steps[0].fastener_host_issues) == 1

    # Tool cone blocked when hood is placed before bolt
    rep_cone = simulate_sequence(
        _tree([host, bolt, hood]),
        tmp_path,
        "p3_cone",
        {},
        [
            _step(1, [("host", "Bracket", [0, 1, 0], 50.0)]),
            _step(2, [("hood", "Top_Hood", [0, 1, 0], 50.0)]),
            _step(3, [("bolt", "M6_Bolt", [0, 1, 0], 10.0)], torque="12 Nm"),
        ],
        settings=settings,
        unit_meshes_override=meshes,
    )
    bolt_pr = rep_cone.steps[2].parts[0]
    assert bolt_pr.fastener_after_host_ok is True
    assert bolt_pr.tool_access_ok is False
    assert "hood" in bolt_pr.tool_cone_blockers
    assert bolt_pr.tool_cone_segment is not None
    assert len(rep_cone.steps[2].joint_transitions) >= 1


def test_phase3_completeness_and_prefix_cache(tmp_path: Path):
    a = _node("a", "Base_A", [0, 0, 0], [50, 10, 50])
    b = _node("b", "Block_B", [10, 10, 10], [40, 30, 40])
    c = _node("c", "Block_C", [10, 30, 10], [40, 50, 40])
    meshes = {
        "a": trimesh.creation.box(bounds=[[0, 0, 0], [50, 10, 50]]),
        "b": trimesh.creation.box(bounds=[[10, 10, 10], [40, 30, 40]]),
        "c": trimesh.creation.box(bounds=[[10, 30, 10], [40, 50, 40]]),
    }
    tree = _tree([a, b, c])

    # Missing unit c -> completeness_ok == False
    rep_miss = simulate_sequence(
        tree,
        tmp_path,
        "p3_miss",
        {},
        [_step(1, [("a", "Base_A", [0, 1, 0], 50.0)]), _step(2, [("b", "Block_B", [0, 1, 0], 50.0)])],
        unit_meshes_override=meshes,
    )
    assert rep_miss.completeness_ok is False
    assert "c" in rep_miss.missing_unit_ids
    assert rep_miss.verdict == "red"

    # Full run populates prefix cache; editing step 3 hits cache on steps 1 & 2
    steps1 = [
        _step(1, [("a", "Base_A", [0, 1, 0], 50.0)]),
        _step(2, [("b", "Block_B", [0, 1, 0], 50.0)]),
        _step(3, [("c", "Block_C", [0, 1, 0], 50.0)]),
    ]
    rep1 = simulate_sequence(tree, tmp_path, "p3_cache", {}, steps1, unit_meshes_override=meshes)
    assert rep1.completeness_ok is True
    assert rep1.prefix_cache_hits == 0

    steps2 = [
        _step(1, [("a", "Base_A", [0, 1, 0], 50.0)]),
        _step(2, [("b", "Block_B", [0, 1, 0], 50.0)]),
        _step(3, [("c", "Block_C", [0, 1, 0], 80.0)]),
    ]
    rep2 = simulate_sequence(tree, tmp_path, "p3_cache", {}, steps2, unit_meshes_override=meshes)
    assert rep2.prefix_cache_hits == 2
    assert rep2.steps[0].cache_hit is True
    assert rep2.steps[1].cache_hit is True
    assert rep2.steps[2].cache_hit is False


def test_phase5_saved_state_export_badge_and_html(tmp_path: Path):
    a = _node("a", "Base_A", [0, 0, 0], [50, 10, 50])
    b = _node("b", "Block_B", [10, 10, 10], [40, 30, 40])
    meshes = {
        "a": trimesh.creation.box(bounds=[[0, 0, 0], [50, 10, 50]]),
        "b": trimesh.creation.box(bounds=[[10, 10, 10], [40, 30, 40]]),
    }
    tree = _tree([a, b])
    settings = ProjectSettings(fit_tolerance_mm=0.3)
    steps = [
        _step(1, [("a", "Base_A", [0, 1, 0], 50.0)]),
        _step(2, [("b", "Block_B", [0, 1, 0], 50.0)]),
    ]

    # Before simulation -> not_simulated
    b0 = compute_simulation_badge(tree, steps, settings, None)
    assert b0.status == "not_simulated"

    # Saved-project simulation -> passed under stated assumptions
    rep = simulate_sequence(
        tree, tmp_path, "p5_badge", {}, steps, settings=settings, state_source="saved_project", unit_meshes_override=meshes
    )
    save_simulation_report(tmp_path, "p5_badge", rep)
    b1 = compute_simulation_badge(tree, steps, settings, rep)
    assert b1.status == "passed"
    assert b1.label == "Passed under stated assumptions"
    assert b1.step_state_hash == rep.step_state_hash

    # Any edit (locked flag or fit_tolerance_mm) auto-invalidates to stale
    edited_steps = [
        _step(1, [("a", "Base_A", [0, 1, 0], 50.0)], locked=True),
        _step(2, [("b", "Block_B", [0, 1, 0], 50.0)]),
    ]
    b_stale_step = compute_simulation_badge(tree, edited_steps, settings, rep)
    assert b_stale_step.status == "stale"

    b_stale_tol = compute_simulation_badge(tree, steps, ProjectSettings(fit_tolerance_mm=0.5), rep)
    assert b_stale_tol.status == "stale"

    # Export interactive HTML embeds badge + hash
    from app.models import ModelChecks

    res = ImportResult(
        file_hash="p5_badge",
        filename="Test_Asm.step",
        assembly_name="Test_Asm",
        total_instances=2,
        unique_parts=2,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[],
        flat_bom=[],
        steps=steps,
        settings=settings,
        checks=ModelChecks(),
    )
    html_path = export_interactive_html(res, tmp_path, tmp_path)
    html_text = html_path.read_text(encoding="utf-8")
    assert "Passed under stated assumptions" in html_text
    assert rep.step_state_hash in html_text
