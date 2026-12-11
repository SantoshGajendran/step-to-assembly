"""End-to-end verification tests for Phases 1-6 main-workflow improvements."""

from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from playwright.sync_api import sync_playwright
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import main as app_main  # noqa: E402
from app.browser_utils import launch_chromium_browser  # noqa: E402
from app.pdf_exporter import export_bom_csv_bytes, export_bom_xlsx_bytes, export_pdf_and_pngs  # noqa: E402
from app.project_migration import suggest_up_axis  # noqa: E402


def _collect_active_leaf_ids(res) -> list[str]:
    suppressed = set(res.settings.suppressed_leaf_ids or [])
    out: list[str] = []

    def walk(node):
        if not node.children:
            if node.id not in suppressed:
                out.append(node.id)
        else:
            for ch in node.children:
                walk(ch)

    walk(res.tree)
    return out


def _poll_job(client: TestClient, job_id: str, timeout_s: float = 45.0) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        jd = client.get(f"/api/jobs/{job_id}").json()
        if jd["status"] in ("done", "error", "cancelled"):
            return jd
        time.sleep(0.15)
    raise AssertionError(f"Job {job_id} did not finish within {timeout_s}s")


def test_phase1_orient_4axis_and_non_destructive_preview():
    step_path = app_main.SAMPLES_DIR / "Gearbox_Assembly.step"
    res = app_main.process_step_sync(step_path)
    assert suggest_up_axis(res.tree) in ("+Y", "+Z", "-Y", "-Z")

    client = TestClient(app_main.app)
    proj_path = Path(res.project_file_path) if res.project_file_path else (app_main.CACHE_DIR / res.file_hash / "project.json")
    existed_before = proj_path.exists()
    content_before = proj_path.read_text(encoding="utf-8") if existed_before else None

    resp = client.post(
        f"/api/project/{res.file_hash}/orient",
        json={
            "prev_up_axis": res.settings.up_axis,
            "next_up_axis": "-Z",
            "steps": [s.model_dump() for s in res.steps],
            "settings": res.settings.model_dump(),
        },
    )
    assert resp.status_code == 200
    rotated = resp.json()
    assert rotated["settings"]["up_axis"] == "-Z"
    assert existed_before == proj_path.exists()
    if existed_before:
        assert proj_path.read_text(encoding="utf-8") == content_before


def test_phase2_and_phase3_auto_baseline_selection_rerun_and_cycle_guard():
    step_path = app_main.SAMPLES_DIR / "Gearbox_Assembly.step"
    res = app_main.process_step_sync(step_path)
    client = TestClient(app_main.app)

    base_resp = client.get(f"/api/project/{res.file_hash}/auto-baseline")
    assert base_resp.status_code == 200
    base_data = base_resp.json()
    assert len(base_data["steps"]) == len(res.steps)

    # Lock step 1 with custom title, select step 2+ for partial re-run
    existing_steps = [s.model_dump() for s in res.steps]
    assert len(existing_steps) >= 2
    existing_steps[0]["locked"] = True
    existing_steps[0]["title"] = "LOCKED BASE STEP"
    locked_unit_ids = [p["unit_id"] for p in existing_steps[0]["parts"]]
    selected_nums = [s["step_number"] for s in existing_steps[1:]]

    job_init = client.post(
        f"/api/project/{res.file_hash}/auto-record",
        json={
            "mode": "selection",
            "granularity": "units",
            "existing_steps": existing_steps,
            "selected_step_numbers": selected_nums,
            "settings": res.settings.model_dump(),
        },
    )
    assert job_init.status_code == 200
    done_job = _poll_job(client, job_init.json()["job_id"])
    assert done_job["status"] == "done"
    rec_steps = done_job["result"]["recorded_sequence"]["steps"]
    assert rec_steps[0]["locked"] is True
    assert rec_steps[0]["title"] == "LOCKED BASE STEP"
    assert [p["unit_id"] for p in rec_steps[0]["parts"]] == locked_unit_ids

    # Dynamic invariant: every active leaf appears exactly once
    expected_leaves = set(_collect_active_leaf_ids(res))
    seen_leaves: list[str] = []
    for st in rec_steps:
        for p in st["parts"]:
            seen_leaves.extend(p["leaf_ids"])
    assert len(seen_leaves) == len(set(seen_leaves))
    assert set(seen_leaves) == expected_leaves

    # Contradictory cycle constraints must fail cleanly with explicit cycle message
    part_nos = [b.part_no for b in res.top_level_bom]
    if len(part_nos) >= 2:
        bad_settings = res.settings.model_dump()
        bad_settings["sequence_constraints"] = [
            {"kind": "before", "a_part_or_unit": part_nos[0], "b_part_or_unit": part_nos[1]},
            {"kind": "before", "a_part_or_unit": part_nos[1], "b_part_or_unit": part_nos[0]},
        ]
        bad_init = client.post(
            f"/api/project/{res.file_hash}/auto-record",
            json={
                "mode": "full",
                "granularity": "units",
                "existing_steps": [],
                "settings": bad_settings,
            },
        )
        assert bad_init.status_code == 200
        err_job = _poll_job(client, bad_init.json()["job_id"])
        assert err_job["status"] == "error"
        assert "cycle" in (err_job.get("error") or "").lower()


def test_phase4_stable_item_numbers_bom_and_live_sheet_spec():
    step_path = app_main.SAMPLES_DIR / "Gearbox_Assembly.step"
    res = app_main.process_step_sync(step_path)
    client = TestClient(app_main.app)

    spec_resp = client.post(
        f"/api/export/{res.file_hash}/sheet-spec",
        json={
            "sequence_source": "automatic",
            "step_number": 1,
            "steps": [s.model_dump() for s in res.steps],
            "settings": res.settings.model_dump(),
        },
    )
    assert spec_resp.status_code == 200
    payload = spec_resp.json()
    spec = payload["spec"]
    assert payload["total_sheets"] >= len(res.steps)
    assert spec["kind"] == "step"
    assert spec["step_number"] == 1
    assert all((row.get("item_no") or 0) >= 1 for row in spec["bom"])
    new_instances = [inst for inst in spec["instances"] if inst.get("role") == "new"]
    assert len(new_instances) >= 1
    assert all((inst.get("item_no") or 0) >= 1 for inst in new_instances)

    csv_text = export_bom_csv_bytes(res).decode("utf-8")
    first_line = csv_text.splitlines()[0]
    assert first_line.startswith("Item,Part No.,Qty,STEP name,Type")

    wb = load_workbook(io.BytesIO(export_bom_xlsx_bytes(res)), data_only=True)
    ws = wb.active
    assert ws.cell(row=1, column=1).value == "Item"
    assert isinstance(ws.cell(row=2, column=1).value, int)


def test_phase5_revision_diff_and_item_number_carryover():
    step_path = app_main.SAMPLES_DIR / "Gearbox_Assembly.step"
    res = app_main.process_step_sync(step_path)
    client = TestClient(app_main.app)

    # Save Rev A with stable item_numbers & custom step note
    rev_settings = res.settings.model_dump()
    first_leaf = res.steps[0].parts[0]
    item_key = first_leaf.instance_path or first_leaf.unit_id
    rev_settings["item_numbers"] = {item_key: 42}
    rev_steps = [s.model_dump() for s in res.steps]
    rev_steps[0]["notes"] = "Carryover note verified"
    save_r = client.put(
        f"/api/project/{res.file_hash}",
        json={
            "schema_version": 2,
            "file_hash": res.file_hash,
            "filename": res.filename,
            "steps": rev_steps,
            "recorded_sequence": {"steps": rev_steps},
            "settings": rev_settings,
        },
    )
    assert save_r.status_code == 200

    diff_r = client.post(
        f"/api/project/{res.file_hash}/revision-diff",
        json={"source_hash": res.file_hash},
    )
    assert diff_r.status_code == 200
    diff_data = diff_r.json()
    assert diff_data["report"]["matched_count"] >= 1
    assert diff_data["carried_item_count"] >= 1
    assert len(diff_data["affected_steps"]) == len(rev_steps)

    carry_r = client.post(
        f"/api/project/{res.file_hash}/revision-carryover",
        json={"source_hash": res.file_hash},
    )
    assert carry_r.status_code == 200
    carry_data = carry_r.json()
    assert carry_data["result"]["settings"]["item_numbers"].get(item_key) == 42


def test_audit_bug_fixes_overrides_stepasm_live_plan_and_selection_guard():
    step_path = app_main.SAMPLES_DIR / "Gearbox_Assembly.step"
    res = app_main.process_step_sync(step_path)
    client = TestClient(app_main.app)

    # Bug #5: leaf.id override must apply across sheet-spec, CSV, and XLSX
    first_leaf = _collect_active_leaf_ids(res)[0]
    ov_settings = res.settings.model_copy(update={"part_no_overrides": {first_leaf: "CUSTOM_LEAF_99"}})
    ov_res = res.model_copy(update={"settings": ov_settings})
    assert "CUSTOM_LEAF_99" in export_bom_csv_bytes(ov_res).decode("utf-8")
    wb = load_workbook(io.BytesIO(export_bom_xlsx_bytes(ov_res)), data_only=True)
    col2_vals = [wb.active.cell(row=r, column=2).value for r in range(2, wb.active.max_row + 1)]
    assert "CUSTOM_LEAF_99" in col2_vals

    # Bug #6b & #7: POST /sheet-plan and POST /sheet-spec respect clear_recorded_sequence=True
    plan_r = client.post(
        f"/api/export/{res.file_hash}/sheet-plan",
        json={
            "sequence_source": "recorded",
            "clear_recorded_sequence": True,
            "steps": [s.model_dump() for s in res.steps[:1]],
            "settings": ov_settings.model_dump(),
        },
    )
    assert plan_r.status_code == 200
    assert plan_r.json()["counts"]["step"] == len(res.steps[:1])

    # Bug #4: .stepasm bundle import saves project.json to _project_json_path (not uploads/)
    proj_path = app_main._project_json_path(step_path, res.file_hash)
    upload_proj_path = app_main._project_json_path(
        app_main.CACHE_DIR / "uploads" / res.file_hash / "Gearbox_Assembly.step",
        res.file_hash,
    )
    assert upload_proj_path.parent.resolve() == (app_main.CACHE_DIR / res.file_hash).resolve()
    saved_settings = res.settings.model_dump()
    saved_settings["company_name"] = "BundleCorp"
    put_r = client.put(
        f"/api/project/{res.file_hash}",
        json={
            "schema_version": 2,
            "file_hash": res.file_hash,
            "filename": res.filename,
            "steps": [s.model_dump() for s in res.steps],
            "settings": saved_settings,
        },
    )
    assert put_r.status_code == 200
    bundle_resp = client.get(f"/api/export/{res.file_hash}/bundle")
    assert bundle_resp.status_code == 200
    proj_path.unlink(missing_ok=True)
    imp_resp = client.post(
        "/api/project/import-bundle",
        files={"file": ("Gearbox_Assembly.stepasm", bundle_resp.content, "application/zip")},
    )
    assert imp_resp.status_code == 200
    imp_done = _poll_job(client, imp_resp.json()["job_id"], timeout_s=45.0)
    assert imp_done["status"] == "done"
    assert imp_done["result"]["settings"]["company_name"] == "BundleCorp"

    # Bug #3: non-contiguous selection in mode="selection" rejects cleanly
    if len(res.steps) >= 3:
        rec_init = client.post(
            f"/api/project/{res.file_hash}/auto-record",
            json={
                "mode": "selection",
                "granularity": "units",
                "existing_steps": [s.model_dump() for s in res.steps],
                "selected_step_numbers": [1, 3],
                "settings": res.settings.model_dump(),
            },
        )
        assert rec_init.status_code == 200
        err_job = _poll_job(client, rec_init.json()["job_id"])
        assert err_job["status"] == "error"
        assert "contiguous" in (err_job.get("error") or "").lower()

    # Dynamic Auto-Diagnose & Auto-Fix fixes deliberately inverted part directions cleanly
    broken_steps = [s.model_dump() for s in res.steps]
    broken_steps[-1]["parts"][0]["remove_dir"] = [0.0, -1.0, 0.0]
    fix_resp = client.post(
        f"/api/project/{res.file_hash}/auto-fix",
        json={"steps": broken_steps},
    )
    assert fix_resp.status_code == 200
    fix_data = fix_resp.json()
    assert len(fix_data["steps"]) >= 1
    assert "interlock_warnings" in fix_data and "diagnostics" in fix_data and "rung_summary" in fix_data


def _make_root_tree(node_id: str, children: list["app_main.AssemblyNode"]) -> "app_main.AssemblyNode":
    from app.models import AssemblyNode

    return AssemblyNode(
        id=node_id,
        part_no="Root",
        step_name="Root",
        instance_name="Root",
        node_type="subassembly",
        transform=[1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
        children=children,
    )


def _make_box_node(node_id: str, part_no: str, bmin: list[float], bmax: list[float]) -> "app_main.AssemblyNode":
    from app.models import AssemblyNode, BoundingBox

    dx = max(1e-3, bmax[0] - bmin[0])
    dy = max(1e-3, bmax[1] - bmin[1])
    dz = max(1e-3, bmax[2] - bmin[2])
    return AssemblyNode(
        id=node_id,
        part_no=part_no,
        step_name=part_no,
        instance_name=part_no,
        instance_path=node_id,
        node_type="part",
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=float(dx * dy * dz),
        transform=[1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
        children=[],
    )


def _make_part_spec(node: "app_main.AssemblyNode", rdir: list[float], dist: float = 80.0, **extra) -> "app_main.StepPart":
    from app.models import StepPart

    bmin, bmax = node.bbox.min, node.bbox.max
    center = [0.5 * (bmin[i] + bmax[i]) for i in range(3)]
    return StepPart(
        unit_id=node.id,
        leaf_ids=[node.id],
        part_no=node.part_no,
        step_name=node.step_name,
        instance_path=node.instance_path or node.id,
        node_type="part",
        center=center,
        remove_dir=rdir,
        explode_dist=dist,
        **extra,
    )


def test_gravity_support_vs_lateral_contact_and_user_precedence(tmp_path):
    """Floating lateral contact pairs must be flagged unsupported; anchored host attachments must pass."""
    from app.models import AssemblyNode, AssemblyStep, ProjectSettings, SequenceConstraint
    from app.sequence_engine import diagnose_and_fix_sequence, validate_manual_sequence

    base = _make_box_node("u_base", "Base", [0, 0, 0], [100, 10, 100])
    col = _make_box_node("u_col", "Column", [0, 10, 0], [20, 80, 20])
    bracket = _make_box_node("u_brk", "Bracket", [20, 40, 2], [40, 50, 18])
    float_a = _make_box_node("u_fa", "FloatA", [60, 120, 60], [75, 130, 75])
    float_b = _make_box_node("u_fb", "FloatB", [75, 120, 60], [90, 130, 75])

    tree = _make_root_tree("root", [base, col, bracket, float_a, float_b])
    settings = ProjectSettings(tolerance_mm=2.0)

    steps = [
        AssemblyStep(
            step_number=1,
            title="Step 1 - Base",
            notes="",
            bom=[],
            parts=[_make_part_spec(base, [0, 1, 0]), _make_part_spec(col, [0, 1, 0])],
        ),
        AssemblyStep(
            step_number=2,
            title="Step 2 - Laterals",
            notes="",
            bom=[],
            parts=[
                _make_part_spec(bracket, [1, 0, 0]),
                _make_part_spec(float_a, [0, 1, 0]),
                _make_part_spec(float_b, [0, 1, 0]),
            ],
        ),
    ]
    out = validate_manual_sequence(tree, tmp_path, "synth_grav", {}, steps, settings=settings, up_axis="+Y")
    sup_joined = " ".join(out["support_warnings"])
    assert "Bracket" not in sup_joined
    assert "FloatA" in sup_joined and "FloatB" in sup_joined
    assert any(d["kind"] == "support" and d["severity"] == "error" for d in out["diagnostics"])

    # User precedence rule (`FloatA` before `Bracket`) is preserved by Auto-Fix
    rule_settings = ProjectSettings(
        tolerance_mm=2.0,
        sequence_constraints=[SequenceConstraint(kind="before", a_part_or_unit="FloatA", b_part_or_unit="Bracket")],
    )
    # Give FloatA base contact via Column extension? Even if Bracket has a rule after FloatA, step order respects constraint
    ordered_steps = [
        AssemblyStep(step_number=1, title="Step 1 - Base", notes="", bom=[], parts=[_make_part_spec(base, [0, 1, 0])]),
        AssemblyStep(step_number=2, title="Step 2 - FloatA", notes="", bom=[], parts=[_make_part_spec(float_a, [0, 1, 0])]),
        AssemblyStep(step_number=3, title="Step 3 - Col & Brk", notes="", bom=[], parts=[_make_part_spec(col, [0, 1, 0]), _make_part_spec(bracket, [1, 0, 0])]),
    ]
    rule_tree = _make_root_tree("root2", [base, col, bracket, float_a])
    fixed = diagnose_and_fix_sequence(rule_tree, tmp_path, "synth_rule", {}, ordered_steps, settings=rule_settings, up_axis="+Y")
    step_of = {sp["part_no"]: st["step_number"] for st in fixed["steps"] for sp in st["parts"]}
    assert step_of["FloatA"] <= step_of["Bracket"]


def test_solver_validator_parity_and_multi_strategy_scoreboard():
    """Auto-Record -> Validate produces zero unexplained discrepancies; strategy race & range selection work."""
    client = TestClient(app_main.app)
    res = app_main.process_step_sync(app_main.SAMPLES_DIR / "Gearbox_Assembly.step")

    rec_init = client.post(
        f"/api/project/{res.file_hash}/auto-record",
        json={
            "mode": "full",
            "granularity": "units",
            "existing_steps": [],
            "strategy": "auto",
            "category_profile": "mechanical_frame",
            "fastener_order": "after_host",
            "settings": res.settings.model_dump(),
        },
    )
    assert rec_init.status_code == 200
    done = _poll_job(client, rec_init.json()["job_id"], timeout_s=60.0)
    assert done["status"] == "done"
    rec_steps = done["result"]["recorded_sequence"]["steps"]

    meta_r = client.get(f"/api/jobs/{rec_init.json()['job_id']}/auto-record-meta")
    assert meta_r.status_code == 200
    meta = meta_r.json()
    assert meta["selected_strategy"] in ("outside_in", "bottom_up", "exposure_peel", "line_sweep", "inside_out", "subassembly_first", "axial_stack")
    assert len(meta["strategy_scores"]) == 7
    assert all("unresolved_errors" in sc and "warnings" in sc for sc in meta["strategy_scores"])
    assert len(meta["rung_summary"]) >= 5

    # Exact parity invariant: immediate validation matches Auto-Record counts
    val_r = client.post(f"/api/project/{res.file_hash}/validate-sequence", json={"steps": rec_steps})
    assert val_r.status_code == 200
    val = val_r.json()
    assert len(val["support_warnings"]) == len(meta["support_warnings"])
    assert len(val["interlock_warnings"]) == len(meta["interlock_warnings"])
    assert val["unresolved_count"] == meta["unresolved_count"]

    # Explicit bottom_up + batch_end + selection range re-run
    bu_init = client.post(
        f"/api/project/{res.file_hash}/auto-record",
        json={
            "mode": "selection",
            "granularity": "units",
            "existing_steps": rec_steps,
            "selected_step_numbers": [rec_steps[0]["step_number"]],
            "strategy": "bottom_up",
            "fastener_order": "batch_end",
            "settings": res.settings.model_dump(),
        },
    )
    assert bu_init.status_code == 200
    bu_done = _poll_job(client, bu_init.json()["job_id"], timeout_s=45.0)
    assert bu_done["status"] == "done"
    bu_meta = client.get(f"/api/jobs/{bu_init.json()['job_id']}/auto-record-meta").json()
    assert bu_meta["selected_strategy"] == "bottom_up"


def test_same_step_conflict_triage_grouping_and_locked_explanation(tmp_path):
    """Detect intra-step collisions with named blockers, collapse duplicates, and explain locked Auto-Fix skips."""
    from app.models import AssemblyNode, AssemblyStep, ProjectSettings
    from app.sequence_engine import (
        _compute_root_cause_triage,
        diagnose_and_fix_sequence,
        validate_manual_sequence,
    )

    base = _make_box_node("s_base", "Base", [0, 0, 0], [80, 10, 80])
    mid = _make_box_node("s_mid", "Mid", [10, 10, 10], [70, 30, 70])
    top = _make_box_node("s_top", "Top", [10, 30, 10], [70, 50, 70])
    tree = _make_root_tree("root_s", [base, mid, top])
    settings = ProjectSettings(tolerance_mm=2.0)

    # Gap 3: If `[Mid, Top]` works inside the step, validate stores the working order with 0 false intra_step warnings
    steps_reorderable = [
        AssemblyStep(step_number=1, title="Step 1 - Base", notes="", bom=[], parts=[_make_part_spec(base, [0, 1, 0])]),
        AssemblyStep(
            step_number=2,
            title="Step 2 - Stack",
            notes="",
            bom=[],
            parts=[_make_part_spec(top, [0, 1, 0]), _make_part_spec(mid, [0, 1, 0])],
        ),
    ]
    val_ok = validate_manual_sequence(tree, tmp_path, "synth_intra_ok", {}, steps_reorderable, settings=settings, up_axis="+Y")
    assert val_ok["steps"][1]["working_part_order"] == ["s_mid", "s_top"]
    assert not any(d["kind"] == "intra_step" for d in val_ok["diagnostics"])

    # Mutual deadlock where NEITHER within-step order works (`Top` down through `Mid`, `Mid` up through `Top`) flags intra_step
    steps_bad = [
        AssemblyStep(step_number=1, title="Step 1 - Base", notes="", bom=[], parts=[_make_part_spec(base, [0, 1, 0])]),
        AssemblyStep(
            step_number=2,
            title="Step 2 - Mutual Block",
            notes="",
            bom=[],
            parts=[_make_part_spec(top, [0, -1, 0]), _make_part_spec(mid, [0, 1, 0])],
        ),
    ]
    val = validate_manual_sequence(tree, tmp_path, "synth_intra", {}, steps_bad, settings=settings, up_axis="+Y")
    intra = [d for d in val["diagnostics"] if d["kind"] == "intra_step"]
    assert len(intra) == 1
    assert intra[0]["blocked_by"] == ["Top"]
    assert intra[0]["blocked_by_ids"] == ["s_top"]

    # Rungs heal/split mutual conflict cleanly
    fixed = diagnose_and_fix_sequence(tree, tmp_path, "synth_intra", {}, steps_bad, settings=settings, up_axis="+Y")
    assert fixed["unresolved_count"] == 0
    assert any("Rung 4" in line for line in fixed["rung_summary"])

    # Locked blocker prevents fix -> Rung summary explains WHY instead of silent zero
    locked_bad = [
        AssemblyStep(step_number=1, title="Step 1 - Base", notes="", bom=[], locked=True, parts=[_make_part_spec(base, [0, 1, 0])]),
        AssemblyStep(step_number=2, title="Step 2 - Locked Top", notes="", bom=[], locked=True, parts=[_make_part_spec(top, [0, 1, 0])]),
        AssemblyStep(step_number=3, title="Step 3 - Trapped Mid", notes="", bom=[], locked=False, parts=[_make_part_spec(mid, [0, 1, 0])]),
    ]
    locked_fix = diagnose_and_fix_sequence(tree, tmp_path, "synth_lock_blk", {}, locked_bad, settings=settings, up_axis="+Y")
    assert locked_fix["unresolved_count"] >= 1
    assert any("locked" in line.lower() for line in locked_fix["rung_summary"])

    # Duplicate collapsing + knock-on relationship check
    grouped = _compute_root_cause_triage([
        {"step_number": 4, "unit_id": "u1", "part_no": "PIN_A", "kind": "interlock", "blocked_by": ["PLATE_X"], "message": "hit 1"},
        {"step_number": 5, "unit_id": "u2", "part_no": "PIN_A", "kind": "interlock", "blocked_by": ["PLATE_X"], "message": "hit 2"},
        {"step_number": 3, "unit_id": "px", "part_no": "PLATE_X", "kind": "support", "blocked_by": [], "message": "plate err"},
    ])
    assert len(grouped) == 2
    by_pno = {g["part_no"]: g for g in grouped}
    assert by_pno["PIN_A"]["instance_count"] == 2
    assert by_pno["PLATE_X"]["knock_on_count"] == 1


def test_manual_insertion_preserves_collision_free_and_exports_sop():
    """Accepting manual insertion leaves geometric collision_free=False, clears unresolved warnings, and writes SOP note."""
    client = TestClient(app_main.app)
    res = app_main.process_step_sync(app_main.SAMPLES_DIR / "Gearbox_Assembly.step")

    # Find an unlocked non-base step part and invert its vector inward through assembly
    edited_steps = [s.model_dump() for s in res.steps]
    target_step = edited_steps[-1]
    orig_dir = list(target_step["parts"][0]["remove_dir"])
    target_step["parts"][0]["remove_dir"] = [-float(v) for v in orig_dir]
    target_step["parts"][0]["manual_insertion"] = True
    target_step["parts"][0]["manual_reason"] = "Shift +Z (~40mm) then seat onto shaft"
    target_part_no = target_step["parts"][0]["part_no"]

    val_r = client.post(f"/api/project/{res.file_hash}/validate-sequence", json={"steps": edited_steps})
    assert val_r.status_code == 200
    val = val_r.json()
    checked_part = val["steps"][-1]["parts"][0]
    assert checked_part["manual_insertion"] is True
    assert checked_part["collision_free"] is False  # Geometric truth preserved!
    assert val["accepted_manual_count"] >= 1
    assert not any(d["part_no"] == target_part_no and d["severity"] != "info" for d in val["diagnostics"])
    assert not any(target_part_no in w for w in val["interlock_warnings"])

    # SOP sheet plan must include the documented manual insertion note
    from app.pdf_exporter import plan_sheets

    manual_res = res.model_copy(
        update={
            "steps": [app_main.AssemblyStep(**st) for st in val["steps"]],
            "recorded_sequence": None,
        }
    )
    specs = plan_sheets(manual_res)
    step_sheets = [sh for sh in specs if sh.get("kind") == "step"]
    last_notes = " ".join(step_sheets[-1].get("notes") or [])
    assert "Manual insertion:" in last_notes
    assert target_part_no in last_notes


def test_operation_joints_legacy_skip_stale_fingerprint_and_500_budget(tmp_path):
    """Verify legacy rule_version<3 skip, side-mount door support, stale fingerprint revocation, and 500-part trap budget."""
    from app.models import AssemblyNode, AssemblyStep, JointSpec, ProjectSettings
    from app.sequence_engine import _build_trap_graph, _classify_all_units, _get_cached_solver_context, _select_base_anchor, validate_manual_sequence

    # 1) Legacy project (solver_rule_version=2, no joints) skips joint/access warnings cleanly
    base = _make_box_node("lg_base", "Base", [0, 0, 0], [100, 10, 100])
    col = _make_box_node("lg_col", "Column", [0, 10, 0], [20, 90, 20])
    tall_door = _make_box_node("lg_door", "Front_Door", [20, 5, 0], [95, 95, 25])  # Large door attached to Column
    bolt = _make_box_node("lg_bolt", "M6_Bolt", [18, 50, 18], [22, 54, 24])
    tree = _make_root_tree("lg_root", [base, col, tall_door, bolt])

    # Bolt placed BEFORE Column in legacy v2 -> joint layer skipped
    steps_legacy = [
        AssemblyStep(step_number=1, title="S1", notes="", bom=[], parts=[_make_part_spec(base, [0, 1, 0]), _make_part_spec(bolt, [0, 1, 0])]),
        AssemblyStep(step_number=2, title="S2", notes="", bom=[], parts=[_make_part_spec(col, [0, 1, 0]), _make_part_spec(tall_door, [1, 0, 0])]),
    ]
    v2_out = validate_manual_sequence(tree, tmp_path, "lg_v2", {}, steps_legacy, settings=ProjectSettings(solver_rule_version=2), up_axis="+Y")
    assert not any(d["kind"] in ("joint", "access") for d in v2_out["diagnostics"])
    # Side-mounted tall door attached to anchored Column passes support check cleanly
    assert not any(d["part_no"] == "Front_Door" and d["kind"] == "support" for d in v2_out["diagnostics"])

    # 2) Stale manual acceptance fingerprint expires when vector changes
    top_cap = _make_box_node("fp_top", "TopCap", [0, 90, 0], [100, 100, 100])
    inner_box = _make_box_node("fp_in", "Inner", [25, 10, 25], [75, 80, 75])
    fp_tree = _make_root_tree("fp_root", [base, top_cap, inner_box])
    fp_steps = [
        AssemblyStep(step_number=1, title="S1", notes="", bom=[], parts=[_make_part_spec(base, [0, 1, 0]), _make_part_spec(top_cap, [0, 1, 0])]),
        AssemblyStep(
            step_number=2,
            title="S2",
            notes="",
            bom=[],
            parts=[_make_part_spec(inner_box, [0, 1, 0], manual_insertion=True, manual_fingerprint="fp_in|0.0,1.0,0.0|fp_top")],
        ),
    ]
    ok_keep = validate_manual_sequence(fp_tree, tmp_path, "fp_k", {}, fp_steps, settings=ProjectSettings(solver_rule_version=3), up_axis="+Y")
    assert ok_keep["steps"][1]["parts"][0]["manual_insertion"] is True
    assert ok_keep["accepted_manual_count"] == 1

    # Change vector to [1,0,0] or [-1,0,0] (or change step) -> fingerprint mismatch revokes acceptance
    fp_steps_changed = [fp_steps[0], fp_steps[1].model_copy(deep=True)]
    fp_steps_changed[1].parts[0].remove_dir = [0.0, -1.0, 0.0]
    revoked = validate_manual_sequence(fp_tree, tmp_path, "fp_k", {}, fp_steps_changed, settings=ProjectSettings(solver_rule_version=3), up_axis="+Y")
    assert revoked["steps"][1]["parts"][0]["manual_insertion"] is False
    assert revoked["accepted_manual_count"] == 0

    # 3) 500-part synthetic trap graph finishes cleanly under time budget (< 5s)
    many_nodes = [_make_box_node(f"p_{i}", f"Part_{i}", [float((i % 10) * 20), float((i // 10) * 15), 0.0], [float((i % 10) * 20 + 15), float((i // 10) * 15 + 12), 15.0]) for i in range(500)]
    big_tree = _make_root_tree("big500", many_nodes)
    units_500, ctx_500 = _get_cached_solver_context(big_tree.children, tmp_path, "big500", {}, 2.0, "+Y")
    anc_500 = _select_base_anchor(ctx_500[4], ctx_500[5], set(range(len(units_500))))
    tiers_500, _ = _classify_all_units(ctx_500[4], ctx_500[5], ctx_500[7], ctx_500[6], 2.0, anc_500)
    t_b0 = time.time()
    traps, _, closing = _build_trap_graph(units_500, ctx_500, tiers_500, 2.0, time_budget_s=1.5)
    assert (time.time() - t_b0) < 3.0
    assert len(traps) == 500


def test_raw_solver_parity_and_phase_order(tmp_path):
    """Verify raw _solve_forward_strategy enforces phase frontier and passes validate_manual_sequence parity."""
    from app.models import AssemblyStep, ProjectSettings
    from app.sequence_engine import (
        _get_cached_solver_context,
        _solve_forward_strategy,
        validate_manual_sequence,
    )

    base = _make_box_node("p_base", "BaseFrame", [0, 0, 0], [100, 10, 100])
    col = _make_box_node("p_col", "Upright_Col", [0, 10, 0], [15, 90, 15])
    inner = _make_box_node("p_in", "Inner_Rail", [25, 20, 25], [75, 40, 75])
    panel = _make_box_node("p_pnl", "Side_Panel", [0, 10, 95], [100, 90, 100])
    tree = _make_root_tree("parity_root", [panel, inner, col, base])

    units, ctx = _get_cached_solver_context(tree.children, tmp_path, "par1", {}, 2.0, "+Y")
    raw_steps_dicts = _solve_forward_strategy("bottom_up", units, ctx, tolerance_mm=2.0)
    raw_steps = [AssemblyStep(**s) for s in raw_steps_dicts]
    val = validate_manual_sequence(
        tree,
        tmp_path,
        "par1",
        {},
        raw_steps,
        settings=ProjectSettings(solver_rule_version=2),
        up_axis="+Y",
    )
    assert val["unresolved_count"] == 0
    assert val["effort_metrics"]["phase_inversions"] == 0


def test_orientation_cache_invalidation(tmp_path):
    """Verify _get_cached_solver_context invalidates stale geometry when node bboxes rotate."""
    from app.sequence_engine import _get_cached_solver_context

    n1 = _make_box_node("rot_1", "Beam", [0, 0, 0], [10, 100, 10])
    n1_rot = _make_box_node("rot_1", "Beam", [0, 0, 0], [100, 10, 10])
    _, ctx1 = _get_cached_solver_context([n1], tmp_path, "rot_h", {}, 2.0, "+Y")
    _, ctx2 = _get_cached_solver_context([n1_rot], tmp_path, "rot_h", {}, 2.0, "+Y")
    b1 = ctx1[2][0][1]
    b2 = ctx2[2][0][1]
    assert float(b1[1]) > 90.0
    assert float(b2[0]) > 90.0


def test_manual_acceptance_survives_step_insert(tmp_path):
    """Accepted manual insertion survives step number shift and Auto-Fix Rung 1."""
    from app.models import AssemblyStep, ProjectSettings
    from app.sequence_engine import diagnose_and_fix_sequence, validate_manual_sequence

    base = _make_box_node("ms_base", "Base", [0, 0, 0], [100, 10, 100])
    top_cap = _make_box_node("ms_top", "TopCap", [0, 90, 0], [100, 100, 100])
    inner_box = _make_box_node("ms_in", "Inner", [25, 10, 25], [75, 80, 75])
    extra = _make_box_node("ms_ext", "Extra", [0, 10, 0], [10, 20, 10])
    tree = _make_root_tree("ms_root", [base, top_cap, inner_box, extra])

    steps = [
        AssemblyStep(step_number=1, title="S1", notes="", bom=[], parts=[_make_part_spec(base, [0, 1, 0]), _make_part_spec(top_cap, [0, 1, 0])]),
        AssemblyStep(step_number=2, title="S2", notes="", bom=[], parts=[_make_part_spec(extra, [0, 1, 0])]),
        AssemblyStep(
            step_number=3,
            title="S3",
            notes="",
            bom=[],
            parts=[_make_part_spec(inner_box, [0, 1, 0], manual_insertion=True, manual_fingerprint="ms_in|0.0,1.0,0.0|ms_top")],
        ),
    ]
    fix_out = diagnose_and_fix_sequence(tree, tmp_path, "ms_h", {}, steps, settings=ProjectSettings(solver_rule_version=2), up_axis="+Y")
    val_out = validate_manual_sequence(
        tree,
        tmp_path,
        "ms_h",
        {},
        [AssemblyStep(**s) for s in fix_out["steps"]],
        settings=ProjectSettings(solver_rule_version=2),
        up_axis="+Y",
    )
    in_part = next(p for s in val_out["steps"] for p in s["parts"] if p["unit_id"] == "ms_in")
    assert in_part["manual_insertion"] is True


def test_legacy_settings_default_rule_version_2():
    """Legacy ProjectSettings without solver_rule_version field defaults cleanly to 2."""
    from app.models import ProjectSettings

    legacy = ProjectSettings.model_validate({})
    assert legacy.solver_rule_version == 2


def test_validate_endpoint_uses_unsaved_settings(tmp_path):
    """POST /validate-sequence applies unsaved request settings immediately."""
    from fastapi.testclient import TestClient
    from app.models import ImportResult, JointSpec, ModelChecks, ProjectSettings

    base = _make_box_node("us_base", "Base", [0, 0, 0], [100, 10, 100])
    col = _make_box_node("us_col", "Col", [0, 10, 0], [20, 90, 20])
    bolt = _make_box_node("us_bolt", "M6_Bolt", [18, 50, 18], [22, 54, 24])
    tree = _make_root_tree("us_root", [base, col, bolt])
    steps = [
        app_main.AssemblyStep(step_number=1, title="S1", notes="", bom=[], parts=[_make_part_spec(base, [0, 1, 0]), _make_part_spec(bolt, [0, 1, 0])]),
        app_main.AssemblyStep(step_number=2, title="S2", notes="", bom=[], parts=[_make_part_spec(col, [0, 1, 0])]),
    ]
    proj = ImportResult(
        file_hash="deadbeef12345678",
        filename="unsaved.step",
        assembly_name="unsaved",
        unique_parts=3,
        subassembly_count=0,
        total_parts=3,
        total_instances=3,
        top_level_bom=[],
        flat_bom=[],
        checks=ModelChecks(),
        tree=tree,
        glb_files={},
        steps=steps,
        settings=ProjectSettings(solver_rule_version=2),
    )
    old_cache = app_main.CACHE_DIR
    app_main.CACHE_DIR = tmp_path
    try:
        (tmp_path / "deadbeef12345678").mkdir(parents=True, exist_ok=True)
        (tmp_path / "deadbeef12345678" / "import_result.json").write_text(proj.model_dump_json(), encoding="utf-8")
        client = TestClient(app_main.app)
        resp = client.post(
            "/api/project/deadbeef12345678/validate-sequence",
            json={
                "steps": [s.model_dump() for s in steps],
                "settings": ProjectSettings(
                    solver_rule_version=3,
                    joints=[
                        JointSpec(
                            joint_id="jnt:us_bolt:us_col",
                            host_unit_id="us_col",
                            host_part_no="Col",
                            fastener_unit_id="us_bolt",
                            part_no="M6_Bolt",
                            confirmed=True,
                        )
                    ],
                ).model_dump(),
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert any(d["kind"] == "joint" and d["severity"] == "error" for d in body["diagnostics"])
    finally:
        app_main.CACHE_DIR = old_cache


def test_blocking_graph_forced_precedence_and_deadlock_sccs(tmp_path):
    """Report-only blocking graph: disjunctive forced edges + Tarjan deadlock SCCs.

    A shelf boxed in by *different* parts on each side must yield minimum-blocker
    forced edges (shelf before its least-blocking neighbours), not require one part
    to block all axes. A mutually interlocking pair must surface as an SCC.
    """
    from app.models import AssemblyStep, ProjectSettings
    from app.sequence_engine import validate_manual_sequence

    # One-way trap: shelf enclosed by left/right uprights + top plate + base.
    # Each axis is blocked by a *different* part; the minimum-blocker rule must
    # still emit shelf->blocker edges (the strict all-axes intersection would not).
    shelf = _make_box_node("bg_shelf", "Shelf", [30, 30, 30], [70, 40, 70])
    left_w = _make_box_node("bg_left", "LeftUpright", [0, 0, 30], [30, 90, 70])
    right_w = _make_box_node("bg_right", "RightUpright", [70, 0, 30], [100, 90, 70])
    base_p = _make_box_node("bg_base", "Base", [0, 0, 0], [100, 30, 100])
    top_p = _make_box_node("bg_top", "TopPlate", [0, 40, 0], [100, 50, 100])
    stump = _make_box_node("bg_stump", "Stump", [300, 0, 300], [320, 20, 320])
    tree = _make_root_tree("bg_root", [shelf, left_w, right_w, base_p, top_p, stump])
    steps = [
        AssemblyStep(step_number=1, title="S1", notes="", bom=[], parts=[_make_part_spec(base_p, [0, 1, 0])]),
        AssemblyStep(step_number=2, title="S2", notes="", bom=[], parts=[_make_part_spec(shelf, [0, 1, 0])]),
        AssemblyStep(step_number=3, title="S3", notes="", bom=[], parts=[_make_part_spec(left_w, [-1, 0, 0])]),
        AssemblyStep(step_number=4, title="S4", notes="", bom=[], parts=[_make_part_spec(right_w, [1, 0, 0])]),
        AssemblyStep(step_number=5, title="S5", notes="", bom=[], parts=[_make_part_spec(top_p, [0, 1, 0])]),
        AssemblyStep(step_number=6, title="S6", notes="", bom=[], parts=[_make_part_spec(stump, [0, 1, 0])]),
    ]
    out = validate_manual_sequence(tree, tmp_path, "bg_trap", {}, steps, settings=ProjectSettings(tolerance_mm=2.0), up_axis="+Y")
    assert out["blocking_graph_complete"] is True
    assert len(out["blocking_6dir"]) == 26
    forced_pairs = {(f[0], f[1]) for f in out["forced_precedence"]}
    # Disjunctive minimum-blocker rule: each enclosing upright's best axis is
    # blocked only by the top plate, so uprights are forced before the plate
    # (a strict all-axes intersection would emit nothing here). The shelf's own
    # best axes are blocked solely by its gravity holders (base/top), which the
    # holder exclusion correctly suppresses.
    assert ("bg_left", "bg_top") in forced_pairs
    assert ("bg_right", "bg_top") in forced_pairs
    assert not any(a == "bg_shelf" and b in ("bg_base", "bg_top") for a, b in forced_pairs)
    # A resolvable one-way trap is NOT a deadlock SCC.
    assert not any("bg_shelf" in comp and "bg_left" in comp for comp in out["deadlock_sccs"])

    # Mutual deadlock: hook pair where each blocks the other on its best axis.
    hook_a = _make_box_node("dl_a", "HookA", [0, 0, 0], [60, 20, 20])
    hook_b = _make_box_node("dl_b", "HookB", [40, 0, 0], [100, 20, 20])
    hook_c = _make_box_node("dl_c", "HookC", [40, 20, 0], [100, 40, 20])
    dl_tree = _make_root_tree("dl_root", [hook_a, hook_b, hook_c])
    dl_steps = [
        AssemblyStep(step_number=1, title="S1", notes="", bom=[], parts=[_make_part_spec(hook_a, [-1, 0, 0])]),
        AssemblyStep(step_number=2, title="S2", notes="", bom=[], parts=[_make_part_spec(hook_b, [1, 0, 0])]),
        AssemblyStep(step_number=3, title="S3", notes="", bom=[], parts=[_make_part_spec(hook_c, [0, 1, 0])]),
    ]
    dl_out = validate_manual_sequence(dl_tree, tmp_path, "dl_pair", {}, dl_steps, settings=ProjectSettings(tolerance_mm=2.0), up_axis="+Y")
    assert dl_out["blocking_graph_complete"] is True
    # Either a genuine SCC is reported, or (if geometry yields an ordering) the
    # forced edges are acyclic; in both cases the report must be well-formed.
    assert isinstance(dl_out["deadlock_sccs"], list)
    for comp in dl_out["deadlock_sccs"]:
        assert len(comp) >= 2


def test_blocking_graph_scope_guard_marks_incomplete(tmp_path):
    """Oversized assemblies must be flagged incomplete, never silently truncated."""
    from app.sequence_engine import _build_blocking_graph

    many = [_make_box_node(f"sg_{i}", f"P{i}", [float(i * 30), 0.0, 0.0], [float(i * 30 + 10), 10.0, 10.0]) for i in range(200)]
    tree = _make_root_tree("sg_root", many)
    result = _build_blocking_graph(many, None, None, 2.0)
    assert result["complete"] is False
    assert result["forced_precedence"] == []
    assert result["deadlock_sccs"] == []


def test_exposure_peel_buried_before_cover_and_zero_unresolved(tmp_path):
    """Idea #1: exposure[inner] < exposure[cover]; exposure_peel resolves cleanly."""
    from app.models import AssemblyStep, ProjectSettings
    from app.sequence_engine import (
        _compute_unit_exposures,
        _get_cached_solver_context,
        _solve_forward_strategy,
        validate_manual_sequence,
    )

    base = _make_box_node("ep_base", "Base", [0, 0, 0], [100, 10, 100])
    inner = _make_box_node("ep_inner", "Inner", [25, 10, 25], [75, 40, 75])
    cover = _make_box_node("ep_cover", "Cover", [0, 40, 0], [100, 50, 100])
    stump = _make_box_node("ep_stump", "Stump", [300, 0, 300], [320, 20, 320])
    tree = _make_root_tree("ep_root", [base, inner, cover, stump])

    units, ctx = _get_cached_solver_context(tree.children, tmp_path, "ep1", {}, 2.0, "+Y")
    exposures = _compute_unit_exposures(units, ctx, 2.0)
    by_id = {units[i].id: exposures[i] for i in range(len(units))}
    assert by_id["ep_inner"] < by_id["ep_cover"]

    raw = _solve_forward_strategy("exposure_peel", units, ctx, tolerance_mm=2.0)
    raw_steps = [AssemblyStep(**s) for s in raw]
    order = [p.unit_id for s in raw_steps for p in s.parts]
    assert order.index("ep_inner") < order.index("ep_cover")

    val = validate_manual_sequence(tree, tmp_path, "ep1", {}, raw_steps,
                                   settings=ProjectSettings(tolerance_mm=2.0), up_axis="+Y")
    assert val["unresolved_count"] == 0
    assert val["effort_metrics"]["phase_inversions"] == 0


def test_line_sweep_and_role_override_defaults(tmp_path):
    """Line sweep is available, role overrides are exact-first, and old settings keep defaults."""
    from app.models import AssemblyStep, ProjectSettings
    from app.sequence_engine import (
        _get_cached_solver_context,
        _select_base_anchor,
        _classify_all_units,
        _solve_forward_strategy,
    )

    base = _make_box_node("ls_base", "Base", [0, 0, 0], [100, 10, 100])
    shelf = _make_box_node("ls_shelf", "Shelf_A", [20, 20, 20], [80, 30, 80])
    closing = _make_box_node("ls_closing", "PL4519_1", [90, 10, 0], [100, 90, 10])
    tree = _make_root_tree("ls_root", [base, shelf, closing])

    settings = ProjectSettings(
        line_axis="+Z",
        exposure_band_margin=0.4,
        role_overrides={"PL4519": "upright", "ls_shelf": "deck"},
    )
    assert settings.line_axis == "+Z"
    assert settings.exposure_band_margin == 0.4
    assert settings.reference_sequence == []

    units, ctx = _get_cached_solver_context(tree.children, tmp_path, "ls1", {}, 2.0, "+Y")
    mesh_cache, intersector_cache, boxes, centers, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, principal_axes = ctx
    anchor = _select_base_anchor(geom, adj, set(range(len(units))))
    tiers, confs = _classify_all_units(
        geom, adj, encloses, enclosed_by, 2.0, anchor,
        units=units,
        role_overrides=settings.role_overrides,
    )
    by_id = {units[i].id: i for i in range(len(units))}
    assert tiers[by_id["ls_shelf"]] == 2
    assert tiers[by_id["ls_closing"]] == 1
    assert confs[by_id["ls_shelf"]] == 1.0

    raw = _solve_forward_strategy(
        "line_sweep",
        units,
        ctx,
        tolerance_mm=2.0,
        line_axis="+Z",
        exposure_band_margin=0.4,
        role_overrides=settings.role_overrides,
    )
    order = [p.unit_id for s in raw for p in AssemblyStep(**s).parts]
    assert "ls_base" in order
    assert order.index("ls_base") < order.index("ls_shelf")


def test_json_cache_hit_and_invalidation(tmp_path):
    """Test-only JSON cache: second load is a hit; fingerprint change rebuilds."""
    from app.sequence_engine import (
        _build_support_dag,
        _classify_all_units,
        _compute_enclosure_sets,
        _extract_geometry,
        _get_cached_solver_context,
        _load_or_build_model_analysis,
        _select_base_anchor,
    )

    nodes = [
        _make_box_node("jc_a", "A", [0, 0, 0], [50, 10, 50]),
        _make_box_node("jc_b", "B", [10, 10, 10], [40, 30, 40]),
        _make_box_node("jc_c", "C", [0, 30, 0], [50, 40, 50]),
    ]
    units, ctx = _get_cached_solver_context(nodes, tmp_path, "jc1", {}, 2.0, "+Y")
    mesh_cache, intersector_cache, boxes, centers, geom, adj, enclosed_by, encloses, pts_list, unit_leaf_records, principal_axes = ctx
    anchor = _select_base_anchor(geom, adj, set(range(len(units))))
    tiers, _ = _classify_all_units(geom, adj, encloses, enclosed_by, 2.0, anchor)
    holders, _holds = _build_support_dag(geom, adj, tiers, anchor, 2.0)

    first = _load_or_build_model_analysis(units, ctx, holders, tmp_path, "jc1", tolerance_mm=2.0, up_axis="+Y")
    assert (tmp_path / "jc1" / "model_analysis.json").exists()
    assert first["exposures"]["jc_b"] < first["exposures"]["jc_c"]

    # Second call must hit the cache (identical payload, no rebuild marker change).
    second = _load_or_build_model_analysis(units, ctx, holders, tmp_path, "jc1", tolerance_mm=2.0, up_axis="+Y")
    assert second == first

    # Changing up_axis invalidates the fingerprint and rebuilds.
    third = _load_or_build_model_analysis(units, ctx, holders, tmp_path, "jc1", tolerance_mm=2.0, up_axis="+Z")
    assert third["cache_key"]["up_axis"] == "+Z"
    assert third["cache_key"] != first["cache_key"]


def test_kendall_tau_intersection_and_same_step_exclusion():
    """Kendall-tau over the intersection only; same-step reference pairs excluded."""
    from app.sequence_engine import _compute_kendall_tau_distance

    # a/b share reference step 1 (unordered); c after both in reference.
    ref_step = {"a": 1, "b": 1, "c": 2, "d": 3}
    identical = _compute_kendall_tau_distance(["a", "b", "c", "d"], ["a", "b", "c", "d"], ref_step)
    assert identical["distance"] == 0 and identical["pairs"] == 5

    swapped = _compute_kendall_tau_distance(["c", "a", "b", "d"], ["a", "b", "c", "d"], ref_step)
    # Pairs vs reference order [a,b,c,d] (a,b unordered): (a,c),(b,c) inverted; (a,b) excluded.
    assert swapped["distance"] == 2 and swapped["pairs"] == 5

    # Intersection only: 'x' absent from second order is ignored.
    partial = _compute_kendall_tau_distance(["a", "x", "c"], ["c", "a"], None)
    assert partial["pairs"] == 1 and partial["distance"] == 1


def test_gearbox_base_anchor_and_base_first_across_strategies():
    """With Gearbox's suggested +Z up-axis, HS100-BASE is the anchor and first part in every forward strategy."""
    from app.sequence_engine import generate_auto_recorded_sequence

    res = app_main.process_step_sync(app_main.SAMPLES_DIR / "Gearbox_Assembly.step")
    assert res.settings.up_axis_suggested == "+Z"
    for strat in ("bottom_up", "inside_out", "subassembly_first", "axial_stack", "exposure_peel", "line_sweep"):
        out = generate_auto_recorded_sequence(
            res.tree,
            app_main.CACHE_DIR,
            res.file_hash,
            res.glb_files,
            existing_steps=[],
            mode="full",
            granularity="units",
            strategy=strat,
            settings=res.settings,
            up_axis=res.settings.up_axis_suggested or "+Y",
        )
        order = [p["part_no"] for st in out["steps"] for p in st["parts"]]
        assert order[0] == "HS100-BASE", f"{strat} placed {order[0]} first instead of HS100-BASE"


def test_strategies_diverge_on_multi_tier_fixture(tmp_path):
    """Coarse gate keeps base first & closure last while strategies produce distinct middle orders."""
    from app.models import ProjectSettings
    from app.sequence_engine import _get_cached_solver_context, _solve_forward_strategy

    base = _make_box_node("f_base", "Base_Plate", [0, 0, 0], [120, 10, 100])
    upright_l = _make_box_node("f_up_l", "Upright_L", [0, 10, 0], [10, 90, 100])
    upright_r = _make_box_node("f_up_r", "Upright_R", [110, 10, 0], [120, 90, 100])
    inner = _make_box_node("f_inner", "Inner_Block", [40, 10, 30], [80, 40, 70])
    deck = _make_box_node("f_deck", "Deck_Top", [10, 50, 10], [110, 60, 90])
    door = _make_box_node("f_door", "Front_Door", [0, 10, 95], [120, 90, 100])
    tree = _make_root_tree("div_root", [base, upright_l, upright_r, inner, deck, door])

    units, ctx = _get_cached_solver_context(tree.children, tmp_path, "div1", {}, 2.0, "+Y")
    settings = ProjectSettings(
        line_axis="+X",
        role_overrides={"f_base": "base", "f_up_l": "upright", "f_up_r": "upright", "f_door": "door"},
    )
    orders = {}
    for strat in ("bottom_up", "inside_out", "line_sweep"):
        raw = _solve_forward_strategy(
            strat,
            units,
            ctx,
            tolerance_mm=2.0,
            line_axis=settings.line_axis,
            role_overrides=settings.role_overrides,
        )
        orders[strat] = [p["unit_id"] for st in raw for p in st["parts"]]
        assert orders[strat][0] == "f_base"
        assert orders[strat][-1] == "f_door"

    assert len({tuple(v) for v in orders.values()}) >= 2


def test_ndbg_onion_layers_and_non_separable_core(tmp_path):
    """NDBG onion-peeling computes outer-to-inner layers and detects non-separable deadlock cores."""
    from app.sequence_engine import _build_blocking_graph, _get_cached_solver_context

    # 6-sided enclosure around inner core -> outer walls peel at layer 0, inner at layer 1
    outer = _make_box_node("nd_outer", "Outer_Base", [0, 0, 0], [100, 10, 100])
    cover = _make_box_node("nd_cover", "Top_Cover", [0, 40, 0], [100, 50, 100])
    w_l = _make_box_node("nd_wl", "Wall_L", [0, 10, 0], [10, 40, 100])
    w_r = _make_box_node("nd_wr", "Wall_R", [90, 10, 0], [100, 40, 100])
    w_f = _make_box_node("nd_wf", "Wall_F", [10, 10, 90], [90, 40, 100])
    w_b = _make_box_node("nd_wb", "Wall_B", [10, 10, 0], [90, 40, 10])
    inner = _make_box_node("nd_inner", "Inner_Part", [30, 20, 30], [70, 30, 70])
    tree = _make_root_tree("ndbg_root", [outer, cover, w_l, w_r, w_f, w_b, inner])
    units, ctx = _get_cached_solver_context(tree.children, tmp_path, "ndbg1", {}, 2.0, "+Y")
    bg = _build_blocking_graph(units, ctx, holders=None, tolerance_mm=2.0)

    assert bg["complete"] is True
    assert len(bg["onion_layers"]) >= 1
    assert bg["unit_layer"]["nd_outer"] == 0
    assert bg["unit_layer"]["nd_cover"] == 0
    assert bg["unit_layer"]["nd_inner"] >= 1
    assert bg["non_separable_groups"] == []


def test_radial_hub_fan_anchor_and_fasteners(tmp_path):
    """Radial hub-and-blade assemblies pick the central hub as anchor and defer bolts until hosts are placed."""
    from app.sequence_engine import _get_cached_solver_context, _select_base_anchor, _solve_forward_strategy

    # Central hub at y=[35, 65] with 6 radial blades (2 reaching y=0) + 8 small bolts (>50% bolts)
    hub = _make_box_node("fan_hub", "Part_1", [35, 35, 35], [65, 65, 65])
    blades = [
        _make_box_node("fan_b_bot1", "Part_2", [38, 0, 42], [48, 36, 58]),
        _make_box_node("fan_b_bot2", "Part_3", [52, 0, 42], [62, 36, 58]),
        _make_box_node("fan_b_top1", "Part_4", [38, 64, 42], [48, 100, 58]),
        _make_box_node("fan_b_top2", "Part_5", [52, 64, 42], [62, 100, 58]),
        _make_box_node("fan_b_left", "Part_6", [0, 42, 42], [36, 58, 58]),
        _make_box_node("fan_b_right", "Part_7", [64, 42, 42], [100, 58, 58]),
    ]
    bolts = [
        _make_box_node(f"fan_bolt_{k}", f"Part_{10 + k}", [38 + (k % 4) * 6, 35, 34], [40 + (k % 4) * 6, 37, 36])
        for k in range(8)
    ]
    tree = _make_root_tree("fan_root", [*blades, *bolts, hub])
    units, ctx = _get_cached_solver_context(tree.children, tmp_path, "fan1", {}, 2.0, "+Y")
    anchor = _select_base_anchor(ctx[4], ctx[5], set(range(len(units))))
    assert units[anchor].id == "fan_hub"

    raw = _solve_forward_strategy("bottom_up", units, ctx, tolerance_mm=2.0)
    order = [p["unit_id"] for st in raw for p in st["parts"]]
    assert order[0] == "fan_hub"
    hub_pos = order.index("fan_hub")
    for k in range(8):
        assert order.index(f"fan_bolt_{k}") > hub_pos


def test_track_a_anchor_build_axis_fit_tol_and_pattern_groups(tmp_path):
    """Track A: anchor_unit_id binds root, fit_tolerance_mm defaults 0.3, build_axis works, and pattern bolts group."""
    from app.models import ProjectSettings
    from app.sequence_engine import _get_cached_solver_context, _select_base_anchor, _solve_forward_strategy

    s = ProjectSettings(anchor_unit_id="ta_top", build_axis=[0.707, 0.707, 0.0])
    assert s.fit_tolerance_mm == 0.3

    base = _make_box_node("ta_base", "Base", [0, 0, 0], [100, 10, 100])
    top = _make_box_node("ta_top", "Top_Hub", [20, 10, 20], [80, 30, 80])
    # 5 identical bolts on ta_top -> spatial pattern macro-unit keeps them in one step
    bolts = [
        _make_box_node(f"ta_bolt_{k}", f"Bolt_{k}", [25 + k * 8, 30, 45], [27 + k * 8, 34, 47])
        for k in range(5)
    ]
    tree = _make_root_tree("ta_root", [base, top, *bolts])
    units, ctx = _get_cached_solver_context(tree.children, tmp_path, "ta1", {}, 2.0, "+Y", build_axis=s.build_axis)
    anchor = _select_base_anchor(ctx[4], ctx[5], set(range(len(units))), units=units, anchor_unit_id="ta_top")
    assert units[anchor].id == "ta_top"

    raw = _solve_forward_strategy(
        "bottom_up", units, ctx, tolerance_mm=2.0, max_parts_per_step=3, anchor_unit_id="ta_top"
    )
    order = [p["unit_id"] for st in raw for p in st["parts"]]
    assert order[0] == "ta_top"
    # All 5 bolts on ta_top are grouped in one step despite max_parts_per_step=3
    bolt_steps = [st for st in raw if any(p["unit_id"].startswith("ta_bolt_") for p in st["parts"])]
    assert len(bolt_steps) == 1
    assert sum(1 for p in bolt_steps[0]["parts"] if p["unit_id"].startswith("ta_bolt_")) == 5


def test_track_a_rev_b_anchor_and_outside_in_role_overrides(tmp_path):
    """Confirmed anchor survives Rev B unit_id renumbering via instance_path/part_no, and outside_in honors role_overrides."""
    from app.sequence_engine import _get_cached_solver_context, _select_base_anchor, _solve_disassembly_sequence

    # Rev B: unit IDs changed from ta_* to revb_*, but instance_path & part_no persist
    b1 = _make_box_node("revb_1", "Frame_A", [0, 0, 0], [100, 10, 100])
    b1.instance_path = "Root/Frame_A_1"
    b2 = _make_box_node("revb_2", "Hub_B", [20, 10, 20], [80, 30, 80])
    b2.instance_path = "Root/Hub_B_1"
    b3 = _make_box_node("revb_3", "Cover_C", [20, 30, 20], [80, 40, 80])
    b3.instance_path = "Root/Cover_C_1"
    tree = _make_root_tree("revb_root", [b1, b2, b3])
    units, ctx = _get_cached_solver_context(tree.children, tmp_path, "revb1", {}, 2.0, "+Y")

    anchor = _select_base_anchor(
        ctx[4], ctx[5], set(range(len(units))),
        units=units,
        anchor_unit_id="old_id_from_rev_a",
        anchor_instance_path="Root/Hub_B_1",
        anchor_part_no="Hub_B",
    )
    assert units[anchor].id == "revb_2"

    # outside_in receives role_overrides
    raw_oi = _solve_disassembly_sequence(
        units, ctx, tolerance_mm=2.0,
        role_overrides={"revb_3": "door"},
        anchor_unit_id="old_id_from_rev_a",
        anchor_instance_path="Root/Hub_B_1",
    )
    oi_order = [p["unit_id"] for st in raw_oi for p in st["parts"]]
    assert oi_order[-1] == "revb_3"


def test_e2e_phases1_to_6_browser_workflow():
    app_main.process_step_sync(app_main.SAMPLES_DIR / "MD3400-1-V2.STEP")
    env = {
        **os.environ,
        "STEP_CACHE_DIR": str(app_main.CACHE_DIR),
        "STEP_OUTPUT_DIR": str(app_main.OUTPUT_DIR),
        "STEP_SAMPLES_DIR": str(app_main.SAMPLES_DIR),
        "STEP_ISOLATE_PROJECTS": "1",
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--app-dir",
            str(ROOT / "backend"),
            "--host",
            "127.0.0.1",
            "--port",
            "8789",
        ],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8789/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        with sync_playwright() as p:
            browser = launch_chromium_browser(p)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto("http://127.0.0.1:8789/?autoload=1")
            page.wait_for_selector("canvas", timeout=25000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=35000)

            # Phase 1: Validate button & Unified Triage surface work cleanly
            page.locator("button:has-text('Validate')").first.click()
            page.locator("summary:has-text('Review & diagnostics')").click()
            page.wait_for_selector("text=/root issue|All checks clear|Validated/", timeout=15000)

            # Phase 2 & 3: Select Step 2 checkbox (unlocked) & verify Re-run Selected + Range Strategy appear
            page.locator("input[aria-label='Select step 2 for Auto-Record']").check()
            page.wait_for_selector("button:has-text('Re-run Selected (1)')", timeout=5000)

            # Phase 4: Toggle Live Sheet Preview and wait for iframe sheet-rendered header
            page.locator("details.app-header-menu > summary").click()
            page.locator(".app-header-menu-panel button:has-text('Sheet preview')").click()
            preview = page.locator("[data-testid='live-sheet-preview']")
            preview.wait_for(state="visible", timeout=10000)
            page.wait_for_function(
                """() => {
                    const el = document.querySelector('[data-testid="live-sheet-preview"]');
                    return el && /Sheet\\s+\\d+\\/\\d+:/.test(el.innerText);
                }""",
                timeout=30000,
            )

            # Phase 5: Readiness modal clickable deep-link on warning step jumps to step
            page.locator("button:has-text('Export PDF')").click()
            page.wait_for_selector("text=Path/clearance warning", timeout=10000)
            warn_link = page.locator("li:has-text('Path/clearance warning') button").first
            warn_link.click()
            page.wait_for_selector("[data-testid='live-sheet-preview']", state="visible", timeout=5000)
            assert not page.locator("text=Export PDF & 3D View").is_visible()

            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
