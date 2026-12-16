"""Kinematic simulation package: geometry checks, physics checks, and sequence simulation engine."""

from .engine import (
    PREFIX_CACHE_SCHEMA_VERSION,
    MAX_PREFIX_CACHE_ENTRIES,
    compute_simulation_badge,
    compute_step_state_hash,
    load_simulation_report,
    save_simulation_report,
    simulate_sequence,
)
from .geometry_checks import (
    _coplanar_sliding_overlap,
    _is_point_inside_mesh,
    _local_interference_depth,
    _point_containment_state,
    _segments_intersect_triangles_vec,
    _triangles_intersect,
)
from .physics_checks import (
    _build_part_path,
    _check_fastener_after_host,
    _check_gravity_support,
    _check_tool_cone,
    _intended_joint_pair,
    _is_fastener_unit,
    _up_vector_from_settings,
)

__all__ = [
    "MAX_PREFIX_CACHE_ENTRIES",
    "PREFIX_CACHE_SCHEMA_VERSION",
    "_build_part_path",
    "_check_fastener_after_host",
    "_check_gravity_support",
    "_check_tool_cone",
    "_coplanar_sliding_overlap",
    "_intended_joint_pair",
    "_is_fastener_unit",
    "_is_point_inside_mesh",
    "_local_interference_depth",
    "_point_containment_state",
    "_segments_intersect_triangles_vec",
    "_triangles_intersect",
    "_up_vector_from_settings",
    "compute_simulation_badge",
    "compute_step_state_hash",
    "load_simulation_report",
    "save_simulation_report",
    "simulate_sequence",
]
