import numpy as np
from backend.app.models import AssemblyNode, AssemblyStep, FastenerBinding, JointSpec, ProjectSettings
from backend.app.project_migration import _build_tree_match_indices, resolve_revision_neighbor_fallback
from backend.app.part_classifier import apply_override_memory, dense_geometry_features, normalize_part_no
from backend.app.sequence_engine import build_fastener_bindings


def test_geometry_normalization_is_scale_invariant():
    rows = [
        {"log_volume": 1.0, "u_min": 0.0, "u_max": 10.0, "rel_footprint": 2.0, "fill_ratio": 0.2, "horiz_span": 3.0, "adj_degree": 1.0, "above_below": 0.0},
        {"log_volume": 2.0, "u_min": 100.0, "u_max": 110.0, "rel_footprint": 4.0, "fill_ratio": 0.4, "horiz_span": 6.0, "adj_degree": 2.0, "above_below": 1.0},
    ]
    scaled = []
    for r in rows:
        scaled.append({k: (v * 1000.0 if k not in {"fill_ratio", "adj_degree", "above_below"} else v) for k, v in r.items()})
    np.testing.assert_array_almost_equal(dense_geometry_features(rows), dense_geometry_features(scaled), decimal=5)


def test_rev_b_normalization_and_fastener_bindings():
    assert normalize_part_no("Cover-REV.B") == "Cover"
    settings = ProjectSettings(joints=[
        JointSpec(joint_id="j1", fastener_unit_id="bolt", part_no="bolt", host_unit_id="housing",
                  mate_unit_ids=["cover"], group_key="bolt-pattern")
    ])
    bindings = build_fastener_bindings([], settings)
    assert bindings == [{"fastener_unit_id": "bolt", "host_ids": ["housing", "cover"], "pattern_group_id": "bolt-pattern"}]
    FastenerBinding(fastener_unit_id="bolt", host_ids=["housing", "cover"])


def test_explicit_override_prevents_classifier_override():
    unit = AssemblyNode(
        id="cover",
        part_no="Cover",
        step_name="Cover",
        instance_name="Cover",
        node_type="part",
        transform=[1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1],
    )
    learned = apply_override_memory(
        [{"normalized_part_no": "Cover", "role": "door"}],
        [unit],
        {"Cover": "panel"},
    )
    assert learned == {}


def test_rev_b_contact_neighbor_fallback():
    transform = [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1]
    cover = AssemblyNode(
        id="cover-b", part_no="Cover-RevB", step_name="Cover", instance_name="Cover",
        instance_path="RenamedParent/Cover-B", node_type="part", transform=transform,
        bbox={"min":[0,0,0],"max":[10,10,10]},
    )
    gasket = AssemblyNode(
        id="gasket-b", part_no="Gasket", step_name="Gasket", instance_name="Gasket",
        instance_path="RenamedParent/Gasket-B", node_type="part", transform=transform,
    )
    parent = AssemblyNode(
        id="renamed", part_no="RenamedParent", step_name="RenamedParent",
        instance_name="RenamedParent", instance_path="RenamedParent",
        node_type="subassembly", transform=transform, children=[cover, gasket],
    )
    tree = AssemblyNode(
        id="root", part_no="Root", step_name="Root", instance_name="Root",
        node_type="subassembly", transform=transform, children=[parent],
    )
    indices = _build_tree_match_indices(tree)
    resolved = resolve_revision_neighbor_fallback(indices, "Cover-RevB", ["Gasket"])
    assert resolved is not None
    assert resolved.id == "cover-b"
