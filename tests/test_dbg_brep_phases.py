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

