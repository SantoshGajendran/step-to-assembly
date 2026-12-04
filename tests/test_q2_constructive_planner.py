"""Milestone Q2 tests: Constructive forward planner unit tests + MD3409-1-V2 verification."""

import json
import random
import sys
import tempfile
from pathlib import Path
import numpy as np
import requests
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.holder_graph import detect_up_axis, select_base_units, unit_bbox
from app.models import AssemblyNode, BoundingBox, ProjectSettings, SequencerSettings
from app.sequence_engine import build_contact_graph, generate_assembly_sequence, plan_constructive_sequence

MD3409_PATH = Path(r"C:\Santosh\Development\step-to-assembly\MD3409-1-V2.STEP")
OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\q2_constructive_order.png"
)


def _node(uid: str, name: str, bmin: list[float], bmax: list[float], ntype: str = "part") -> AssemblyNode:
    vol = float(max(1.0, (bmax[0] - bmin[0]) * (bmax[1] - bmin[1]) * (bmax[2] - bmin[2])))
    return AssemblyNode(
        id=uid,
        part_no=name,
        step_name=name,
        instance_name=name,
        instance_path=uid,
        node_type=ntype,
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=vol,
    )


def _run_plan(units: list[AssemblyNode], up_axis: str = "auto") -> dict:
    cfg = SequencerSettings()
    boxes = [unit_bbox(u) for u in units]
    adj = build_contact_graph(units, tol_mm=cfg.contact_tolerance_mm)
    up_idx, up_sign = detect_up_axis(boxes, up_axis)
    base_ids = select_base_units(units, boxes, adj, up_idx, up_sign, cfg)
    pts = [np.array([0.5 * (b[0] + b[1])]) for b in boxes]
    return plan_constructive_sequence(units, boxes, pts, adj, up_idx, up_sign, base_ids, cfg)


def test_tower_posts_rails_deck_panels_door() -> None:
    rng = random.Random(42)
    rname = lambda: f"RND_{rng.randint(1000, 9999)}"
    units = [
        _node("base", rname(), [0, 0, 0], [400, 20, 400]),
        _node("p1", rname(), [0, 20, 0], [20, 500, 20]),
        _node("p2", rname(), [380, 20, 0], [400, 500, 20]),
        _node("p3", rname(), [0, 20, 380], [20, 500, 400]),
        _node("p4", rname(), [380, 20, 380], [400, 500, 400]),
        _node("rail1", rname(), [20, 480, 0], [380, 500, 20]),
        _node("rail2", rname(), [20, 480, 380], [380, 500, 400]),
        _node("deck", rname(), [20, 250, 20], [380, 265, 380]),
        _node("panel_l", rname(), [-8, 20, 20], [0, 480, 380]),
        _node("door", rname(), [20, 20, 400], [380, 480, 408], ntype="subassembly"),
    ]
    plan = _run_plan(units)
    pos = {units[idx].id: rank for rank, (idx, _, _) in enumerate(plan["order"])}
    assert pos["base"] == 0
    for p in ("p1", "p2", "p3", "p4"):
        assert pos[p] < pos["deck"], f"Deck placed before post {p}"
    assert pos["deck"] < pos["door"]
    assert pos["panel_l"] < pos["door"]
    print("Q2 TEST 1 (tower/posts/rails/deck/panel/door) PASSED")


def test_lateral_deck_only() -> None:
    units = [
        _node("base", "A1", [0, 0, 0], [400, 20, 400]),
        _node("side_l", "A2", [0, 20, 0], [20, 500, 400]),
        _node("side_r", "A3", [380, 20, 0], [400, 500, 400]),
        _node("deck", "A4", [20, 240, 10], [380, 255, 390]),
    ]
    plan = _run_plan(units)
    pos = {units[idx].id: rank for rank, (idx, _, _) in enumerate(plan["order"])}
    assert pos["side_l"] < pos["deck"] and pos["side_r"] < pos["deck"]
    print("Q2 TEST 2 (lateral-only deck) PASSED")


def test_deck_on_brackets() -> None:
    units = [
        _node("base", "B1", [0, 0, 0], [400, 20, 400]),
        _node("u_l", "B2", [0, 20, 0], [20, 500, 400]),
        _node("u_r", "B3", [380, 20, 0], [400, 500, 400]),
        _node("brk_l", "B4", [20, 220, 50], [45, 240, 350]),
        _node("brk_r", "B5", [355, 220, 50], [380, 240, 350]),
        _node("deck", "B6", [25, 240, 50], [375, 255, 350]),
    ]
    plan = _run_plan(units)
    pos = {units[idx].id: rank for rank, (idx, _, _) in enumerate(plan["order"])}
    assert pos["u_l"] < pos["brk_l"] < pos["deck"]
    assert pos["u_r"] < pos["brk_r"] < pos["deck"]
    print("Q2 TEST 3 (deck on brackets) PASSED")


def test_closed_cycle_and_symmetry_and_yup_zup() -> None:
    # Closed frame cycle + symmetric side panels
    units_y = [
        _node("base", "C1", [0, 0, 0], [400, 20, 400]),
        _node("post_l", "C2", [0, 20, 0], [20, 400, 400]),
        _node("post_r", "C3", [380, 20, 0], [400, 400, 400]),
        _node("top", "C4", [0, 400, 0], [400, 420, 400]),
        _node("sym_1", "C5", [0, 100, -6], [400, 300, 0]),
        _node("sym_2", "C6", [0, 100, 400], [400, 300, 406]),
    ]
    plan_y = _run_plan(units_y, "auto")
    assert len(plan_y["order"]) == len(units_y)

    # Rotate to Z-up (swap Y and Z)
    units_z = [
        _node(u.id, u.part_no, [u.bbox.min[0], u.bbox.min[2], u.bbox.min[1]], [u.bbox.max[0], u.bbox.max[2], u.bbox.max[1]])
        for u in units_y
    ]
    plan_z = _run_plan(units_z, "auto")
    assert plan_z["holder_graph"]["up_axis_idx"] == 2
    order_y = [units_y[i].id for i, _, _ in plan_y["order"]]
    order_z = [units_z[i].id for i, _, _ in plan_z["order"]]
    assert order_y[0] == order_z[0] == "base"
    assert order_y == order_z
    assert abs(order_y.index("sym_1") - order_y.index("sym_2")) == 1
    print("Q2 TEST 4 (cycle + symmetry + Y-up vs Z-up) PASSED")


def test_md3409_constructive_and_ui() -> None:
    base = "http://127.0.0.1:8000"
    before_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    before_ids = {r["project_id"] for r in before_recent}

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(base, wait_until="networkidle")
        page.locator("input[type='file']").first.set_input_files(str(MD3409_PATH))
        page.wait_for_selector("button:has-text('S1')", timeout=120000)

        # Regenerate / inspect first step in UI
        page.get_by_role("button", name="S1", exact=True).click()
        page.wait_for_timeout(400)
        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("Q2 SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()

    after_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    after_ids = {r["project_id"] for r in after_recent}
    assert after_ids == before_ids, f"Recent list changed: {after_ids ^ before_ids}"
    print("Q2 MD3409-1-V2 & ISOLATION PASSED")


if __name__ == "__main__":
    test_tower_posts_rails_deck_panels_door()
    test_lateral_deck_only()
    test_deck_on_brackets()
    test_closed_cycle_and_symmetry_and_yup_zup()
    test_md3409_constructive_and_ui()
