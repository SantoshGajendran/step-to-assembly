"""PR 2a tests: wrapper unwrapping, PARSER_VERSION invalidation, upload collision/hash safety & synthetic fixtures."""

import io
import json
from pathlib import Path
import shutil
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.step_parser import PARSER_VERSION, compute_file_hash, normalize_part_no  # noqa: E402
from fixtures.build_fixtures import ensure_all_fixtures  # noqa: E402


def test_normalize_part_no_strips_step_extensions_and_stays_general():
    assert normalize_part_no("ACP1278_ACP1278_1.STEP") == "ACP1278_1"
    assert normalize_part_no("Wrapped_Machine.stp") == "Wrapped_Machine"
    assert normalize_part_no("FR1359") == "FR1359"
    assert normalize_part_no("RL4469_default") == "RL4469"


def test_synthetic_fixtures_parse_and_unwrap_wrapper():
    fixtures = ensure_all_fixtures()
    assert len(fixtures) == 4
    for p in fixtures.values():
        assert p.exists() and p.stat().st_size > 0

    # Nested single-child wrapper must unwrap cleanly to 4 top-level units (3 parts + 1 subassembly)
    res = app_main.process_step_sync(fixtures["nested_wrapper"])
    assert res.parser_version == PARSER_VERSION
    assert len(res.tree.children) == 4
    assert res.subassembly_count == 1
    assert res.subassemblies[0].part_no == "SUB_TOP_1"
    assert res.subassemblies[0].subassembly_id != ""
    assert res.total_instances == 5  # 3 direct parts + 2 parts inside SUB_TOP_1
    assert sum(line.qty for line in res.top_level_bom) == 4

    # Verify unwrapped union of leaf world bboxes equals root tree bbox within 1e-4 mm
    from app.pdf_exporter import _collect_leaves
    n_leaves = _collect_leaves(res.tree)
    for axis_i in range(3):
        assert abs(min(l.bbox.min[axis_i] for l in n_leaves) - res.tree.bbox.min[axis_i]) < 1e-4
        assert abs(max(l.bbox.max[axis_i] for l in n_leaves) - res.tree.bbox.max[axis_i]) < 1e-4

    # Thin panel box must contain sheet metal < 2.0 mm thick
    r_thin = app_main.process_step_sync(fixtures["thin_panel_box"])
    thin_thicknesses = [
        min(c.bbox.max[k] - c.bbox.min[k] for k in range(3))
        for c in r_thin.tree.children
        if c.bbox
    ]
    assert min(thin_thicknesses) < 2.0

    # Hollow frame must enclose interior part inside frame AABB
    r_hollow = app_main.process_step_sync(fixtures["hollow_frame_interior"])
    hollow_boxes = [c.bbox for c in r_hollow.tree.children if c.bbox]
    assert any(
        any(
            i != j
            and hollow_boxes[i].min[0] >= hollow_boxes[j].min[0]
            and hollow_boxes[i].max[0] <= hollow_boxes[j].max[0]
            and hollow_boxes[i].min[1] >= hollow_boxes[j].min[1]
            and hollow_boxes[i].max[1] <= hollow_boxes[j].max[1]
            for j in range(len(hollow_boxes))
        )
        for i in range(len(hollow_boxes))
    )

    # All 4 fixtures parse cleanly
    for key in ("thin_panel_box", "hollow_frame_interior", "z_up_tower"):
        r = app_main.process_step_sync(fixtures[key])
        assert r.parser_version == PARSER_VERSION
        assert r.total_instances >= 3
        assert len(r.steps) >= 1

    # Old-layout upload path (cache/uploads/<file>.step) resolves project.json identically to new hash subdir
    legacy_path = app_main.CACHE_DIR / "uploads" / "legacy_name.step"
    new_path = app_main.CACHE_DIR / "uploads" / "0123456789abcdef" / "legacy_name.step"
    assert app_main._project_json_path(legacy_path, "0123456789abcdef") == (
        app_main.CACHE_DIR / "0123456789abcdef" / "project.json"
    )
    assert app_main._project_json_path(new_path, "0123456789abcdef") == (
        app_main.CACHE_DIR / "0123456789abcdef" / "project.json"
    )


def test_parser_version_mismatch_invalidates_stale_cache():
    fixtures = ensure_all_fixtures()
    step_path = fixtures["nested_wrapper"]
    fhash = compute_file_hash(step_path)
    cache_file = app_main.CACHE_DIR / fhash / "import_result.json"

    # Populate valid v2 cache first
    res = app_main.process_step_sync(step_path)
    assert cache_file.exists()

    # Corrupt cached file to simulate v1 cache with old 1-child wrapper tree
    raw = json.loads(cache_file.read_text(encoding="utf-8"))
    raw["parser_version"] = 1
    raw["total_instances"] = 999
    cache_file.write_text(json.dumps(raw), encoding="utf-8")

    # Re-processing must detect parser_version != PARSER_VERSION and re-parse cleanly
    refreshed = app_main.process_step_sync(step_path)
    assert refreshed.parser_version == PARSER_VERSION
    assert refreshed.total_instances == res.total_instances == 5


def test_file_hash_validation_and_upload_collision_isolation():
    client = TestClient(app_main.app)

    # Reject non-hex / traversal file_hash
    for bad in ("../etc", "bad_hash", "1234", "zzzzzzzzzzzzzzzz"):
        r1 = client.get(f"/api/project/{bad}/base-suggestion")
        assert r1.status_code in (400, 404)
        if r1.status_code == 400:
            assert "file_hash" in r1.json()["detail"]
    assert client.get("/api/project/not_a_valid_hash/base-suggestion").status_code == 400
    assert client.get("/api/cache/not_a_valid_hash/meshes/a.glb").status_code == 400

    # Two different STEP files uploaded with identical filename must not overwrite each other
    fixtures = ensure_all_fixtures()
    bytes_a = fixtures["nested_wrapper"].read_bytes()
    bytes_b = fixtures["z_up_tower"].read_bytes()
    h_a = compute_file_hash(fixtures["nested_wrapper"])
    h_b = compute_file_hash(fixtures["z_up_tower"])
    assert h_a != h_b

    try:
        up_a = client.post(
            "/api/upload",
            files={"file": ("shared_name.step", io.BytesIO(bytes_a), "application/octet-stream")},
        )
        up_b = client.post(
            "/api/upload",
            files={"file": ("shared_name.step", io.BytesIO(bytes_b), "application/octet-stream")},
        )
        assert up_a.status_code == 200 and up_b.status_code == 200
        dest_a = app_main.CACHE_DIR / "uploads" / h_a / "shared_name.step"
        dest_b = app_main.CACHE_DIR / "uploads" / h_b / "shared_name.step"
        assert dest_a.exists() and dest_b.exists()
        assert dest_a.read_bytes() == bytes_a
        assert dest_b.read_bytes() == bytes_b
    finally:
        shutil.rmtree(app_main.CACHE_DIR / "uploads" / h_a, ignore_errors=True)
        shutil.rmtree(app_main.CACHE_DIR / "uploads" / h_b, ignore_errors=True)
        shutil.rmtree(app_main.CACHE_DIR / h_a, ignore_errors=True)
        shutil.rmtree(app_main.CACHE_DIR / h_b, ignore_errors=True)


def test_upload_rejects_oversized_files(monkeypatch):
    client = TestClient(app_main.app)
    monkeypatch.setattr(app_main, "MAX_UPLOAD_BYTES", 64)
    resp = client.post(
        "/api/upload",
        files={"file": ("too_big.step", io.BytesIO(b"A" * 128), "application/octet-stream")},
    )
    assert resp.status_code == 413
    assert "exceeds max upload limit" in resp.json()["detail"]
