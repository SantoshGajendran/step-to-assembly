"""Assembly step, joint, precedence DAG, mounting tree, and sequence constraint schemas."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, model_validator

from .cad import BomLine
from .common import LineAxisChoice

JointStateChoice = Literal["placed", "loose", "snug", "final"]
StepOperationChoice = Literal["place", "fit_loose", "close", "fasten", "torque", "route", "inspect"]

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
    confidence: float = 0.0
    evidence: list[str] = Field(default_factory=list)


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
    raw_steps_ref: Optional[str] = None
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


class SequenceReferenceRow(BaseModel):
    """A hand-made or marked ground-truth row. Instance paths take precedence."""

    instance_path: Optional[str] = None
    part_no: Optional[str] = None
    step_number: int = Field(..., ge=1)
