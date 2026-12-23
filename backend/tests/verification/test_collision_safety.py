"""Safety regression tests for real physical collisions that MUST stay `red`.

These tests lock in ground-truth collision behavior BEFORE any speed or
false-positive collision-rule changes. Every scenario here represents a real
physical impossibility along an insertion path.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh

from backend.app.models import AssemblyNode, BoundingBox, ProjectSettings
from backend.app.schemas.sequencing import AssemblyStep, StepPart
from backend.app.simulation.engine import simulate_sequence
from backend.app.simulation.geometry_checks import _coplanar_sliding_overlap


_IDENT = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]


def _make_node(uid: str, name: str, mesh: trimesh.Trimesh) -> AssemblyNode:
    bmin, bmax = mesh.bounds
    return AssemblyNode(
        id=uid,
        instance_name=name,
        part_no=name,
        step_name=name,
        instance_path=name,
        node_type="part",
        mesh_id=uid,
        volume_mm3=float(max(0.0, mesh.volume)) if mesh.is_watertight else 1.0,
        bbox=BoundingBox(min=bmin.tolist(), max=bmax.tolist()),
        transform=list(_IDENT),
        children=[],
    )


def _make_tree(nodes: list[AssemblyNode]) -> AssemblyNode:
    all_min = np.min([n.bbox.min for n in nodes], axis=0)
    all_max = np.max([n.bbox.max for n in nodes], axis=0)
    return AssemblyNode(
        id="root",
        instance_name="SafetyRoot",
        part_no="SafetyRoot",
        step_name="SafetyRoot",
        instance_path="SafetyRoot",
        node_type="assembly",
        mesh_id=None,
        volume_mm3=1.0,
        bbox=BoundingBox(min=all_min.tolist(), max=all_max.tolist()),
        transform=list(_IDENT),
        children=nodes,
    )


def _sp(uid: str, name: str, remove_dir: list[float], explode_dist: float, mesh: trimesh.Trimesh) -> StepPart:
    bmin, bmax = mesh.bounds
    center = (0.5 * (bmin + bmax)).tolist()
    return StepPart(
        unit_id=uid,
        leaf_ids=[uid],
        part_no=name,
        step_name=name,
        node_type="part",
        center=center,
        remove_dir=remove_dir,
        explode_dist=explode_dist,
    )


def _step(step_number: int, title: str, parts: list[StepPart]) -> AssemblyStep:
    return AssemblyStep(step_number=step_number, title=title, notes="", parts=parts, bom=[])


def _make_bushing_mesh(outer_r: float = 12.0, inner_r: float = 6.0, length: float = 20.0) -> trimesh.Trimesh:
    """Annular bushing centered at origin with bore along +X."""
    ring = trimesh.creation.annulus(r_min=inner_r, r_max=outer_r, height=length, sections=24)
    rot = trimesh.transformations.rotation_matrix(np.pi / 2.0, [0, 1, 0])
    ring.apply_transform(rot)
    return ring


def _part_report(report, uid: str):
    for st in report.steps:
        for p in st.parts:
            if p.unit_id == uid:
                return p
    raise AssertionError(f"Unit {uid} missing from simulation report")


def test_rod_through_bushing_hitting_solid_blocker_stays_red(tmp_path: Path):
    """A rod sliding coaxially through a bushing MUST stay red if a solid plate blocks its path."""
    bushing = _make_bushing_mesh(outer_r=12.0, inner_r=6.0, length=20.0)
    # Blocking plate sits along the rod's +X insertion path at x=60 (between start x=140 and seated x=0)
    blocker = trimesh.creation.box(extents=[10.0, 60.0, 60.0])
    blocker.apply_translation([60.0, 0.0, 0.0])
    rod = trimesh.creation.cylinder(radius=5.0, height=120.0, sections=24)
    rod.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2.0, [0, 1, 0]))

    nodes = [
        _make_node("bushing", "Bushing_01", bushing),
        _make_node("blocker", "EndWall_01", blocker),
        _make_node("rod", "Rod_01", rod),
    ]
    tree = _make_tree(nodes)
    steps = [
        _step(1, "Place bushing and wall", [
            _sp("bushing", "Bushing_01", [0, 1, 0], 0.0, bushing),
            _sp("blocker", "EndWall_01", [0, 1, 0], 0.0, blocker),
        ]),
        _step(2, "Slide rod through bushing into blocker", [
            _sp("rod", "Rod_01", [1, 0, 0], 140.0, rod),
        ]),
    ]
    meshes = {"bushing": bushing, "blocker": blocker, "rod": rod}
    report = simulate_sequence(
        tree, tmp_path, "safety_rod_blk", {}, steps,
        settings=ProjectSettings(fit_tolerance_mm=0.3, tolerance_mm=2.0),
        unit_meshes_override=meshes,
    )
    rp = _part_report(report, "rod")
    assert rp.verdict == "red", f"Expected red, got {rp.verdict}: {rp.reason}"
    assert "blocker" in rp.colliding_unit_ids, f"Blocker missing from colliding_unit_ids: {rp.colliding_unit_ids}"
    assert rp.retraction_mm > 50.0, f"Expected substantial retraction, got {rp.retraction_mm}"


def test_rod_through_bushing_hitting_cross_pin_stays_red(tmp_path: Path):
    """A rod sliding coaxially through a bushing MUST stay red if a cross pin blocks the bore."""
    bushing = _make_bushing_mesh(outer_r=12.0, inner_r=6.0, length=20.0)
    cross_pin = trimesh.creation.cylinder(radius=2.5, height=40.0, sections=16)
    cross_pin.apply_translation([40.0, 0.0, 0.0])  # Vertical pin cutting straight across the X-axis bore
    rod = trimesh.creation.cylinder(radius=5.0, height=100.0, sections=24)
    rod.apply_transform(trimesh.transformations.rotation_matrix(np.pi / 2.0, [0, 1, 0]))

    nodes = [
        _make_node("bushing", "Bushing_01", bushing),
        _make_node("pin", "CrossPin_01", cross_pin),
        _make_node("rod", "Rod_01", rod),
    ]
    tree = _make_tree(nodes)
    steps = [
        _step(1, "Place bushing and cross pin", [
            _sp("bushing", "Bushing_01", [0, 1, 0], 0.0, bushing),
            _sp("pin", "CrossPin_01", [0, 1, 0], 0.0, cross_pin),
        ]),
        _step(2, "Insert rod into blocked bore", [
            _sp("rod", "Rod_01", [1, 0, 0], 130.0, rod),
        ]),
    ]
    meshes = {"bushing": bushing, "pin": cross_pin, "rod": rod}
    report = simulate_sequence(
        tree, tmp_path, "safety_rod_pin", {}, steps,
        settings=ProjectSettings(fit_tolerance_mm=0.3, tolerance_mm=2.0),
        unit_meshes_override=meshes,
    )
    rp = _part_report(report, "rod")
    assert rp.verdict == "red", f"Expected red, got {rp.verdict}: {rp.reason}"
    assert "pin" in rp.colliding_unit_ids, f"Cross pin missing from colliding_unit_ids: {rp.colliding_unit_ids}"


def test_thin_plate_in_insertion_path_stays_red_no_tunneling(tmp_path: Path):
    """A thin 1mm plate blocking a moving block MUST stay red (adaptive sampling must not tunnel)."""
    base = trimesh.creation.box(extents=[100.0, 20.0, 100.0])
    thin_wall = trimesh.creation.box(extents=[100.0, 1.0, 100.0])
    thin_wall.apply_translation([0.0, 60.0, 0.0])
    moving = trimesh.creation.box(extents=[30.0, 30.0, 30.0])
    moving.apply_translation([0.0, 25.0, 0.0])

    nodes = [
        _make_node("base", "Base", base),
        _make_node("wall", "ThinWall", thin_wall),
        _make_node("blk", "MovingBlock", moving),
    ]
    tree = _make_tree(nodes)
    steps = [
        _step(1, "Base and thin wall", [
            _sp("base", "Base", [0, 1, 0], 0.0, base),
            _sp("wall", "ThinWall", [0, 1, 0], 0.0, thin_wall),
        ]),
        _step(2, "Insert block through thin wall", [
            _sp("blk", "MovingBlock", [0, 1, 0], 140.0, moving),
        ]),
    ]
    meshes = {"base": base, "wall": thin_wall, "blk": moving}
    report = simulate_sequence(
        tree, tmp_path, "safety_thin_wall", {}, steps,
        settings=ProjectSettings(fit_tolerance_mm=0.3, tolerance_mm=2.0),
        unit_meshes_override=meshes,
    )
    rp = _part_report(report, "blk")
    assert rp.verdict == "red", f"Expected red, got {rp.verdict}: {rp.reason}"
    assert "wall" in rp.colliding_unit_ids


def test_explode_too_short_starting_in_obstacle_stays_red(tmp_path: Path):
    """A part whose explode start pose already intersects an obstacle MUST stay red."""
    obstacle = trimesh.creation.box(extents=[60.0, 60.0, 60.0])
    obstacle.apply_translation([0.0, 60.0, 0.0])
    moving = trimesh.creation.box(extents=[20.0, 20.0, 20.0])
    moving.apply_translation([0.0, 0.0, 0.0])

    nodes = [
        _make_node("obs", "Obstacle", obstacle),
        _make_node("mov", "MovingPart", moving),
    ]
    tree = _make_tree(nodes)
    steps = [
        _step(1, "Place obstacle", [
            _sp("obs", "Obstacle", [0, 1, 0], 0.0, obstacle),
        ]),
        _step(2, "Part starts inside obstacle", [
            _sp("mov", "MovingPart", [0, 1, 0], 60.0, moving),
        ]),
    ]
    meshes = {"obs": obstacle, "mov": moving}
    report = simulate_sequence(
        tree, tmp_path, "safety_short_explode", {}, steps,
        settings=ProjectSettings(fit_tolerance_mm=0.3, tolerance_mm=2.0),
        unit_meshes_override=meshes,
    )
    rp = _part_report(report, "mov")
    assert rp.verdict == "red", f"Expected red, got {rp.verdict}: {rp.reason}"
    assert rp.explode_too_short is True


def test_coplanar_sliding_overlap_detects_flush_slide():
    """Two flush blocks sliding past each other across a shared plane must trigger coplanar overlap."""
    box_a = trimesh.creation.box(extents=[40.0, 20.0, 20.0])
    box_b = trimesh.creation.box(extents=[40.0, 20.0, 20.0])
    box_b.apply_translation([0.0, 20.0, 0.0])  # Flush on Y=10 plane
    tris_a = np.asarray(box_a.triangles, dtype=np.float64)
    tris_b = np.asarray(box_b.triangles, dtype=np.float64)
    bounds_a = (np.asarray(box_a.bounds[0], dtype=np.float64), np.asarray(box_a.bounds[1], dtype=np.float64))
    bounds_b = (np.asarray(box_b.bounds[0], dtype=np.float64), np.asarray(box_b.bounds[1], dtype=np.float64))
    assert _coplanar_sliding_overlap(
        tris_a, bounds_a, tris_b, bounds_b,
        offset_a=np.array([10.0, 0.0, 0.0]),
        seg_dir=np.array([1.0, 0.0, 0.0]),
    ) is True
