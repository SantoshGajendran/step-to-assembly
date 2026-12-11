"""Pydantic schemas for STEP assembly import, BOM, v2 project persistence, and model checks."""

from __future__ import annotations

import os
from pathlib import Path
import threading
import time
import uuid
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator, model_validator

_WRITE_LOCKS_GUARD = threading.Lock()
_WRITE_LOCKS: dict[Path, threading.Lock] = {}


def _path_write_lock(path: Path) -> threading.Lock:
    rp = path.resolve()
    with _WRITE_LOCKS_GUARD:
        lk = _WRITE_LOCKS.get(rp)
        if lk is None:
            lk = threading.Lock()
            _WRITE_LOCKS[rp] = lk
        return lk


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text atomically via per-path lock, same-dir temp file, and os.replace with Windows retry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _path_write_lock(path):
        tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
        try:
            tmp.write_text(content, encoding=encoding)
            for attempt in range(5):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.01 * (attempt + 1))
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

UnitChoice = Literal["mm", "inch", "m"]
UpAxisChoice = Literal["+Y", "+Z", "-Y", "-Z"]

UNIT_DISPLAY_SCALE: dict[str, float] = {
    "mm": 1.0,
    "inch": 1.0 / 25.4,
    "m": 0.001,
}

# Centralized version constants
CURRENT_SOLVER_RULE_VERSION: int = 3
SIMULATOR_VERSION: str = "1.1.0"


def normalize_units(raw: object) -> UnitChoice:
    """Migrate legacy free-text unit labels to canonical mm / inch / m."""
    if not isinstance(raw, str):
        return "mm"
    s = raw.strip().lower()
    if s in {"inch", "inches", "in", '"'}:
        return "inch"
    if s in {"m", "meter", "meters", "metre", "metres"}:
        return "m"
    return "mm"


class BoundingBox(BaseModel):
    min: list[float] = Field(..., min_length=3, max_length=3)
    max: list[float] = Field(..., min_length=3, max_length=3)


class AssemblyNode(BaseModel):
    id: str
    instance_name: str
    step_name: str
    part_no: str
    instance_path: str = ""
    node_type: Literal["assembly", "subassembly", "part"]
    transform: list[float] = Field(..., min_length=16, max_length=16)  # row-major 4x4 in mm
    color: Optional[list[float]] = None  # [r, g, b] 0..1
    volume_mm3: float = 0.0
    bbox: Optional[BoundingBox] = None
    mesh_id: Optional[str] = None
    children: list[AssemblyNode] = Field(default_factory=list)


class BomLine(BaseModel):
    part_no: str
    qty: int
    step_name: str
    node_type: Literal["subassembly", "part"]
    volume_mm3: float = 0.0
    item_no: Optional[int] = None


class DuplicateWarning(BaseModel):
    part_no: str
    step_name: str
    total_instances: int
    duplicate_pairs: list[tuple[str, str]]
    position_hint: str
    message: str


class ModelChecks(BaseModel):
    duplicates: list[DuplicateWarning] = Field(default_factory=list)
    unnamed_parts: list[str] = Field(default_factory=list)
    zero_volume_parts: list[str] = Field(default_factory=list)
    no_contact_parts: list[str] = Field(default_factory=list)
    single_part_subassemblies: list[str] = Field(default_factory=list)


class SubassemblyPart(BaseModel):
    node_id: str
    part_no: str
    step_name: str
    is_base: bool
    volume_mm3: float
    explode_dir: list[float]
    explode_dist: float


class SubassemblySpec(BaseModel):
    subassembly_id: str = ""
    part_no: str
    step_name: str
    qty_per_top_level: int
    instance_ids: list[str]
    representative_id: str
    base_part_id: str
    base_part_no: str
    base_part_volume_mm3: float
    part_count: int
    bom: list[BomLine]
    parts: list[SubassemblyPart]
    notes: list[str]


class StepPart(BaseModel):
    unit_id: str
    leaf_ids: list[str]
    part_no: str
    step_name: str
    instance_path: str = ""
    node_type: Literal["assembly", "subassembly", "part"]
    center: list[float]
    remove_dir: list[float]
    explode_dist: float
    collision_checked: bool = True
    collision_free: bool = True
    suggested: bool = False
    role: Optional[str] = None
    confidence: Optional[float] = None
    explode_override: bool = False
    item_no: Optional[int] = None
    volume_mm3: float = 0.0
    manual_insertion: bool = False
    manual_reason: Optional[str] = None
    manual_fingerprint: Optional[str] = None
    collision_free_with_loose_fit: Optional[bool] = None
    requires_loose_fit: bool = False


class StepCamera(BaseModel):
    position: list[float]
    target: list[float]
    zoom: float = 1.0


class PartMeta(BaseModel):
    material: Optional[str] = None
    finish: Optional[str] = None
    vendor: Optional[str] = None
    make_or_buy: Literal["", "make", "buy"] = ""


class CustomSubassemblyGroup(BaseModel):
    group_id: str
    title: str
    leaf_ids: list[str] = Field(default_factory=list)


JointStateChoice = Literal["placed", "loose", "snug", "final"]
StepOperationChoice = Literal["place", "fit_loose", "close", "fasten", "torque", "route", "inspect"]


class JointSpec(BaseModel):
    joint_id: str
    kind: Literal["bolt", "clip", "weld", "press", "friction", "heuristic"] = "heuristic"
    fastener_unit_id: str
    fastener_unit_ids: list[str] = Field(default_factory=list)
    part_no: str
    host_unit_id: str
    host_part_no: str = ""
    mate_unit_ids: list[str] = Field(default_factory=list)
    count: int = 1
    tool_access_dir: Optional[list[float]] = None
    confirmed: bool = False
    group_key: str = ""


class FastenerBinding(BaseModel):
    fastener_unit_id: str
    host_ids: list[str] = Field(default_factory=list)
    pattern_group_id: Optional[str] = None


class PrecedenceEdge(BaseModel):
    before_unit_id: str
    after_unit_id: str
    reason: Literal["support", "fastener", "tool_cone", "geometry", "user", "collision"] = "geometry"
    confirmed: bool = False
    edge_kind: Literal["tree", "cross_edge"] = "cross_edge"


class PrecedenceDAG(BaseModel):
    nodes: list[str] = Field(default_factory=list)
    edges: list[PrecedenceEdge] = Field(default_factory=list)
    acyclic: bool = True


class MountingTreeNode(BaseModel):
    unit_id: str
    parent_unit_id: Optional[str] = None
    parent_reason: Literal["joint", "support", "contact", "fallback"] = "fallback"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    unsupported: bool = False
    child_unit_ids: list[str] = Field(default_factory=list)


class MountingTree(BaseModel):
    root_unit_id: str
    nodes: list[MountingTreeNode] = Field(default_factory=list)
    cross_edges: list[PrecedenceEdge] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    state_hash: str = ""


SequenceStrategyChoice = Literal[
    "auto",
    "beam",
    "outside_in",
    "bottom_up",
    "inside_out",
    "subassembly_first",
    "axial_stack",
    "exposure_peel",
    "line_sweep",
    "mounting_tree_dfs",
    "mounting_tree_bfs",
]


class RunSpec(BaseModel):
    request_id: str = ""
    requested_strategy: SequenceStrategyChoice = "auto"
    resolved_strategy: Optional[SequenceStrategyChoice] = None
    algorithm_version: str = "sequence-engine-v1"
    objective_metric_version: str = "objective-v1"
    profile: Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"] = "generic"
    fastener_order: Literal["after_host", "batch_end"] = "after_host"
    granularity: Literal["units", "leaves"] = "units"
    mode: Literal["full", "remaining", "selection"] = "remaining"
    effective_anchor_unit_id: Optional[str] = None
    effective_anchor_instance_path: Optional[str] = None
    line_axis: Optional[LineAxisChoice] = None
    exposure_band_margin: float = Field(default=0.25, ge=0.0, le=1.0)
    input_state_hash: str = ""


class SequenceProvenance(BaseModel):
    run_spec: Optional[RunSpec] = None
    raw_sequence_fingerprint: str = ""
    final_sequence_fingerprint: str = ""
    strategy_conformance: Literal[
        "honored",
        "repaired_not_honored",
        "modified",
        "conflict",
        "legacy_unknown",
    ] = "legacy_unknown"
    physical_status: Literal["clean", "unresolved"] = "unresolved"
    repair_diff: list[dict] = Field(default_factory=list)
    generation_state: Literal[
        "not_generated",
        "generated",
        "repairing",
        "validating",
        "valid",
        "needs_review",
        "invalid",
        "simulating",
        "simulated",
    ] = "not_generated"


class AssemblyStep(BaseModel):
    step_number: int
    title: str
    notes: str
    bom: list[BomLine]
    parts: list[StepPart]
    source: Literal["auto", "manual"] = "manual"
    locked: bool = False
    operation: StepOperationChoice = "place"
    sub_operations: list[str] = Field(default_factory=list)
    station: Optional[str] = None
    joint_state: Optional[JointStateChoice] = None
    joint_ids: list[str] = Field(default_factory=list)
    gate_check: Optional[str] = None
    reason: Optional[str] = None
    requires_loose_fit: bool = False
    working_part_order: list[str] = Field(default_factory=list)
    tools_required: list[str] = Field(default_factory=list)
    torque_spec: Optional[str] = None
    safety_warning: Optional[str] = None
    estimated_minutes: Optional[int] = None
    camera: Optional[StepCamera] = None


class RecordedSequence(BaseModel):
    steps: list[AssemblyStep] = Field(default_factory=list)
    base_unit_id: Optional[str] = None
    base_instance_path: Optional[str] = None
    updated_at: Optional[str] = None
    raw_steps: list[AssemblyStep] = Field(default_factory=list)
    provenance: Optional[SequenceProvenance] = None


class SequenceMatchReport(BaseModel):
    matched_count: int = 0
    missing_parts: list[str] = Field(default_factory=list)
    new_parts: list[str] = Field(default_factory=list)
    auto_applied_ids: list[str] = Field(default_factory=list)
    review_queue_ids: list[str] = Field(default_factory=list)


class SequenceConstraint(BaseModel):
    kind: Literal["before", "group", "last"]
    a_part_or_unit: Optional[str] = None
    b_part_or_unit: Optional[str] = None
    unit_or_part_nos: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_rule(self):
        if self.kind == "before":
            if not self.a_part_or_unit or not self.b_part_or_unit:
                raise ValueError("'before' constraints require both part or unit references.")
            if self.a_part_or_unit.strip() == self.b_part_or_unit.strip():
                raise ValueError("'before' constraint references must be different.")
        else:
            references = {value.strip() for value in self.unit_or_part_nos if value.strip()}
            minimum = 2 if self.kind == "group" else 1
            if len(references) < minimum:
                raise ValueError(f"'{self.kind}' constraint requires at least {minimum} reference(s).")
        return self


LineAxisChoice = Literal["+X", "-X", "+Y", "-Y", "+Z", "-Z"]


class SequenceReferenceRow(BaseModel):
    """A hand-made or marked ground-truth row. Instance paths take precedence."""
    instance_path: Optional[str] = None
    part_no: Optional[str] = None
    step_number: int = Field(..., ge=1)


class ProjectSettings(BaseModel):
    tolerance_mm: float = 2.0
    min_parts_per_step: int = 3
    max_parts_per_step: int = 8
    units: UnitChoice = "mm"
    up_axis: UpAxisChoice = "+Y"
    up_axis_suggested: Optional[UpAxisChoice] = None
    page_size: Literal["A3", "A4"] = "A3"
    lock_camera: bool = False
    assembly_name_override: Optional[str] = None
    company_name: Optional[str] = None
    doc_number: Optional[str] = None
    revision: Optional[str] = None
    logo_data_uri: Optional[str] = None
    monochrome_print: bool = False
    export_language: Literal["en", "de", "fr", "es", "ta", "ja"] = "en"
    include_subassemblies: bool = True
    included_subassembly_ids: Optional[list[str]] = None
    suppressed_leaf_ids: list[str] = Field(default_factory=list)
    geometry_exemptions: dict[str, str] = Field(default_factory=dict)
    ignored_qa_keys: list[str] = Field(default_factory=list)
    part_metadata: dict[str, PartMeta] = Field(default_factory=dict)
    subassembly_cameras: dict[str, StepCamera] = Field(default_factory=dict)
    custom_subassembly_groups: list[CustomSubassemblyGroup] = Field(default_factory=list)
    flattened_subassembly_ids: list[str] = Field(default_factory=list)
    group_identical_fasteners: bool = False
    sequence_constraints: list[SequenceConstraint] = Field(default_factory=list)
    item_numbers: dict[str, int] = Field(default_factory=dict)
    part_no_overrides: dict[str, str] = Field(default_factory=dict)
    sequence_strategy: SequenceStrategyChoice = "auto"
    category_profile: Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"] = "generic"
    fastener_order: Literal["after_host", "batch_end"] = "after_host"
    line_axis: Optional[LineAxisChoice] = None
    exposure_band_margin: float = Field(default=0.25, ge=0.0, le=1.0)
    role_overrides: dict[str, Literal["base", "upright", "deck", "inner", "panel", "door", "fastener"]] = Field(default_factory=dict)
    anchor_unit_id: Optional[str] = None
    anchor_instance_path: Optional[str] = None
    anchor_part_no: Optional[str] = None
    build_axis: Optional[list[float]] = None
    fit_tolerance_mm: float = Field(default=0.3, ge=0.01, le=5.0)
    reference_sequence: list[SequenceReferenceRow] = Field(default_factory=list)
    joints: list[JointSpec] = Field(default_factory=list)
    learned_rules: list[SequenceConstraint] = Field(default_factory=list)
    solver_rule_version: int = CURRENT_SOLVER_RULE_VERSION

    @field_validator("units", mode="before")
    @classmethod
    def _coerce_units(cls, v):
        return normalize_units(v)


class BuildVariant(BaseModel):
    variant_id: str
    name: str
    description: str = ""
    is_baseline: bool = False
    steps: list[AssemblyStep] = Field(default_factory=list)
    raw_steps: list[AssemblyStep] = Field(default_factory=list)
    provenance: Optional[SequenceProvenance] = None
    sequence_strategy: SequenceStrategyChoice = "auto"
    category_profile: Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"] = "generic"
    fastener_order: Literal["after_host", "batch_end"] = "after_host"
    line_axis: Optional[LineAxisChoice] = None
    exposure_band_margin: float = Field(default=0.25, ge=0.0, le=1.0)
    role_overrides: Optional[dict[str, Literal["base", "upright", "deck", "inner", "panel", "door", "fastener"]]] = None
    sequence_constraints: Optional[list[SequenceConstraint]] = None
    included_subassembly_ids: Optional[list[str]] = None
    include_subassemblies: bool = True
    strategy_alternatives: list[dict] = Field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""


class ProjectFile(BaseModel):
    schema_version: int = 1
    file_hash: str
    filename: str
    steps: list[AssemblyStep]
    recorded_sequence: Optional[RecordedSequence] = None
    build_variants: list[BuildVariant] = Field(default_factory=list)
    active_variant_id: Optional[str] = None
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    up_axis_at_save: Optional[UpAxisChoice] = None
    updated_at: Optional[str] = None


class ProjectDraft(BaseModel):
    draft_schema_version: int = 1
    file_hash: str
    saved_at: str
    base_project_updated_at: Optional[str] = None
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    steps: list[AssemblyStep] = Field(default_factory=list)
    recorded_steps: list[AssemblyStep] = Field(default_factory=list)
    build_variants: list[BuildVariant] = Field(default_factory=list)
    active_variant_id: Optional[str] = None
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    undo_stack: list[dict] = Field(default_factory=list)
    redo_stack: list[dict] = Field(default_factory=list)


class ProjectSummary(BaseModel):
    file_hash: str
    filename: str
    assembly_name: str
    total_instances: int
    unique_parts: int
    subassembly_count: int
    step_count: int
    recorded_step_count: int = 0
    has_saved_project: bool = False
    has_draft: bool = False
    updated_at: str
    thumb_url: Optional[str] = None


class ExportReadinessReport(BaseModel):
    sequence_source: Literal["automatic", "recorded"]
    active_leaf_count: int
    sequenced_leaf_count: int
    suppressed_leaf_count: int = 0
    unsequenced_leaf_ids: list[str] = Field(default_factory=list)
    unsequenced_part_nos: list[str] = Field(default_factory=list)
    collision_warning_steps: list[dict] = Field(default_factory=list)
    unchecked_steps: list[dict] = Field(default_factory=list)
    duplicate_leaf_ids: list[str] = Field(default_factory=list)
    unresolved_unit_ids: list[str] = Field(default_factory=list)
    blank_title_steps: list[dict] = Field(default_factory=list)
    unchecked_items: list[dict] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    can_export: bool = True
    ready: bool = True


class ImportResult(BaseModel):
    parser_version: int = 1
    file_hash: str
    filename: str
    assembly_name: str
    raw_assembly_name: Optional[str] = None
    units: UnitChoice = "mm"
    total_instances: int
    unique_parts: int
    subassembly_count: int
    tree: AssemblyNode
    top_level_bom: list[BomLine]
    flat_bom: list[BomLine]
    subassemblies: list[SubassemblySpec] = Field(default_factory=list)
    steps: list[AssemblyStep] = Field(default_factory=list)
    recorded_sequence: Optional[RecordedSequence] = None
    sequence_match_report: Optional[SequenceMatchReport] = None
    build_variants: list[BuildVariant] = Field(default_factory=list)
    active_variant_id: Optional[str] = None
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    project_file_path: Optional[str] = None
    checks: ModelChecks
    mounting_tree: Optional[MountingTree] = None
    glb_files: dict[str, str] = Field(default_factory=dict)  # mesh_id -> relative URL
    state_hash: str = ""


class JobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "parsing", "tessellating", "checking", "done", "error", "cancelled"]
    progress: float = 0.0  # 0..100
    stage: str = ""
    error: Optional[str] = None
    output_path: Optional[str] = None
    result: Optional[ImportResult] = None


class WorkerParseOutput(BaseModel):
    """Serializable JSON IPC contract produced by `app.parse_worker` inside an isolated staging directory."""

    file_hash: str
    filename: str
    assembly_name: str
    total_instances: int
    unique_parts: int
    tree: AssemblyNode
    top_level_bom: list[BomLine]
    flat_bom: list[BomLine]
    checks: ModelChecks
    glb_files: dict[str, str]
    single_part_subassemblies: list[str] = Field(default_factory=list)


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
    # Phase 3 static & process checks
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
    # Phase 3 static, process & prefix cache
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
    # Phase 3 completeness & process summary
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
