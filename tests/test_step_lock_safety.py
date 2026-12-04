from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.models import AssemblyNode, AssemblyStep  # noqa: E402
from app.sequence_engine import generate_auto_recorded_sequence  # noqa: E402


def test_legacy_step_defaults_to_unlocked():
    step = AssemblyStep(step_number=1, title="Step 1", notes="", bom=[], parts=[])

    assert step.locked is False


def test_full_auto_record_refuses_to_replace_locked_step():
    root = AssemblyNode(
        id="root",
        instance_name="root",
        step_name="root",
        part_no="root",
        node_type="assembly",
        transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        children=[],
    )
    locked_step = AssemblyStep(
        step_number=1,
        title="Locked step",
        notes="",
        bom=[],
        parts=[],
        locked=True,
    )

    with pytest.raises(ValueError, match="would overwrite locked steps"):
        generate_auto_recorded_sequence(
            root,
            Path("."),
            "test",
            {},
            [locked_step],
            mode="full",
        )
