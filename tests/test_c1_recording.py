"""Milestone C1 tests: click-to-sequence recording, instance_path matching, base suggestion & autofill."""

from pathlib import Path
import sys

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import SAMPLES_DIR, app, match_recorded_sequence, process_step_sync  # noqa: E402
from app.models import RecordedSequence  # noqa: E402


def test_c1_instance_paths_base_suggestion_and_autofill():
    step_path = SAMPLES_DIR / "MD3400-1-V2.STEP"
    res = process_step_sync(step_path)

    # Every top-level unit has a unique non-empty instance_path
    paths = [u.instance_path for u in res.tree.children]
    assert all(p for p in paths)
    assert len(set(paths)) == len(paths) == 94

    client = TestClient(app)
    bs = client.get(f"/api/project/{res.file_hash}/base-suggestion")
    assert bs.status_code == 200
    assert bs.json()["part_no"] == "FR1359"

    # Autofill remaining units after base plate
    base_uid = bs.json()["unit_id"]
    af = client.post(
        f"/api/project/{res.file_hash}/autofill",
        json={"sequenced_unit_ids": [base_uid]},
    )
    assert af.status_code == 200
    rem = af.json()
    assert len(rem) == 93
    assert all(p["suggested"] is True for p in rem)


def test_c1_recorded_sequence_persistence_and_reimport_matching():
    step_path = SAMPLES_DIR / "MD3400-1-V2.STEP"
    proj_path = step_path.with_suffix(".project.json")
    if proj_path.exists():
        proj_path.unlink()

    res = process_step_sync(step_path)
    client = TestClient(app)

    # Build a 2-step recorded sequence using first 2 sequenced parts
    all_parts = [p for st in res.steps for p in st.parts]
    p1 = all_parts[0]
    p2 = all_parts[1]
    rec = {
        "steps": [
            {
                "step_number": 1,
                "title": "Step 1 - Clicked Base",
                "notes": "Base plate clicked first.",
                "bom": [],
                "parts": [p1.model_dump()],
            },
            {
                "step_number": 2,
                "title": "Step 2 - Clicked Second",
                "notes": "Second part clicked.",
                "bom": [],
                "parts": [p2.model_dump()],
            },
        ],
        "base_unit_id": p1.unit_id,
        "base_instance_path": p1.instance_path,
    }

    put_resp = client.put(
        f"/api/project/{res.file_hash}",
        json={
            "file_hash": res.file_hash,
            "filename": res.filename,
            "steps": [s.model_dump() for s in res.steps],
            "recorded_sequence": rec,
            "settings": res.settings.model_dump(),
        },
    )
    assert put_resp.status_code == 200
    assert proj_path.exists()

    # Re-import matches by (part_no, instance_path)
    reimported = process_step_sync(step_path)
    assert reimported.recorded_sequence is not None
    assert len(reimported.recorded_sequence.steps) == 2
    assert reimported.sequence_match_report is not None
    assert reimported.sequence_match_report.matched_count == 2
    assert len(reimported.sequence_match_report.new_parts) == 92

    # Simulated missing part in recorded sequence is flagged, never silently dropped
    fake_rec = RecordedSequence.model_validate(rec)
    fake_rec.steps[1].parts[0].part_no = "MISSING_PART_999"
    fake_rec.steps[1].parts[0].instance_path = "MD3400-1-V2/MISSING_PART_999#0"
    _, report = match_recorded_sequence(res.tree, fake_rec)
    assert report.matched_count == 1
    assert len(report.missing_parts) == 1

    # Clean up
    client.post(f"/api/project/{res.file_hash}/reset")
    assert not proj_path.exists()
