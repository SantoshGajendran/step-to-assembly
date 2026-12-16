from __future__ import annotations

from pathlib import Path
import re
import sys

import trimesh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app.models import (  # noqa: E402
    AssemblyNode,
    BoundingBox,
    CustomSubassemblyGroup,
    ProjectSettings,
)
from app.sequence_engine import (  # noqa: E402
    _compute_kendall_tau_distance,
    _get_cached_solver_context,
    _solve_beam_sequence,
    _solve_forward_strategy,
    generate_auto_recorded_sequence,
)


def _node(uid: str, name: str, path: str, bmin: list[float], bmax: list[float]) -> AssemblyNode:
    cx = 0.5 * (bmin[0] + bmax[0])
    cy = 0.5 * (bmin[1] + bmax[1])
    cz = 0.5 * (bmin[2] + bmax[2])
    vol = max(1.0, (bmax[0] - bmin[0]) * (bmax[1] - bmin[1]) * (bmax[2] - bmin[2]))
    return AssemblyNode(
        id=uid,
        instance_name=name,
        step_name=name,
        part_no=name,
        instance_path=path,
        node_type="part",
        transform=[1, 0, 0, cx, 0, 1, 0, cy, 0, 0, 1, cz, 0, 0, 0, 1],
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


def _flatten_ids(steps: list[dict]) -> list[str]:
    return [sp["unit_id"] for st in steps for sp in st.get("parts", [])]


def test_discriminating_fixtures_across_strategies_no_cosmetic_aliases(tmp_path: Path):
    fhash = "p2_disc_00000001"
    # Base plate spans X[-200,200], Z[-100,100], with asymmetric parts along Y and Z and X
    nodes = [
        _node("base", "Base_Chassis", "Root/Base_Chassis", [-200.0, 0.0, -100.0], [200.0, 10.0, 100.0]),
        _node("u_left_tall", "Module_Left_Tall", "Root/ModL/P1", [-170.0, 10.0, -30.0], [-120.0, 70.0, 30.0]),
        _node("u_mid_deep", "Inner_Core_Block", "Root/Core/C1", [-20.0, 10.0, -20.0], [20.0, 50.0, 20.0]),
        _node("u_right_short", "Module_Right_Short", "Root/ModR/P1", [120.0, 10.0, 40.0], [170.0, 35.0, 80.0]),
        _node("u_front_post", "Post_Front", "Root/Posts/Front", [-60.0, 10.0, -90.0], [-30.0, 55.0, -60.0]),
        _node("u_rear_post", "Post_Rear", "Root/Posts/Rear", [50.0, 10.0, 60.0], [80.0, 80.0, 90.0]),
    ]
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
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        children=nodes,
    )
    units_ord, ctx = _get_cached_solver_context(nodes, tmp_path, fhash, glbs, 2.0, "+Y")
    settings = ProjectSettings(sequence_strategy="auto", anchor_unit_id="base", line_axis="+X")

    orders: dict[str, list[str]] = {}
    for strat in ("outside_in", "bottom_up", "exposure_peel", "line_sweep", "inside_out", "subassembly_first"):
        out = generate_auto_recorded_sequence(
            tree,
            tmp_path,
            fhash,
            glbs,
            existing_steps=[],
            mode="full",
            granularity="units",
            settings=settings.model_copy(update={"sequence_strategy": strat}),
            strategy=strat,
        )
        ids = _flatten_ids(out["steps"])
        assert len(ids) == len(nodes), f"{strat} omitted parts: {ids}"
        assert set(ids) == {nd.id for nd in nodes}
        assert ids[0] == "base", f"{strat} violated base-first: {ids}"
        orders[strat] = ids

    # Line Sweep +X must move along X strictly earlier than bottom_up/inside_out
    assert _compute_kendall_tau_distance(orders["line_sweep"], orders["bottom_up"])["distance"] > 0
    assert len({tuple(v) for v in orders.values()}) >= 3


def test_subassembly_first_completes_custom_and_path_subassemblies(tmp_path: Path):
    fhash = "p2_subf_00000002"
    nodes = [
        _node("base", "Chassis_Base", "Asm/Chassis_Base", [-200.0, 0.0, -100.0], [200.0, 10.0, 100.0]),
        _node("a1", "Alpha_Block", "Asm/SubAlpha/Alpha_1", [-150.0, 10.0, -20.0], [-110.0, 35.0, 20.0]),
        _node("a2", "Alpha_Plate", "Asm/SubAlpha/Alpha_2", [-150.0, 35.0, -20.0], [-110.0, 55.0, 20.0]),
        _node("b1", "Beta_Block", "Asm/SubBeta/Beta_1", [100.0, 10.0, -20.0], [140.0, 35.0, 20.0]),
        _node("b2", "Beta_Plate", "Asm/SubBeta/Beta_2", [100.0, 35.0, -20.0], [140.0, 55.0, 20.0]),
        _node("loose1", "Standalone_Pad", "Asm/Standalone_Pad", [-10.0, 10.0, -10.0], [10.0, 25.0, 10.0]),
    ]
    glbs = {}
    for nd in nodes:
        glbs[nd.id] = f"{nd.id}.glb"
        _write_box_glb(tmp_path, fhash, nd.id, nd.bbox.min, nd.bbox.max)

    custom_groups = [
        CustomSubassemblyGroup(group_id="grp_alpha", title="AlphaGroup", leaf_ids=["a1", "a2"]),
        CustomSubassemblyGroup(group_id="grp_beta", title="BetaGroup", leaf_ids=["b1", "b2"]),
    ]
    units_ord, ctx = _get_cached_solver_context(nodes, tmp_path, fhash, glbs, 2.0, "+Y")
    steps = _solve_forward_strategy(
        "subassembly_first",
        units_ord,
        ctx,
        anchor_unit_id="base",
        custom_subassembly_groups=custom_groups,
    )
    order = _flatten_ids(steps)
    assert set(order) == {nd.id for nd in nodes}
    # Alpha group indices must be consecutive, Beta group indices must be consecutive, and before standalone loose1
    ia1, ia2 = order.index("a1"), order.index("a2")
    ib1, ib2 = order.index("b1"), order.index("b2")
    assert abs(ia1 - ia2) == 1, f"Alpha subassembly split apart in {order}"
    assert abs(ib1 - ib2) == 1, f"Beta subassembly split apart in {order}"
    assert max(ia1, ia2, ib1, ib2) < order.index("loose1"), f"Loose part placed before subassemblies in {order}"


def test_beam_truncation_preserves_all_parts_and_flags_fallback(tmp_path: Path):
    fhash = "p2_beam_00000003"
    nodes = [
        _node("base", "Base", "Root/Base", [-100.0, 0.0, -100.0], [100.0, 10.0, 100.0]),
        _node("p1", "Post1", "Root/Post1", [-60.0, 10.0, -60.0], [-40.0, 40.0, -40.0]),
        _node("p2", "Post2", "Root/Post2", [40.0, 10.0, -60.0], [60.0, 40.0, -40.0]),
        _node("p3", "Post3", "Root/Post3", [-60.0, 10.0, 40.0], [-40.0, 40.0, 60.0]),
        _node("p4", "Post4", "Root/Post4", [40.0, 10.0, 40.0], [60.0, 40.0, 60.0]),
    ]
    glbs = {}
    for nd in nodes:
        glbs[nd.id] = f"{nd.id}.glb"
        _write_box_glb(tmp_path, fhash, nd.id, nd.bbox.min, nd.bbox.max)
    units_ord, ctx = _get_cached_solver_context(nodes, tmp_path, fhash, glbs, 2.0, "+Y")

    steps = _solve_beam_sequence(
        units_ord,
        ctx,
        beam_width=2,
        max_checks=2,  # Force immediate budget truncation
        anchor_unit_id="base",
    )
    order = _flatten_ids(steps)
    assert len(order) == len(nodes)
    assert set(order) == {nd.id for nd in nodes}
    assert "reached check budget" in (steps[0].get("notes") or "")


def test_frontend_primary_strategy_cap_and_parameter_applicability():
    components_dir = ROOT / "frontend" / "src" / "components"
    rec_tsx = (components_dir / "SequenceStagePanel.tsx").read_text(encoding="utf-8")
    recording_dir = components_dir / "recording"
    if recording_dir.is_dir():
        rec_tsx += "\n" + "\n".join(
            path.read_text(encoding="utf-8") for path in sorted(recording_dir.glob("*.tsx"))
        )
    step_tsx = (components_dir / "StepEditorPanel.tsx").read_text(encoding="utf-8")
    steps_dir = components_dir / "steps"
    if steps_dir.is_dir():
        step_tsx += "\n" + "\n".join(
            path.read_text(encoding="utf-8") for path in sorted(steps_dir.glob("*.tsx"))
        )

    # Primary options before <optgroup label="Advanced"> in RecordSequencePanel must be <= 5
    rec_sel_m = re.search(r'aria-label="Build strategy".*?</select>', rec_tsx, re.DOTALL)
    assert rec_sel_m is not None
    rec_before_adv = rec_sel_m.group(0).split('<optgroup label="Advanced">')[0]
    rec_primary_opts = re.findall(r"<option\s+value=", rec_before_adv)
    assert len(rec_primary_opts) <= 5

    # Same check in StepEditorPanel range selector
    step_sel_m = re.search(r'aria-label="Step range strategy".*?</select>', step_tsx, re.DOTALL)
    assert step_sel_m is not None
    step_before_adv = step_sel_m.group(0).split('<optgroup label="Advanced">')[0]
    step_primary_opts = re.findall(r"<option\s+value=", step_before_adv)
    assert len(step_primary_opts) <= 5

    # Exposure band input only shown for exposure_peel, and profile disabled when mounting_tree_*
    assert "strategy === 'exposure_peel' && onChangeExposureBandMargin" in rec_tsx
    assert "disabled={strategy.startsWith('mounting_tree_')}" in rec_tsx
