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
    part_no: str
    host_unit_id: str
    host_part_no: str = ""
    mate_unit_ids: list[str] = Field(default_factory=list)
    count: int = 1
    tool_access_dir: Optional[list[float]] = None
    confirmed: bool = False
    group_key: str = ""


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


class SequenceMatchReport(BaseModel):
    matched_count: int = 0
    missing_parts: list[str] = Field(default_factory=list)
    new_parts: list[str] = Field(default_factory=list)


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
    ignored_qa_keys: list[str] = Field(default_factory=list)
    part_metadata: dict[str, PartMeta] = Field(default_factory=dict)
    subassembly_cameras: dict[str, StepCamera] = Field(default_factory=dict)
    custom_subassembly_groups: list[CustomSubassemblyGroup] = Field(default_factory=list)
    flattened_subassembly_ids: list[str] = Field(default_factory=list)
    group_identical_fasteners: bool = False
    sequence_constraints: list[SequenceConstraint] = Field(default_factory=list)
    item_numbers: dict[str, int] = Field(default_factory=dict)
    part_no_overrides: dict[str, str] = Field(default_factory=dict)
    sequence_strategy: Literal["auto", "outside_in", "bottom_up", "inside_out", "subassembly_first", "axial_stack", "exposure_peel", "line_sweep"] = "auto"
    category_profile: Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"] = "generic"
    fastener_order: Literal["after_host", "batch_end"] = "after_host"
    line_axis: Optional[LineAxisChoice] = None
    exposure_band_margin: float = Field(default=0.25, ge=0.0, le=1.0)
    role_overrides: dict[str, Literal["base", "upright", "deck", "inner", "panel", "door"]] = Field(default_factory=dict)
    reference_sequence: list[SequenceReferenceRow] = Field(default_factory=list)
    joints: list[JointSpec] = Field(default_factory=list)
    learned_rules: list[SequenceConstraint] = Field(default_factory=list)
    solver_rule_version: int = 2

    @field_validator("units", mode="before")
    @classmethod
    def _coerce_units(cls, v):
        return normalize_units(v)


class ProjectFile(BaseModel):
    schema_version: int = 1
    file_hash: str
    filename: str
    steps: list[AssemblyStep]
    recorded_sequence: Optional[RecordedSequence] = None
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
    blank_title_steps: list[dict] = Field(default_factory=list)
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
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    project_file_path: Optional[str] = None
    checks: ModelChecks
    glb_files: dict[str, str] = Field(default_factory=dict)  # mesh_id -> relative URL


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
