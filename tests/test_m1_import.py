"""Milestone M1 tests: STEP XCAF parsing, Part No. normalization, BOM, duplicate check, GLB export."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import CACHE_DIR, process_step_sync  # noqa: E402
from app.step_parser import normalize_part_no  # noqa: E402


def test_normalize_part_no():
    assert normalize_part_no("FR1359") == "FR1359"
    assert normalize_part_no("RL4469_default") == "RL4469"
    assert normalize_part_no("PL3599_PL3599-1") == "PL3599-1"
    assert normalize_part_no("APL1278_APL1278-1 w-latches") == "APL1278-1"
    assert normalize_part_no("V01-1063_Short connections") == "V01-1063"
    assert normalize_part_no("f6_leaf_door_clf") == "f6_leaf_door_clf"
    assert normalize_part_no("NONE") == ""


def test_md3400_import_bom_and_duplicates():
    step_path = ROOT / "samples" / "MD3400-1-V2.STEP"
    assert step_path.exists()

    result = process_step_sync(step_path)

    assert result.assembly_name == "MD3400-1-V2"
    assert result.units == "mm"
    assert result.subassembly_count == 5
    assert len(result.tree.children) == 94

    # Single-part sub-assemblies
    for pn in ["APN1225", "ACP1249-1", "ACP1250-1", "ACP1251-1", "ARL1772-1"]:
        assert pn in result.checks.single_part_subassemblies

    # Top-level BOM quantities
    bom_by_pn = {line.part_no: line for line in result.top_level_bom}
    assert sum(line.qty for line in result.top_level_bom) == 94
    assert bom_by_pn["FR1359"].qty == 1
    assert bom_by_pn["RL4469"].qty == 3
    assert bom_by_pn["PL3599-1"].qty == 3
    assert bom_by_pn["V02-0008"].qty == 6
    assert bom_by_pn["V02-0008"].node_type == "subassembly"
    assert bom_by_pn["APL1278-1"].qty == 1
    assert bom_by_pn["APL1278-1"].step_name == "APL1278_APL1278-1 w-latches"

    # Duplicate-instance check catches PL3599-1
    dup_pns = {d.part_no: d for d in result.checks.duplicates}
    assert "PL3599-1" in dup_pns
    assert dup_pns["PL3599-1"].total_instances == 3
    assert len(dup_pns["PL3599-1"].duplicate_pairs) >= 1
    assert "identical position" in dup_pns["PL3599-1"].message

    # GLB files exported
    assert len(result.glb_files) == result.unique_parts
    for mesh_id in result.glb_files:
        glb_path = CACHE_DIR / result.file_hash / "meshes" / f"{mesh_id}.glb"
        assert glb_path.exists() and glb_path.stat().st_size > 0
