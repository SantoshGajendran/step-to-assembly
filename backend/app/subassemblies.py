"""Sub-assembly detection, base-part selection (largest volume), and initial explode layout."""

from __future__ import annotations

from collections import defaultdict
import numpy as np

from .models import AssemblyNode, BomLine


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


def _collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    for c in node.children:
        out.extend(_collect_leaves(c))
    return out


def detect_subassemblies(tree: AssemblyNode) -> list[dict]:
    """
    Detect all multi-part sub-assemblies (2+ child parts).
    Base part = largest-volume leaf part.
    Deduplicates identical sub-assemblies (e.g. 6x V02-0008) and tracks qty_per_top_level.
    """
    grouped: dict[str, list[AssemblyNode]] = defaultdict(list)

    def walk(node: AssemblyNode) -> None:
        for child in node.children:
            if child.node_type == "subassembly":
                leaves = _collect_leaves(child)
                if len(leaves) >= 2:
                    key = child.part_no or child.step_name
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
