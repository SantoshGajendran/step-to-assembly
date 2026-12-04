"""Tests for the purely geometry- and contact-graph-driven Dynamic Auto-Sequence Engine."""

from __future__ import annotations

import copy
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app.main import CACHE_DIR, process_step_sync  # noqa: E402
from app.models import AssemblyNode, AssemblyStep, ProjectSettings, StepPart  # noqa: E402
from app.sequence_engine import generate_assembly_sequence, generate_auto_recorded_sequence  # noqa: E402
from fixtures.build_fixtures import ensure_all_fixtures  # noqa: E402


def _unit_rank_map(steps: list[dict]) -> dict[str, int]:
    order: dict[str, int] = {}
    pos = 0
    for st in steps:
        for sp in st["parts"]:
            order[sp["part_no"]] = pos
            pos += 1
    return order


def test_base_to_top_physical_support_flows():
    fixtures = ensure_all_fixtures()

    # 1. Gearbox (Z-up): Base -> Side walls -> Internal shaft & gears -> Top cover
    gb = process_step_sync(ROOT / "samples" / "Gearbox_Assembly.step")
    gb_steps = generate_assembly_sequence(
        gb.tree, CACHE_DIR, gb.file_hash, gb.glb_files, settings=ProjectSettings(up_axis="+Z")
    )
    gb_pos = _unit_rank_map(gb_steps)
    assert gb_pos["HS100-BASE"] < gb_pos["HS101-SIDE_1"]
    assert gb_pos["HS100-BASE"] < gb_pos["HS101-SIDE_2"]
    assert gb_pos["HS101-SIDE_1"] < gb_pos["SH300-MAIN"]
    assert gb_pos["HS101-SIDE_2"] < gb_pos["SH300-MAIN"]
    assert gb_pos["SH300-MAIN"] < gb_pos["SUB_COVER_1"]
    assert gb_pos["GR401-LARGE"] < gb_pos["SUB_COVER_1"]
    assert gb_pos["GR402-SMALL"] < gb_pos["SUB_COVER_1"]

    # 2. Hollow frame interior (+Y up): Frame -> Shelf -> Block -> Pin
    hf = process_step_sync(fixtures["hollow_frame_interior"])
    hf_pos = _unit_rank_map([s.model_dump() for s in hf.steps])
    assert hf_pos["FRAME_MAIN"] < hf_pos["INNER_SHELF"] < hf_pos["INNER_BLOCK"] < hf_pos["FASTENER_PIN"]

    # 3. Thin panel box (+Y up): Base -> Side walls -> Top cover
    tp = process_step_sync(fixtures["thin_panel_box"])
    tp_pos = _unit_rank_map([s.model_dump() for s in tp.steps])
    for wall in ("PANEL_FRONT", "PANEL_REAR", "PANEL_LEFT", "PANEL_RIGHT"):
        assert tp_pos["BASE_PLATE"] < tp_pos[wall] < tp_pos["PANEL_TOP"]

    # 4. Z-up tower (+Z up): Base -> Column -> Cap
    zt = process_step_sync(fixtures["z_up_tower"])
    zt_steps = generate_assembly_sequence(
        zt.tree, CACHE_DIR, zt.file_hash, zt.glb_files, settings=ProjectSettings(up_axis="+Z")
    )
    zt_pos = _unit_rank_map(zt_steps)
    assert zt_pos["TOWER_BASE"] < zt_pos["TOWER_COLUMN"] < zt_pos["TOWER_CAP"]


def test_zero_name_or_prefix_dependency():
    """Sequencer must produce identical unit order when all names/part_nos are obfuscated."""
    gb = process_step_sync(ROOT / "samples" / "Gearbox_Assembly.step")
    orig_steps = generate_assembly_sequence(
        gb.tree, CACHE_DIR, gb.file_hash, gb.glb_files, settings=ProjectSettings(up_axis="+Z")
    )
    orig_ids = [sp["unit_id"] for st in orig_steps for sp in st["parts"]]

    # Deep copy tree and erase all meaningful names/prefixes
    anon_tree = copy.deepcopy(gb.tree)

    def _anonymize(node: AssemblyNode, counter: list[int]) -> None:
        idx = counter[0]
        counter[0] += 1
        node.part_no = f"ANON_{idx}"
        node.step_name = f"ITEM_{idx}"
        node.instance_name = f"INST_{idx}"
        for c in node.children:
            _anonymize(c, counter)

    _anonymize(anon_tree, [0])
    anon_steps = generate_assembly_sequence(
        anon_tree, CACHE_DIR, gb.file_hash, gb.glb_files, settings=ProjectSettings(up_axis="+Z")
    )
    anon_ids = [sp["unit_id"] for st in anon_steps for sp in st["parts"]]
    assert anon_ids == orig_ids


def test_exploded_boxes_never_overlap_within_step_and_respect_settings():
    fixtures = ensure_all_fixtures()
    tp = process_step_sync(fixtures["thin_panel_box"])
    unit_by_id = {u.id: u for u in tp.tree.children}

    # Respects custom max_parts_per_step from ProjectSettings
    steps_max2 = generate_assembly_sequence(
        tp.tree,
        CACHE_DIR,
        tp.file_hash,
        tp.glb_files,
        settings=ProjectSettings(max_parts_per_step=2, tolerance_mm=2.0, up_axis="+Y"),
    )
    assert all(len(st["parts"]) <= 2 for st in steps_max2)

    # Exploded AABBs within any step must never overlap each other
    for st in tp.steps:
        exploded = []
        for sp in st.parts:
            assert sp.explode_dist > 0.0
            u = unit_by_id[sp.unit_id]
            assert u.bbox is not None
            d = np.array(sp.remove_dir, dtype=np.float64) * sp.explode_dist
            b0 = np.array(u.bbox.min) + d
            b1 = np.array(u.bbox.max) + d
            for eb0, eb1 in exploded:
                ov = np.all(b0 <= eb1) and np.all(b1 >= eb0)
                assert not ov, f"Exploded overlap in {st.title}: {sp.part_no}"
            exploded.append((b0, b1))


def test_manual_sequence_always_takes_priority():
    fixtures = ensure_all_fixtures()
    tp = process_step_sync(fixtures["thin_panel_box"])
    base_u = next(u for u in tp.tree.children if u.part_no == "BASE_PLATE")
    top_u = next(u for u in tp.tree.children if u.part_no == "PANEL_TOP")

    manual = [
        AssemblyStep(
            step_number=1,
            title="Custom Manual Base",
            notes="Manual priority",
            bom=[],
            source="manual",
            parts=[
                StepPart(
                    unit_id=base_u.id,
                    leaf_ids=[base_u.id],
                    part_no=base_u.part_no,
                    step_name=base_u.step_name,
                    instance_path=base_u.instance_path,
                    node_type="part",
                    center=[0.0, 6.0, 0.0],
                    remove_dir=[0.0, 1.0, 0.0],
                    explode_dist=50.0,
                )
            ],
        ),
        AssemblyStep(
            step_number=2,
            title="Custom Manual Early Top",
            notes="Manual priority override",
            bom=[],
            source="manual",
            parts=[
                StepPart(
                    unit_id=top_u.id,
                    leaf_ids=[top_u.id],
                    part_no=top_u.part_no,
                    step_name=top_u.step_name,
                    instance_path=top_u.instance_path,
                    node_type="part",
                    center=[0.0, 192.75, 0.0],
                    remove_dir=[0.0, 1.0, 0.0],
                    explode_dist=50.0,
                )
            ],
        ),
    ]
    out = generate_auto_recorded_sequence(
        tp.tree,
        CACHE_DIR,
        tp.file_hash,
        tp.glb_files,
        existing_steps=manual,
        mode="remaining",
        settings=ProjectSettings(up_axis="+Y"),
    )
    # Manual steps remain first and untouched; missing support for early top is warned
    assert out["steps"][0]["title"] == "Custom Manual Base"
    assert out["steps"][1]["title"] == "Custom Manual Early Top"
    assert out["steps"][0]["source"] == "manual"
    assert out["steps"][1]["source"] == "manual"
    assert len(out["support_warnings"]) >= 1
    covered = {sp["unit_id"] for st in out["steps"] for sp in st["parts"]}
    assert len(covered) == 6


def test_monotonic_tier_flow_and_min3_max8_step_bounds():
    """Large assemblies must flow strictly Base->Uprights->Decks->Inner->Panels->Doors with 3..8 parts/step."""
    res = process_step_sync(ROOT / "samples" / "MD3400-1-V2.STEP")
    steps = generate_assembly_sequence(
        res.tree,
        CACHE_DIR,
        res.file_hash,
        res.glb_files,
        settings=ProjectSettings(min_parts_per_step=3, max_parts_per_step=8, tolerance_mm=2.0, up_axis="+Y"),
        up_axis="+Y",
    )
    assert 10 <= len(steps) <= 22
    assert all(3 <= len(st["parts"]) <= 8 for st in steps)

    # Tier rank per part across steps must be strictly non-decreasing (zero backtracking to base/uprights/decks)
    role_order = {
        "Base Frame": 0,
        "Side Frame / Upright": 1,
        "Deck / Shelf / Plate": 2,
        "Internal Component": 3,
        "Outer Panel / Cover": 4,
        "Outer Door / Closure": 5,
    }
    part_ranks = [role_order[sp["role"]] for st in steps for sp in st["parts"]]
    assert part_ranks == sorted(part_ranks)

    # Zero exploded AABB overlap inside every generated step
    unit_by_id = {u.id: u for u in res.tree.children}
    for st in steps:
        exploded = []
        for sp in st["parts"]:
            u = unit_by_id[sp["unit_id"]]
            assert u.bbox is not None
            d = np.array(sp["remove_dir"], dtype=np.float64) * sp["explode_dist"]
            b0 = np.array(u.bbox.min) + d
            b1 = np.array(u.bbox.max) + d
            for eb0, eb1 in exploded:
                assert not (np.all(b0 <= eb1) and np.all(b1 >= eb0))
            exploded.append((b0, b1))
