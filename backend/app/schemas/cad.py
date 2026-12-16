"""CAD tree, BOM, model QA check, subassembly, and parse-worker IPC schemas."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field

from .common import BoundingBox


class ExtractedMetadata(BaseModel):
    product_name: Optional[str] = None
    description: Optional[str] = None
    revision: Optional[str] = None
    material: Optional[str] = None
    density: Optional[float] = None
    source: str = "step_xcaf"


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
    extracted_metadata: Optional[ExtractedMetadata] = None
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


class GeometryWarning(BaseModel):
    part_no: str
    node_id: str = ""
    mesh_id: Optional[str] = None
    check_type: Literal["brep_validity", "solid_validity", "shell_closure", "edge_validity"]
    severity: Literal["warning", "error"] = "warning"
    message: str


class ModelChecks(BaseModel):
    duplicates: list[DuplicateWarning] = Field(default_factory=list)
    unnamed_parts: list[str] = Field(default_factory=list)
    zero_volume_parts: list[str] = Field(default_factory=list)
    no_contact_parts: list[str] = Field(default_factory=list)
    single_part_subassemblies: list[str] = Field(default_factory=list)
    geometry_warnings: list[GeometryWarning] = Field(default_factory=list)
    transform_warnings: list[str] = Field(default_factory=list)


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
