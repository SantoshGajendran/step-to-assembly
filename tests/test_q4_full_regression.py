"""Milestone Q4 tests: Validator, Rename test, Gearbox_Assembly.step, MD3409-1-V2 & Settings UI."""

import random
import sys
import time
from pathlib import Path
import numpy as np
import requests
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.holder_graph import detect_up_axis, select_base_units, unit_bbox
from app.models import AssemblyNode, BoundingBox, SequencerSettings
from app.sequence_engine import build_contact_graph, plan_constructive_sequence, validate_sequence

MD3409_PATH = Path(r"C:\Santosh\Development\step-to-assembly\MD3409-1-V2.STEP")
GEARBOX_PATH = Path(r"C:\Santosh\Development\step-to-assembly\samples\Gearbox_Assembly.step")
OUT_SHOT = Path(
    r"C:\Users\Santosh G\.gemini\antigravity\brain\3f55c8e9-75fa-4655-b4b4-f1bc52d9cf29\scratch\q4_settings_and_validator.png"
)


def _node(uid: str, name: str, bmin: list[float], bmax: list[float]) -> AssemblyNode:
    vol = float(max(1.0, (bmax[0] - bmin[0]) * (bmax[1] - bmin[1]) * (bmax[2] - bmin[2])))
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


def test_validator_and_rename() -> None:
    units = [
        _node("u_base", "BASE_01", [0, 0, 0], [400, 20, 400]),
        _node("u_left", "SIDE_L", [0, 20, 0], [20, 500, 400]),
        _node("u_right", "SIDE_R", [380, 20, 0], [400, 500, 400]),
        _node("u_deck", "MID_DECK", [20, 240, 10], [380, 255, 390]),
    ]
    # 1. Invalid sequence: deck placed before its side holders -> validator catches it
    bad_steps = [
        {"step_number": 1, "parts": [{"unit_id": "u_base"}]},
        {"step_number": 2, "parts": [{"unit_id": "u_deck"}]},
        {"step_number": 3, "parts": [{"unit_id": "u_left"}]},
        # u_right omitted -> unsequenced
    ]
    rep_bad = validate_sequence(units, bad_steps)
    assert rep_bad["valid"] is False
    assert any(x["unit_id"] == "u_deck" for x in rep_bad["before_holders"])
    assert any(x["unit_id"] == "u_right" for x in rep_bad["unsequenced"])

    # 2. Valid sequence
    good_steps = [
        {"step_number": 1, "parts": [{"unit_id": "u_base"}]},
        {"step_number": 2, "parts": [{"unit_id": "u_left"}, {"unit_id": "u_right"}]},
        {"step_number": 3, "parts": [{"unit_id": "u_deck"}]},
    ]
    rep_good = validate_sequence(units, good_steps)
    assert rep_good["valid"] is True, rep_good

    # 3. Rename test: scramble all part names -> identical order structure
    cfg = SequencerSettings()
    boxes = [unit_bbox(u) for u in units]
    adj = build_contact_graph(units, tol_mm=cfg.contact_tolerance_mm)
    up_idx, up_sign = detect_up_axis(boxes, "auto")
    base_ids = select_base_units(units, boxes, adj, up_idx, up_sign, cfg)
    pts = [np.array([0.5 * (b[0] + b[1])]) for b in boxes]
    plan_orig = plan_constructive_sequence(units, boxes, pts, adj, up_idx, up_sign, base_ids, cfg)

    rng = random.Random(999)
    scrambled = [
        _node(u.id, f"SCRAMBLE_{rng.randint(10000, 99999)}", u.bbox.min, u.bbox.max)
        for u in units
    ]
    plan_scram = plan_constructive_sequence(scrambled, boxes, pts, adj, up_idx, up_sign, base_ids, cfg)
    assert [units[i].id for i, _, _ in plan_orig["order"]] == [
        scrambled[i].id for i, _, _ in plan_scram["order"]
    ]
    print("Q4 UNIT VALIDATOR & RENAME TEST PASSED")


def _wait_job(base: str, job_id: str, timeout_s: int = 120) -> dict:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < timeout_s:
        jd = requests.get(f"{base}/api/jobs/{job_id}", timeout=10).json()
        if jd["status"] in ("done", "error", "cancelled"):
            return jd
        time.sleep(0.3)
    raise TimeoutError(f"Job {job_id} timed out")


def test_e2e_md3409_gearbox_and_settings_ui() -> None:
    base = "http://127.0.0.1:8000"
    before_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    before_ids = {r["project_id"] for r in before_recent}

    # 1. Validate MD3409-1-V2 (3156fb6246966d01)
    r_val = requests.post(
        f"{base}/api/project/3156fb6246966d01/validate-sequence",
        json={},
        timeout=180,
    )
    assert r_val.ok, r_val.text
    v_md = r_val.json()
    print(
        f"MD3409-1-V2 VALIDATION: units={v_md['total_units']}, "
        f"unseq={len(v_md['unsequenced'])}, dups={len(v_md['duplicates'])}, "
        f"floating={len(v_md['floating_parts'])}, before_holders={len(v_md['before_holders'])}, "
        f"overlaps={len(v_md['overlaps'])}, collisions={len(v_md['path_collisions'])}"
    )
    assert v_md["unsequenced"] == [] and v_md["duplicates"] == []

    # 2. Upload & validate Gearbox_Assembly.step with zero code changes
    assert GEARBOX_PATH.exists(), f"Missing {GEARBOX_PATH}"
    with GEARBOX_PATH.open("rb") as f:
        up = requests.post(
            f"{base}/api/upload",
            files={"file": (GEARBOX_PATH.name, f, "application/octet-stream")},
            timeout=30,
        ).json()
    jd_gb = _wait_job(base, up["job_id"])
    assert jd_gb["status"] == "done", jd_gb.get("error")
    gb_res = jd_gb["result"]
    gb_val = requests.post(
        f"{base}/api/project/{gb_res['file_hash']}/validate-sequence",
        json={},
        timeout=30,
    ).json()
    assert gb_val["unsequenced"] == [] and gb_val["duplicates"] == []
    print(f"GEARBOX_ASSEMBLY PASSED: steps={len(gb_res['steps'])}, units={gb_val['total_units']}")

    # 3. Settings UI screenshot on MD3409-1-V2
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(base, wait_until="networkidle")
        page.locator("input[type='file']").first.set_input_files(str(MD3409_PATH))
        page.wait_for_selector("button:has-text('S1')", timeout=120000)

        page.locator("button[title='Project Settings']").click()
        modal = page.locator("[data-testid='project-settings-modal']")
        modal.wait_for(state="visible", timeout=5000)
        assert "dynamic sequencer thresholds" in modal.inner_text().lower()
        assert "min holders" in modal.inner_text().lower()

        OUT_SHOT.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(OUT_SHOT))
        print("Q4 SCREENSHOT SAVED:", OUT_SHOT)
        browser.close()

    after_recent = requests.get(f"{base}/api/asmproj/recent", timeout=10).json()
    after_ids = {r["project_id"] for r in after_recent}
    assert after_ids == before_ids, f"Recent list changed: {after_ids ^ before_ids}"
    print("Q4 FULL REGRESSION & ISOLATION PASSED")


if __name__ == "__main__":
    test_validator_and_rename()
    test_e2e_md3409_gearbox_and_settings_ui()
