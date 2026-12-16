"""Shared scalar types, unit normalization, bounding boxes, and version constants."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field

from ..core.config import CURRENT_SOLVER_RULE_VERSION, SIMULATOR_VERSION

LEGACY_SOLVER_RULE_VERSION: int = 2

UnitChoice = Literal["mm", "inch", "m"]
UpAxisChoice = Literal["+Y", "+Z", "-Y", "-Z"]
LineAxisChoice = Literal["+X", "-X", "+Y", "-Y", "+Z", "-Z"]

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
