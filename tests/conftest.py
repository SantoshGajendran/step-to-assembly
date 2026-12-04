"""Session-wide test workspace isolation: never mutate live cache/, output/, or samples/*.project.json."""

from __future__ import annotations

import atexit
import os
from pathlib import Path
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
_TEST_WORKSPACE = Path(tempfile.mkdtemp(prefix="step_to_asm_pytest_"))
_TEST_CACHE = _TEST_WORKSPACE / "cache"
_TEST_OUTPUT = _TEST_WORKSPACE / "output"
_TEST_SAMPLES = _TEST_WORKSPACE / "samples"

_TEST_CACHE.mkdir(parents=True, exist_ok=True)
_TEST_OUTPUT.mkdir(parents=True, exist_ok=True)
_TEST_SAMPLES.mkdir(parents=True, exist_ok=True)

# Copy only source STEP/STP CAD models from samples/ (never sidecar .project.json files).
src_samples = ROOT / "samples"
if src_samples.exists():
    for item in src_samples.iterdir():
        if item.is_file() and item.suffix.lower() in {".step", ".stp"}:
            shutil.copy2(item, _TEST_SAMPLES / item.name)

# Copy raw uploaded test STEP models needed by Stage 0 acceptance tests (read-only input).
md3409_src = ROOT / "cache" / "uploads" / "3156fb6246966d01" / "MD3409-1-V2.STEP"
if md3409_src.exists():
    md3409_dst = _TEST_CACHE / "uploads" / "3156fb6246966d01"
    md3409_dst.mkdir(parents=True, exist_ok=True)
    shutil.copy2(md3409_src, md3409_dst / md3409_src.name)

os.environ["STEP_CACHE_DIR"] = str(_TEST_CACHE)
os.environ["STEP_OUTPUT_DIR"] = str(_TEST_OUTPUT)
os.environ["STEP_SAMPLES_DIR"] = str(_TEST_SAMPLES)
os.environ["STEP_ISOLATE_PROJECTS"] = "1"


def _cleanup_test_workspace() -> None:
    shutil.rmtree(_TEST_WORKSPACE, ignore_errors=True)


atexit.register(_cleanup_test_workspace)
