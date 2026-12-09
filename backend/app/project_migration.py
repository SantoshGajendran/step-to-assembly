"""Up-axis canonical rotation (R_up / R_delta), BOM volume hydration, and v1->v2 project migration."""

from __future__ import annotations

import re
from typing import Optional

import numpy as np

from .models import (
    AssemblyNode,
    AssemblyStep,
    BomLine,
    BoundingBox,
    ImportResult,
    ProjectFile,
    RecordedSequence,
    SequenceMatchReport,
    StepCamera,
    StepPart,
    SubassemblySpec,
    UpAxisChoice,
)
from .step_parser import normalize_part_no

CURRENT_PROJECT_SCHEMA_VERSION = 2
_STEP_EXT_RE = re.compile(r"\.(?:step|stp)$", re.IGNORECASE)


def rotation_matrix_for_up_axis(up_axis: UpAxisChoice) -> np.ndarray:
    """Return 3x3 right-handed rotation matrix mapping `up_axis` to canonical +Y."""
    if up_axis == "+Z":
        # -90 deg around +X: (x, y, z) -> (x, z, -y)
        return np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]], dtype=np.float64)
    if up_axis == "-Z":
        # +90 deg around +X: (x, y, z) -> (x, -z, y)
        return np.array([[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]], dtype=np.float64)
    if up_axis == "-Y":
        # 180 deg around +X: (x, y, z) -> (x, -y, -z)
        return np.array([[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]], dtype=np.float64)
    return np.eye(3, dtype=np.float64)


def suggest_up_axis(tree: AssemblyNode) -> UpAxisChoice:
    """Non-binding heuristic suggestion for raw STEP up-axis across 4 approved choices (+Y, +Z, -Y, -Z)."""
    if tree.bbox is None:
        return "+Y"
    bmin = np.array(tree.bbox.min, dtype=np.float64)
    bmax = np.array(tree.bbox.max, dtype=np.float64)
    span = np.maximum(1.0, bmax - bmin)
    y_bot_grounded = abs(float(bmin[1])) <= 0.05 * float(span[1]) and float(bmax[1]) > 0.25 * float(span[1])
    y_top_grounded = abs(float(bmax[1])) <= 0.05 * float(span[1]) and float(bmin[1]) < -0.5 * float(span[1])
    z_bot_grounded = abs(float(bmin[2])) <= 0.05 * float(span[2]) and float(bmax[2]) > 0.25 * float(span[2]) and abs(float(bmin[1]) + float(bmax[1])) < 0.25 * float(span[1])
    z_top_grounded = abs(float(bmax[2])) <= 0.05 * float(span[2]) and float(bmin[2]) < -0.5 * float(span[2]) and abs(float(bmin[1]) + float(bmax[1])) < 0.25 * float(span[1])
    if z_bot_grounded and not y_bot_grounded:
        return "+Z"
    if z_top_grounded and not y_bot_grounded and not y_top_grounded:
        return "-Z"
    if y_top_grounded and not y_bot_grounded and not z_bot_grounded:
        return "-Y"
    return "+Y"


def _rotate_bbox(bbox: Optional[BoundingBox], r3: np.ndarray) -> Optional[BoundingBox]:
    if bbox is None:
        return None
    bmin, bmax = bbox.min, bbox.max
    corners = np.array(
        [
            [x, y, z]
            for x in (bmin[0], bmax[0])
            for y in (bmin[1], bmax[1])
            for z in (bmin[2], bmax[2])
        ],
        dtype=np.float64,
    )
    rot = (r3 @ corners.T).T
    return BoundingBox(
        min=[round(float(v), 4) for v in rot.min(axis=0)],
        max=[round(float(v), 4) for v in rot.max(axis=0)],
    )


def _rotate_node(node: AssemblyNode, r4: np.ndarray, r3: np.ndarray) -> AssemblyNode:
    m = np.array(node.transform, dtype=np.float64).reshape(4, 4)
    rot_m = r4 @ m
    return node.model_copy(
        update={
            "transform": [round(float(x), 6) for x in rot_m.ravel().tolist()],
            "bbox": _rotate_bbox(node.bbox, r3),
            "children": [_rotate_node(c, r4, r3) for c in node.children],
        }
    )


def _rotate_vec3(vec: list[float], r3: np.ndarray, normalize: bool = False) -> list[float]:
    v = r3 @ np.array(vec[:3], dtype=np.float64)
    if normalize:
        n = float(np.linalg.norm(v))
        if n > 1e-8:
            v = v / n
        return [round(float(x), 4) for x in v]
    return [round(float(x), 2) for x in v]


def _rotate_camera(cam: Optional[StepCamera], r3: np.ndarray) -> Optional[StepCamera]:
    if cam is None:
        return None
    return cam.model_copy(
        update={
            "position": _rotate_vec3(cam.position, r3, normalize=False),
            "target": _rotate_vec3(cam.target, r3, normalize=False),
        }
    )


def rotate_cameras_dict(cams: dict[str, StepCamera], r3: np.ndarray) -> dict[str, StepCamera]:
    if not cams or np.allclose(r3, np.eye(3)):
        return cams
    return {k: _rotate_camera(v, r3) or v for k, v in cams.items()}


def rotate_steps_by_matrix(steps: list[AssemblyStep], r3: np.ndarray) -> list[AssemblyStep]:
    """Rotate center, remove_dir, and canonical camera vectors in steps by a 3x3 rotation matrix."""
    if np.allclose(r3, np.eye(3)):
        return steps
    out: list[AssemblyStep] = []
    for st in steps:
        new_parts = [
            sp.model_copy(
                update={
                    "center": _rotate_vec3(sp.center, r3, normalize=False),
                    "remove_dir": _rotate_vec3(sp.remove_dir, r3, normalize=True),
                }
            )
            for sp in st.parts
        ]
        out.append(st.model_copy(update={"parts": new_parts, "camera": _rotate_camera(st.camera, r3)}))
    return out


def _rotate_line_axis_preset(line_axis: Optional[str], r3: np.ndarray) -> Optional[str]:
    if line_axis is None:
        return None
    axis_vectors = {
        "+X": np.array([1.0, 0.0, 0.0]),
        "-X": np.array([-1.0, 0.0, 0.0]),
        "+Y": np.array([0.0, 1.0, 0.0]),
        "-Y": np.array([0.0, -1.0, 0.0]),
        "+Z": np.array([0.0, 0.0, 1.0]),
        "-Z": np.array([0.0, 0.0, -1.0]),
    }
    if line_axis not in axis_vectors:
        return None
    rotated = r3 @ axis_vectors[line_axis]
    return max(axis_vectors, key=lambda name: float(np.dot(rotated, axis_vectors[name])))


def apply_up_axis_to_result(
    raw_result: ImportResult,
    target_up_axis: UpAxisChoice,
    rotate_auto_steps: bool = True,
) -> ImportResult:
    """
    Hydrate a raw cached ImportResult by applying `R_up` for `target_up_axis` at load time.
    Cached raw JSON remains unrotated so switching up_axis never invalidates the STEP parse cache.
    """
    r3 = rotation_matrix_for_up_axis(target_up_axis)
    if np.allclose(r3, np.eye(3)):
        return raw_result

    r4 = np.eye(4, dtype=np.float64)
    r4[:3, :3] = r3
    rot_tree = _rotate_node(raw_result.tree, r4, r3)

    rot_subs: list[SubassemblySpec] = []
    for sub in raw_result.subassemblies:
        new_parts = [
            sp.model_copy(
                update={
                    "explode_dir": (
                        [0.0, 0.0, 0.0]
                        if sp.is_base
                        else _rotate_vec3(sp.explode_dir, r3, normalize=True)
                    )
                }
            )
            for sp in sub.parts
        ]
        rot_subs.append(sub.model_copy(update={"parts": new_parts}))

    rot_steps = rotate_steps_by_matrix(raw_result.steps, r3) if rotate_auto_steps else raw_result.steps
    rot_sub_cams = rotate_cameras_dict(raw_result.settings.subassembly_cameras, r3)
    rot_settings = raw_result.settings.model_copy(
        update={
            "subassembly_cameras": rot_sub_cams,
            "line_axis": _rotate_line_axis_preset(raw_result.settings.line_axis, r3),
        }
    )
    return raw_result.model_copy(
        update={
            "tree": rot_tree,
            "subassemblies": rot_subs,
            "steps": rot_steps,
            "settings": rot_settings,
        }
    )


def _build_volume_maps(tree: Optional[AssemblyNode]) -> tuple[dict[str, float], dict[tuple[str, str], float]]:
    by_id: dict[str, float] = {}
    by_key: dict[tuple[str, str], float] = {}
    if tree is None:
        return by_id, by_key

    def walk(n: AssemblyNode) -> None:
        by_id[n.id] = n.volume_mm3
        pno = n.part_no or n.step_name
        if (pno, n.step_name) not in by_key or n.volume_mm3 > 0:
            by_key[(pno, n.step_name)] = n.volume_mm3
        for c in n.children:
            walk(c)

    walk(tree)
    return by_id, by_key


def recompute_step_boms(
    steps: list[AssemblyStep],
    tree: Optional[AssemblyNode] = None,
) -> list[AssemblyStep]:
    """Recompute step BOM quantities and preserve real part volumes from the assembly tree."""
    vol_by_id, vol_by_key = _build_volume_maps(tree)
    out: list[AssemblyStep] = []
    for idx, s in enumerate(steps, start=1):
        bom_counts: dict[tuple[str, str], dict] = {}
        for p in s.parts:
            key = (p.part_no, p.step_name)
            if key not in bom_counts:
                vol = vol_by_id.get(p.unit_id, vol_by_key.get(key, 0.0))
                bom_counts[key] = {
                    "part_no": p.part_no,
                    "qty": 0,
                    "step_name": p.step_name,
                    "node_type": "subassembly" if p.node_type == "subassembly" else "part",
                    "volume_mm3": round(float(vol), 3),
                }
            bom_counts[key]["qty"] += 1
        out.append(
            s.model_copy(
                update={
                    "step_number": idx,
                    "bom": [BomLine(**v) for v in bom_counts.values()],
                    "parts": s.parts,
                }
            )
        )
    return out


def _collect_leaf_ids(node: AssemblyNode) -> list[str]:
    if node.node_type == "part":
        return [node.id]
    out: list[str] = []
    for c in node.children:
        out.extend(_collect_leaf_ids(c))
    return out


def _normalize_legacy_path(path: str) -> str:
    """Strip .STEP/.STP extensions and normalize wrapper path segments for v1->v2 lookup."""
    if not path:
        return ""
    segs = []
    for seg in path.split("/"):
        if "#" in seg:
            name, idx = seg.rsplit("#", 1)
            segs.append(f"{normalize_part_no(name) or _STEP_EXT_RE.sub('', name)}#{idx}")
        else:
            segs.append(normalize_part_no(seg) or _STEP_EXT_RE.sub("", seg))
    return "/".join(segs)


def _build_tree_match_indices(tree: AssemblyNode):
    by_key: dict[tuple[str, str], AssemblyNode] = {}
    by_path: dict[str, AssemblyNode] = {}
    by_tail: dict[tuple[str, str], list[AssemblyNode]] = {}
    by_part_no: dict[str, list[AssemblyNode]] = {}
    by_neighbor_key: dict[tuple[str, tuple[str, ...]], list[AssemblyNode]] = {}
    siblings: dict[str, list[AssemblyNode]] = {}

    def walk_children(parent: AssemblyNode) -> None:
        nodes = list(parent.children)
        for node in nodes:
            if node.node_type != "assembly":
                parent_key = parent.instance_path or parent.id
                siblings.setdefault(parent_key, []).append(node)
            walk_children(node)

    def walk(node: AssemblyNode) -> None:
        if node.node_type != "assembly":
            pno = node.part_no or node.step_name
            by_key[(pno, node.instance_path)] = node
            if node.instance_path:
                by_path[node.instance_path] = node
                norm_p = _normalize_legacy_path(node.instance_path)
                by_path.setdefault(norm_p, node)
                tail = norm_p.split("/")[-1]
                by_tail.setdefault((pno, tail), []).append(node)
            by_part_no.setdefault(pno, []).append(node)
        for c in node.children:
            walk(c)

    walk(tree)
    walk_children(tree)

    for nodes in siblings.values():
        for node in nodes:
            norm_p = normalize_part_no(node.part_no or node.step_name)
            neighbor_nos = tuple(sorted({
                normalize_part_no(other.part_no or other.step_name)
                for other in nodes
                if other.id != node.id
            }))
            by_neighbor_key.setdefault((norm_p, neighbor_nos), []).append(node)
    return by_key, by_path, by_tail, by_part_no, by_neighbor_key


def _resolve_node_for_part(part: StepPart, indices) -> Optional[AssemblyNode]:
    by_key, by_path, by_tail, by_part_no, by_neighbor_key = indices
    norm_pno = normalize_part_no(part.part_no) or part.part_no
    node = by_key.get((part.part_no, part.instance_path)) or by_key.get((norm_pno, part.instance_path))
    if node is not None:
        return node
    if part.instance_path:
        node = by_path.get(part.instance_path) or by_path.get(_normalize_legacy_path(part.instance_path))
        if node is not None:
            return node
        # Try dropping unwrapped wrapper segment (segs[0]/wrapper/rest -> segs[0]/rest)
        segs = _normalize_legacy_path(part.instance_path).split("/")
        if len(segs) >= 3:
            for drop_idx in range(1, len(segs) - 1):
                candidate = "/".join([segs[0], *segs[drop_idx + 1 :]])
                if candidate in by_path:
                    return by_path[candidate]
        tail = segs[-1]
        cands = by_tail.get((norm_pno, tail)) or by_tail.get((part.part_no, tail))
        if cands and len(cands) == 1:
            return cands[0]
    p_cands = by_part_no.get(norm_pno)
    if p_cands and len(p_cands) == 1:
        return p_cands[0]
    return None


def resolve_revision_neighbor_fallback(
    indices,
    normalized_part_no: str,
    contact_neighbor_part_nos: list[str],
) -> Optional[AssemblyNode]:
    """Tier-2 Rev-B lookup keyed by normalized part number and sorted contact neighbors."""
    neighbor_key = tuple(sorted(normalize_part_no(part_no) for part_no in contact_neighbor_part_nos if part_no))
    candidates = indices[4].get((normalize_part_no(normalized_part_no), neighbor_key), [])
    return candidates[0] if len(candidates) == 1 else None


def _leaf_nodes_by_id(tree: AssemblyNode) -> dict[str, AssemblyNode]:
    out: dict[str, AssemblyNode] = {}

    def walk(n: AssemblyNode) -> None:
        if n.node_type == "part":
            out[n.id] = n
        for c in n.children:
            walk(c)

    walk(tree)
    return out


def match_recorded_sequence(
    tree: AssemblyNode,
    rec: RecordedSequence,
) -> tuple[RecordedSequence, SequenceMatchReport]:
    """
    Match a saved RecordedSequence against a (re-)imported/unwrapped STEP tree.
    Enforces strict 1:1 `unit_id -> full subtree leaf_ids` and prevents double-counting
    if a legacy recording partially split a sub-assembly across steps.
    """
    indices = _build_tree_match_indices(tree)
    leaf_nodes = _leaf_nodes_by_id(tree)
    matched_top_paths: set[str] = set()
    matched_leaf_ids: set[str] = set()
    missing_parts: list[str] = []
    matched_count = 0
    new_steps: list[AssemblyStep] = []

    # First pass: collect explicit single-leaf steps so partial parent entries don't steal leaves sequenced later
    explicit_single_leaf_paths: set[str] = set()
    for s in rec.steps:
        for p in s.parts:
            node = _resolve_node_for_part(p, indices)
            if node is not None and node.node_type == "part":
                explicit_single_leaf_paths.add(node.id)

    for s in rec.steps:
        kept_parts: list[StepPart] = []
        for p in s.parts:
            node = _resolve_node_for_part(p, indices)
            if node is None:
                missing_parts.append(f"{p.part_no} ({p.instance_path or p.unit_id})")
                continue

            full_lids = _collect_leaf_ids(node)
            # Determine which leaves of `node` actually remain unsequenced
            if node.node_type == "part":
                remaining_lids = [lid for lid in full_lids if lid not in matched_leaf_ids]
            else:
                remaining_lids = [
                    lid
                    for lid in full_lids
                    if lid not in matched_leaf_ids and lid not in explicit_single_leaf_paths
                ]
            if not remaining_lids:
                continue

            matched_top_paths.add(node.instance_path)
            if len(remaining_lids) == len(full_lids):
                # Strict 1:1 node mapping
                matched_leaf_ids.update(remaining_lids)
                matched_count += 1
                kept_parts.append(
                    p.model_copy(
                        update={
                            "unit_id": node.id,
                            "leaf_ids": remaining_lids,
                            "part_no": node.part_no or p.part_no,
                            "step_name": node.step_name or p.step_name,
                            "instance_path": node.instance_path,
                        }
                    )
                )
            else:
                # Expand partial sub-assembly slice into 1:1 leaf StepParts so no leaf is double-counted
                for lid in remaining_lids:
                    lnode = leaf_nodes.get(lid)
                    if lnode is None:
                        continue
                    matched_leaf_ids.add(lid)
                    matched_count += 1
                    l_center = (
                        [
                            round(0.5 * (lnode.bbox.min[k] + lnode.bbox.max[k]), 2)
                            for k in range(3)
                        ]
                        if lnode.bbox
                        else p.center
                    )
                    kept_parts.append(
                        p.model_copy(
                            update={
                                "unit_id": lnode.id,
                                "leaf_ids": [lnode.id],
                                "part_no": lnode.part_no or lnode.step_name,
                                "step_name": lnode.step_name,
                                "instance_path": lnode.instance_path,
                                "node_type": "part",
                                "center": l_center,
                            }
                        )
                    )
        if kept_parts:
            new_steps.append(s.model_copy(update={"parts": kept_parts}))

    new_parts: list[str] = []
    for u in tree.children:
        u_leaves = set(_collect_leaf_ids(u))
        if u.instance_path not in matched_top_paths and not u_leaves.issubset(matched_leaf_ids):
            new_parts.append(f"{u.part_no} ({u.instance_path})")

    base_uid = rec.base_unit_id
    base_path = rec.base_instance_path
    if base_path:
        _, by_path, _, _ = indices
        base_node = by_path.get(base_path) or by_path.get(_normalize_legacy_path(base_path))
        if base_node is not None:
            base_uid = base_node.id
            base_path = base_node.instance_path

    matched_rec = RecordedSequence(
        steps=recompute_step_boms(new_steps, tree),
        base_unit_id=base_uid,
        base_instance_path=base_path,
        updated_at=rec.updated_at,
    )
    report = SequenceMatchReport(
        matched_count=matched_count,
        missing_parts=missing_parts,
        new_parts=new_parts,
    )
    return matched_rec, report


def migrate_project_file(
    pf: ProjectFile,
    tree: AssemblyNode,
) -> tuple[ProjectFile, Optional[SequenceMatchReport]]:
    """Migrate a v1 ProjectFile (wrapper paths, free-text units, schema_version) to v2."""
    indices = _build_tree_match_indices(tree)
    migrated_steps: list[AssemblyStep] = []
    for st in pf.steps:
        new_parts: list[StepPart] = []
        for sp in st.parts:
            node = _resolve_node_for_part(sp, indices)
            if node is not None:
                new_parts.append(
                    sp.model_copy(
                        update={
                            "unit_id": node.id,
                            "leaf_ids": _collect_leaf_ids(node),
                            "part_no": node.part_no or sp.part_no,
                            "step_name": node.step_name or sp.step_name,
                            "instance_path": node.instance_path,
                        }
                    )
                )
        if new_parts:
            migrated_steps.append(st.model_copy(update={"parts": new_parts}))

    # If v1 steps couldn't resolve (e.g. old 1-node wrapper project.json), drop empty steps so auto steps remain intact
    final_steps = recompute_step_boms(migrated_steps, tree) if migrated_steps else []

    rec_out = pf.recorded_sequence
    match_report: Optional[SequenceMatchReport] = None
    if pf.recorded_sequence is not None:
        rec_out, match_report = match_recorded_sequence(tree, pf.recorded_sequence)

    migrated_pf = pf.model_copy(
        update={
            "schema_version": CURRENT_PROJECT_SCHEMA_VERSION,
            "steps": final_steps,
            "recorded_sequence": rec_out,
        }
    )
    return migrated_pf, match_report
