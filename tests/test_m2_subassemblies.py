"""Milestone M2 tests: sub-assembly detection, quantities, and largest-volume base parts."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import process_step_sync  # noqa: E402


def test_md3400_subassemblies_and_base_parts():
    step_path = ROOT / "samples" / "MD3400-1-V2.STEP"
    result = process_step_sync(step_path)

    assert result.subassembly_count == 5
    assert len(result.subassemblies) == 5

    by_pn = {s.part_no: s for s in result.subassemblies}
    assert set(by_pn.keys()) == {"APL1276-1", "ARL1761", "APL1278-1", "APL1279-5", "V02-0008"}

    # Quantities per top-level
    assert by_pn["APL1278-1"].qty_per_top_level == 1
    assert by_pn["APL1279-5"].qty_per_top_level == 1
    assert by_pn["APL1276-1"].qty_per_top_level == 1
    assert by_pn["ARL1761"].qty_per_top_level == 1
    assert by_pn["V02-0008"].qty_per_top_level == 6

    # Base part = largest-volume part in each sub-assembly
    for sub in result.subassemblies:
        max_vol = max(p.volume_mm3 for p in sub.parts)
        base_parts = [p for p in sub.parts if p.is_base]
        assert len(base_parts) == 1
        assert base_parts[0].part_no == sub.base_part_no
        assert base_parts[0].volume_mm3 == max_vol

    assert by_pn["APL1278-1"].base_part_no == "PL3753-1"
    assert by_pn["APL1279-5"].base_part_no == "PL3755-5"
    assert by_pn["V02-0008"].base_part_no == "f6_leaf_door_clf"
