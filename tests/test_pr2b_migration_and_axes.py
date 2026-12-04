"""PR 2b tests: ProjectFile v2 schema, up-axis R_up/R_delta, unit migration, and v1->v2 path migration."""

import json
from pathlib import Path
import shutil
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.models import ProjectSettings  # noqa: E402
from app.step_parser import compute_file_hash  # noqa: E402
from fixtures.build_fixtures import ensure_all_fixtures  # noqa: E402


def test_units_free_text_migration_and_fallback():
    assert ProjectSettings(units="millimeters").units == "mm"
    assert ProjectSettings(units="in").units == "inch"
    assert ProjectSettings(units="Inches").units == "inch"
    assert ProjectSettings(units="meters").units == "m"
    assert ProjectSettings(units="unknown_unit").units == "mm"


def test_up_axis_load_time_rotation_preserves_raw_cache_and_rotates_vectors():
    fixtures = ensure_all_fixtures()
    step_path = fixtures["z_up_tower"]
    proj_path = step_path.with_suffix(".project.json")
    proj_path.unlink(missing_ok=True)

    client = TestClient(app_main.app)
    try:
        res = app_main.process_step_sync(step_path)
        assert res.settings.up_axis_suggested == "+Z"
        assert res.settings.up_axis == "+Y"

        # Verify raw cached tree has Z span ~360 (0..360) and Y span ~220
        raw_cache = json.loads((app_main.CACHE_DIR / res.file_hash / "import_result.json").read_text(encoding="utf-8"))
        raw_y_span = raw_cache["tree"]["bbox"]["max"][1] - raw_cache["tree"]["bbox"]["min"][1]
        raw_z_span = raw_cache["tree"]["bbox"]["max"][2] - raw_cache["tree"]["bbox"]["min"][2]
        assert raw_z_span > raw_y_span

        # Switch up_axis to +Z with an explicit +Z removal vector; R_delta maps +Z -> +Y
        edited_steps = [s.model_dump() for s in res.steps]
        edited_steps[0]["parts"][0]["remove_dir"] = [0.0, 0.0, 1.0]
        edited_steps[0]["parts"][0]["explode_override"] = True
        new_settings = res.settings.model_copy(update={"up_axis": "+Z", "units": "inch"}).model_dump()

        put_resp = client.put(
            f"/api/project/{res.file_hash}",
            json={
                "schema_version": 2,
                "file_hash": res.file_hash,
                "filename": res.filename,
                "steps": edited_steps,
                "settings": new_settings,
                "up_axis_at_save": "+Y",
            },
        )
        assert put_resp.status_code == 200
        hydrated = put_resp.json()
        assert hydrated["units"] == "inch"
        # Canonical +Y now holds the 360mm vertical tower height
        rot_y_span = hydrated["tree"]["bbox"]["max"][1] - hydrated["tree"]["bbox"]["min"][1]
        assert rot_y_span > 350.0
        # R_delta rotated [0, 0, 1] (+Z) -> [0, 1, 0] (+Y)
        rdir = hydrated["steps"][0]["parts"][0]["remove_dir"]
        assert abs(rdir[1] - 1.0) < 1e-3
        # BomLine volume preserved (> 0)
        assert hydrated["steps"][0]["bom"][0]["volume_mm3"] > 0.0

        # Raw import_result.json on disk remains unrotated
        raw_after = json.loads((app_main.CACHE_DIR / res.file_hash / "import_result.json").read_text(encoding="utf-8"))
        assert raw_after["tree"]["bbox"]["max"][1] - raw_after["tree"]["bbox"]["min"][1] == raw_y_span

        # Recompute directions preserves explode_override=True part
        rec_resp = client.post(f"/api/project/{res.file_hash}/recompute-directions")
        assert rec_resp.status_code == 200
        assert abs(rec_resp.json()["steps"][0]["parts"][0]["remove_dir"][1] - 1.0) < 1e-3
    finally:
        proj_path.unlink(missing_ok=True)


def test_v1_project_json_migration_and_fresh_import_recorded_matching():
    fixtures = ensure_all_fixtures()
    step_path = fixtures["nested_wrapper"]
    fhash = compute_file_hash(step_path)
    proj_path = step_path.with_suffix(".project.json")
    proj_path.unlink(missing_ok=True)

    try:
        res = app_main.process_step_sync(step_path)
        # Craft a legacy v1 project.json with pre-unwrap wrapper segment and .STEP suffixes
        v1_proj = {
            "file_hash": fhash,
            "filename": res.filename,
            "steps": [],
            "recorded_sequence": {
                "steps": [
                    {
                        "step_number": 1,
                        "title": "Step 1 - Legacy Base",
                        "notes": "Saved before v2 unwrapping.",
                        "bom": [],
                        "parts": [
                            {
                                "unit_id": "old_id_1",
                                "leaf_ids": ["old_leaf_1"],
                                "part_no": "BASE_100",
                                "step_name": "BASE_100",
                                "instance_path": "Root_Wrapper_Asm/Wrapped_Machine.STEP#0/BASE_100#0",
                                "node_type": "part",
                                "center": [0.0, 8.0, 0.0],
                                "remove_dir": [0.0, 1.0, 0.0],
                                "explode_dist": 100.0,
                            }
                        ],
                    },
                    {
                        "step_number": 2,
                        "title": "Step 2 - Legacy Sub",
                        "notes": "Saved sub-assembly.",
                        "bom": [],
                        "parts": [
                            {
                                "unit_id": "old_id_2",
                                "leaf_ids": ["old_leaf_2", "old_leaf_3"],
                                "part_no": "SUB_TOP_1.STEP",
                                "step_name": "SUB_TOP_1.STEP",
                                "instance_path": "Root_Wrapper_Asm/Wrapped_Machine.STEP#0/SUB_TOP_1.STEP#0",
                                "node_type": "subassembly",
                                "center": [0.0, 141.0, 0.0],
                                "remove_dir": [0.0, 1.0, 0.0],
                                "explode_dist": 120.0,
                            }
                        ],
                    },
                ],
                "base_unit_id": "old_id_1",
                "base_instance_path": "Root_Wrapper_Asm/Wrapped_Machine.STEP#0/BASE_100#0",
            },
            "settings": {
                "units": "inches",
                "assembly_name_override": "Custom_Nested_Name",
            },
        }
        proj_path.write_text(json.dumps(v1_proj, indent=2), encoding="utf-8")

        # Delete import_result.json to verify fresh import also loads & migrates recorded_sequence + override
        shutil.rmtree(app_main.CACHE_DIR / fhash, ignore_errors=True)
        migrated = app_main.process_step_sync(step_path)

        assert migrated.assembly_name == "Custom_Nested_Name"
        assert migrated.units == "inch"
        assert migrated.recorded_sequence is not None
        assert len(migrated.recorded_sequence.steps) == 2
        assert migrated.sequence_match_report is not None
        assert migrated.sequence_match_report.matched_count == 2
        assert migrated.sequence_match_report.missing_parts == []
        # Migrated BomLine volume must be > 0 (never zeroed)
        assert migrated.recorded_sequence.steps[0].bom[0].volume_mm3 > 0.0
    finally:
        proj_path.unlink(missing_ok=True)
