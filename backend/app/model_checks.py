"""Model quality checks: duplicate instances, unnamed, zero-volume, and isolated parts."""

from __future__ import annotations

from collections import defaultdict
import numpy as np

from .models import AssemblyNode, DuplicateWarning, GeometryWarning, ModelChecks
from .step_parser import ParsedStep


def _transforms_identical(t1: list[float], t2: list[float], pos_tol_mm: float = 0.01) -> bool:
    m1 = np.array(t1, dtype=np.float64).reshape(4, 4)
    m2 = np.array(t2, dtype=np.float64).reshape(4, 4)
    pos_dist = float(np.linalg.norm(m1[:3, 3] - m2[:3, 3]))
    if pos_dist > pos_tol_mm:
        return False
    rot_diff = float(np.linalg.norm(m1[:3, :3] - m2[:3, :3]))
    return rot_diff <= 1e-3


def _validate_transform_matrix(t: list[float], label: str) -> list[str]:
    """Validate 4x4 homogeneous transform for finiteness, bottom row, orthogonality, and rigid determinant."""
    if not t or len(t) != 16:
        return [f"Transform warning ({label}): expected 16 matrix entries, got {len(t) if t else 0}."]
    m = np.asarray(t, dtype=np.float64).reshape(4, 4)
    if not np.all(np.isfinite(m)):
        return [f"Transform warning ({label}): non-finite (NaN/Inf) matrix values."]
    warnings: list[str] = []
    if float(np.linalg.norm(m[3, :] - np.array([0.0, 0.0, 0.0, 1.0]))) > 1e-4:
        warnings.append(f"Transform warning ({label}): invalid homogeneous bottom row {m[3, :].tolist()}.")
    rot = m[:3, :3]
    ortho_err = float(np.linalg.norm(rot.T @ rot - np.eye(3)))
    if ortho_err > 1e-3:
        warnings.append(f"Transform warning ({label}): non-orthogonal 3x3 rotation/scale (err={ortho_err:.4f}).")
    det = float(np.linalg.det(rot))
    if abs(det - 1.0) > 1e-3:
        warnings.append(f"Transform warning ({label}): determinant {det:.4f} != +1.0 (scale or reflection).")
    return warnings


def _collect_tree_transform_warnings(root: AssemblyNode) -> list[str]:
    """Validate transforms across the entire assembly hierarchy."""
    warnings: list[str] = []
    stack = [root]
    while stack:
        node = stack.pop()
        label = f"{node.part_no or node.step_name or node.id} ({node.id})"
        warnings.extend(_validate_transform_matrix(node.transform, label))
        stack.extend(node.children)
    return warnings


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

    # 3. Prototype B-Rep / solid / shell-closure / edge validity warnings
    geometry_warnings: list[GeometryWarning] = []
    proto_by_mesh = {p.mesh_id: p for p in (parsed.prototypes or {}).values()}
    seen_mesh_issues: set[str] = set()
    for leaf in leaves:
        mid = leaf.mesh_id
        if not mid or mid in seen_mesh_issues:
            continue
        proto = proto_by_mesh.get(mid)
        if proto and getattr(proto, "geometry_issues", None):
            seen_mesh_issues.add(mid)
            for issue in proto.geometry_issues:
                geometry_warnings.append(
                    GeometryWarning(
                        part_no=leaf.part_no or leaf.step_name or proto.part_no,
                        node_id=leaf.id,
                        mesh_id=mid,
                        check_type=issue["check_type"],
                        severity=issue.get("severity", "warning"),
                        message=f"{leaf.part_no or leaf.step_name or mid}: {issue['message']}",
                    )
                )

    # 4. Transform hierarchy validation
    transform_warnings = _collect_tree_transform_warnings(parsed.tree) if parsed.tree else []

    return ModelChecks(
        duplicates=duplicates,
        unnamed_parts=unnamed,
        zero_volume_parts=zero_vol,
        no_contact_parts=no_contact,
        single_part_subassemblies=parsed.single_part_subassemblies,
        geometry_warnings=geometry_warnings,
        transform_warnings=transform_warnings,
    )
