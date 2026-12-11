from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient
import trimesh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import main as app_main  # noqa: E402
from app.models import (  # noqa: E402
    AssemblyNode,
    AssemblyStep,
    BomLine,
    BoundingBox,
    ModelChecks,
    ProjectSettings,
    RecordedSequence,
    StepPart,
)
from app.project_migration import classify_revision_carryover, match_recorded_sequence  # noqa: E402
from app.sequence_engine import generate_auto_recorded_sequence  # noqa: E402


_ID4 = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _part(uid: str, part_no: str, path: str, bmin: list[float], bmax: list[float], vol: float | None = None) -> AssemblyNode:
    v = float(vol if vol is not None else max(1.0, (bmax[0] - bmin[0]) * (bmax[1] - bmin[1]) * (bmax[2] - bmin[2])))
    return AssemblyNode(
        id=uid,
        instance_name=part_no,
        step_name=part_no,
        part_no=part_no,
        instance_path=path,
        node_type="part",
        transform=list(_ID4),
        bbox=BoundingBox(min=bmin, max=bmax),
        volume_mm3=v,
        children=[],
    )


def _write_box(cache_dir: Path, fhash: str, uid: str, bmin: list[float], bmax: list[float]) -> None:
    mdir = cache_dir / fhash / "meshes"
    mdir.mkdir(parents=True, exist_ok=True)
    m = trimesh.creation.box(extents=[max(0.5, bmax[i] - bmin[i]) for i in range(3)])
    m.apply_translation([0.5 * (bmin[i] + bmax[i]) for i in range(3)])
    m.export(str(mdir / f"{uid}.glb"))


def test_revb_split_unit_renamed_path_and_carryover_tiers():
    # Rev A had a subassembly SubA(p1, p2) + explicit step for p1, and a part RenamedPart in OldFolder
    p1_b = _part("b_p1", "BRK-100", "Root/SubA/BRK-100", [0, 10, 0], [20, 30, 20], vol=8000.0)
    p2_b = _part("b_p2", "BRK-200", "Root/SubA/BRK-200", [25, 10, 0], [45, 30, 20], vol=8000.0)
    ren_ok = _part("b_ren_ok", "PN-300_RevB", "Root/OldFolder/PN-300_RevB", [50, 10, 0], [70, 30, 20], vol=8000.0)
    ren_moved = _part("b_ren_mv", "PN-350_RevB", "Root/NewFolder/PN-350_RevB", [55, 10, 0], [75, 30, 20], vol=8000.0)
    ren_chg = _part("b_ren_chg", "PN-400_RevB", "Root/OldFolder/PN-400_RevB", [80, 10, 0], [100, 50, 20], vol=16000.0)

    rev_b_tree = AssemblyNode(
        id="root",
        instance_name="Root",
        step_name="Root",
        part_no="Root",
        instance_path="Root",
        node_type="subassembly",
        transform=list(_ID4),
        children=[
            AssemblyNode(
                id="sub_a",
                instance_name="SubA",
                step_name="SubA",
                part_no="SubA",
                instance_path="Root/SubA",
                node_type="subassembly",
                transform=list(_ID4),
                children=[p1_b, p2_b],
            ),
            ren_ok,
            ren_moved,
            ren_chg,
        ],
    )

    sp_sub = StepPart(
        unit_id="old_sub_a",
        leaf_ids=["old_p1", "old_p2"],
        part_no="SubA",
        step_name="SubA",
        instance_path="Root/SubA",
        node_type="subassembly",
        center=[22.5, 20.0, 10.0],
        remove_dir=[0, 1, 0],
        explode_dist=50.0,
    )
    sp_p1_split = StepPart(
        unit_id="old_p1",
        leaf_ids=["old_p1"],
        part_no="BRK-100",
        step_name="BRK-100",
        instance_path="Root/SubA/BRK-100",
        node_type="part",
        center=[10.0, 20.0, 10.0],
        remove_dir=[0, 1, 0],
        explode_dist=50.0,
    )
    sp_ren_ok = StepPart(
        unit_id="old_ren_ok",
        leaf_ids=["old_ren_ok"],
        part_no="PN-300_RevA",
        step_name="PN-300_RevA",
        instance_path="Root/OldFolder/PN-300_RevA",
        node_type="part",
        center=[60.0, 20.0, 10.0],
        volume_mm3=8000.0,
        remove_dir=[0, 1, 0],
        explode_dist=50.0,
    )
    sp_ren_moved = StepPart(
        unit_id="old_ren_mv",
        leaf_ids=["old_ren_mv"],
        part_no="PN-350_RevA",
        step_name="PN-350_RevA",
        instance_path="Root/OldFolder/PN-350_RevA",
        node_type="part",
        center=[65.0, 20.0, 10.0],
        volume_mm3=8000.0,
        remove_dir=[0, 1, 0],
        explode_dist=50.0,
    )
    sp_ren_chg = StepPart(
        unit_id="old_ren_chg",
        leaf_ids=["old_ren_chg"],
        part_no="PN-400_RevA",
        step_name="PN-400_RevA",
        instance_path="Root/OldFolder/PN-400_RevA",
        node_type="part",
        center=[90.0, 20.0, 10.0],
        volume_mm3=8000.0,
        remove_dir=[0, 1, 0],
        explode_dist=50.0,
    )

    rec = RecordedSequence(
        steps=[
            AssemblyStep(step_number=1, title="SubA rest", notes="", bom=[], parts=[sp_sub]),
            AssemblyStep(step_number=2, title="Early p1", notes="", bom=[], parts=[sp_p1_split]),
            AssemblyStep(step_number=3, title="Renamed matches", notes="", bom=[], parts=[sp_ren_ok, sp_ren_moved, sp_ren_chg]),
        ]
    )

    assert classify_revision_carryover(sp_ren_ok, ren_ok) == "auto_apply"
    assert classify_revision_carryover(sp_ren_moved, ren_moved) == "review_queue"
    assert classify_revision_carryover(sp_ren_chg, ren_chg) == "review_queue"

    matched_rec, report = match_recorded_sequence(rev_b_tree, rec)
    all_matched_leaves = [lid for st in matched_rec.steps for sp in st.parts for lid in sp.leaf_ids]
    # Strict 1:1 leaf conservation — partial SubA must split to b_p2 without duplicating b_p1!
    assert len(all_matched_leaves) == len(set(all_matched_leaves)) == 5
    assert "b_ren_ok" in report.auto_applied_ids
    assert "b_ren_mv" in report.review_queue_ids
    assert "b_ren_chg" in report.review_queue_ids


def test_bom_import_preview_matches_normalized_parts_without_mutating(tmp_path: Path):
    p1 = _part("u1", "P100_RevA", "Root/P100", [0, 0, 0], [100, 10, 100])
    p2 = _part("u2", "COV-200", "Root/COV-200", [0, 10, 0], [50, 20, 50])
    tree = AssemblyNode(id="root", instance_name="Root", step_name="Root", part_no="Root", instance_path="Root", node_type="subassembly", transform=list(_ID4), children=[p1, p2])
    fhash = "1234567890abcdef"
    cdir = app_main.CACHE_DIR / fhash
    cdir.mkdir(parents=True, exist_ok=True)
    res = app_main.ImportResult(
        file_hash=fhash,
        filename="bom.step",
        assembly_name="BomTest",
        total_instances=2,
        unique_parts=2,
        subassembly_count=0,
        tree=tree,
        top_level_bom=[
            BomLine(part_no="P100_RevA", qty=1, step_name="P100_RevA", node_type="part", volume_mm3=100000.0),
            BomLine(part_no="COV-200", qty=1, step_name="COV-200", node_type="part", volume_mm3=25000.0),
        ],
        flat_bom=[],
        subassemblies=[],
        steps=[],
        settings=ProjectSettings(),
        checks=ModelChecks(),
        glb_files={},
    )
    (cdir / "import_result.json").write_text(res.model_dump_json(), encoding="utf-8")

    client = TestClient(app_main.app)
    resp = client.post(
        f"/api/project/{fhash}/bom-import-preview",
        json={
            "csv_text": (
                "part_no,role,material,finish,vendor,source\n"
                "P100_RevB,base,304 SS,Brushed,ShopA,make\n"
                "COV-200,cover,Aluminum,Anodized,ShopB,buy\n"
                "UNKNOWN-999,fastener,Steel,,,buy\n"
            )
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["matched"]) == 2
    assert len(data["unmatched"]) == 1
    assert data["proposed_role_overrides"]["P100_RevA"] == "base"
    assert data["proposed_role_overrides"]["COV-200"] == "panel"
    assert data["proposed_part_metadata"]["P100_RevA"]["material"] == "304 SS"

    # Must NOT mutate cached settings on preview alone
    reloaded = app_main._load_cached_result(fhash)
    assert reloaded.settings.role_overrides == {}


def test_confirmed_anchor_and_role_override_control_sequence_order(tmp_path: Path):
    fhash = "p3_anch_00000002"
    # Even if 'c_plate' is larger/lower in geometry heuristic, confirming anchor_unit_id='a_base' + role_overrides={'COV':'cover'} must win
    b_node = _part("a_base", "BASE_X", "Root/BASE_X", [-40, 10, -40], [40, 20, 40])
    cov_node = _part("c_plate", "COV_PANEL", "Root/COV_PANEL", [-80, 0, -80], [80, 10, 80])
    mid_node = _part("m_core", "CORE_MOD", "Root/CORE_MOD", [-20, 20, -20], [20, 45, 20])
    nodes = [b_node, cov_node, mid_node]
    glbs = {nd.id: f"{nd.id}.glb" for nd in nodes}
    for nd in nodes:
        _write_box(tmp_path, fhash, nd.id, nd.bbox.min, nd.bbox.max)

    tree = AssemblyNode(id="root", instance_name="Root", step_name="Root", part_no="Root", instance_path="Root", node_type="subassembly", transform=list(_ID4), children=nodes)
    settings = ProjectSettings(
        sequence_strategy="bottom_up",
        anchor_unit_id="a_base",
        role_overrides={"COV_PANEL": "panel"},
    )
    out = generate_auto_recorded_sequence(
        tree, tmp_path, fhash, glbs, existing_steps=[], mode="full", granularity="units", settings=settings, strategy="bottom_up"
    )
    order = [sp["unit_id"] for st in out["steps"] for sp in st["parts"]]
    assert order[0] == "a_base"
    assert order[-1] == "c_plate"
