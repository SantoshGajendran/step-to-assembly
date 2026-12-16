"""Export readiness and async background job status schemas."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field

from .project import ImportResult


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


class JobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "parsing", "tessellating", "checking", "done", "error", "cancelled"]
    progress: float = 0.0  # 0..100
    stage: str = ""
    error: Optional[str] = None
    output_path: Optional[str] = None
    result: Optional[ImportResult] = None
