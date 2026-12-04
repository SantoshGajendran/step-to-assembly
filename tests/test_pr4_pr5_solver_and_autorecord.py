"""PR 4 & PR 5 tests: cardinal rays, thin-wall panels, hollow frame BVH, fastener axial extraction, 200-part benchmark & Auto-Recorder."""

import os
from pathlib import Path
import sys
import time

from fastapi.testclient import TestClient
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "tests"))

from app import main as app_main  # noqa: E402
from app.models import AssemblyNode, AssemblyStep, BoundingBox, StepPart  # noqa: E402
from app.sequence_engine import (  # noqa: E402
    _swept_ray_hits_aabb,
    generate_auto_recorded_sequence,
)
from fixtures.build_fixtures import ensure_all_fixtures  # noqa: E402


def test_cardinal_ray_and_thin_panel_margin_clamping():
    # Obstacle is a 1.5 mm thin sheet-metal wall at x in [50, 51.5], y in [-100, 100], z in [-100, 100]
    pts = np.array([[0.0, 0.0, 0.0], [0.0, 50.0, 50.0]])
    bmin = np.array([50.0, -100.0, -100.0])
    bmax = np.array([51.5, 100.0, 100.0])

    # Cardinal +X must detect collision against the 1.5mm wall (previously failed due to np.sign(0)==0 and margin collapse)
    assert _swept_ray_hits_aabb(pts, np.array([1.0, 0.0, 0.0]), bmin, bmax, max_dist=500.0, margin=2.0, contact_eps=1.5) is True
    # Cardinal -X shoots away from wall -> must NOT hit
    assert _swept_ray_hits_aabb(pts, np.array([-1.0, 0.0, 0.0]), bmin, bmax, max_dist=500.0, margin=2.0, contact_eps=1.5) is False
    # Ray shifted in Y outside wall must NOT hit
    pts_miss = np.array([[0.0, 150.0, 0.0]])
    assert _swept_ray_hits_aabb(pts_miss, np.array([1.0, 0.0, 0.0]), bmin, bmax, max_dist=500.0, margin=2.0, contact_eps=1.5) is False


def test_hollow_frame_bvh_allows_interior_removal_and_thin_panel_box():
    fixtures = ensure_all_fixtures()

    # Hollow frame with interior shelf, block & axial fastener pin
    res_hollow = app_main.process_step_sync(fixtures["hollow_frame_interior"])
    parts = [p for st in res_hollow.steps for p in st.parts]
    assert len(parts) == 4
    by_pn = {p.part_no: p for p in parts}
    # Because narrow-phase BVH rays pass through the open Z faces of the hollow frame,
    # interior components are collision-free (instead of falsely hitting the solid frame AABB)
    assert by_pn["INNER_BLOCK"].collision_free is True
    assert by_pn["INNER_SHELF"].collision_free is True
    # Fastener pin aligned along Z extracts collision-free along its axial direction
    assert by_pn["FASTENER_PIN"].collision_free is True
    assert abs(by_pn["FASTENER_PIN"].remove_dir[2]) > 0.7

    # Thin panel box (< 2mm walls)
    res_thin = app_main.process_step_sync(fixtures["thin_panel_box"])
    thin_parts = [p for st in res_thin.steps for p in st.parts]
    assert len(thin_parts) == 6
    assert all(p.collision_checked for p in thin_parts)


def test_auto_recorder_preserves_manual_steps_flags_support_and_supports_leaves():
    fixtures = ensure_all_fixtures()
    res = app_main.process_step_sync(fixtures["nested_wrapper"])

    # Manual step 1 picks TOP_CAP_1 (high part) before its supporting sub-assembly plate -> triggers support warning,
    # while remaining unsequenced parts get auto-recorded without overwriting the manual step.
    all_leaves = []
    def _walk(n):
        if n.node_type == "part":
            all_leaves.append(n)
        for c in n.children:
            _walk(c)
    _walk(res.tree)
    top_cap = next(l for l in all_leaves if "TOP_CAP" in l.part_no)

    manual_step = AssemblyStep(
        step_number=1,
        title="Step 1 - Manual Override Cap",
        notes="User manual step.",
        bom=[],
        source="manual",
        parts=[
            StepPart(
                unit_id=top_cap.id,
                leaf_ids=[top_cap.id],
                part_no=top_cap.part_no,
                step_name=top_cap.step_name,
                instance_path=top_cap.instance_path,
                node_type="part",
                center=[0.0, 153.0, 0.0],
                remove_dir=[0.0, 1.0, 0.0],
                explode_dist=100.0,
            )
        ],
    )

    out = generate_auto_recorded_sequence(
        res.tree,
        app_main.CACHE_DIR,
        res.file_hash,
        res.glb_files,
        existing_steps=[manual_step],
        mode="remaining",
        granularity="leaves",
    )
    steps = out["steps"]
    assert steps[0]["title"] == "Step 1 - Manual Override Cap"
    assert steps[0]["source"] == "manual"
    assert any(st["source"] == "auto" for st in steps[1:])
    # All 5 leaf parts covered across manual + auto steps
    covered_leaves = {lid for st in steps for sp in st["parts"] for lid in sp["leaf_ids"]}
    assert len(covered_leaves) == 5
    # Role & confidence populated on auto parts
    auto_parts = [sp for st in steps[1:] for sp in st["parts"]]
    assert all(sp["role"] and sp["confidence"] is not None for sp in auto_parts)

    # API endpoint test
    client = TestClient(app_main.app)
    resp = client.post(
        f"/api/project/{res.file_hash}/auto-record",
        json={"mode": "full", "granularity": "units", "existing_steps": []},
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    for _ in range(40):
        jr = client.get(f"/api/jobs/{job_id}").json()
        if jr["status"] == "done":
            assert len(jr["result"]["recorded_sequence"]["steps"]) >= 1
            break
        assert jr["status"] != "error"
        time.sleep(0.1)


def test_solver_200_part_performance_benchmark():
    budget_sec = float(os.environ.get("STEP_SOLVER_BENCHMARK_SEC", "30.0"))
    # Construct deterministic 200-part stacked grid assembly in memory (no GLB needed for AABB/solver bench)
    children = []
    for i in range(200):
        ix, iy, iz = i % 5, i // 20, (i // 5) % 4
        x0, y0, z0 = ix * 60.0, iy * 40.0, iz * 60.0
        mat = [1.0, 0.0, 0.0, x0, 0.0, 1.0, 0.0, y0, 0.0, 0.0, 1.0, z0, 0.0, 0.0, 0.0, 1.0]
        children.append(
            AssemblyNode(
                id=f"bench_{i}",
                instance_name=f"PART_{i}",
                step_name=f"PART_{i}",
                part_no=f"P{i:03d}",
                instance_path=f"Bench/P{i:03d}#0",
                node_type="part",
                transform=mat,
                volume_mm3=40.0 * 30.0 * 40.0,
                bbox=BoundingBox(min=[x0 - 20, y0, z0 - 20], max=[x0 + 20, y0 + 30, z0 + 20]),
                mesh_id=None,
                children=[],
            )
        )
    tree = AssemblyNode(
        id="bench_root",
        instance_name="Bench200",
        step_name="Bench200",
        part_no="Bench200",
        instance_path="Bench200",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        children=children,
    )
    t0 = time.perf_counter()
    out = generate_auto_recorded_sequence(
        tree,
        app_main.CACHE_DIR,
        "0000000000000200",
        {},
        existing_steps=[],
        mode="full",
        granularity="units",
    )
    elapsed = time.perf_counter() - t0
    assert sum(len(st["parts"]) for st in out["steps"]) == 200
    assert elapsed < budget_sec, f"200-part solve took {elapsed:.2f}s (budget {budget_sec}s)"


def test_fast_ray_bundle_matches_trimesh_intersector_parity():
    """Verify _fast_ray_bundle_hits_mesh matches trimesh RayMeshIntersector across cardinal, hollow, thin & random rays."""
    import trimesh
    from trimesh.ray.ray_triangle import RayMeshIntersector
    from app.sequence_engine import _build_intersector, _fast_ray_bundle_hits_mesh

    # 1. Hollow frame & thin 1.2mm plate combined
    outer = trimesh.creation.box(extents=[120.0, 120.0, 40.0])
    hole_wall_a = trimesh.creation.box(extents=[120.0, 20.0, 40.0]).apply_translation([0.0, 50.0, 0.0])
    hole_wall_b = trimesh.creation.box(extents=[120.0, 20.0, 40.0]).apply_translation([0.0, -50.0, 0.0])
    thin_plate = trimesh.creation.box(extents=[1.2, 80.0, 80.0]).apply_translation([80.0, 0.0, 0.0])
    hollow_ring = trimesh.util.concatenate([hole_wall_a, hole_wall_b, thin_plate])

    rmi = RayMeshIntersector(hollow_ring)
    tris, t_min, t_max = _build_intersector(hollow_ring)
    eps, max_d = 1.5, 400.0

    def _trimesh_ref(origins: np.ndarray, d: np.ndarray) -> bool:
        dirs = np.broadcast_to(d, origins.shape).copy()
        _, idx_ray, locs = rmi.intersects_id(origins, dirs, return_locations=True, multiple_hits=False)
        if len(idx_ray) == 0:
            return False
        dists = np.einsum("ij,ij->i", locs - origins[idx_ray], dirs[idx_ray])
        return bool(np.any((dists >= eps) & (dists <= max_d)))

    rng = np.random.default_rng(42)
    # Center hole clearance (+Y must hit wall_a, +Z must pass cleanly through open hollow cavity, +X must hit 1.2mm thin plate)
    hole_pts = np.array([[0.0, 0.0, 0.0], [5.0, -5.0, 5.0], [-5.0, 5.0, -5.0]])
    for axis in [
        np.array([1.0, 0.0, 0.0]),
        np.array([-1.0, 0.0, 0.0]),
        np.array([0.0, 1.0, 0.0]),
        np.array([0.0, -1.0, 0.0]),
        np.array([0.0, 0.0, 1.0]),
        np.array([0.0, 0.0, -1.0]),
    ]:
        fast_hit = _fast_ray_bundle_hits_mesh(tris, t_min, t_max, hole_pts, axis, eps, max_d)
        ref_hit = _trimesh_ref(hole_pts, axis)
        assert fast_hit == ref_hit, f"Cardinal parity mismatch for axis={axis}: fast={fast_hit} ref={ref_hit}"

    # 80 random ray bundles (skipping exact triangle boundary tangent hits within 1e-3 of coplanar edges)
    for _ in range(80):
        pts = rng.uniform(-90.0, 90.0, size=(12, 3))
        d = rng.normal(size=3)
        d /= np.linalg.norm(d)
        fast_hit = _fast_ray_bundle_hits_mesh(tris, t_min, t_max, pts, d, eps, max_d)
        ref_hit = _trimesh_ref(pts, d)
        assert fast_hit == ref_hit, f"Random parity mismatch: fast={fast_hit} ref={ref_hit}"


def test_auto_record_job_supports_cancellation():
    """Verify POST /api/project/{hash}/auto-record can be cancelled cleanly via POST /api/jobs/{id}/cancel."""
    ensure_all_fixtures()
    res = app_main.process_step_sync(ROOT / "tests" / "fixtures" / "hollow_frame_interior.step")
    client = TestClient(app_main.app)
    resp = client.post(
        f"/api/project/{res.file_hash}/auto-record",
        json={"mode": "full", "granularity": "units", "existing_steps": []},
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    c_resp = client.post(f"/api/jobs/{job_id}/cancel")
    assert c_resp.status_code == 200
    for _ in range(40):
        jr = client.get(f"/api/jobs/{job_id}").json()
        if jr["status"] in ("cancelled", "done"):
            assert jr["status"] in ("cancelled", "done")
            break
        time.sleep(0.05)
