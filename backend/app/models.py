"""Pydantic schemas for STEP assembly import, BOM, and model checks."""

from __future__ import annotations

import uuid
from typing import Literal, Optional
from pydantic import BaseModel, Field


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
    role: Optional[str] = None
    children: list[AssemblyNode] = Field(default_factory=list)


class BomLine(BaseModel):
    part_no: str
    qty: int
    step_name: str
    node_type: Literal["subassembly", "part"]
    volume_mm3: float = 0.0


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
    custom_dir: Optional[list[float]] = None
    explode_dist_ratio: Optional[float] = None
    move_with_parent_id: Optional[str] = None
    auto_remove_dir: Optional[list[float]] = None
    auto_explode_dist: Optional[float] = None


class CameraState(BaseModel):
    position: list[float]
    target: list[float]
    up: list[float] = Field(default_factory=lambda: [0.0, 1.0, 0.0])
    zoom: float = 1.0


class StepConfig(BaseModel):
    custom_notes: bool = False
    auto_title: Optional[str] = None
    auto_notes: Optional[str] = None
    explode_factor: float = 1.0
    auto_spacing: bool = True
    previous_parts_mode: Literal["grey", "transparent", "hidden"] = "grey"
    base_part_always_visible: bool = True
    new_parts_color: str = "#1657B4"
    show_arrows: bool = True
    show_labels: bool = True
    label_style: Literal["pill", "callout", "minimal"] = "pill"
    show_edges: bool = True
    quadrant: Literal["iso_ne", "iso_nw", "iso_se", "iso_sw", "custom"] = "iso_ne"
    camera_state: Optional[CameraState] = None
    lock_camera: bool = False
    auto_fit_bounds: bool = True
    show_parts_table: bool = True
    show_notes: bool = True
    show_legend: bool = True
    show_title_block: bool = True
    stamp: Literal["none", "DRAFT", "PRELIMINARY"] = "PRELIMINARY"
    table_columns: list[str] = Field(default_factory=lambda: ["part_no", "qty", "step_name"])
    paper_size: Literal["A3", "A4"] = "A3"
    orientation: Literal["landscape", "portrait"] = "landscape"
    view_zoom: float = 1.0
    sheet_numbering: Literal["sequence", "standalone"] = "sequence"


class AssemblyStep(BaseModel):
    step_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    step_number: int
    title: str
    notes: str
    bom: list[BomLine]
    parts: list[StepPart]
    locked: bool = False
    custom_title: bool = False
    config: StepConfig = Field(default_factory=StepConfig)


class RecordedSequence(BaseModel):
    steps: list[AssemblyStep] = Field(default_factory=list)
    base_unit_id: Optional[str] = None
    base_instance_path: Optional[str] = None
    updated_at: Optional[str] = None


class SequenceMatchReport(BaseModel):
    matched_count: int = 0
    missing_parts: list[str] = Field(default_factory=list)
    new_parts: list[str] = Field(default_factory=list)


class SequencerSettings(BaseModel):
    min_holders: int = 1
    overlap_tolerance_mm: float = 1.5
    contact_tolerance_mm: float = 2.0
    base_band_ratio: float = 0.08
    side_overlap_ratio: float = 0.25
    thin_aspect_ratio: float = 0.08
    elongated_aspect_ratio: float = 1.6
    hardware_vol_ratio: float = 0.05
    perimeter_margin_ratio: float = 0.12
    min_steps: int = 8
    max_steps: int = 15
    candidate_directions: int = 14


class ProjectSettings(BaseModel):
    tolerance_mm: float = 2.0
    max_parts_per_step: int = 8
    units: str = "mm"
    page_size: Literal["A3", "A4"] = "A3"
    lock_camera: bool = False
    assembly_name_override: Optional[str] = None
    company_name: Optional[str] = None
    up_axis: Literal["auto", "+Y", "+Z", "-Y", "-Z"] = "auto"
    language: str = "en"
    autosave_interval_sec: int = 30
    trash_retention_days: int = 30
    embed_step_default: bool = True
    export_options: dict = Field(default_factory=dict)
    sequencer: SequencerSettings = Field(default_factory=SequencerSettings)


class ProjectFile(BaseModel):
    file_hash: str
    filename: str
    steps: list[AssemblyStep]
    recorded_sequence: Optional[RecordedSequence] = None
    settings: ProjectSettings = Field(default_factory=ProjectSettings)


class ImportResult(BaseModel):
    file_hash: str
    filename: str
    assembly_name: str
    units: str = "mm"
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
    result: Optional[ImportResult] = None
    export_info: Optional[dict] = None
