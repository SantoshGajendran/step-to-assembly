"""Milestone M3 tests: contact graph, 12-dir collision-checked disassembly, step grouping & determinism."""

from pathlib import Path
import sys
import math

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import process_step_sync  # noqa: E402


def test_md3400_sequence_and_collision_checks():
    step_path = ROOT / "samples" / "MD3400-1-V2.STEP"
    result = process_step_sync(step_path)

    assert len(result.steps) >= 8
    total_units = sum(len(s.parts) for s in result.steps)
    assert total_units == 94

    # Every part arrow is collision-checked and has a unit-length removal vector
    for s in result.steps:
        assert s.title.startswith(f"Step {s.step_number} - ")
        assert "PRELIMINARY" in s.notes
        for p in s.parts:
            assert p.collision_checked is True
            norm = math.sqrt(sum(v * v for v in p.remove_dir))
            assert abs(norm - 1.0) < 1e-2
            assert p.explode_dist > 0

    # Base frame FR1359 is in Step 1; doors APL1278-1 / APL1279-5 are in the final step(s)
    step1_pns = {p.part_no for p in result.steps[0].parts}
    assert "FR1359" in step1_pns

    last_two_pns = {p.part_no for s in result.steps[-2:] for p in s.parts}
    assert "APL1278-1" in last_two_pns
    assert "APL1279-5" in last_two_pns

    # Determinism check
    result2 = process_step_sync(step_path)
    assert [(s.title, [p.part_no for p in s.parts]) for s in result.steps] == [
        (s.title, [p.part_no for p in s.parts]) for s in result2.steps
    ]
