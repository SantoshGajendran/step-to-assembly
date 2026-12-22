"""Up-axis canonical rotation (R_up / R_delta), BOM volume hydration, and v1->v2 project migration."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Optional

import numpy as np

from .models import (
    AssemblyNode,
    AssemblyStep,
    BomLine,
    BoundingBox,
    BuildVariant,
    ImportResult,
    ProjectFile,
    ProjectSettings,
    RecordedSequence,
    SequenceMatchReport,
    StepCamera,
    StepPart,
    SubassemblySpec,
    UpAxisChoice,
)
from .part_classifier import normalize_part_no as _strip_rev_suffix
from .step_parser import normalize_part_no as _strip_cad_suffix


def normalize_part_no(part_no: str) -> str:
    """Normalize both CAD suffixes (.step/_default) and revision suffixes (-RevA/-V2)."""
    return _strip_rev_suffix(_strip_cad_suffix(part_no))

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
    rot_variants: list[BuildVariant] = []
    for bv in getattr(raw_result, "build_variants", []) or []:
        rot_variants.append(
            bv.model_copy(
                update={
                    "steps": rotate_steps_by_matrix(bv.steps, r3) if rotate_auto_steps else bv.steps,
                    "raw_steps": rotate_steps_by_matrix(bv.raw_steps, r3) if rotate_auto_steps else bv.raw_steps,
                    "line_axis": _rotate_line_axis_preset(bv.line_axis, r3),
                }
            )
        )
    return raw_result.model_copy(
        update={
            "tree": rot_tree,
            "subassemblies": rot_subs,
            "steps": rot_steps,
            "settings": rot_settings,
            "build_variants": rot_variants,
        }
    )


def rotate_project_state(
    *,
    from_up: UpAxisChoice,
    to_up: UpAxisChoice,
    tree: Optional[AssemblyNode] = None,
    steps: Optional[list[AssemblyStep]] = None,
    recorded_sequence: Optional[RecordedSequence] = None,
    build_variants: Optional[list[BuildVariant]] = None,
    settings: Optional[ProjectSettings] = None,
    rotate_cameras: bool = True,
) -> tuple[
    list[AssemblyStep],
    Optional[RecordedSequence],
    list[BuildVariant],
    Optional[ProjectSettings],
]:
    """Single shared helper to rotate project steps, recorded_sequence (including raw_steps),
    build_variants (steps, raw_steps, line_axis), and settings.subassembly_cameras from
    `from_up` into `to_up`. Recomputes step BOMs when `tree` (in `to_up` frame) is provided.
    """
    needs_rot = from_up != to_up
    r_delta = (
        rotation_matrix_for_up_axis(to_up) @ rotation_matrix_for_up_axis(from_up).T
        if needs_rot
        else None
    )

    def _rot_steps(src: list[AssemblyStep]) -> list[AssemblyStep]:
        if not src:
            return []
        rotated = rotate_steps_by_matrix(src, r_delta) if (needs_rot and r_delta is not None) else list(src)
        return recompute_step_boms(rotated, tree) if tree is not None else rotated

    out_steps = _rot_steps(list(steps or []))

    out_rec: Optional[RecordedSequence] = None
    if recorded_sequence is not None:
        out_rec = RecordedSequence(
            steps=_rot_steps(list(recorded_sequence.steps or [])),
            base_unit_id=recorded_sequence.base_unit_id,
            base_instance_path=recorded_sequence.base_instance_path,
            updated_at=recorded_sequence.updated_at,
            raw_steps=_rot_steps(list(recorded_sequence.raw_steps or [])) if recorded_sequence.raw_steps else [],
            raw_steps_ref=recorded_sequence.raw_steps_ref,
            provenance=recorded_sequence.provenance,
        )

    out_variants: list[BuildVariant] = []
    for bv in (build_variants or []):
        out_variants.append(
            bv.model_copy(
                update={
                    "steps": _rot_steps(list(bv.steps or [])),
                    "raw_steps": _rot_steps(list(bv.raw_steps or [])) if bv.raw_steps else [],
                    "line_axis": (
                        _rotate_line_axis_preset(bv.line_axis, r_delta)
                        if (needs_rot and r_delta is not None and bv.line_axis)
                        else bv.line_axis
                    ),
                }
            )
        )

    out_settings = settings
    if settings is not None:
        next_cams = (
            rotate_cameras_dict(settings.subassembly_cameras, r_delta)
            if (rotate_cameras and needs_rot and r_delta is not None and settings.subassembly_cameras)
            else settings.subassembly_cameras
        )
        out_settings = settings.model_copy(
            update={
                "up_axis": to_up,
                "subassembly_cameras": next_cams,
            }
        )

    return out_steps, out_rec, out_variants, out_settings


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
            norm_pno = normalize_part_no(pno) or pno
            by_key[(pno, node.instance_path)] = node
            if norm_pno != pno:
                by_key.setdefault((norm_pno, node.instance_path), node)
            if node.instance_path:
                by_path[node.instance_path] = node
                norm_p = _normalize_legacy_path(node.instance_path)
                by_path.setdefault(norm_p, node)
                tail = norm_p.split("/")[-1]
                by_tail.setdefault((pno, tail), []).append(node)
                if norm_pno != pno:
                    by_tail.setdefault((norm_pno, tail), []).append(node)
            by_part_no.setdefault(pno, []).append(node)
            if norm_pno != pno:
                by_part_no.setdefault(norm_pno, []).append(node)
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


def classify_revision_carryover(source_part: StepPart, target_node: AssemblyNode) -> str:
    """Return deterministic carry-over tier: auto_apply or review_queue."""
    exact_path = bool(source_part.instance_path) and source_part.instance_path == target_node.instance_path
    source_meshes = tuple(sorted(lid for lid in source_part.leaf_ids if lid))
    target_meshes = tuple(sorted(
        leaf.mesh_id or leaf.id
        for leaf in ([target_node] if target_node.node_type == "part" else [])
    ))
    mesh_match = exact_path and bool(target_meshes) and source_meshes == target_meshes
    exact_leaf_match = bool(source_meshes) and target_node.id in source_meshes
    if exact_path and (mesh_match or exact_leaf_match):
        return "auto_apply"

    source_part_no = normalize_part_no(source_part.part_no)
    target_part_no = normalize_part_no(target_node.part_no or target_node.step_name)
    source_volume = float(getattr(source_part, "volume_mm3", 0.0) or 0.0)
    target_volume = float(getattr(target_node, "volume_mm3", 0.0) or 0.0)
    volume_match = (
        source_volume > 0.0
        and target_volume > 0.0
        and abs(source_volume - target_volume) <= max(0.01, 0.05 * max(source_volume, target_volume))
    )
    source_parent = (source_part.instance_path or "").rsplit("/", 1)[0]
    target_parent = (target_node.instance_path or "").rsplit("/", 1)[0]
    if source_part_no == target_part_no and volume_match and source_parent == target_parent:
        return "auto_apply"
    return "review_queue"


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
    auto_applied_ids: list[str] = []
    review_queue_ids: list[str] = []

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
            tier = classify_revision_carryover(p, node)
            if tier == "auto_apply":
                auto_applied_ids.append(node.id)
            else:
                review_queue_ids.append(node.id)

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
                            "volume_mm3": float(node.volume_mm3 or getattr(p, "volume_mm3", 0.0) or 0.0),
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
                                "volume_mm3": float(lnode.volume_mm3 or 0.0),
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
        _, by_path, _, _, _ = indices
        base_node = by_path.get(base_path) or by_path.get(_normalize_legacy_path(base_path))
        if base_node is not None:
            base_uid = base_node.id
            base_path = base_node.instance_path

    matched_rec = RecordedSequence(
        steps=recompute_step_boms(new_steps, tree),
        base_unit_id=base_uid,
        base_instance_path=base_path,
        updated_at=rec.updated_at,
        raw_steps=list(rec.raw_steps or []),
        provenance=rec.provenance,
    )
    report = SequenceMatchReport(
        matched_count=matched_count,
        missing_parts=missing_parts,
        new_parts=new_parts,
        auto_applied_ids=sorted(set(auto_applied_ids)),
        review_queue_ids=sorted(set(review_queue_ids)),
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
                            "volume_mm3": float(node.volume_mm3 or getattr(sp, "volume_mm3", 0.0) or 0.0),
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

    migrated_variants: list[BuildVariant] = []
    for bv in getattr(pf, "build_variants", []) or []:
        if bv.is_baseline:
            v_steps = recompute_step_boms(
                [
                    st.model_copy(
                        update={
                            "parts": [
                                sp.model_copy(
                                    update={
                                        "unit_id": n.id,
                                        "leaf_ids": _collect_leaf_ids(n),
                                        "part_no": n.part_no or sp.part_no,
                                        "step_name": n.step_name or sp.step_name,
                                        "instance_path": n.instance_path,
                                        "volume_mm3": float(n.volume_mm3 or getattr(sp, "volume_mm3", 0.0) or 0.0),
                                    }
                                )
                                for sp in st.parts
                                for n in [_resolve_node_for_part(sp, indices)]
                                if n is not None
                            ]
                        }
                    )
                    for st in bv.steps
                ],
                tree,
            )
            migrated_variants.append(bv.model_copy(update={"steps": [s for s in v_steps if s.parts]}))
        else:
            v_rec, _ = match_recorded_sequence(
                tree,
                RecordedSequence(
                    steps=bv.steps,
                    raw_steps=bv.raw_steps,
                    provenance=bv.provenance,
                    updated_at=bv.updated_at,
                ),
            )
            migrated_variants.append(
                bv.model_copy(
                    update={
                        "steps": v_rec.steps,
                        "raw_steps": v_rec.raw_steps,
                        "provenance": v_rec.provenance,
                    }
                )
            )

    ensured_variants, active_vid = ensure_build_variants(
        steps=final_steps,
        recorded_sequence=rec_out,
        settings=pf.settings,
        build_variants=migrated_variants,
        active_variant_id=pf.active_variant_id,
    )

    migrated_pf = pf.model_copy(
        update={
            "schema_version": CURRENT_PROJECT_SCHEMA_VERSION,
            "steps": final_steps,
            "recorded_sequence": rec_out,
            "build_variants": ensured_variants,
            "active_variant_id": active_vid,
        }
    )
    return migrated_pf, match_report


def ensure_build_variants(
    steps: list[AssemblyStep],
    recorded_sequence: Optional[RecordedSequence],
    settings: ProjectSettings,
    build_variants: Optional[list[BuildVariant]] = None,
    active_variant_id: Optional[str] = None,
) -> tuple[list[BuildVariant], str]:
    """Synthesize or normalize named BuildVariant records from legacy steps/recorded_sequence."""
    now_iso = datetime.now(timezone.utc).isoformat()
    variants = list(build_variants or [])
    if not variants:
        variants.append(
            BuildVariant(
                variant_id="baseline",
                name="Auto Baseline",
                description="Default auto-generated assembly baseline",
                is_baseline=True,
                steps=list(steps),
                raw_steps=list(steps),
                sequence_strategy=settings.sequence_strategy,
                category_profile=settings.category_profile,
                fastener_order=settings.fastener_order,
                line_axis=settings.line_axis,
                exposure_band_margin=settings.exposure_band_margin,
                role_overrides=dict(settings.role_overrides) if settings.role_overrides else None,
                sequence_constraints=list(settings.sequence_constraints) if settings.sequence_constraints else None,
                included_subassembly_ids=(
                    list(settings.included_subassembly_ids)
                    if settings.included_subassembly_ids is not None
                    else None
                ),
                include_subassemblies=settings.include_subassemblies,
                created_at=now_iso,
                updated_at=now_iso,
            )
        )
        if recorded_sequence is not None and recorded_sequence.steps:
            variants.append(
                BuildVariant(
                    variant_id="rec_1",
                    name="Custom Build 1",
                    description="Migrated custom sequence",
                    is_baseline=False,
                    steps=list(recorded_sequence.steps),
                    raw_steps=list(recorded_sequence.raw_steps or []),
                    provenance=recorded_sequence.provenance,
                    sequence_strategy=settings.sequence_strategy,
                    category_profile=settings.category_profile,
                    fastener_order=settings.fastener_order,
                    line_axis=settings.line_axis,
                    exposure_band_margin=settings.exposure_band_margin,
                    role_overrides=dict(settings.role_overrides) if settings.role_overrides else None,
                    sequence_constraints=list(settings.sequence_constraints) if settings.sequence_constraints else None,
                    included_subassembly_ids=(
                        list(settings.included_subassembly_ids)
                        if settings.included_subassembly_ids is not None
                        else None
                    ),
                    include_subassemblies=settings.include_subassemblies,
                    created_at=recorded_sequence.updated_at or now_iso,
                    updated_at=recorded_sequence.updated_at or now_iso,
                )
            )

    valid_ids = {v.variant_id for v in variants}
    if active_variant_id and active_variant_id in valid_ids:
        chosen_id = active_variant_id
    elif any(v.variant_id == "rec_1" for v in variants):
        chosen_id = "rec_1"
    else:
        chosen_id = variants[0].variant_id
    return variants, chosen_id
