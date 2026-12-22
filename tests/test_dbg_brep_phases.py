"""Verification tests for the in-process DBG + B-Rep + Numba redesign phases."""

from __future__ import annotations

import numpy as np

from backend.app.cad.brep_features import (
    CylindricalFeature,
    PlanarFeature,
    PrototypeBrepFeatures,
    infer_pair_mate_evidence,
)
from backend.app.cad.fast_kernels import (
    _fast_ray_bundle_hits_mesh_numpy,
    fast_ray_bundle_hits_mesh,
    fast_segments_intersect_triangles,
)
from backend.app.main import CACHE_DIR, SAMPLES_DIR, process_step_sync
from backend.app.models import ProjectSettings
from backend.app.sequencing.core import DIRECTIONS_HASH, PROXY_MAX_TRIS, SEQUENCER_VERSION
from backend.app.sequencing.hierarchical import select_safe_hierarchical_groups
from backend.app.sequencing.orchestrator import generate_auto_recorded_sequence


def test_fast_ray_bundle_matches_numpy_reference():
    rng = np.random.default_rng(123)
    for _ in range(30):
        tris = rng.uniform(-40.0, 40.0, size=(150, 3, 3))
        tmin, tmax = tris.min(axis=1), tris.max(axis=1)
        origins = rng.uniform(-50.0, 50.0, size=(32, 3))
        d = rng.normal(size=3)
        d = d / np.linalg.norm(d)
        expected = _fast_ray_bundle_hits_mesh_numpy(tris, tmin, tmax, origins, d, 0.5, 180.0)
        actual = fast_ray_bundle_hits_mesh(tris, tmin, tmax, origins, d, 0.5, 180.0)
        assert actual == expected


def test_fast_segments_intersect_triangles_hit_and_miss():
    tris = np.array([[[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 10.0, 0.0]]], dtype=np.float64)
    hit_start = np.array([[1.0, 1.0, -5.0]], dtype=np.float64)
    hit_end = np.array([[1.0, 1.0, 5.0]], dtype=np.float64)
    miss_start = np.array([[20.0, 20.0, -5.0]], dtype=np.float64)
    miss_end = np.array([[20.0, 20.0, 5.0]], dtype=np.float64)

    res_hit = fast_segments_intersect_triangles(hit_start, hit_end, tris, eps=1e-6)
    res_miss = fast_segments_intersect_triangles(miss_start, miss_end, tris, eps=1e-6)
    if res_hit is not None:
        assert res_hit is True
    if res_miss is not None:
        assert res_miss is False


def test_brep_candidate_axes_returned_for_coaxial_and_planar():
    ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    fa = PrototypeBrepFeatures(
        mesh_id="a",
        cylinders=[
            CylindricalFeature(
                radius_mm=5.0,
                axis_dir=[0.0, 0.0, 1.0],
                origin_mm=[0.0, 0.0, 0.0],
                surface_sense="external",
            )
        ],
        planes=[
            PlanarFeature(normal=[0.0, 1.0, 0.0], origin_mm=[0.0, 0.0, 0.0], area_mm2=100.0)
        ],
    )
    fb = PrototypeBrepFeatures(
        mesh_id="b",
        cylinders=[
            CylindricalFeature(
                radius_mm=5.0,
                axis_dir=[0.0, 0.0, 1.0],
                origin_mm=[0.0, 0.0, 10.0],
                surface_sense="internal",
            )
        ],
        planes=[
            PlanarFeature(normal=[0.0, -1.0, 0.0], origin_mm=[0.0, 0.0, 0.0], area_mm2=100.0)
        ],
    )
    mate = infer_pair_mate_evidence(fa, ident, fb, ident)
    assert mate["coaxial_internal_external"] is True
    assert mate["planar_mate"] is True
    assert len(mate["candidate_axes"]) == 2


def test_dbg_cache_key_constants_and_settings_defaults():
    assert SEQUENCER_VERSION >= 5
    assert PROXY_MAX_TRIS == 2500
    assert isinstance(DIRECTIONS_HASH, str) and len(DIRECTIONS_HASH) == 16

    s = ProjectSettings()
    assert s.use_mate_axes is False
    assert s.deterministic_auto_race is True


def test_hierarchical_falls_back_below_threshold():
    accepted, fallback = select_safe_hierarchical_groups(
        [[0, 1], [2, 3]],
        total_units=10,
        ctx=None,
        min_units_for_hierarchy=24,
    )
    assert accepted == []
    assert fallback == [[0, 1], [2, 3]]


def test_auto_mode_deterministic_and_mate_axes_flag():
    res = process_step_sync(SAMPLES_DIR / "Gearbox_Assembly.step")
    s1 = res.settings.model_copy(update={"use_mate_axes": False, "deterministic_auto_race": True})
    s2 = res.settings.model_copy(update={"use_mate_axes": True, "deterministic_auto_race": True})

    out1 = generate_auto_recorded_sequence(
        res.tree, CACHE_DIR, res.file_hash, res.glb_files,
        existing_steps=[], mode="full", strategy="auto", settings=s1,
    )
    out2 = generate_auto_recorded_sequence(
        res.tree, CACHE_DIR, res.file_hash, res.glb_files,
        existing_steps=[], mode="full", strategy="auto", settings=s1,
    )
    out_mate = generate_auto_recorded_sequence(
        res.tree, CACHE_DIR, res.file_hash, res.glb_files,
        existing_steps=[], mode="full", strategy="auto", settings=s2,
    )
    assert [r["id"] for r in out1["strategy_scores"]] == [r["id"] for r in out2["strategy_scores"]]
    assert out1["selected_strategy"] == out2["selected_strategy"]
    assert out_mate["steps"]
    assert "hierarchical_groups_accepted" in out1
    assert "hierarchical_groups_fallback" in out1


def test_fast_kernels_fallback_when_numba_disabled(monkeypatch):
    import backend.app.cad.fast_kernels as fk

    monkeypatch.setattr(fk, "_NUMBA_AVAILABLE", False)
    tris = np.array([[[0.0, 0.0, 0.0], [10.0, 0.0, 0.0], [0.0, 10.0, 0.0]]], dtype=np.float64)
    tmin, tmax = tris.min(axis=1), tris.max(axis=1)
    hit_origin = np.array([[1.0, 1.0, -5.0]], dtype=np.float64)
    miss_origin = np.array([[25.0, 25.0, -5.0]], dtype=np.float64)
    d = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    assert fk.fast_ray_bundle_hits_mesh(tris, tmin, tmax, hit_origin, d, 0.1, 20.0) is True
    assert fk.fast_ray_bundle_hits_mesh(tris, tmin, tmax, miss_origin, d, 0.1, 20.0) is False
    assert fk.fast_segments_intersect_triangles(hit_origin, hit_origin + 10 * d, tris) is None


def test_hierarchical_checks_rigid_body_path_and_falls_back(monkeypatch):
    import backend.app.sequencing.hierarchical as hmod

    # Group [0, 1] is clear; group [2, 3] is blocked
    def _fake_rigid_path(grp, all_idx, ctx, tolerance_mm=2.0):
        return (grp == [0, 1]), (np.array([0.0, 1.0, 0.0]) if grp == [0, 1] else None)

    monkeypatch.setattr(hmod, "check_subassembly_rigid_path", _fake_rigid_path)
    accepted, fallback = select_safe_hierarchical_groups(
        [[0, 1], [2, 3], [4]],
        total_units=30,
        ctx=None,
        min_units_for_hierarchy=24,
    )
    assert accepted == [[0, 1]]
    assert fallback == [[2, 3], [4]]


def _coplanar_sliding_overlap_ref(
    tris_a: np.ndarray,
    bounds_a: tuple[np.ndarray, np.ndarray],
    tris_b: np.ndarray,
    bounds_b: tuple[np.ndarray, np.ndarray],
    offset_a,
    seg_dir: np.ndarray,
    gap_tol: float = 0.05,
) -> bool:
    """Exact original reference implementation of _coplanar_sliding_overlap."""
    bmin_a = bounds_a[0] + offset_a if offset_a is not None else bounds_a[0]
    bmax_a = bounds_a[1] + offset_a if offset_a is not None else bounds_a[1]
    bmin_b, bmax_b = bounds_b
    if np.any(bmax_a < bmin_b - gap_tol) or np.any(bmax_b < bmin_a - gap_tol):
        return False
    ta = tris_a + offset_a if offset_a is not None else tris_a
    ta_min, ta_max = ta.min(axis=1), ta.max(axis=1)
    mask_a = np.all((ta_max >= bmin_b - gap_tol) & (ta_min <= bmax_b + gap_tol), axis=1)
    tb_min, tb_max = tris_b.min(axis=1), tris_b.max(axis=1)
    mask_b = np.all((tb_max >= bmin_a - gap_tol) & (tb_min <= bmax_a + gap_tol), axis=1)
    ta_sub, tb_sub = ta[mask_a], tris_b[mask_b]
    if len(ta_sub) == 0 or len(tb_sub) == 0:
        return False

    na = np.cross(ta_sub[:, 1] - ta_sub[:, 0], ta_sub[:, 2] - ta_sub[:, 0])
    na_l = np.linalg.norm(na, axis=1, keepdims=True)
    na = na / np.maximum(1e-12, na_l)
    nb = np.cross(tb_sub[:, 1] - tb_sub[:, 0], tb_sub[:, 2] - tb_sub[:, 0])
    nb_l = np.linalg.norm(nb, axis=1, keepdims=True)
    nb = nb / np.maximum(1e-12, nb_l)

    dots = np.abs(na @ nb.T)
    ia, ib = np.nonzero(dots > 0.995)
    if len(ia) == 0:
        return False
    for a_i, b_i in zip(ia, ib):
        n_vec = na[a_i]
        if abs(float(np.dot(n_vec, seg_dir))) > 0.25:
            continue
        plane_d = abs(float(np.dot(ta_sub[a_i, 0] - tb_sub[b_i, 0], n_vec)))
        if plane_d <= gap_tol:
            drop_ax = int(np.argmax(np.abs(n_vec)))
            keep_ax = [k for k in (0, 1, 2) if k != drop_ax]
            a2_min, a2_max = ta_sub[a_i][:, keep_ax].min(axis=0), ta_sub[a_i][:, keep_ax].max(axis=0)
            b2_min, b2_max = tb_sub[b_i][:, keep_ax].min(axis=0), tb_sub[b_i][:, keep_ax].max(axis=0)
            ov = np.minimum(a2_max, b2_max) - np.maximum(a2_min, b2_min)
            if np.all(ov > 0.2):
                return True
    return False


def _segments_intersect_triangles_bruteforce(
    seg_starts: np.ndarray,
    seg_ends: np.ndarray,
    tris: np.ndarray,
    eps: float = 1e-6,
) -> bool:
    """Reference brute-force Moller-Trumbore segment-vs-triangle intersection."""
    for s_i in range(len(seg_starts)):
        orig = seg_starts[s_i]
        dvec = seg_ends[s_i] - orig
        seg_len = float(np.linalg.norm(dvec))
        if seg_len <= 1e-9:
            continue
        d = dvec / seg_len
        for t_i in range(len(tris)):
            v0, v1, v2 = tris[t_i, 0], tris[t_i, 1], tris[t_i, 2]
            e1 = v1 - v0
            e2 = v2 - v0
            h = np.cross(d, e2)
            a = float(np.dot(e1, h))
            if abs(a) <= 1e-9:
                continue
            f = 1.0 / a
            s = orig - v0
            u = f * float(np.dot(s, h))
            if u <= 1e-4 or u >= 1.0 - 1e-4:
                continue
            q = np.cross(s, e1)
            v = f * float(np.dot(d, q))
            if v <= 1e-4 or u + v >= 1.0 - 1e-4:
                continue
            t = f * float(np.dot(e2, q))
            end_eps = min(1e-3, 0.05 * seg_len)
            if end_eps < t < seg_len - end_eps:
                return True
    return False


def test_differential_coplanar_sliding_overlap_random_and_chunk_boundary():
    from backend.app.simulation.geometry_checks import _coplanar_sliding_overlap

    rng = np.random.default_rng(2026)
    for case_i in range(80):
        # Include chunk-boundary case (> 256 triangles in A)
        na = 300 if case_i == 0 else int(rng.integers(4, 30))
        nb = 260 if case_i == 0 else int(rng.integers(4, 30))
        ta = rng.uniform(-10.0, 10.0, size=(na, 3, 3))
        tb = rng.uniform(-10.0, 10.0, size=(nb, 3, 3))
        if case_i % 3 == 0:
            # Force nearly coplanar faces in XY plane
            ta[: na // 2, :, 2] = 0.0
            tb[: nb // 2, :, 2] = float(rng.uniform(-0.08, 0.08))
        ba = (ta.min(axis=(0, 1)), ta.max(axis=(0, 1)))
        bb = (tb.min(axis=(0, 1)), tb.max(axis=(0, 1)))
        seg_dir = rng.normal(size=3)
        seg_dir /= np.linalg.norm(seg_dir)
        offset = rng.uniform(-1.0, 1.0, size=3) if case_i % 2 == 0 else None
        ref = _coplanar_sliding_overlap_ref(ta, ba, tb, bb, offset, seg_dir, gap_tol=0.05)
        new = _coplanar_sliding_overlap(ta, ba, tb, bb, offset, seg_dir, gap_tol=0.05)
        assert new == ref, f"Mismatch on case {case_i}: ref={ref} new={new}"


def test_differential_coplanar_nb_near_threshold_normal():
    """Verify conservative slide_b=0.36 bound preserves pairs where |na·d|<=0.25 and |nb·d|>0.25."""
    from backend.app.simulation.geometry_checks import _coplanar_sliding_overlap

    # na has |na·d| = 0.24 <= 0.25; nb tilted slightly (dot(na,nb) > 0.995) so |nb·d| ≈ 0.30 > 0.25
    d = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    na = np.array([np.sqrt(1 - 0.24**2), 0.0, 0.24], dtype=np.float64)
    nb = np.array([np.sqrt(1 - 0.31**2), 0.0, 0.31], dtype=np.float64)
    assert abs(float(np.dot(na, nb))) > 0.995

    def _tri_with_normal(n: np.ndarray, origin: np.ndarray) -> np.ndarray:
        u = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        v = np.cross(n, u)
        v /= np.linalg.norm(v)
        return np.array([[origin, origin + 2.0 * u, origin + 2.0 * v]], dtype=np.float64)

    ta = _tri_with_normal(na, np.array([0.0, 0.0, 0.0]))
    tb = _tri_with_normal(nb, np.array([0.0, 0.0, 0.0]))
    ba = (ta.min(axis=(0, 1)), ta.max(axis=(0, 1)))
    bb = (tb.min(axis=(0, 1)), tb.max(axis=(0, 1)))
    assert _coplanar_sliding_overlap(ta, ba, tb, bb, None, d, gap_tol=0.05) == _coplanar_sliding_overlap_ref(
        ta, ba, tb, bb, None, d, gap_tol=0.05
    )


def test_differential_segments_sweep_and_prune_vs_bruteforce():
    rng = np.random.default_rng(99)
    for case_i in range(120):
        n_tris = int(rng.integers(1, 25))
        n_segs = int(rng.integers(1, 25))
        tris = rng.uniform(-10.0, 10.0, size=(n_tris, 3, 3))
        s0 = rng.uniform(-12.0, 12.0, size=(n_segs, 3))
        s1 = rng.uniform(-12.0, 12.0, size=(n_segs, 3))
        ref = _segments_intersect_triangles_bruteforce(s0, s1, tris, eps=1e-6)
        jit = fast_segments_intersect_triangles(s0, s1, tris, eps=1e-6)
        if jit is not None:
            assert jit == ref, f"Mismatch on case {case_i}: ref={ref} jit={jit}"


def test_recorded_sequence_raw_steps_ref_roundtrip():
    from backend.app.schemas.sequencing import RecordedSequence

    rec = RecordedSequence(raw_steps_ref="raw_steps/abc123.json")
    reloaded = RecordedSequence.model_validate_json(rec.model_dump_json())
    assert reloaded.raw_steps_ref == "raw_steps/abc123.json"


