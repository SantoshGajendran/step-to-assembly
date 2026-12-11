from __future__ import annotations

from pathlib import Path
import sys

import trimesh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.models import (  # noqa: E402
    AssemblyNode,
    AssemblyStep,
    BoundingBox,
    ProjectSettings,
    StepPart,
)
from app.sequence_engine import (  # noqa: E402
    MAX_ADDED_AMBER_FINDINGS,
    _build_support_dag,
    _classify_all_units,
    _get_cached_solver_context,
    _repair_quality_is_acceptable,
    _select_base_anchor,
    build_mounting_tree,
    diagnose_and_fix_sequence,
    solve_mounting_tree_sequence,
)
from app.simulator import SimulationReport  # noqa: E402


_ID4 = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _part(uid: str, name: str, bmin: list[float], bmax: list[float]) -> AssemblyNode:
    return AssemblyNode(
        id=uid,
        instance_name=name,
        step_name=name,
        part_no=name,
        instance_path=f"Root/{name}",
        node_type="part",
        transform=list(_ID4),
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=max(1.0, (bmax[0] - bmin[0]) * (bmax[1] - bmin[1]) * (bmax[2] - bmin[2])),
        children=[],
    )


def _write_box(cache_dir: Path, fhash: str, uid: str, bmin: list[float], bmax: list[float]) -> None:
    mdir = cache_dir / fhash / "meshes"
    mdir.mkdir(parents=True, exist_ok=True)
    m = trimesh.creation.box(extents=[max(0.5, bmax[i] - bmin[i]) for i in range(3)])
    m.apply_translation([0.5 * (bmin[i] + bmax[i]) for i in range(3)])
    m.export(str(mdir / f"{uid}.glb"))


def test_mounting_tree_contact_evidence_and_base_first_closures_last_gate(tmp_path: Path):
    fhash = "p4_mt_00000001"
    base = _part("z_base", "Base_Chassis", [-100, 0, -100], [100, 10, 100])
    # Cover sits below/next to core alphabetically earlier ('a_cover')
    cover = _part("a_cover", "Front_Cover_Panel", [-90, 10, -90], [90, 20, -70])
    core = _part("m_core", "Inner_Motor", [-15, 10, -15], [15, 50, 15])
    nodes = [cover, core, base]
    glbs = {nd.id: f"{nd.id}.glb" for nd in nodes}
    for nd in nodes:
        _write_box(tmp_path, fhash, nd.id, nd.bbox.min, nd.bbox.max)

    settings = ProjectSettings(
        anchor_unit_id="z_base",
        role_overrides={"Front_Cover_Panel": "panel"},
    )
    units_ord, ctx = _get_cached_solver_context(nodes, tmp_path, fhash, glbs, 2.0, "+Y")
    anchor_idx = _select_base_anchor(ctx[4], ctx[5], set(range(len(units_ord))), units=units_ord, anchor_unit_id="z_base")
    tiers, _ = _classify_all_units(ctx[4], ctx[5], ctx[7], ctx[6], 2.0, anchor_idx, units=units_ord, role_overrides=settings.role_overrides)
    holders, _ = _build_support_dag(ctx[4], ctx[5], tiers, anchor_idx, 2.0)

    mt = build_mounting_tree(units_ord, ctx, anchor_idx, holders, settings=settings)
    assert mt.root_unit_id == "z_base"
    node_map = {nd.unit_id: nd for nd in mt.nodes}
    assert node_map["m_core"].parent_unit_id == "z_base"
    assert node_map["m_core"].parent_reason in {"support", "contact"}

    for strat in ("mounting_tree_bfs", "mounting_tree_dfs"):
        steps = solve_mounting_tree_sequence(strat, units_ord, ctx, mt, holders, role_overrides=settings.role_overrides)
        order = [sp["unit_id"] for st in steps for sp in st["parts"]]
        assert order[0] == "z_base"
        assert order[-1] == "a_cover"


def test_amber_budget_zero_and_rejected_amber_logging(tmp_path: Path, monkeypatch):
    assert MAX_ADDED_AMBER_FINDINGS == 0
    assert _repair_quality_is_acceptable(1, 0, 1, 0, 1, 0) is False  # Never allow +1 Amber under cap=0
    assert _repair_quality_is_acceptable(1, 1, 1, 0, 1, 0) is True   # Reducing Red & unresolved with 0 added Amber passes

    fhash = "p5_amber_00001"
    base = _part("u_base", "Base", [-60, 0, -60], [60, 10, 60])
    blocker = _part("u_lid", "Top_Cover", [-40, 50, -40], [40, 60, 40])
    inner = _part("u_inner", "Core", [-20, 10, -20], [20, 50, 20])
    cap = _part("u_cap", "Finial", [-10, 60, -10], [10, 70, 10])
    nodes = [base, blocker, inner, cap]
    glbs = {nd.id: f"{nd.id}.glb" for nd in nodes}
    for nd in nodes:
        _write_box(tmp_path, fhash, nd.id, nd.bbox.min, nd.bbox.max)
    tree = AssemblyNode(id="root", instance_name="Root", step_name="Root", part_no="Root", instance_path="Root", node_type="subassembly", transform=list(_ID4), children=nodes)

    steps = [
        AssemblyStep(step_number=1, title="Base", notes="", bom=[], parts=[StepPart(unit_id="u_base", leaf_ids=["u_base"], part_no="Base", step_name="Base", node_type="part", explode_dist=50.0, center=[0, 5, 0], remove_dir=[0, 1, 0])]),
        AssemblyStep(step_number=2, title="Lid early", notes="", bom=[], parts=[StepPart(unit_id="u_lid", leaf_ids=["u_lid"], part_no="Top_Cover", step_name="Top_Cover", node_type="part", explode_dist=50.0, center=[0, 55, 0], remove_dir=[0, 1, 0])]),
        AssemblyStep(step_number=3, title="Core late", notes="", bom=[], parts=[StepPart(unit_id="u_inner", leaf_ids=["u_inner"], part_no="Core", step_name="Core", node_type="part", explode_dist=50.0, center=[0, 30, 0], remove_dir=[0, 1, 0])]),
        AssemblyStep(step_number=4, title="Finial", notes="", bom=[], parts=[StepPart(unit_id="u_cap", leaf_ids=["u_cap"], part_no="Finial", step_name="Finial", node_type="part", explode_dist=50.0, center=[0, 65, 0], remove_dir=[0, 1, 0])]),
    ]

    from app.simulator import SIMULATOR_VERSION, compute_step_state_hash

    def _fake_sim(tree_arg, cache_arg, fhash_arg, glb_arg, st_arg, settings=None, **kw):
        is_reordered = len(st_arg) < 2 or not st_arg[1].parts or st_arg[1].parts[0].unit_id != "u_lid"
        return SimulationReport(
            simulator_version=SIMULATOR_VERSION,
            step_state_hash=compute_step_state_hash(tree_arg, st_arg, settings or ProjectSettings()),
            verdict="amber" if is_reordered else "red",
            steps=[],
            red_count=0 if is_reordered else 1,
            amber_count=2 if is_reordered else 0,
            green_count=1,
            completeness_ok=True,
            sequence_complete=True,
            physical_verification_complete=True,
        )

    import app.simulator as sim_mod
    monkeypatch.setattr(sim_mod, "simulate_sequence", _fake_sim)
    baseline_rep = _fake_sim(tree, tmp_path, fhash, glbs, steps, settings=ProjectSettings())
    out = diagnose_and_fix_sequence(tree, tmp_path, fhash, glbs, steps, settings=ProjectSettings(), simulation_report=baseline_rep)
    assert isinstance(out.get("rejected_amber_repairs"), list)
    assert len(out["rejected_amber_repairs"]) >= 1
    assert any("Amber budget" in line or "amber" in line.lower() for line in out["rung_summary"])
