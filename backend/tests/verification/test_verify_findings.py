"""Verification tests for root cause analysis findings.

These tests reproduce or refute findings WITHOUT modifying production code.
Each test is intentionally written to FAIL when the bug is present (or assert the
buggy behavior clearly with diagnostic output) so pytest output proves the claim.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
import trimesh

from backend.app.api.export import _track_app_export_path, open_path
from backend.app.api.sequencing import api_approve_sequence
from backend.app.export.readiness import build_live_export_result, compute_export_readiness
from backend.app.job_manager import JobManager
from backend.app.models import (
    AssemblyNode,
    AssemblyStep,
    BoundingBox as BBox,
    BuildVariant,
    ImportResult,
    JobStatus,
    ModelChecks,
    ProjectFile,
    ProjectSettings,
    RecordedSequence,
    StepCamera,
    StepPart,
    SubassemblySpec,
)
from backend.app.project_migration import (
    apply_up_axis_to_result,
    match_recorded_sequence,
    rotate_cameras_dict,
    rotation_matrix_for_up_axis,
)
from backend.app.projects.store import hydrate_project_result, load_raw_cached_result
from backend.app.schemas.requests import LiveExportStateRequest, OpenPathRequest, ValidateSequenceRequest
from backend.app.sequencing.core import (
    _build_intersector,
    _find_blocking_obstacles_for_dir,
    _prepare_solver_context,
    _sample_unit_points,
    _unit_bbox,
)
from backend.app.simulation.engine import compute_step_state_hash


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_box_mesh(lo: tuple[float, float, float], hi: tuple[float, float, float]) -> trimesh.Trimesh:
    extents = [hi[i] - lo[i] for i in range(3)]
    center = [0.5 * (hi[i] + lo[i]) for i in range(3)]
    m = trimesh.creation.box(extents=extents)
    m.apply_translation(center)
    return m


def _make_l_bracket_mesh() -> trimesh.Trimesh:
    """Thin-walled L-bracket spanning [0, 100] x [0, 100] x [0, 20].

    Leg 1 (horizontal flange): X in [0, 100], Y in [0, 10], Z in [0, 20]
    Leg 2 (vertical flange):   X in [0, 10],  Y in [10, 100], Z in [0, 20]
    Its bbox center (50, 50, 10) is empty air!
    """
    leg1 = _make_box_mesh((0, 0, 0), (100, 10, 20))
    leg2 = _make_box_mesh((0, 10, 0), (10, 100, 20))
    return trimesh.util.concatenate([leg1, leg2])


def _make_hollow_frame_mesh() -> trimesh.Trimesh:
    """Hollow rectangular sheet-metal frame spanning [0, 100] x [0, 100] x [0, 20].

    Wall thickness = 5 mm on all four sides. Interior [5, 95] x [5, 95] is empty air.
    """
    bottom = _make_box_mesh((0, 0, 0), (100, 5, 20))
    top = _make_box_mesh((0, 95, 0), (100, 100, 20))
    left = _make_box_mesh((0, 5, 0), (5, 95, 20))
    right = _make_box_mesh((95, 5, 0), (100, 95, 20))
    return trimesh.util.concatenate([bottom, top, left, right])


def _make_node(
    node_id: str,
    part_no: str,
    bmin: list[float],
    bmax: list[float],
    volume_mm3: float = 100.0,
    mesh_id: str | None = "m1",
    node_type: str = "part",
    children: list[AssemblyNode] | None = None,
) -> AssemblyNode:
    return AssemblyNode(
        id=node_id,
        instance_name=part_no,
        part_no=part_no,
        step_name=part_no,
        instance_path=part_no,
        node_type=node_type,  # type: ignore[arg-type]
        mesh_id=mesh_id,
        volume_mm3=volume_mm3,
        bbox=BBox(min=bmin, max=bmax),
        transform=np.eye(4).reshape(-1).tolist(),
        children=children or [],
    )


def _node_from_mesh(node_id: str, part_no: str, mesh: trimesh.Trimesh, mesh_id: str) -> AssemblyNode:
    bmin, bmax = mesh.bounds
    return _make_node(
        node_id,
        part_no,
        [float(x) for x in bmin],
        [float(x) for x in bmax],
        volume_mm3=float(abs(mesh.volume)),
        mesh_id=mesh_id,
    )


def _make_step_part(
    unit_id: str = "u1",
    part_no: str = "P1",
    step_name: str = "P1",
    instance_path: str = "P1",
    leaf_ids: list[str] | None = None,
    volume_mm3: float = 100.0,
    remove_dir: list[float] | None = None,
) -> StepPart:
    return StepPart(
        unit_id=unit_id,
        part_no=part_no,
        step_name=step_name,
        instance_path=instance_path,
        node_type="part",
        leaf_ids=leaf_ids if leaf_ids is not None else [unit_id],
        center=[0.0, 0.0, 0.0],
        remove_dir=remove_dir if remove_dir is not None else [0.0, 1.0, 0.0],
        explode_dist=50.0,
        volume_mm3=volume_mm3,
    )


def _make_step(
    step_number: int = 1,
    title: str = "S1",
    parts: list[StepPart] | None = None,
    notes: str = "",
) -> AssemblyStep:
    return AssemblyStep(
        step_number=step_number,
        title=title,
        notes=notes,
        bom=[],
        parts=parts if parts is not None else [_make_step_part()],
    )


def _make_import_result(
    file_hash: str,
    tree: AssemblyNode,
    steps: list[AssemblyStep] | None = None,
    settings: ProjectSettings | None = None,
    filename: str = "t.step",
    assembly_name: str = "T",
) -> ImportResult:
    return ImportResult(
        file_hash=file_hash,
        filename=filename,
        assembly_name=assembly_name,
        total_instances=1,
        unique_parts=1,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[],
        flat_bom=[],
        checks=ModelChecks(),
        steps=steps or [],
        settings=settings or ProjectSettings(up_axis="+Y"),
    )


def _identity_leaf_records(units: list[AssemblyNode]):
    recs = []
    for u in units:
        bmin, bmax = _unit_bbox(u)
        recs.append([(bmin, bmax, np.eye(4, dtype=np.float64), u.mesh_id)])
    return recs


# ---------------------------------------------------------------------------
# 1. Ray-bundle origin inset toward bbox center (L-bracket & hollow frame)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    strict=True,
    reason="Known ray-bundle bbox-center inset + sparse sampling false negative on L-bracket (core.py:1187-1193)",
)
def test_ray_inset_misses_collision_on_l_bracket():
    """Verify whether insetting surface points toward bbox center misses a real collision
    for a thin-walled L-bracket moving along +Z against a thin pin directly in front of Leg 2.
    """
    l_mesh = _make_l_bracket_mesh()
    # Place a narrow obstacle bar flush in front of the outer edge of Leg 2 (X in [0.2, 2.0])
    # Moving L-bracket along +Z MUST hit this bar.
    # Because tolerance_mm=2.0, inset_per_axis = min(0.9, 0.12*100) = 0.9mm toward X=50,
    # shifting X=0 points inward toward X~0.9 and X=10 points inward toward X~10.72!
    # Put obstacle right at X in [-0.5, 0.5] overlapping Leg 2's outer wall [0, 10] slightly?
    # Better: put obstacle strictly inside [0, 2.5] x [85, 95] x [22, 30] — well inside Leg 2 [0, 10]!
    # With tol=5.0mm (or even tol=2.0mm): let's check both!
    obs_mesh = _make_box_mesh((0.0, 88.0, 22.0), (0.8, 99.0, 30.0))

    l_node = _node_from_mesh("l1", "L_BRACKET", l_mesh, "m_l")
    o_node = _node_from_mesh("o1", "OBSTACLE", obs_mesh, "m_o")

    mesh_cache = {"m_l": l_mesh, "m_o": obs_mesh}
    inter_cache = {"m_l": _build_intersector(l_mesh), "m_o": _build_intersector(obs_mesh)}
    units = [l_node, o_node]
    boxes = [_unit_bbox(u) for u in units]
    pts_list = [_sample_unit_points(u, mesh_cache) for u in units]
    recs = _identity_leaf_records(units)

    # Confirm the two geometries genuinely overlap in XY projection (guaranteed +Z collision)
    l_raw = pts_list[0]
    on_outer_wall = l_raw[(l_raw[:, 0] <= 10.0) & (l_raw[:, 1] >= 88.0) & (l_raw[:, 1] <= 99.0)]
    print(f"L-bracket sample pts total={len(l_raw)}, overlapping obs XY={len(on_outer_wall)}")
    print(f"L-bracket raw X min={l_raw[:, 0].min():.3f}, Y max={l_raw[:, 1].max():.3f}")

    # Test directly with tol=2.0mm (default)
    blockers_tol2 = _find_blocking_obstacles_for_dir(
        0, np.array([0.0, 0.0, 1.0]), {1}, pts_list, recs, boxes,
        model_diag=200.0, tolerance_mm=2.0,
        mesh_cache=mesh_cache, intersector_cache=inter_cache,
    )
    print(f"L-bracket +Z blockers (tol=2.0mm): {blockers_tol2}")
    assert blockers_tol2 == [1], (
        f"CONFIRMED: ray-bundle bbox-center inset missed collision on L-bracket at tol=2.0mm "
        f"(blockers={blockers_tol2}, expected=[1])"
    )


@pytest.mark.xfail(
    strict=True,
    reason="Known ray-bundle bbox-center inset + AABB eff_margin false negative on hollow frame outer wall (core.py:1187-1193)",
)
def test_ray_inset_shifts_points_into_empty_interior_hollow_frame():
    """Verify whether insetting surface points toward bbox center shifts hollow-frame
    surface vertices into its empty air cavity, missing a collision with a thin pin
    standing directly in front of the outer wall.
    """
    frame_mesh = _make_hollow_frame_mesh()
    # Wall is X in [0, 5], Y in [0, 100], Z in [0, 20]. Interior [5, 95]x[5, 95] is EMPTY AIR.
    # Place obstacle directly in front of the outer left wall: X in [0.0, 0.9], Y in [20, 80], Z in [22, 30].
    # Any surface point at X=0 inset toward center X=50 by 0.9mm lands at X=0.9,
    # and any point at X=5 inset toward X=50 by 0.9mm lands at X=5.8 -> in EMPTY AIR!
    obs_mesh = _make_box_mesh((0.0, 20.0, 22.0), (0.85, 80.0, 30.0))

    f_node = _node_from_mesh("f1", "HOLLOW_FRAME", frame_mesh, "m_f")
    o_node = _node_from_mesh("o1", "WALL_BLOCKER", obs_mesh, "m_o")

    mesh_cache = {"m_f": frame_mesh, "m_o": obs_mesh}
    inter_cache = {"m_f": _build_intersector(frame_mesh), "m_o": _build_intersector(obs_mesh)}
    units = [f_node, o_node]
    boxes = [_unit_bbox(u) for u in units]
    pts_list = [_sample_unit_points(u, mesh_cache) for u in units]
    recs = _identity_leaf_records(units)

    # Check the actual inset calculation from core.py:1168-1174
    raw_pts = pts_list[0]
    bmin_i, bmax_i = boxes[0]
    span_i = np.maximum(1e-3, bmax_i - bmin_i)
    c_i = 0.5 * (bmin_i + bmax_i)
    inset_per_axis = np.minimum(max(0.4, 0.45 * 2.0), 0.12 * span_i)
    scale_i = np.maximum(0.72, 1.0 - (inset_per_axis / np.maximum(1e-3, 0.5 * span_i)))
    inset_pts = c_i + (raw_pts - c_i) * scale_i
    in_empty_cavity = np.sum(
        (inset_pts[:, 0] > 5.0) & (inset_pts[:, 0] < 95.0)
        & (inset_pts[:, 1] > 5.0) & (inset_pts[:, 1] < 95.0)
    )
    raw_in_cavity = np.sum(
        (raw_pts[:, 0] > 5.0) & (raw_pts[:, 0] < 95.0)
        & (raw_pts[:, 1] > 5.0) & (raw_pts[:, 1] < 95.0)
    )
    print(f"Hollow frame raw pts in empty cavity: {raw_in_cavity}/{len(raw_pts)}")
    print(f"Hollow frame inset pts in empty cavity: {in_empty_cavity}/{len(inset_pts)}")
    print(f"Left-wall raw X=0 -> inset X={inset_pts[raw_pts[:, 0] == 0.0, 0][:3]}")
    print(f"Left-wall inner X=5 -> inset X={inset_pts[np.isclose(raw_pts[:, 0], 5.0), 0][:3]}")

    blockers = _find_blocking_obstacles_for_dir(
        0, np.array([0.0, 0.0, 1.0]), {1}, pts_list, recs, boxes,
        model_diag=200.0, tolerance_mm=2.0,
        mesh_cache=mesh_cache, intersector_cache=inter_cache,
    )
    print(f"Hollow frame +Z blockers (tol=2.0mm): {blockers}")
    assert blockers == [1], (
        f"CONFIRMED: ray-bundle inset shifted hollow-frame points into empty air / missed blocker "
        f"(raw_in_cavity={raw_in_cavity}, inset_in_cavity={in_empty_cavity}, blockers={blockers})"
    )


@pytest.mark.xfail(
    strict=True,
    reason="Known ray-bundle bbox-center inset false positive on hollow frame cavity when STEP_DISABLE_RAY_INSET is unset (core.py:1187-1193)",
)
def test_ray_inset_hits_false_positive_on_hollow_frame_cavity():
    """Verify whether insetting hollow-frame inner-wall vertices (X=5) into the empty cavity
    (X>5) causes a FALSE POSITIVE collision with a part passing cleanly through the open hole!
    """
    frame_mesh = _make_hollow_frame_mesh()
    # A bar sitting cleanly inside the hollow opening X in [5.2, 5.75], Y in [20, 80], Z in [22, 30].
    # It does NOT touch the frame's walls (wall ends at X=5.0), so +Z movement is physically CLEAR!
    # Yet inset pushes X=5.0 -> 5.81mm (0.81mm into the hole), directly hitting the clear bar!
    hole_part = _make_box_mesh((5.2, 20.0, 22.0), (6.5, 80.0, 30.0))

    f_node = _node_from_mesh("f1", "HOLLOW_FRAME", frame_mesh, "m_f")
    h_node = _node_from_mesh("h1", "HOLE_PART", hole_part, "m_h")

    mesh_cache = {"m_f": frame_mesh, "m_h": hole_part}
    inter_cache = {"m_f": _build_intersector(frame_mesh), "m_h": _build_intersector(hole_part)}
    units = [f_node, h_node]
    boxes = [_unit_bbox(u) for u in units]
    pts_list = [_sample_unit_points(u, mesh_cache) for u in units]
    recs = _identity_leaf_records(units)

    blockers = _find_blocking_obstacles_for_dir(
        0, np.array([0.0, 0.0, 1.0]), {1}, pts_list, recs, boxes,
        model_diag=200.0, tolerance_mm=2.0,
        mesh_cache=mesh_cache, intersector_cache=inter_cache,
    )
    print(f"Hollow frame vs clear interior bar (X in [5.2, 6.5]) blockers: {blockers}")
    assert blockers == [], (
        f"CONFIRMED FALSE POSITIVE: inset shifted inner-wall vertices into empty opening and "
        f"reported collision with a physically clear interior bar (blockers={blockers})"
    )


# ---------------------------------------------------------------------------
# 2. NameError on `sp` in project_migration.match_recorded_sequence
# ---------------------------------------------------------------------------

def test_match_recorded_sequence_zero_volume_name_error():
    """Verify NameError: name 'sp' is not defined when node.volume_mm3 == 0.0."""
    zero_node = _make_node("u1", "ZERO_VOL", [0, 0, 0], [10, 10, 10], volume_mm3=0.0)
    tree = _make_node("root", "ROOT", [0, 0, 0], [10, 10, 10], volume_mm3=0.0, mesh_id=None, node_type="assembly", children=[zero_node])
    rec = RecordedSequence(
        steps=[
            _make_step(
                step_number=1,
                title="Step 1",
                parts=[
                    _make_step_part(
                        unit_id="u1",
                        part_no="ZERO_VOL",
                        step_name="ZERO_VOL",
                        instance_path="ZERO_VOL",
                        leaf_ids=["u1"],
                        volume_mm3=0.0,
                    )
                ],
            )
        ]
    )
    # Should not raise NameError
    match_recorded_sequence(tree, rec)


# ---------------------------------------------------------------------------
# 3. Up-axis rotation paths
# ---------------------------------------------------------------------------

def test_revision_carryover_double_rotates_subassembly_cameras():
    """Verify carryover_from_revision double-rotates subassembly_cameras when source != target up_axis."""
    from backend.app.api.revisions import carryover_from_revision
    from backend.app.schemas.requests import RevisionCarryoverRequest

    orig_cam = StepCamera(position=[0.0, 100.0, 0.0], target=[0.0, 0.0, 0.0], up=[0.0, 0.0, 1.0])
    node = _make_node("u1", "P1", [0, 0, 0], [10, 10, 10])
    tree = _make_node("root", "R", [0, 0, 0], [10, 10, 10], mesh_id=None, node_type="assembly", children=[node])
    target_raw = _make_import_result("a" * 16, tree, settings=ProjectSettings(up_axis="+Z"))
    # `source` returned by cached_fn (load_cached_result) is ALREADY in source.settings.up_axis ("+Y")
    source_hydrated = _make_import_result(
        "b" * 16,
        tree,
        settings=ProjectSettings(
            up_axis="+Y",
            subassembly_cameras={"sub1": orig_cam},
        ),
        filename="s.step",
        assembly_name="S",
    )
    matched_rec = RecordedSequence(steps=[])
    r_expected = rotation_matrix_for_up_axis("+Y") @ rotation_matrix_for_up_axis("+Z").T
    # Expected: cameras from hydrated source (already in +Y) stay at orig_cam!
    # Actual bug: revisions.py multiplies source.settings.subassembly_cameras by r_delta (+Y vs +Z).
    captured_pf = {}

    def fake_atomic_write(path, content):
        captured_pf["json"] = content

    dummy_report = SimpleNamespace(model_dump=lambda: {})
    with (
        patch("backend.app.api.revisions._prepare_revision_carryover", return_value=(target_raw, source_hydrated, matched_rec, dummy_report, {}, [])),
        patch("backend.app.api.revisions.resolve_proj_path", return_value=Path("dummy/project.json")),
        patch("backend.app.api.revisions.hydrate_project_result", return_value=target_raw),
        patch("backend.app.api.revisions.atomic_write_text", side_effect=fake_atomic_write),
    ):
        carryover_from_revision("a" * 16, RevisionCarryoverRequest(source_hash="b" * 16))

    saved_pf = ProjectFile.model_validate_json(captured_pf["json"])
    saved_cam = saved_pf.settings.subassembly_cameras["sub1"]
    print(f"orig_cam.position={orig_cam.position}, saved_cam.position={saved_cam.position}")
    assert np.allclose(saved_cam.position, orig_cam.position, atol=1e-3), (
        f"CONFIRMED: subassembly_cameras rotated again on already-hydrated source: "
        f"{orig_cam.position} -> {saved_cam.position} (r_delta rotated it!)"
    )


def test_save_project_does_not_rotate_recorded_raw_steps():
    """Verify save_project rotates recorded_sequence.steps but NOT recorded_sequence.raw_steps."""
    from backend.app.api.projects import save_project

    node = _make_node("u1", "P1", [0, 0, 0], [10, 10, 10])
    tree = _make_node("root", "R", [0, 0, 0], [10, 10, 10], mesh_id=None, node_type="assembly", children=[node])
    raw_result = _make_import_result("a" * 16, tree, settings=ProjectSettings(up_axis="+Y"))
    step = _make_step(
        step_number=1, title="S1",
        parts=[_make_step_part(remove_dir=[0.0, 1.0, 0.0])],
    )
    payload = ProjectFile(
        file_hash="a" * 16,
        filename="t.step",
        settings=ProjectSettings(up_axis="+Z"),
        up_axis_at_save="+Y",  # client sends steps in +Y, requests save into +Z
        steps=[step],
        recorded_sequence=RecordedSequence(steps=[step], raw_steps=[step]),
    )
    saved_out = {}

    def fake_write(path, content):
        saved_out["json"] = content

    with (
        patch("backend.app.api.projects.main_attr", side_effect=lambda name, default: (lambda fh: raw_result) if name == "_load_raw_cached_result" else default),
        patch("backend.app.api.projects.atomic_write_text", side_effect=fake_write),
        patch("backend.app.api.projects.write_project_summary"),
    ):
        save_project("a" * 16, payload)

    saved_pf = ProjectFile.model_validate_json(saved_out["json"])
    rec_dir = saved_pf.recorded_sequence.steps[0].parts[0].remove_dir
    raw_dir = saved_pf.recorded_sequence.raw_steps[0].parts[0].remove_dir
    print(f"recorded.steps[0].remove_dir={rec_dir}, recorded.raw_steps[0].remove_dir={raw_dir}")
    assert np.allclose(rec_dir, raw_dir, atol=1e-3), (
        f"CONFIRMED: save_project rotated recorded_sequence.steps ({rec_dir}) "
        f"but left recorded_sequence.raw_steps unrotated ({raw_dir})"
    )


# ---------------------------------------------------------------------------
# 4. State-hash callers & export readiness contracts
# ---------------------------------------------------------------------------

def test_autofix_omits_variant_id_from_state_hash():
    """Verify _run_auto_fix_core passes explicit variant_id and sequence_source to compute_step_state_hash."""
    from backend.app.api import sequencing as seq_api

    src = inspect.getsource(seq_api._run_auto_fix_core)
    assert "variant_id=" in src and "sequence_source=" in src, (
        "_run_auto_fix_core must pass explicit variant_id= and sequence_source= to compute_step_state_hash"
    )
    node = _make_node("u1", "P1", [0, 0, 0], [10, 10, 10])
    tree = _make_node("root", "R", [0, 0, 0], [10, 10, 10], mesh_id=None, node_type="assembly", children=[node])
    settings = ProjectSettings(up_axis="+Y")
    steps = [_make_step(step_number=1, title="S1", parts=[_make_step_part()])]
    h_auto = compute_step_state_hash(tree, steps, settings, variant_id="var_123", sequence_source="automatic")
    h_rec = compute_step_state_hash(tree, steps, settings, variant_id="var_123", sequence_source="recorded")
    assert h_auto != h_rec, "sequence_source must distinguish automatic vs recorded hashes"


def test_simulation_badge_ignores_sequence_source_recorded():
    """Verify get_simulation_badge has no sequence_source parameter and mismatches recorded reports."""
    from backend.app.api.simulation import get_simulation_badge

    sig = inspect.signature(get_simulation_badge)
    print(f"get_simulation_badge signature: {sig}")
    assert "sequence_source" in sig.parameters, (
        f"CONFIRMED: get_simulation_badge({sig}) accepts no sequence_source parameter; "
        f"it always hashes automatic saved_res.steps even if the report was run on recorded steps."
    )


def test_hydrate_baseline_variant_hashes_recorded_steps():
    """Verify hydrate_project_result sets recorded_sequence even when active variant is baseline."""
    node = _make_node("u1", "P1", [0, 0, 0], [10, 10, 10])
    tree = _make_node("root", "R", [0, 0, 0], [10, 10, 10], mesh_id=None, node_type="assembly", children=[node])
    auto_step = _make_step(step_number=1, title="AUTO", parts=[_make_step_part()])
    rec_step = _make_step(step_number=1, title="RECORDED_DIFFERENT", parts=[_make_step_part(remove_dir=[1.0, 0.0, 0.0])])
    raw = _make_import_result("a" * 16, tree, steps=[auto_step], settings=ProjectSettings(up_axis="+Y"))
    baseline_bv = BuildVariant(variant_id="baseline", name="Baseline", is_baseline=True, steps=[auto_step])
    pf = ProjectFile(
        file_hash="a" * 16,
        filename="t.step",
        settings=ProjectSettings(up_axis="+Y"),
        steps=[auto_step],
        recorded_sequence=RecordedSequence(steps=[rec_step]),
        build_variants=[baseline_bv],
        active_variant_id="baseline",
    )
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "project.json"
        p.write_text(pf.model_dump_json(), encoding="utf-8")
        hydrated = hydrate_project_result(raw, p)

    expected_baseline_hash = compute_step_state_hash(
        hydrated.tree, hydrated.steps, hydrated.settings, variant_id="baseline", sequence_source="automatic"
    )
    wrong_recorded_hash = compute_step_state_hash(
        hydrated.tree, [rec_step], hydrated.settings, variant_id="baseline", sequence_source="recorded"
    )
    assert hydrated.state_hash != wrong_recorded_hash
    print(f"active_variant_id={hydrated.active_variant_id}")
    print(f"hydrated.state_hash={hydrated.state_hash[:16]}...")
    print(f"expected baseline  ={expected_baseline_hash[:16]}...")
    assert hydrated.state_hash == expected_baseline_hash, (
        f"CONFIRMED: hydrate_project_result hashed recorded_sequence under active baseline variant "
        f"({hydrated.state_hash[:12]} != {expected_baseline_hash[:12]})"
    )


def test_build_live_export_result_drops_req_recorded_sequence():
    """Verify build_live_export_result overwrites recorded_sequence.steps with req.steps."""
    node = _make_node("u1", "P1", [0, 0, 0], [10, 10, 10])
    tree = _make_node("root", "R", [0, 0, 0], [10, 10, 10], mesh_id=None, node_type="assembly", children=[node])
    auto_step = _make_step(step_number=1, title="AUTO_STEP", parts=[_make_step_part()])
    rec_step = _make_step(step_number=1, title="RECORDED_STEP", parts=[_make_step_part()])
    saved = _make_import_result("a" * 16, tree, steps=[auto_step], settings=ProjectSettings(up_axis="+Y"))
    req = LiveExportStateRequest(
        steps=[auto_step],
        recorded_sequence=RecordedSequence(steps=[rec_step]),
        sequence_source="recorded",
    )
    with (
        patch("backend.app.export.readiness.main_attr", side_effect=lambda name, default: (lambda fh: saved) if name in ("_load_raw_cached_result", "_load_cached_result") else ((lambda r, p: saved) if name == "_hydrate_project_result" else default)),
    ):
        out = build_live_export_result("a" * 16, req)

    got_title = out.recorded_sequence.steps[0].title
    print(f"expected recorded title='RECORDED_STEP', got='{got_title}'")
    assert got_title == "RECORDED_STEP", (
        f"CONFIRMED: build_live_export_result dropped req.recorded_sequence and returned '{got_title}'"
    )


def test_require_export_state_hash_rejects_empty_string():
    """Verify state_hash='' fails require_export_state_hash with HTTP 409."""
    from fastapi import HTTPException
    from backend.app.export.readiness import require_export_state_hash

    from backend.app.export import readiness as readiness_mod
    dummy_node = _make_node("u1", "P1", [0, 0, 0], [10, 10, 10])
    dummy_tree = _make_node("root", "R", [0, 0, 0], [10, 10, 10], mesh_id=None, node_type="assembly", children=[dummy_node])
    dummy_res = _make_import_result("a" * 16, dummy_tree, steps=[_make_step(step_number=1, title="S1", parts=[_make_step_part()])])
    dummy_res.state_hash = "abc123expected"
    with patch.object(readiness_mod, "load_cached_result", return_value=dummy_res), \
         patch.object(readiness_mod, "main_attr", side_effect=lambda name, default: (lambda fh: dummy_res) if name == "_load_cached_result" else default):
        with pytest.raises(HTTPException) as exc:
            require_export_state_hash("a" * 16, "")
        print(f"HTTP {exc.value.status_code}: {exc.value.detail}")
        assert exc.value.status_code == 409


# ---------------------------------------------------------------------------
# 5. Cache shallow copy & active_job_hashes & contact graph poisoning
# ---------------------------------------------------------------------------

def test_raw_result_memo_returns_shallow_copy():
    """Verify mutating nested settings on load_raw_cached_result corrupts the memo cache."""
    import tempfile
    from backend.app.projects import store as store_mod

    node = _make_node("u1", "P1", [0, 0, 0], [10, 10, 10])
    tree = _make_node("root", "R", [0, 0, 0], [10, 10, 10], mesh_id=None, node_type="assembly", children=[node])
    fh = "deadbeef12345678"
    res = _make_import_result(fh, tree)
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / fh
        d.mkdir(parents=True)
        (d / "import_result.json").write_text(res.model_dump_json(), encoding="utf-8")
        with patch.object(store_mod, "main_attr", side_effect=lambda name, default: Path(td) if name == "CACHE_DIR" else default):
            first = load_raw_cached_result(fh)
            first.settings.tolerance_mm = 999.0
            second = load_raw_cached_result(fh)
            print(f"second.settings.tolerance_mm after mutating first: {second.settings.tolerance_mm}")
            assert second.settings.tolerance_mm != 999.0, (
                "CONFIRMED: _RAW_RESULT_MEMO returns shallow model_copy(); nested mutation leaked across calls."
            )


def test_active_job_hashes_misses_inflight_import_without_result():
    """Verify active_job_hashes() fails to protect a file_hash while j.result is still None."""
    jm = JobManager()
    fh = "cafebabe12345678"
    jm.register_job(JobStatus(job_id="imp_1234", status="parsing", progress=10.0, stage="Parsing"), file_hash=fh)
    protected = jm.active_job_hashes()
    print(f"protected={protected}, expected to contain {fh}")
    assert fh in protected, (
        f"CONFIRMED: active_job_hashes() returned {protected}; file_hash {fh} is unprotected during in-flight import!"
    )


def test_contact_graph_cache_poisoning_writes_scoped_to_default():
    """Verify _prepare_solver_context writes a scoped contact graph into default_cg_path."""
    import tempfile

    src = inspect.getsource(_prepare_solver_context)
    for idx, line in enumerate(src.splitlines(), 1):
        if "default_cg_path" in line or "scoped_cg_path" in line:
            print(f"L{idx}: {line}")
    assert "if not default_cg_path.exists():" not in src, (
        "CONFIRMED: _prepare_solver_context writes scoped_cg_path payload into default_cg_path if missing."
    )


# ---------------------------------------------------------------------------
# 6. Auto-Record 36-part skip & scorer-guided flag & meta contract
# ---------------------------------------------------------------------------

def test_auto_record_36_part_simulation_skip_code_path():
    """Verify orchestrator.py exposes simulation_skipped honestly when the 36-part cap skips finalist simulation."""
    from backend.app.sequencing import orchestrator as orch

    src = inspect.getsource(orch.generate_auto_recorded_sequence)
    assert "len(active_subset) <= 36" in src
    assert '"simulation_skipped"' in src


def test_auto_record_meta_missing_precedence_dag():
    """Verify api/sequencing.py auto_record_meta dict never populates precedence_dag."""
    from backend.app.api import sequencing as seq_api

    src = inspect.getsource(seq_api.start_auto_record_job)
    assert '"precedence_dag"' in src, (
        "CONFIRMED: start_auto_record_job never writes 'precedence_dag' into auto_record_meta."
    )


def test_scorer_guided_sets_collision_free_true_checked_false():
    """Verify repair.py scorer-guided rearrangement does NOT claim collision_free=True while collision_checked=False."""
    from backend.app.sequencing import repair as rep_mod
    import re

    src = inspect.getsource(rep_mod.diagnose_and_fix_sequence)
    bad = re.search(r'"collision_free"\s*:\s*True\s*,\s*"collision_checked"\s*:\s*False', src)
    assert bad is None, (
        "CONFIRMED: repair.py scorer-guided move sets collision_free=True while collision_checked=False."
    )


# ---------------------------------------------------------------------------
# 7. Intentionality / Design checks
# ---------------------------------------------------------------------------

def test_open_path_allows_parent_directory_of_output():
    """Verify whether /api/open-path permits opening ROOT_DIR (parent of output/)."""
    import tempfile
    from fastapi import HTTPException

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        out_dir = root / "output"
        out_dir.mkdir()
        pdf = out_dir / "test.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        jm = JobManager()
        created: set[Path] = set()
        with (
            patch("backend.app.api.export.main_attr", side_effect=lambda name, default: jm if name == "_job_manager" else (created if name == "_app_created_paths" else default)),
            patch("backend.app.api.export._open_with_os") if hasattr(__import__("backend.app.api.export", fromlist=["x"]), "_open_with_os") else patch("webbrowser.open"),
        ):
            # Reproduce _track_app_export_path directly
            created.add(pdf.resolve())
            created.add(pdf.parent.resolve())
            # Call the actual fixed open_path check: p.is_file() prevents grandparent directory leak
            with pytest.raises(HTTPException) as exc:
                open_path(OpenPathRequest(path=str(root.resolve()), reveal_folder=False))
            assert exc.value.status_code == 403


def test_approve_sequence_intentionally_disabled():
    """Check api_approve_sequence return payload and docstring."""
    out = api_approve_sequence("a" * 16, ValidateSequenceRequest(steps=[]))
    print(f"api_approve_sequence returned: {out}")
    print(f"docstring: {api_approve_sequence.__doc__}")
    assert out.get("approved") is False and out.get("reason") == "synthetic_learning_disabled"


def test_e2e_state_hash_matches_badge_and_export_for_auto_recorded_and_variant():
    """B1.9: End-to-end verification that compute_step_state_hash, simulate_sequence,
    compute_simulation_badge, hydrate_project_result, and require_export_state_hash
    agree across automatic, recorded, and non-baseline variant states.
    """
    import tempfile
    from backend.app.export import readiness as readiness_mod
    from backend.app.simulation.engine import compute_simulation_badge, simulate_sequence

    node = _make_node("u1", "P1", [0, 0, 0], [10, 10, 10])
    tree = _make_node("root", "R", [0, 0, 0], [10, 10, 10], mesh_id=None, node_type="assembly", children=[node])
    auto_step = _make_step(1, "AUTO", [_make_step_part(remove_dir=[0.0, 1.0, 0.0])])
    rec_step = _make_step(1, "REC", [_make_step_part(remove_dir=[1.0, 0.0, 0.0])])
    settings = ProjectSettings(up_axis="+Y")
    raw = _make_import_result("b" * 16, tree, steps=[auto_step], settings=settings)

    with tempfile.TemporaryDirectory() as td:
        cache_dir = Path(td)
        # Case 1: automatic (baseline variant)
        pf_auto = ProjectFile(
            file_hash="b" * 16,
            filename="t.step",
            settings=settings,
            steps=[auto_step],
            recorded_sequence=RecordedSequence(steps=[rec_step]),
            build_variants=[BuildVariant(variant_id="baseline", name="Baseline", is_baseline=True, steps=[auto_step])],
            active_variant_id="baseline",
        )
        p = cache_dir / "project.json"
        p.write_text(pf_auto.model_dump_json(), encoding="utf-8")
        hyd_auto = hydrate_project_result(raw, p)
        rep_auto = simulate_sequence(
            hyd_auto.tree, cache_dir, hyd_auto.file_hash, {}, hyd_auto.steps,
            settings=hyd_auto.settings, variant_id="baseline", sequence_source="automatic",
        )
        badge_auto = compute_simulation_badge(
            hyd_auto.tree, hyd_auto.steps, hyd_auto.settings, rep_auto,
            variant_id="baseline", sequence_source="automatic",
        )
        assert badge_auto.status != "stale", f"baseline auto badge was stale: {badge_auto}"
        assert rep_auto.step_state_hash == hyd_auto.state_hash

        # Case 2: recorded (non-baseline variant)
        pf_var = ProjectFile(
            file_hash="b" * 16,
            filename="t.step",
            settings=settings,
            steps=[auto_step],
            recorded_sequence=RecordedSequence(steps=[rec_step]),
            build_variants=[
                BuildVariant(variant_id="baseline", name="Baseline", is_baseline=True, steps=[auto_step]),
                BuildVariant(variant_id="var_custom", name="Custom", is_baseline=False, steps=[rec_step]),
            ],
            active_variant_id="var_custom",
        )
        p.write_text(pf_var.model_dump_json(), encoding="utf-8")
        hyd_var = hydrate_project_result(raw, p)
        rep_var = simulate_sequence(
            hyd_var.tree, cache_dir, hyd_var.file_hash, {}, hyd_var.recorded_sequence.steps,
            settings=hyd_var.settings, variant_id="var_custom", sequence_source="recorded",
        )
        badge_var = compute_simulation_badge(
            hyd_var.tree, hyd_var.recorded_sequence.steps, hyd_var.settings, rep_var,
            variant_id="var_custom", sequence_source="recorded",
        )
        assert badge_var.status != "stale", f"custom recorded variant badge was stale: {badge_var}"
        assert rep_var.step_state_hash == hyd_var.state_hash

        # Export optimistic-concurrency check accepts hyd_var.state_hash and rejects stale source
        with patch.object(readiness_mod, "main_attr", side_effect=lambda name, default: (lambda fh: hyd_var) if name == "_load_cached_result" else default):
            res_ok = readiness_mod.require_export_state_hash("b" * 16, hyd_var.state_hash)
            assert res_ok.file_hash == "b" * 16
            badge_wrong_src = compute_simulation_badge(
                hyd_var.tree, hyd_var.recorded_sequence.steps, hyd_var.settings, rep_var,
                variant_id="var_custom", sequence_source="automatic",
            )
            assert badge_wrong_src.status == "stale"
