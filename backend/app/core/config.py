"""Centralized path configuration and version constants for STEP-to-Assembly."""

from __future__ import annotations

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[3]
CACHE_DIR = Path(os.environ.get("STEP_CACHE_DIR", str(ROOT_DIR / "cache")))
SAMPLES_DIR = Path(os.environ.get("STEP_SAMPLES_DIR", str(ROOT_DIR / "samples")))
DEFAULT_SAMPLES_DIR = (ROOT_DIR / "samples").resolve()
ISOLATE_PROJECTS = os.environ.get("STEP_ISOLATE_PROJECTS") == "1"
OUTPUT_DIR = Path(os.environ.get("STEP_OUTPUT_DIR", str(ROOT_DIR / "output")))
STATIC_DIR = Path(__file__).resolve().parents[1] / "static"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
SHEET_RENDERER_DIR = ROOT_DIR / "sheet-renderer"
THREE_DIR = (
    (ROOT_DIR / "three")
    if (ROOT_DIR / "three").exists()
    else (ROOT_DIR / "frontend" / "node_modules" / "three")
)

CURRENT_SOLVER_RULE_VERSION: int = 3
SIMULATOR_VERSION: str = "1.1.0"
MAX_UPLOAD_BYTES: int = 350 * 1024 * 1024
