"""Dynamic geometry- and contact-graph-driven assembly sequence & collision solver.

Compatibility facade re-exporting symbols from `app.sequencing`.
"""

from __future__ import annotations

import time  # re-exported for test monkeypatching

from .sequencing import *  # noqa: F401,F403

from .sequencing.core import _RAW_DIRS, _repair_quality_is_acceptable, _sequence_signature, _TIER_TITLES, _TIER_ROLE_LABELS, _UP_AXIS_VECTORS, _PHASE_BY_TIER, _STRATEGY_LABELS, _FASTENER_TOKEN_RE, _BLOCKING_GRAPH_CACHE, _SOLVER_CACHE_LOCK, _SOLVER_CTX_CACHE, _SOLVER_CACHE_MAX, _GEOMETRY_DIGEST_LOCK, _GEOMETRY_DIGEST_CACHE, _GEOMETRY_DIGEST_CACHE_MAX, _EXPOSURE_CACHE, _EXPOSURE_CACHE_LOCK, _EXPOSURE_CACHE_MAX, _up_vector, _orthonormal_basis, _collect_leaves, _unit_bbox, _bbox_corners, _sample_unit_points, _principal_axis, _swept_ray_hits_aabb, _fast_ray_bundle_hits_mesh, _narrow_phase_hits_leaf, _build_intersector, _boxes_overlap, _triangles_touch_box, _refine_contact_graph_with_meshes, _UnitGeom, _AssemblyGeomSummary, _extract_geometry, _compute_enclosure_sets, _horizontal_overlap, _settings_fingerprint, _compute_kendall_tau_distance, _unit_phase, _compute_effort_metrics, _compute_anchored_units, _manual_insertion_fingerprint, _prepare_solver_context, _get_geometry_digest, _is_removal_supported, _find_blocking_obstacles_for_dir, _find_collision_free_dir, _find_two_segment_escape, _compute_unit_exposures, _get_unit_exposures, _get_cached_solver_context, _resolve_units_for_steps, _sequence_coverage
from .sequencing.classifiers import _select_base_anchor, _classify_all_units, _identify_fastener_hosts, _detect_joints_from_geometry, _classify_category_phases, _detect_assembly_patterns, _patterns_to_constraints, _infer_category_profile
from .sequencing.step_builder import _auto_step_name_and_notes, _compute_step_explode_distances, _partition_assembly_steps, _coalesce_grouped_steps, _split_intra_step_collisions, _materialize_steps_from_order
from .sequencing.dag import _build_support_dag, _build_trap_graph, _build_blocking_graph, _load_or_build_model_analysis, _load_or_build_routes_benchmark, _apply_sequence_constraints, _apply_constraints_safe, _removed_shadow_placeholder
from .sequencing.replay import _strategy_primary_key_fn, extract_reorder_pairs, learn_rules_from_correction
from .sequencing.repair import _is_part_supported_in_pool, _check_part_feasibility, _compute_root_cause_triage
from .sequencing.strategies.disassembly import _solve_disassembly_sequence
from .sequencing.strategies.forward import _build_spatial_pattern_groups, _solve_forward_strategy
from .sequencing.strategies.beam import _solve_beam_sequence
