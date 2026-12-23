"""Project persistence, settings, variants, draft, and import result schemas."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator

from .cad import AssemblyNode, BomLine, ModelChecks, SubassemblySpec
from .common import LEGACY_SOLVER_RULE_VERSION, LineAxisChoice, UnitChoice, UpAxisChoice, normalize_units
from .sequencing import (
    AssemblyStep,
    JointSpec,
    MountingTree,
    RecordedSequence,
    SequenceConstraint,
    SequenceMatchReport,
    SequenceProvenance,
    SequenceReferenceRow,
    SequenceStrategyChoice,
    StepCamera,
)


class PartMeta(BaseModel):
    material: Optional[str] = None
    finish: Optional[str] = None
    vendor: Optional[str] = None
    make_or_buy: Literal["", "make", "buy"] = ""


class CustomSubassemblyGroup(BaseModel):
    group_id: str
    title: str
    leaf_ids: list[str] = Field(default_factory=list)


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
    part_type_overrides: dict[str, str] = Field(default_factory=dict)
    anchor_unit_id: Optional[str] = None
    anchor_instance_path: Optional[str] = None
    anchor_part_no: Optional[str] = None
    build_axis: Optional[list[float]] = None
    fit_tolerance_mm: float = Field(default=0.3, ge=0.01, le=5.0)
    reference_sequence: list[SequenceReferenceRow] = Field(default_factory=list)
    joints: list[JointSpec] = Field(default_factory=list)
    learned_rules: list[SequenceConstraint] = Field(default_factory=list)
    # Opt-in B-Rep mate-axis seeding for direction search (gated until judged against marked baselines).
    use_mate_axes: bool = False
    # When True, auto mode waits for all candidate strategies to finish (under a safety cap)
    # instead of truncating at 18s, ensuring machine-load-independent deterministic winners.
    deterministic_auto_race: bool = True
    # Default to 2 so legacy project.json files without this field preserve v2 validation semantics;
    # new STEP imports and resets explicitly set CURRENT_SOLVER_RULE_VERSION (3).
    solver_rule_version: int = LEGACY_SOLVER_RULE_VERSION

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
