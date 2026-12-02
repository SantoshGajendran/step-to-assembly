"""Model quality checks: duplicate instances, unnamed, zero-volume, and isolated parts."""

from __future__ import annotations

from collections import defaultdict
import numpy as np

from .models import AssemblyNode, DuplicateWarning, ModelChecks
from .step_parser import ParsedStep


def _transforms_identical(t1: list[float], t2: list[float], pos_tol_mm: float = 0.01) -> bool:
    m1 = np.array(t1, dtype=np.float64).reshape(4, 4)
    m2 = np.array(t2, dtype=np.float64).reshape(4, 4)
    pos_dist = float(np.linalg.norm(m1[:3, 3] - m2[:3, 3]))
    if pos_dist > pos_tol_mm:
        return False
    rot_diff = float(np.linalg.norm(m1[:3, :3] - m2[:3, :3]))
    return rot_diff <= 1e-3


def _position_hint(node: AssemblyNode, root_bbox) -> str:
    if not node.bbox or not root_bbox:
        return "identical position"
    cx = 0.5 * (node.bbox.min[0] + node.bbox.max[0])
    rcx = 0.5 * (root_bbox.min[0] + root_bbox.max[0])
    span_x = max(1e-3, root_bbox.max[0] - root_bbox.min[0])
    if cx < rcx - 0.1 * span_x:
        return "left side"
    if cx > rcx + 0.1 * span_x:
        return "right side"
    return "center"


def run_model_checks(
    parsed: ParsedStep,
    duplicate_tol_mm: float = 0.01,
    contact_tol_mm: float = 1.0,
) -> ModelChecks:
    """Run duplicate, unnamed, zero-volume, and no-contact checks on parsed STEP."""
    leaves = parsed.leaf_instances
    by_part: dict[str, list[AssemblyNode]] = defaultdict(list)
    unnamed: list[str] = []
    zero_vol: list[str] = []

    for leaf in leaves:
        key = leaf.part_no or leaf.step_name
        if not leaf.part_no:
            unnamed.append(leaf.id)
        if leaf.volume_mm3 <= 1e-6:
            zero_vol.append(f"{key} ({leaf.id})")
        by_part[key].append(leaf)

    # 1. Duplicate instance check (same part, same transform within 0.01 mm)
    duplicates: list[DuplicateWarning] = []
    for part_no, group in by_part.items():
        if len(group) < 2:
            continue
        pairs: list[tuple[str, str]] = []
        hint_node = None
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                if a.mesh_id == b.mesh_id and _transforms_identical(
                    a.transform, b.transform, duplicate_tol_mm
                ):
                    pairs.append((a.id, b.id))
                    hint_node = a
        if pairs and hint_node is not None:
            hint = _position_hint(hint_node, parsed.tree.bbox)
            msg = (
                f"Model check: {part_no} has {len(group)} instances, but two sit at the "
                f"identical position ({hint}). Likely a duplicate - delete one in the assembly."
            )
            duplicates.append(
                DuplicateWarning(
                    part_no=part_no,
                    step_name=group[0].step_name,
                    total_instances=len(group),
                    duplicate_pairs=pairs,
                    position_hint=hint,
                    message=msg,
                )
            )

    # 2. AABB broad-phase no-contact check
    no_contact: list[str] = []
    valid_boxes = [(leaf, leaf.bbox) for leaf in leaves if leaf.bbox is not None]
    if len(valid_boxes) > 1:
        mins = np.array([b.min for _, b in valid_boxes], dtype=np.float64) - contact_tol_mm
        maxs = np.array([b.max for _, b in valid_boxes], dtype=np.float64) + contact_tol_mm
        for i, (leaf, _) in enumerate(valid_boxes):
            overlap = np.all(mins <= maxs[i], axis=1) & np.all(maxs >= mins[i], axis=1)
            overlap[i] = False
            if not np.any(overlap):
                no_contact.append(f"{leaf.part_no or leaf.step_name} ({leaf.id})")

    return ModelChecks(
        duplicates=duplicates,
        unnamed_parts=unnamed,
        zero_volume_parts=zero_vol,
        no_contact_parts=no_contact,
        single_part_subassemblies=parsed.single_part_subassemblies,
    )
