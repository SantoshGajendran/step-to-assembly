"""Milestone Q1 tests: Holder (Support) Graph unit tests + MD3409-1-V2 debug view E2E."""

import sys
import tempfile
import time
from pathlib import Path
import numpy as np
import requests
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.holder_graph import (
    build_holder_graph,
    detect_up_axis,
    select_base_units,
    unit_bbox,
)
from app.models import AssemblyNode, BoundingBox, SequencerSettings
from app.sequence_engine import build_contact_graph

MD3409_PATH = Path(r"C:\Santosh\Development\step-to-assembly\MD3409-1-V2.STEP")
OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\q1_holder_graph.png"
)


def _node(uid: str, name: str, bmin: list[float], bmax: list[float]) -> AssemblyNode:
    vol = float((bmax[0] - bmin[0]) * (bmax[1] - bmin[1]) * (bmax[2] - bmin[2]))
    return AssemblyNode(
        id=uid,
        part_no=name,
        step_name=name,
        instance_name=name,
        instance_path=uid,
        node_type="part",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=vol,
    )


def test_unit_holder_graph() -> None:
    cfg = SequencerSettings()
    # Base + 2 tall side frames + mid-deck held only laterally by the 2 side frames
    units = [
        _node("base", "X_BASE", [0, 0, 0], [400, 20, 400]),
        _node("left", "X_LEFT", [0, 20, 0], [20, 500, 400]),
        _node("right", "X_RIGHT", [380, 20, 0], [400, 500, 400]),
        _node("deck", "X_DECK", [20, 240, 10], [380, 255, 390]),
    ]
    boxes = [unit_bbox(u) for u in units]
    adj = build_contact_graph(units, tol_mm=2.0)
    up_idx, up_sign = detect_up_axis(boxes, "auto")
    assert (up_idx, up_sign) == (1, 1)

    base_ids = select_base_units(units, boxes, adj, up_idx, up_sign, cfg)
    assert 0 in base_ids

    hg = build_holder_graph(units, boxes, adj, up_idx, up_sign, base_ids, cfg)
    nodes = {n["unit_id"]: n for n in hg["nodes"]}
    assert nodes["base"]["grounded"] is True
    assert nodes["left"]["grounded"] is True
    assert 0 in nodes["left"]["under_supports"]
    # Deck is held laterally by left (1) and right (2)
    assert set(nodes["deck"]["side_holders"]) >= {1, 2}
    assert nodes["deck"]["needs_holders"] is True
    assert nodes["deck"]["required_holders"] >= 1
    assert nodes["deck"]["grounded"] is True
    print("Q1 UNIT TESTS PASSED")


def test_e2e_md3409_holder_graph() -> None:
    base = "http://127.0.0.1:8000"
    before_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    before_ids = {r["project_id"] for r in before_recent}

    assert MD3409_PATH.exists(), f"Missing {MD3409_PATH}"
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(base, wait_until="networkidle")

        # Upload MD3409-1-V2.STEP
        page.locator("input[type='file']").first.set_input_files(str(MD3409_PATH))

        page.wait_for_selector("button:has-text('Holders')", timeout=120000)
        page.get_by_role("button", name="Holders", exact=True).click()
        panel = page.locator("[data-testid='holder-graph-panel']")
        panel.wait_for(state="visible", timeout=15000)
        page.wait_for_selector("[data-holder-part]", timeout=15000)

        # Select a mid-elevation part (row 5) to highlight it and its holders
        rows = panel.locator("tbody tr")
        assert rows.count() > 5
        rows.nth(5).click()
        page.wait_for_timeout(400)
        assert "Under-supports" in panel.inner_text()
        assert "Side-holders" in panel.inner_text()

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("Q1 SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()

    after_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    after_ids = {r["project_id"] for r in after_recent}
    assert after_ids == before_ids, f"Recent list changed: {after_ids ^ before_ids}"
    print("Q1 E2E ON MD3409-1-V2 PASSED")


if __name__ == "__main__":
    test_unit_holder_graph()
    test_e2e_md3409_holder_graph()
