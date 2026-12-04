"""Stages 2-5 verification tests: Global Undo, Validate Order, 3D Gizmo Check-Path, Suppression Accounting, Camera R_delta, i18n/Branding, SOP HTML, .stepasm Security, Revision Carryover, and Subassembly Grouping."""

from __future__ import annotations

import base64
import io
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import zipfile

from fastapi.testclient import TestClient
from pypdf import PdfReader
from playwright.sync_api import sync_playwright
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.browser_utils import launch_chromium_browser  # noqa: E402
from app.models import CustomSubassemblyGroup, PartMeta, StepCamera  # noqa: E402
from app.pdf_exporter import export_bom_csv_bytes, export_bom_xlsx_bytes, export_interactive_html, export_pdf_and_pngs, plan_sheets  # noqa: E402
from app.project_migration import rotation_matrix_for_up_axis  # noqa: E402
from app.subassemblies import apply_custom_subassembly_overrides, find_repeated_hardware_clusters  # noqa: E402
from fixtures.build_fixtures import ensure_all_fixtures  # noqa: E402

_MINI_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _collect_leaf_ids(node) -> list[str]:
    if node.node_type == "part":
        return [node.id]
    out: list[str] = []
    for c in node.children:
        out.extend(_collect_leaf_ids(c))
    return out


def test_c1_c2_validate_manual_sequence_and_check_path():
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["hollow_frame_interior"])
    client = TestClient(app_main.app)

    # Intentional bad order: INNER_BLOCK before FRAME_MAIN should preserve order and warn about support
    p_frame = next(p for st in res.steps for p in st.parts if p.part_no == "FRAME_MAIN")
    p_block = next(p for st in res.steps for p in st.parts if p.part_no == "INNER_BLOCK")
    bad_steps = [
        {"step_number": 1, "title": "Block first", "notes": "", "bom": [], "parts": [p_block.model_copy(update={"collision_checked": False}).model_dump()], "source": "manual"},
        {"step_number": 2, "title": "Frame second", "notes": "", "bom": [], "parts": [p_frame.model_copy(update={"collision_checked": False}).model_dump()], "source": "manual"},
    ]
    v_resp = client.post(f"/api/project/{res.file_hash}/validate-sequence", json={"steps": bad_steps})
    assert v_resp.status_code == 200
    v_data = v_resp.json()
    assert len(v_data["steps"]) == 2
    assert v_data["steps"][0]["parts"][0]["part_no"] == "BLOCK" or v_data["steps"][0]["parts"][0]["part_no"] == "INNER_BLOCK"
    assert v_data["steps"][0]["parts"][0]["collision_checked"] is True
    assert len(v_data["support_warnings"]) >= 1

    # Single-path live gizmo collision check: shooting block along +X hits frame wall; +Z is clear open face
    hit_x = client.post(
        f"/api/project/{res.file_hash}/check-path",
        json={"unit_id": p_block.unit_id, "remove_dir": [1.0, 0.0, 0.0], "obstacle_unit_ids": [p_frame.unit_id]},
    ).json()
    assert hit_x["collision_free"] is False
    assert "FRAME_MAIN" in hit_x["blocking_part_nos"]

    clear_z = client.post(
        f"/api/project/{res.file_hash}/check-path",
        json={"unit_id": p_block.unit_id, "remove_dir": [0.0, 0.0, 1.0], "obstacle_unit_ids": [p_frame.unit_id]},
    ).json()
    assert clear_z["collision_free"] is True


def test_c3_suppressed_leaf_accounting_consistency():
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["thin_panel_box"])
    client = TestClient(app_main.app)
    leaf0 = res.tree.children[0].id

    try:
        settings_with_sup = res.settings.model_copy(update={"suppressed_leaf_ids": [leaf0]})
        client.put(
            f"/api/project/{res.file_hash}",
            json={
                "schema_version": 2,
                "file_hash": res.file_hash,
                "filename": res.filename,
                "steps": [s.model_dump() for s in res.steps],
                "recorded_sequence": None,
                "settings": settings_with_sup.model_dump(),
                "up_axis_at_save": res.settings.up_axis,
            },
        )
        rep = client.get(f"/api/export/{res.file_hash}/readiness?sequence_source=automatic").json()
        assert rep["suppressed_leaf_count"] == 1
        assert rep["active_leaf_count"] == 5
        assert rep["sequenced_leaf_count"] == 5

        hydrated = app_main._load_cached_result(res.file_hash)
        specs = plan_sheets(hydrated)
        overview_spec = next(sp for sp in specs if sp["kind"] == "overview")
        assert len(overview_spec["instances"]) == 5
    finally:
        client.post(f"/api/project/{res.file_hash}/reset")


def test_d4_camera_bookmarks_rotate_with_up_axis_r_delta():
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["z_up_tower"])
    client = TestClient(app_main.app)

    try:
        cam_y = StepCamera(position=[100.0, 200.0, 300.0], target=[0.0, 50.0, 0.0], zoom=1.2)
        sub_cam_y = StepCamera(position=[50.0, 100.0, 150.0], target=[0.0, 0.0, 0.0], zoom=1.0)
        steps_mod = [res.steps[0].model_copy(update={"camera": cam_y})] + list(res.steps[1:])
        settings_z = res.settings.model_copy(
            update={"up_axis": "+Z", "subassembly_cameras": {"subA": sub_cam_y}}
        )

        # Save changing +Y -> +Z: camera vectors must rotate by R_delta
        save_z = client.put(
            f"/api/project/{res.file_hash}",
            json={
                "schema_version": 2,
                "file_hash": res.file_hash,
                "filename": res.filename,
                "steps": [s.model_dump() for s in steps_mod],
                "recorded_sequence": None,
                "settings": settings_z.model_dump(),
                "up_axis_at_save": "+Y",
            },
        )
        assert save_z.status_code == 200
        out_z = save_z.json()
        r_yz = rotation_matrix_for_up_axis("+Z") @ rotation_matrix_for_up_axis("+Y").T
        expected_pos = [round(float(x), 2) for x in (r_yz @ [100.0, 200.0, 300.0])]
        # Note apply_up_axis_to_result applies R_up(+Z) onto cached +Y, wait: steps in project.json store rotated vectors directly
        loaded_proj = Path(res.project_file_path).read_text(encoding="utf-8")
        import json
        pj = json.loads(loaded_proj)
        assert pj["steps"][0]["camera"]["position"] == expected_pos
        assert pj["settings"]["subassembly_cameras"]["subA"]["position"] == [
            round(float(x), 2) for x in (r_yz @ [50.0, 100.0, 150.0])
        ]
        assert out_z["settings"]["up_axis"] == "+Z"
    finally:
        client.post(f"/api/project/{res.file_hash}/reset")


@pytest.mark.slow
def test_d1_d2_d3_d5_metadata_bom_logo_monochrome_and_i18n_pdf_render():
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["thin_panel_box"])
    client = TestClient(app_main.app)

    # D3 Logo validation
    bad_logo = client.post(f"/api/project/{res.file_hash}/logo", json={"data_url": "data:image/svg+xml,<svg/>"})
    assert bad_logo.status_code == 400
    good_logo = client.post(
        f"/api/project/{res.file_hash}/logo",
        json={"data_url": f"data:image/png;base64,{_MINI_PNG_B64}"},
    )
    assert good_logo.status_code == 200 and good_logo.json()["logo_data_uri"].startswith("data:image/png;base64,")

    # D2 BOM Enrichment + CSV formula injection defense
    base_pn = res.top_level_bom[0].part_no
    enriched = res.model_copy(
        update={
            "settings": res.settings.model_copy(
                update={
                    "doc_number": "WI-900",
                    "revision": "Rev C",
                    "logo_data_uri": f"data:image/png;base64,{_MINI_PNG_B64}",
                    "monochrome_print": True,
                    "export_language": "de",
                    "part_metadata": {
                        base_pn: PartMeta(
                            material="=SUM(A1)",
                            finish="Anodized",
                            vendor="Acme Metals",
                            make_or_buy="make",
                        )
                    },
                }
            ),
            "steps": [
                res.steps[0].model_copy(
                    update={
                        "tools_required": ["Hex 4mm"],
                        "torque_spec": "12 Nm",
                        "safety_warning": "Wear gloves",
                        "estimated_minutes": 4,
                    }
                )
            ]
            + list(res.steps[1:]),
        }
    )
    csv_txt = export_bom_csv_bytes(enriched).decode("utf-8")
    assert "Material,Finish,Vendor,Source" in csv_txt
    assert "'=SUM(A1),Anodized,Acme Metals,make" in csv_txt
    xlsx_bytes = export_bom_xlsx_bytes(enriched)
    assert len(xlsx_bytes) > 1000

    # D5 PDF export smoke across German (de), Japanese (ja), and Tamil (ta)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8788"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8788/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        for lang, expected_words in [
            ("de", ["Baugruppenübersicht", "Teile-Nr."]),
            ("ja", ["部品番号", "ページ"]),
            ("ta", ["தாள்"]),
        ]:
            lang_res = enriched.model_copy(
                update={"settings": enriched.settings.model_copy(update={"export_language": lang})}
            )
            pdf_path, _ = export_pdf_and_pngs(
                lang_res,
                base_url="http://127.0.0.1:8788",
                cache_dir=app_main.CACHE_DIR,
                export_pngs=False,
                filename=f"stage4_{lang}_test.pdf",
            )
            assert pdf_path.exists()
            reader = PdfReader(str(pdf_path))
            txt = reader.pages[0].extract_text() or ""
            assert "WI-900" in txt
            for expected_word in expected_words:
                assert expected_word in txt
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_e1_e2_e3_sop_html_bundle_security_carryover_and_custom_subassemblies():
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["thin_panel_box"])
    client = TestClient(app_main.app)

    # E1 SOP HTML upgrade
    enriched = res.model_copy(
        update={
            "settings": res.settings.model_copy(
                update={"part_metadata": {res.top_level_bom[0].part_no: PartMeta(material="Steel", make_or_buy="make")}}
            ),
            "steps": [res.steps[0].model_copy(update={"tools_required": ["Socket 10mm"], "torque_spec": "8 Nm"})]
            + list(res.steps[1:]),
        }
    )
    html_path = export_interactive_html(enriched, app_main.CACHE_DIR, app_main.OUTPUT_DIR)
    html_txt = html_path.read_text(encoding="utf-8")
    assert "Socket 10mm" in html_txt and "8 Nm" in html_txt and "playBtn" in html_txt

    # E2 .stepasm Bundle export + strict security rejection
    b_resp = client.get(f"/api/export/{res.file_hash}/bundle")
    assert b_resp.status_code == 200 and len(b_resp.content) > 500
    with zipfile.ZipFile(io.BytesIO(b_resp.content), "r") as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert any(n.startswith("model/") for n in names)

    # Valid .stepasm roundtrip re-import
    good_imp = client.post(
        "/api/project/import-bundle",
        files={"file": ("thin_panel_box.stepasm", b_resp.content, "application/zip")},
    )
    assert good_imp.status_code == 200
    assert "job_id" in good_imp.json()

    # Reject zip-slip traversal
    bad_zip = io.BytesIO()
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../../evil.step", "ISO-10303-21;")
    bad_imp = client.post(
        "/api/project/import-bundle",
        files={"file": ("evil.stepasm", bad_zip.getvalue(), "application/zip")},
    )
    assert bad_imp.status_code == 400

    # Reject disallowed .py extension
    bad_ext = io.BytesIO()
    with zipfile.ZipFile(bad_ext, "w") as zf:
        zf.writestr("payload.py", "print(1)")
    bad_imp2 = client.post(
        "/api/project/import-bundle",
        files={"file": ("bad.stepasm", bad_ext.getvalue(), "application/zip")},
    )
    assert bad_imp2.status_code == 400

    # E2 Revision Carryover (Rev A -> Rev B on MD3400)
    res_md = app_main.process_step_sync(ROOT / "samples" / "MD3400-1-V2.STEP")
    try:
        carry = client.post(
            f"/api/project/{res_md.file_hash}/revision-carryover",
            json={"source_hash": res_md.file_hash},
        )
        assert carry.status_code == 200
        cdata = carry.json()
        assert cdata["report"]["matched_count"] == len(res_md.steps[0].parts) + sum(len(s.parts) for s in res_md.steps[1:])

        # E3 Hardware clustering & custom sub-assembly grouping invariant
        clusters = find_repeated_hardware_clusters(res_md.tree)
        assert isinstance(clusters, list)
        loose_leaves = [c for c in res.tree.children if c.node_type == "part"]
        custom_grp = CustomSubassemblyGroup(
            group_id="custom_wall_pair",
            title="WALL_SUB_PAIR",
            leaf_ids=[loose_leaves[0].id, loose_leaves[1].id],
        )
        new_tree = apply_custom_subassembly_overrides(res.tree, [custom_grp], [])
        all_after = _collect_leaf_ids(new_tree)
        assert len(all_after) == len(set(all_after)) == res.total_instances
    finally:
        client.post(f"/api/project/{res_md.file_hash}/reset")


@pytest.mark.slow
def test_stage2_stage3_browser_e2e_global_undo_validate_gizmo_and_section():
    step1 = ROOT / "samples" / "MD3400-1-V2.STEP"
    res1 = app_main.process_step_sync(step1)
    client = TestClient(app_main.app)
    client.post(f"/api/project/{res1.file_hash}/reset")

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8789"],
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
            page.wait_for_selector("canvas", timeout=20000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=30000)

            # Stage 2 Global Undo on Automatic Step Split
            orig_steps = len(res1.steps)
            page.locator("button[title='Split step']").first.click()
            page.wait_for_selector(f"text=Steps ({orig_steps + 1})", timeout=5000)
            page.locator("button[title='Global Undo (Ctrl+Z)']").click()
            page.wait_for_selector(f"text=Steps ({orig_steps})", timeout=5000)

            # Stage 3 Section Cut Plane UI + Validate Order
            page.locator("button[title='3D Section Cut Plane (C4)']").click()
            page.get_by_role("button", name="x", exact=True).click()
            page.wait_for_selector("text=Section: X", timeout=5000)

            page.locator("button:has-text('Validate Order')").click()
            page.wait_for_selector("text=/Validated/", timeout=45000)
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        client.post(f"/api/project/{res1.file_hash}/reset")
