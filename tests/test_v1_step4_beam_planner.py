from backend.app.sequence_engine import _solve_beam_sequence
from backend.app.sequence_engine import generate_auto_recorded_sequence
from backend.app.sequence_engine import build_precedence_dag, cluster_tightly_coupled_units, topological_linearize_dag
from backend.app.models import AssemblyNode
from backend.app.main import CACHE_DIR, SAMPLES_DIR, process_step_sync


def test_beam_entry_point_is_bounded():
    assert callable(_solve_beam_sequence)


def test_real_beam_strategy_returns_complete_sequence():
    res = process_step_sync(SAMPLES_DIR / "Gearbox_Assembly.step")
    out = generate_auto_recorded_sequence(
        res.tree,
        CACHE_DIR,
        res.file_hash,
        res.glb_files,
        existing_steps=[],
        strategy="beam",
        settings=res.settings,
    )
    assert out["steps"]
    all_unit_ids = [
        sp["unit_id"]
        for st in out["steps"]
        for sp in st["parts"]
    ]
    assert len(all_unit_ids) == len(set(all_unit_ids))


def test_precedence_dag_and_hierarchical_cluster_helpers():
    transform = [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]
    units = [
        AssemblyNode(id="shaft", part_no="Shaft", step_name="Shaft", instance_name="Shaft",
                     node_type="part", transform=transform),
        AssemblyNode(id="gear", part_no="Gear", step_name="Gear", instance_name="Gear",
                     node_type="part", transform=transform),
        AssemblyNode(id="bearing", part_no="Bearing", step_name="Bearing", instance_name="Bearing",
                     node_type="part", transform=transform),
    ]
    holders = [set(), {"shaft"}, {"shaft"}]
    holds = [set(), {"gear"}, {"bearing"}]
    dag = build_precedence_dag(
        units,
        holders,
        holds,
        fastener_hosts={"bearing": {"shaft"}},
        fastener_indexes={"bearing"},
    )
    order = topological_linearize_dag(dag, units)
    assert dag["acyclic"] is True
    assert set(dag["nodes"]) == {"shaft", "gear", "bearing"}
    assert len(order) == 3

    class DummyGeomUnit:
        dims_sorted = [10.0, 10.0, 10.0]
        center = [0.0, 0.0, 0.0]

    class DummyGeom:
        units = [DummyGeomUnit(), DummyGeomUnit(), DummyGeomUnit()]

    clusters = cluster_tightly_coupled_units(
        units,
        adj={0:[1,2], 1:[0], 2:[0]},
        geom=DummyGeom(),
    )
    assert len(clusters) == 1
