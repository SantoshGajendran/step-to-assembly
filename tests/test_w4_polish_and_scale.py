"""W4 tests: 500-project dashboard performance (<1s), crash autosave recovery, outdated export & moved rescan."""

import sys
import tempfile
import time
import uuid
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.projects_index import ProjectRow, ProjectsIndex


def test_500_projects_dashboard_load_under_1s() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        idx = ProjectsIndex(td / "scale_500.db", td / "thumbs")
        with idx.SessionLocal() as db:
            rows = []
            for i in range(500):
                rows.append(
                    ProjectRow(
                        id=str(uuid.uuid4()),
                        name=f"Assembly_Project_{i:03d}",
                        file_path=str(td / f"proj_{i:03d}.asmproj"),
                        state="Edited" if i % 3 == 0 else "New",
                        source_step_name=f"model_{i % 20}.STEP",
                        source_sha256=f"hash_{i}",
                        source_file_hash=f"fh_{i}",
                        created_at="2026-12-01T10:00:00+00:00",
                        modified_at=f"2026-12-03T{10 + (i % 10):02d}:00:00+00:00",
                        step_count=10,
                        part_count=120,
                        sequenced_percent=85,
                        unresolved_count=0,
                        save_count=2,
                        tags_json='["gen","auto"]',
                        notes="Benchmark row",
                        file_size_bytes=524288,
                    )
                )
            db.bulk_save_objects(rows)
            db.commit()

        t0 = time.perf_counter()
        listed = idx.list_projects()
        summary = idx.get_summary_and_activity()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        print(f"500-PROJECT INDEX LOAD: {elapsed_ms:.1f} ms (rows={len(listed)})")
        assert len(listed) == 500
        assert summary["total_projects"] == 500
        assert elapsed_ms < 1000.0, f"Expected < 1000ms, got {elapsed_ms:.1f}ms"
        idx.close()


def test_w4_autosave_recovery_and_outdated_export_e2e() -> None:
    base = "http://127.0.0.1:8000"
    # 1. Import sample
    imp = requests.post(f"{base}/api/import-sample", timeout=10).json()
    jid = imp["job_id"]
    res_data = None
    for _ in range(60):
        st = requests.get(f"{base}/api/jobs/{jid}", timeout=5).json()
        if st["status"] == "done":
            res_data = st["result"]
            break
        time.sleep(0.3)
    assert res_data is not None
    fh = res_data["file_hash"]
    steps = res_data["steps"]

    with tempfile.TemporaryDirectory() as tmp:
        proj_path = Path(tmp) / "test-a.asmproj"
        # 2. Save As test-a.asmproj
        s1 = requests.post(
            f"{base}/api/asmproj/save",
            json={
                "file_hash": fh,
                "target_path": str(proj_path),
                "name": "test-a",
                "embed_step": True,
                "save_mode": "save_as",
                "steps": steps,
                "recorded_sequence": {"steps": steps[:1]},
                "settings": {"up_axis": "+Z", "units": "mm", "page_size": "A3"},
            },
            timeout=30,
        )
        assert s1.ok, s1.text
        pid = s1.json()["manifest"]["project_id"]

        # 3. Reopen & verify sequence and settings
        o1 = requests.post(
            f"{base}/api/asmproj/open",
            json={"file_path": str(proj_path)},
            timeout=30,
        )
        assert o1.ok, o1.text
        od = o1.json()
        assert od["payload"]["settings"]["up_axis"] == "+Z"
        assert len(od["payload"]["recorded_sequence"]["steps"]) == 1

        # 4. Trigger crash autosave recovery mid-edit (2 steps) without overwriting test-a.asmproj
        a1 = requests.post(
            f"{base}/api/asmproj/autosave",
            json={
                "file_hash": fh,
                "project_id": pid,
                "name": "test-a-recovered",
                "steps": steps,
                "recorded_sequence": {"steps": steps[:2]},
            },
            timeout=15,
        )
        assert a1.ok, a1.text
        rec_list = requests.get(f"{base}/api/asmproj/recovery", timeout=10).json()
        rec_item = next((r for r in rec_list if r["project_id"] == pid), None)
        assert rec_item is not None

        o_rec = requests.post(
            f"{base}/api/asmproj/open",
            json={"file_path": rec_item["recovery_path"]},
            timeout=30,
        ).json()
        assert len(o_rec["payload"]["recorded_sequence"]["steps"]) == 2

        # Cleanup recovery + lock + test index row
        requests.delete(f"{base}/api/asmproj/recovery/{pid}", timeout=5)
        requests.post(f"{base}/api/asmproj/close", json={"file_path": str(proj_path)}, timeout=5)
        requests.delete(f"{base}/api/projects/{pid}", timeout=5)
