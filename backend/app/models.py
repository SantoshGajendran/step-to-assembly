"""Pydantic schemas for STEP assembly import, BOM, and model checks."""

from __future__ import annotations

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


class AssemblyStep(BaseModel):
    step_number: int
    title: str
    notes: str
    bom: list[BomLine]
    parts: list[StepPart]


class RecordedSequence(BaseModel):
    steps: list[AssemblyStep] = Field(default_factory=list)
    base_unit_id: Optional[str] = None
    base_instance_path: Optional[str] = None
    updated_at: Optional[str] = None


class SequenceMatchReport(BaseModel):
    matched_count: int = 0
    missing_parts: list[str] = Field(default_factory=list)
    new_parts: list[str] = Field(default_factory=list)


class ProjectSettings(BaseModel):
    tolerance_mm: float = 2.0
    max_parts_per_step: int = 8
    units: str = "mm"
    page_size: Literal["A3", "A4"] = "A3"
    lock_camera: bool = False
    assembly_name_override: Optional[str] = None
    company_name: Optional[str] = None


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
    status: Literal["queued", "parsing", "tessellating", "checking", "done", "error"]
    progress: float = 0.0  # 0..100
    stage: str = ""
    error: Optional[str] = None
    result: Optional[ImportResult] = None
