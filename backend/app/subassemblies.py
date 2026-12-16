"""Sub-assembly detection, base-part selection (largest volume), and initial explode layout."""

from __future__ import annotations

from collections import defaultdict
import re
import numpy as np

from .cad.geometry_utils import collect_leaves as _collect_leaves
from .models import AssemblyNode, BoundingBox, CustomSubassemblyGroup


def _bbox_center(node: AssemblyNode) -> np.ndarray:
    if node.bbox is None:
        m = np.array(node.transform, dtype=np.float64).reshape(4, 4)
        return m[:3, 3]
    bmin = np.array(node.bbox.min, dtype=np.float64)
    bmax = np.array(node.bbox.max, dtype=np.float64)
    return 0.5 * (bmin + bmax)


def _node_diag(node: AssemblyNode) -> float:
    if node.bbox is None:
        return 100.0
    bmin = np.array(node.bbox.min, dtype=np.float64)
    bmax = np.array(node.bbox.max, dtype=np.float64)
    return max(10.0, float(np.linalg.norm(bmax - bmin)))


def detect_subassemblies(tree: AssemblyNode) -> list[dict]:
    """
    Detect all multi-part sub-assemblies (2+ child parts).
    Base part = largest-volume leaf part.
    Deduplicates identical sub-assemblies and tracks qty_per_top_level.
    """
    grouped: dict[tuple[str, str], list[AssemblyNode]] = defaultdict(list)

    def walk(node: AssemblyNode) -> None:
        for child in node.children:
            if child.node_type == "subassembly":
                leaves = _collect_leaves(child)
                if len(leaves) >= 2:
                    key = (child.part_no or child.step_name, child.step_name)
                    grouped[key].append(child)
                walk(child)

    walk(tree)

    subassemblies: list[dict] = []
    for key, instances in grouped.items():
        rep = instances[0]
        leaves = _collect_leaves(rep)
        base_leaf = max(leaves, key=lambda n: n.volume_mm3)
        base_center = _bbox_center(base_leaf)
        sub_diag = _node_diag(rep)

        # Build BOM for this sub-assembly (base part first, then remaining parts)
        bom_counts: dict[tuple[str, str], dict] = {}
        ordered_leaves = [base_leaf] + [l for l in leaves if l.id != base_leaf.id]
        for l in ordered_leaves:
            bkey = (l.part_no or l.step_name, l.step_name)
            if bkey not in bom_counts:
                bom_counts[bkey] = {
                    "part_no": l.part_no or l.step_name,
                    "qty": 0,
                    "step_name": l.step_name,
                    "node_type": "part",
                    "volume_mm3": l.volume_mm3,
                }
            bom_counts[bkey]["qty"] += 1

        # Compute initial outward explode vector from base part centroid
        part_items = []
        for idx, l in enumerate(leaves):
            is_base = l.id == base_leaf.id
            if is_base:
                vec = [0.0, 0.0, 0.0]
            else:
                delta = _bbox_center(l) - base_center
                norm = float(np.linalg.norm(delta))
                if norm < 1e-3:
                    # Fallback deterministic axis if concentric
                    axes = [[1, 0, 0], [0, 1, 0], [0, 0, 1], [-1, 0, 0], [0, -1, 0], [0, 0, -1]]
                    vec = [float(v) for v in axes[idx % len(axes)]]
                else:
                    vec = [round(float(v), 4) for v in (delta / norm)]
            part_items.append(
                {
                    "node_id": l.id,
                    "part_no": l.part_no or l.step_name,
                    "step_name": l.step_name,
                    "is_base": is_base,
                    "volume_mm3": l.volume_mm3,
                    "explode_dir": vec,
                    "explode_dist": 0.0 if is_base else round(sub_diag * 0.35, 2),
                }
            )

        subassemblies.append(
            {
                "subassembly_id": rep.instance_path or rep.id,
                "part_no": rep.part_no or rep.step_name,
                "step_name": rep.step_name,
                "qty_per_top_level": len(instances),
                "instance_ids": [inst.id for inst in instances],
                "representative_id": rep.id,
                "base_part_id": base_leaf.id,
                "base_part_no": base_leaf.part_no or base_leaf.step_name,
                "base_part_volume_mm3": base_leaf.volume_mm3,
                "part_count": len(leaves),
                "bom": list(bom_counts.values()),
                "parts": part_items,
                "notes": [
                    f"Build {len(instances)} of this sub-assembly.",
                    "Parts shown exploded from base part (light blue).",
                ],
            }
        )

    return subassemblies


def find_repeated_hardware_clusters(tree: AssemblyNode) -> list[dict]:
    """Identify identical loose parts (>= 3 instances with same mesh_id & part_no, compact volume) for E3 grouping."""
    loose = [c for c in tree.children if c.node_type == "part"]
    all_vols = sorted([l.volume_mm3 for l in _collect_leaves(tree) if l.volume_mm3 > 0])
    med_vol = all_vols[len(all_vols) // 2] if all_vols else 0.0
    by_key: dict[tuple[str, str], list[AssemblyNode]] = defaultdict(list)
    for node in loose:
        if node.mesh_id and (med_vol == 0 or node.volume_mm3 <= med_vol * 1.25):
            by_key[(node.part_no or node.step_name, node.mesh_id)].append(node)
    clusters: list[dict] = []
    for (pno, mid), nodes in sorted(by_key.items(), key=lambda kv: (-len(kv[1]), kv[0][0])):
        if len(nodes) >= 3:
            clusters.append(
                {
                    "part_no": pno,
                    "mesh_id": mid,
                    "count": len(nodes),
                    "leaf_ids": [n.id for n in nodes],
                }
            )
    return clusters


def apply_custom_subassembly_overrides(
    tree: AssemblyNode,
    custom_groups: list[CustomSubassemblyGroup],
    flattened_ids: list[str],
) -> AssemblyNode:
    """
    Return a derived AssemblyNode tree with flattened CAD wrappers and custom user sub-assemblies,
    preserving strict 1:1 unique leaf ownership across all nodes.
    """
    flat_set = set(flattened_ids or [])
    grouped_leaf_set: set[str] = set()
    valid_groups: list[CustomSubassemblyGroup] = []
    leaf_by_id = {l.id: l for l in _collect_leaves(tree)}

    for grp in custom_groups or []:
        uniq = [lid for lid in grp.leaf_ids if lid in leaf_by_id and lid not in grouped_leaf_set]
        if len(uniq) >= 2:
            grouped_leaf_set.update(uniq)
            valid_groups.append(CustomSubassemblyGroup(group_id=grp.group_id, title=grp.title, leaf_ids=uniq))

    def _strip_or_flatten(node: AssemblyNode) -> list[AssemblyNode]:
        if node.node_type == "part":
            return [] if node.id in grouped_leaf_set else [node]
        if node.node_type == "subassembly":
            key = node.instance_path or node.id
            if key in flat_set or node.id in flat_set:
                return [l for l in _collect_leaves(node) if l.id not in grouped_leaf_set]
            kept_children: list[AssemblyNode] = []
            for ch in node.children:
                kept_children.extend(_strip_or_flatten(ch))
            if not kept_children:
                return []
            if len(kept_children) == 1:
                return kept_children
            return [node.model_copy(update={"children": kept_children})]
        out_ch: list[AssemblyNode] = []
        for ch in node.children:
            out_ch.extend(_strip_or_flatten(ch))
        return out_ch

    new_children = _strip_or_flatten(tree)
    for grp in valid_groups:
        safe_title = re.sub(r"[/\\]+", "_", grp.title or "").strip() or grp.group_id
        grp_path = f"{tree.part_no}/{safe_title}#{grp.group_id}"
        g_leaves = [
            leaf_by_id[lid].model_copy(
                update={"instance_path": f"{grp_path}/{leaf_by_id[lid].part_no or leaf_by_id[lid].step_name}#{lid}"}
            )
            for lid in grp.leaf_ids
        ]
        boxes = [l.bbox for l in g_leaves if l.bbox is not None]
        g_bbox = (
            BoundingBox(
                min=[min(b.min[i] for b in boxes) for i in range(3)],
                max=[max(b.max[i] for b in boxes) for i in range(3)],
            )
            if boxes
            else None
        )
        new_children.append(
            AssemblyNode(
                id=grp.group_id,
                instance_name=grp.title,
                step_name=grp.title,
                part_no=grp.title,
                instance_path=grp_path,
                node_type="subassembly",
                transform=[1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
                volume_mm3=round(sum(l.volume_mm3 for l in g_leaves), 3),
                bbox=g_bbox,
                children=g_leaves,
            )
        )
    return tree.model_copy(update={"children": new_children})
