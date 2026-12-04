"""Phase A regression tests: partial subassembly leaf deduplication, atomic writes, thread-safe job state, and import cancel."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.models import AssemblyStep, RecordedSequence, StepPart, atomic_write_text  # noqa: E402
from app.project_migration import _collect_leaf_ids, match_recorded_sequence  # noqa: E402
from fixtures.build_fixtures import ensure_all_fixtures  # noqa: E402


def test_partial_subassembly_no_leaf_double_counting_on_reload():
    """Two leaves of a sub-assembly added manually plus parent node later must never double-count on save/reload."""
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["nested_wrapper"])
    sub = next(c for c in res.tree.children if c.node_type == "subassembly")
    assert len(sub.children) >= 2
    leaf0 = sub.children[0]
    leaf1 = sub.children[1]

    # Step 1 has leaf0 individually; Step 2 references parent SUB node (legacy partial save scenario)
    rec = RecordedSequence(
        steps=[
            AssemblyStep(
                step_number=1,
                title="Step 1 - Single leaf from sub",
                notes="",
                bom=[],
                parts=[
                    StepPart(
                        unit_id=leaf0.id,
                        leaf_ids=[leaf0.id],
                        part_no=leaf0.part_no,
                        step_name=leaf0.step_name,
                        instance_path=leaf0.instance_path,
                        node_type="part",
                        center=[0.0, 0.0, 0.0],
                        remove_dir=[0.0, 1.0, 0.0],
                        explode_dist=100.0,
                    )
                ],
                source="manual",
            ),
            AssemblyStep(
                step_number=2,
                title="Step 2 - Parent sub remaining",
                notes="",
                bom=[],
                parts=[
                    StepPart(
                        unit_id=sub.id,
                        leaf_ids=[leaf1.id],
                        part_no=sub.part_no,
                        step_name=sub.step_name,
                        instance_path=sub.instance_path,
                        node_type="subassembly",
                        center=[0.0, 0.0, 0.0],
                        remove_dir=[0.0, 1.0, 0.0],
                        explode_dist=100.0,
                    )
                ],
                source="manual",
            ),
        ]
    )

    matched, report = match_recorded_sequence(res.tree, rec)
    all_lids = [lid for st in matched.steps for sp in st.parts for lid in sp.leaf_ids]
    # Zero duplicate leaves across steps
    assert len(all_lids) == len(set(all_lids))
    assert set(all_lids) == set(_collect_leaf_ids(sub))
    assert report.missing_parts == []
    # Every part maintains 1:1 unit_id -> full subtree leaf_ids invariant
    by_id: dict[str, object] = {}

    def _index(n):
        by_id[n.id] = n
        for c in n.children:
            _index(c)

    _index(res.tree)
    for st in matched.steps:
        for sp in st.parts:
            assert set(sp.leaf_ids) == set(_collect_leaf_ids(by_id[sp.unit_id]))  # type: ignore[arg-type]


def test_atomic_write_text_and_concurrent_save_project(tmp_path):
    """Concurrent atomic_write_text and parallel PUT /api/project saves must never corrupt JSON."""
    target = tmp_path / "concurrent.json"

    def _writer(i: int):
        for k in range(20):
            atomic_write_text(target, json.dumps({"worker": i, "iter": k}))

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_writer, i) for i in range(4)]
        for f in futs:
            f.result()
            parsed = json.loads(target.read_text(encoding="utf-8"))
            assert "worker" in parsed and "iter" in parsed

    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["thin_panel_box"])
    client = TestClient(app_main.app)

    def _save(i: int):
        settings = res.settings.model_copy(update={"assembly_name_override": f"Concurrent_{i}"})
        resp = client.put(
            f"/api/project/{res.file_hash}",
            json={
                "schema_version": 2,
                "file_hash": res.file_hash,
                "filename": res.filename,
                "steps": [s.model_dump() for s in res.steps],
                "recorded_sequence": None,
                "settings": settings.model_dump(),
                "up_axis_at_save": settings.up_axis,
            },
        )
        assert resp.status_code == 200

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for f in [pool.submit(_save, i) for i in range(6)]:
                f.result()
        loaded = app_main._load_cached_result(res.file_hash)
        assert loaded.assembly_name.startswith("Concurrent_")
    finally:
        client.post(f"/api/project/{res.file_hash}/reset")


def test_import_pipeline_cancel_check_marks_job_cancelled():
    """Cancelling an import job sets job status to cancelled cleanly."""
    fixtures = ensure_all_fixtures()
    step_path = fixtures["thin_panel_box"]

    with pytest.raises(RuntimeError, match="cancelled"):
        app_main.process_step_sync(step_path, cancel_check=lambda: True)

    job_id = "test_imp_cancel"
    app_main._register_job(
        app_main.JobStatus(job_id=job_id, status="queued", progress=0.0, stage="Queued")
    )
    with app_main._jobs_lock:
        app_main._cancelled_jobs.add(job_id)
    app_main._run_job(job_id, step_path)
    with app_main._jobs_lock:
        assert app_main._jobs[job_id].status == "cancelled"
