"""Compatibility facade re-exporting kinematic simulation symbols from `app.simulation`."""

from __future__ import annotations

from .models import SimulationReport  # noqa: F401
from .simulation.engine import (  # noqa: F401
    MAX_PREFIX_CACHE_ENTRIES,
    PREFIX_CACHE_SCHEMA_VERSION,
    SIMULATOR_VERSION,
    _PREFIX_CACHE_ACCESS_ORDER,
    _PREFIX_CACHE_LOCKS,
    _PREFIX_CACHE_ORDER_LOCK,
    _UNIT_DATA_CACHE,
    _UNIT_DATA_CACHE_LOCK,
    _UNIT_DATA_CACHE_MAX,
    _get_process_peak_ram_mb,
    _load_prefix_entry,
    _prefix_cache_lock,
    _prefix_entry_path,
    _sim_report_path,
    _simulate_sequence_impl,
    _store_prefix_entry,
    compute_simulation_badge,
    compute_step_state_hash,
    load_simulation_report,
    save_simulation_report,
    simulate_sequence,
)
from .simulation.geometry_checks import (  # noqa: F401
    _coplanar_sliding_overlap,
    _is_point_inside_mesh,
    _local_interference_depth,
    _point_containment_state,
    _segments_intersect_triangles_vec,
    _triangles_intersect,
)
from .simulation.physics_checks import (  # noqa: F401
    _AXIS_DIR_MAP,
    _FASTENER_NAME_RE,
    _TWO_SEG_RE,
    _build_part_path,
    _check_fastener_after_host,
    _check_gravity_support,
    _check_tool_cone,
    _intended_joint_pair,
    _is_fastener_unit,
    _up_vector_from_settings,
)
