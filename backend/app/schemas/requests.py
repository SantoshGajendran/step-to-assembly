"""FastAPI request and payload Pydantic schemas centralized from main.py."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel

from ..u3d_writer import QualityTier
from .common import LineAxisChoice, UpAxisChoice
from .project import CustomSubassemblyGroup, ProjectSettings
from .sequencing import (
    AssemblyStep,
    RecordedSequence,
    RunSpec,
    SequenceConstraint,
    SequenceProvenance,
    SequenceStrategyChoice,
)


class ThumbPayload(BaseModel):
    data_url: str


class LogoPayload(BaseModel):
    data_url: str


class OrientRequest(BaseModel):
    prev_up_axis: UpAxisChoice = "+Y"
    next_up_axis: UpAxisChoice = "+Y"
    steps: list[AssemblyStep] = []
    recorded_sequence: Optional[RecordedSequence] = None
    settings: Optional[ProjectSettings] = None


class ReadinessRequest(BaseModel):
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None
    steps: Optional[list[AssemblyStep]] = None


class BuildVariantCreateRequest(BaseModel):
    name: str
    description: str = ""
    source_mode: Literal["empty", "baseline", "duplicate"] = "duplicate"
    source_variant_id: Optional[str] = None
    set_active: bool = True


class BuildVariantUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    steps: Optional[list[AssemblyStep]] = None
    raw_steps: Optional[list[AssemblyStep]] = None
    provenance: Optional[SequenceProvenance] = None
    sequence_strategy: Optional[SequenceStrategyChoice] = None
    category_profile: Optional[Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"]] = None
    fastener_order: Optional[Literal["after_host", "batch_end"]] = None
    line_axis: Optional[LineAxisChoice] = None
    exposure_band_margin: Optional[float] = None
    role_overrides: Optional[dict[str, Literal["base", "upright", "deck", "inner", "panel", "door", "fastener"]]] = None
    sequence_constraints: Optional[list[SequenceConstraint]] = None
    included_subassembly_ids: Optional[list[str]] = None
    include_subassemblies: Optional[bool] = None
    set_active: Optional[bool] = None


class ValidateSequenceRequest(BaseModel):
    steps: list[AssemblyStep]
    settings: Optional[ProjectSettings] = None
    run_spec: Optional[RunSpec] = None
    is_manual_edit: bool = False
    variant_id: Optional[str] = None
    sequence_source: Optional[str] = None
    simulation_job_id: Optional[str] = None


class CheckPathRequest(BaseModel):
    unit_id: str
    remove_dir: list[float]
    obstacle_unit_ids: list[str] = []
    allow_empty_obstacles: bool = False
    settings: Optional[ProjectSettings] = None


class RevisionCarryoverRequest(BaseModel):
    source_hash: str
    create_variant: bool = True
    variant_name: Optional[str] = None


class SubassemblyStructureRequest(BaseModel):
    custom_groups: list[CustomSubassemblyGroup] = []
    flattened_subassembly_ids: list[str] = []


class SimulateJobRequest(BaseModel):
    steps: list[AssemblyStep] = []
    settings: Optional[ProjectSettings] = None
    use_saved: bool = False
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None


class AutoRecordRequest(BaseModel):
    mode: Literal["full", "remaining", "selection"] = "remaining"
    granularity: Literal["units", "leaves"] = "units"
    existing_steps: list[AssemblyStep] = []
    selected_step_numbers: list[int] = []
    strategy: Optional[SequenceStrategyChoice] = None
    category_profile: Optional[Literal["generic", "enclosure", "mechanical_frame", "electrical_panel"]] = None
    fastener_order: Optional[Literal["after_host", "batch_end"]] = None
    settings: Optional[ProjectSettings] = None
    target_mode: Literal["new_variant", "replace_variant"] = "replace_variant"
    variant_name: Optional[str] = None
    variant_id: Optional[str] = None


class AutofillRequest(BaseModel):
    sequenced_unit_ids: list[str] = []


class PdfExportRequest(BaseModel):
    output_dir: Optional[str] = None
    filename: Optional[str] = None
    page_range: Optional[str] = None
    step_number: Optional[int] = None
    lock_camera: Optional[bool] = None
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None
    include_subassemblies: Optional[bool] = None
    included_subassembly_ids: Optional[list[str]] = None
    warnings_acknowledged: bool = False
    state_hash: Optional[str] = None


class LiveExportStateRequest(BaseModel):
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None
    step_number: Optional[int] = None
    subassembly_id: Optional[str] = None
    include_subassemblies: Optional[bool] = None
    included_subassembly_ids: Optional[list[str]] = None
    steps: Optional[list[AssemblyStep]] = None
    recorded_sequence: Optional[RecordedSequence] = None
    clear_recorded_sequence: bool = False
    settings: Optional[ProjectSettings] = None


class Pdf3dExportRequest(BaseModel):
    output_dir: Optional[str] = None
    filename: Optional[str] = None
    quality: QualityTier = "medium"
    scope: str = "all_steps"
    selected_step_number: Optional[int] = None
    include_instruction_pages: bool = False
    include_exploded_views: bool = True
    sequence_source: Literal["automatic", "recorded"] = "automatic"
    variant_id: Optional[str] = None
    include_subassemblies: Optional[bool] = None
    included_subassembly_ids: Optional[list[str]] = None
    warnings_acknowledged: bool = False
    state_hash: Optional[str] = None


class OpenPathRequest(BaseModel):
    path: str
    reveal_folder: bool = True


class BomImportPreviewRequest(BaseModel):
    csv_text: str = ""


class DecisionOptInRequest(BaseModel):
    enabled: bool


class LogDecisionRequest(BaseModel):
    product_family: str = "generic"
