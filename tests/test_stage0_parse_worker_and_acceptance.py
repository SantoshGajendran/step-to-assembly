"""Stage 0 verification tests: killable parse subprocess IPC, staging cleanup, and MD3409 178-leaf acceptance."""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

from fastapi.testclient import TestClient
from pypdf import PdfReader
from playwright.sync_api import sync_playwright
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.browser_utils import launch_chromium_browser  # noqa: E402
from app.models import AssemblyNode  # noqa: E402
from app.sequence_engine import generate_auto_recorded_sequence  # noqa: E402
from app.step_parser import compute_file_hash  # noqa: E402
from fixtures.build_fixtures import ensure_all_fixtures  # noqa: E402

MD3409_PATH = app_main.CACHE_DIR / "uploads" / "3156fb6246966d01" / "MD3409-1-V2.STEP"


def _collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    for c in node.children:
        out.extend(_collect_leaves(c))
    return out


def test_subprocess_parse_worker_cancel_cleans_staging_and_leaves_no_partial_cache(tmp_path):
    """Killing/cancelling a parse subprocess mid-flight cleans `.staging_*` and never creates `CACHE_DIR/<hash>`."""
    fixtures = ensure_all_fixtures()
    src_text = fixtures["hollow_frame_interior"].read_text(encoding="utf-8", errors="replace")
    # Append a benign STEP comment so it gets a unique file_hash not already in CACHE_DIR
    alt_step = tmp_path / "hollow_cancel_probe.step"
    alt_step.write_text(src_text + "\n/* stage0_cancel_probe */\n", encoding="utf-8")
    fhash = compute_file_hash(alt_step)

    target_dir = app_main.CACHE_DIR / fhash
    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)

    cancel_flag = {"cancelled": False}

    def on_progress(pct: float, _stage: str):
        if pct >= 5.0:
            cancel_flag["cancelled"] = True

    try:
        with pytest.raises(RuntimeError, match="cancelled"):
            app_main.process_step_sync(
                alt_step,
                progress_cb=on_progress,
                cancel_check=lambda: cancel_flag["cancelled"],
            )

        assert not target_dir.exists(), "Partial cache directory leaked after cancelled subprocess parse!"
        leftover_staging = list(app_main.CACHE_DIR.glob(f".staging_{fhash}_*"))
        assert leftover_staging == [], f"Staging directories leaked after cancel: {leftover_staging}"

        # Now run cleanly to completion via subprocess IPC and verify cache promotion
        res = app_main.process_step_sync(alt_step)
        assert res.file_hash == fhash
        assert (target_dir / "import_result.json").exists()
        assert (target_dir / "meshes").exists() and len(list((target_dir / "meshes").glob("*.glb"))) == res.unique_parts
        assert list(app_main.CACHE_DIR.glob(f".staging_{fhash}_*")) == []
    finally:
        shutil.rmtree(target_dir, ignore_errors=True)


def test_md3409_178_leaves_counts_bbox_and_autorecord_invariants():
    """Verify MD3409-1-V2.STEP meets all Stage 0 numeric counts, bbox preservation, and zero-duplicate invariants."""
    assert MD3409_PATH.exists(), f"Missing MD3409 STEP file at {MD3409_PATH}"
    res = app_main.process_step_sync(MD3409_PATH)

    assert res.total_instances == 178
    assert len(res.tree.children) == 107
    sub_nodes = [c for c in res.tree.children if c.node_type == "subassembly"]
    loose_nodes = [c for c in res.tree.children if c.node_type == "part"]
    assert len(sub_nodes) == 17
    assert len(loose_nodes) == 90
    assert len(res.subassemblies) == 8

    # BBox match against union across all 178 leaves (preserved across wrapper unwrapping)
    leaves = _collect_leaves(res.tree)
    assert len(leaves) == 178
    leaf_min = [min(l.bbox.min[i] for l in leaves if l.bbox) for i in range(3)]
    leaf_max = [max(l.bbox.max[i] for l in leaves if l.bbox) for i in range(3)]
    assert res.tree.bbox is not None
    for i in range(3):
        assert abs(res.tree.bbox.min[i] - leaf_min[i]) < 0.1
        assert abs(res.tree.bbox.max[i] - leaf_max[i]) < 0.1

    # Automatic sequence invariants: every leaf once, grounded base first, all collision checked
    auto_leaf_seq: list[str] = []
    for st in res.steps:
        for sp in st.parts:
            assert sp.collision_checked is True
            norm = math.sqrt(sum(v * v for v in sp.remove_dir))
            assert abs(norm - 1.0) < 1e-2
            auto_leaf_seq.extend(sp.leaf_ids)
    assert len(auto_leaf_seq) == 178
    assert len(set(auto_leaf_seq)) == 178

    unit_by_id = {u.id: u for u in res.tree.children}
    step1_min_y = min(unit_by_id[sp.unit_id].bbox.min[1] for sp in res.steps[0].parts if unit_by_id[sp.unit_id].bbox)
    assert step1_min_y <= res.tree.bbox.min[1] + 5.0

    # Auto-Record invariants in both `units` and `leaves` granularities: zero duplicate leaf IDs
    for gran in ("units", "leaves"):
        out = generate_auto_recorded_sequence(
            res.tree,
            app_main.CACHE_DIR,
            res.file_hash,
            res.glb_files,
            existing_steps=[],
            mode="full",
            granularity=gran,
            settings=res.settings,
        )
        rec_leaf_ids = [lid for st in out["steps"] for sp in st["parts"] for lid in sp["leaf_ids"]]
        assert len(rec_leaf_ids) == 178, f"{gran}: expected 178 leaves, got {len(rec_leaf_ids)}"
        assert len(set(rec_leaf_ids)) == 178, f"{gran}: duplicate leaf_ids found in Auto-Record output"


@pytest.mark.slow
def test_md3409_browser_e2e_record_playback_and_export():
    """Headline acceptance: MD3409 (178 leaves) uploads, Auto-Records, plays back, and exports PDF in browser."""
    assert MD3409_PATH.exists(), f"Missing MD3409 STEP file at {MD3409_PATH}"
    proj_file = MD3409_PATH.with_suffix(".project.json")
    cache_proj = app_main.CACHE_DIR / "3156fb6246966d01" / "project.json"
    for p in (proj_file, cache_proj):
        if p.exists():
            p.unlink()

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--app-dir", str(ROOT / "backend"), "--port", "8784"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = TestClient(app_main.app)

    try:
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:8784/api/health", timeout=1)
                break
            except Exception:
                time.sleep(0.5)

        with sync_playwright() as p:
            browser = launch_chromium_browser(p)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.goto("http://127.0.0.1:8784/")
            page.set_input_files("input[type='file']", str(MD3409_PATH))
            page.wait_for_selector("text=178 parts", timeout=30000)
            page.wait_for_selector("canvas", timeout=20000)
            page.wait_for_function("() => !document.body.innerText.includes('Loading meshes')", timeout=45000)

            # Under 5 clicks to complete Auto-Record of 178 leaves:
            # Click 1: Record Sequence -> Click 2: Auto-Record (exact inside sidebar)
            page.get_by_role("button", name="Record Sequence", exact=True).click()
            page.get_by_role("button", name="Auto-Record", exact=True).click()
            page.wait_for_selector("text=All 178 parts sequenced!", timeout=150000)

            page.locator("header button:has-text('Save')").click()
            page.wait_for_selector("text=Saved", timeout=10000)

            page.locator("button:has-text('Build Playback')").click()
            page.locator("button[title='Skip to completed model']").click()
            assert page.locator("text=/Step \\d+\\/\\d+ — Part \\d+\\/\\d+/").is_visible()

            page.locator("button:has-text('Export PDF')").click()
            page.locator("button:has-text('1. Assembly instruction PDF')").click()
            page.locator("button:has-text('My recorded sequence')").click()
            page.fill("input[value*='_Assembly_Steps.pdf']", "MD3409_Stage0_Test.pdf")
            ack_box = page.locator("label:has-text('Acknowledge warnings and export anyway') input[type='checkbox']")
            if ack_box.count() > 0:
                ack_box.check()
            page.locator("button:has-text('Generate Instruction PDF')").click()
            page.wait_for_selector("text=Export complete", timeout=180000)
            browser.close()

        out_pdf = app_main.OUTPUT_DIR / "MD3409_Stage0_Test.pdf"
        assert out_pdf.exists() and out_pdf.stat().st_size > 100_000
        reader = PdfReader(str(out_pdf))
        assert len(reader.pages) >= 15
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        client.post("/api/project/3156fb6246966d01/reset")
        for p in (proj_file, cache_proj):
            if p.exists():
                p.unlink()
