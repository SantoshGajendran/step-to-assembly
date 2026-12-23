"""Kinematic simulation report, step/part telemetry, and badge schemas."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field

from .common import SIMULATOR_VERSION


class SimulationPathSegment(BaseModel):
    start_offset: list[float]
    end_offset: list[float]
    length_mm: float = 0.0


class SimulationPartReport(BaseModel):
    step_number: int
    unit_id: str
    part_no: str
    verdict: Literal["green", "amber", "red"]
    min_clearance_mm: float = 0.0
    retraction_mm: float = 0.0
    local_interference_mm: float = 0.0
    colliding_unit_ids: list[str] = Field(default_factory=list)
    colliding_part_nos: list[str] = Field(default_factory=list)
    samples_checked: int = 0
    explode_too_short: bool = False
    path_segments: list[SimulationPathSegment] = Field(default_factory=list)
    elapsed_ms: float = 0.0
    reason: str = ""
    supported: bool = True
    support_note: str = ""
    fastener_after_host_ok: bool = True
    tool_access_ok: bool = True
    tool_cone_blockers: list[str] = Field(default_factory=list)
    tool_cone_segment: Optional[SimulationPathSegment] = None
    endpoint_ok: bool = True
    geometry_check_status: Literal["checked", "missing", "corrupt", "empty", "exempt"] = "checked"
    confidence: Literal["confirmed", "heuristic", "guessed"] = "heuristic"
    tool_access_checked: bool = True
    tool_access_note: str = ""


class SimulationStepReport(BaseModel):
    step_number: int
    title: str = ""
    verdict: Literal["green", "amber", "red"]
    parts: list[SimulationPartReport] = Field(default_factory=list)
    elapsed_ms: float = 0.0
    parts_held_count: int = 0
    parts_held_note: str = "Estimate only (heuristic box contacts; confirm joints for exact stability)"
    floating_unit_ids: list[str] = Field(default_factory=list)
    fastener_host_issues: list[str] = Field(default_factory=list)
    tool_access_issues: list[str] = Field(default_factory=list)
    joint_transitions: list[dict] = Field(default_factory=list)
    reorientation_deg: float = 0.0
    cache_hit: bool = False


class SimulationDisagreement(BaseModel):
    step_number: int
    unit_id: str
    part_no: str
    simulator_verdict: Literal["green", "amber", "red"]
    validator_collision_free: Optional[bool] = None
    kind: Literal["definition_difference", "defect"]
    detail: str = ""


class SimulationBadge(BaseModel):
    status: Literal["passed", "passed_with_unchecked", "stale", "failed", "not_simulated"]
    label: str
    variant_id: Optional[str] = None
    step_state_hash: str = ""
    saved_state_hash: str = ""
    simulator_version: str = SIMULATOR_VERSION
    verdict: Optional[Literal["green", "amber", "red"]] = None
    assumptions: list[str] = Field(default_factory=list)
    unchecked_items: list[dict] = Field(default_factory=list)
    timestamp: Optional[str] = None
    sequence_complete: Optional[bool] = None
    physical_verification_complete: Optional[bool] = None


class SimulationReport(BaseModel):
    simulator_version: str
    variant_id: Optional[str] = None
    state_source: Literal["live_request", "saved_project"] = "live_request"
    assumptions: list[str] = Field(default_factory=list)
    step_state_hash: str
    fit_tolerance_mm: float = 0.3
    tolerance_mm: float = 2.0
    verdict: Literal["green", "amber", "red"]
    steps: list[SimulationStepReport] = Field(default_factory=list)
    disagreements: list[SimulationDisagreement] = Field(default_factory=list)
    total_elapsed_s: float = 0.0
    pruning_ratio: float = 0.0
    peak_ram_mb: Optional[float] = None
    green_count: int = 0
    amber_count: int = 0
    red_count: int = 0
    completeness_ok: bool = True
    sequence_complete: bool = True
    physical_verification_complete: bool = True
    duplicate_unit_ids: list[str] = Field(default_factory=list)
    missing_unit_ids: list[str] = Field(default_factory=list)
    endpoint_mismatch_unit_ids: list[str] = Field(default_factory=list)
    geometry_unchecked_unit_ids: list[str] = Field(default_factory=list)
    geometry_error_messages: dict[str, str] = Field(default_factory=dict)
    geometry_exempt_unit_ids: list[str] = Field(default_factory=list)
    tool_access_unchecked_unit_ids: list[str] = Field(default_factory=list)
    unchecked_items: list[dict] = Field(default_factory=list)
    unresolved_unit_ids: list[str] = Field(default_factory=list)
    total_reorientations: int = 0
    max_parts_held_estimate: int = 0
    prefix_cache_hits: int = 0
    timestamp: str = ""
