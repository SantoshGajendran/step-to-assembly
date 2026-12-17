"""STEP AP214/AP203 XCAF parser, Part No. normalizer, and BOM builder."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.Quantity import Quantity_Color
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_AsciiString, TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name, TDataStd_NamedData
from OCP.TDF import TDF_Label, TDF_LabelSequence, TDF_Tool
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_EDGE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.XCAFDoc import (
    XCAFDoc_ColorCurv,
    XCAFDoc_ColorGen,
    XCAFDoc_ColorSurf,
    XCAFDoc_ColorTool,
    XCAFDoc_DocumentTool,
    XCAFDoc_Material,
    XCAFDoc_MaterialTool,
)

from .cad.brep_features import PrototypeBrepFeatures, extract_brep_features
from .core.config import CACHE_DIR
from .models import AssemblyNode, BomLine, BoundingBox, ExtractedMetadata

PARSER_VERSION = 2

_PART_CODE_RE = re.compile(r"^[A-Z0-9]+(?:-[A-Z0-9]+)*$")
_STEP_EXT_RE = re.compile(r"\.(?:step|stp)$", re.IGNORECASE)


def normalize_part_no(step_name: str) -> str:
    """Derive clean Part No. from raw STEP node name."""
    name = (step_name or "").strip()
    if not name or name.upper() == "NONE":
        return ""
    name = _STEP_EXT_RE.sub("", name).strip()
    if "_" in name:
        prefix, rest = name.split("_", 1)
        if rest.lower() == "default":
            return prefix
        if rest.startswith(prefix):
            return rest.split()[0]
        if _PART_CODE_RE.match(prefix) and (" " in rest or any(c.islower() for c in rest)):
            return prefix
    return name


def _get_label_name(label: TDF_Label) -> str:
    attr = TDataStd_Name()
    if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
        return attr.Get().ToExtString().strip()
    return ""


def _get_label_entry(label: TDF_Label) -> str:
    s = TCollection_AsciiString()
    TDF_Tool.Entry_s(label, s)
    return s.ToCString()


def _loc_to_matrix(loc: TopLoc_Location) -> np.ndarray:
    """Convert TopLoc_Location to 4x4 float64 numpy matrix (translation in mm)."""
    trsf = loc.Transformation()
    mat = np.eye(4, dtype=np.float64)
    for r in range(3):
        for c in range(4):
            mat[r, c] = trsf.Value(r + 1, c + 1)
    return mat


def _extract_named_data_strings(lbl: TDF_Label) -> dict[str, str]:
    """Read optional TDataStd_NamedData string attributes from a TDF_Label."""
    out: dict[str, str] = {}
    nd = TDataStd_NamedData()
    try:
        if not lbl.FindAttribute(TDataStd_NamedData.GetID_s(), nd):
            return out
        if not nd.HasStrings():
            return out
        container = nd.GetStringsContainer()
        for item in container:
            try:
                key = item.Key().ToExtString().strip()
                val = item.Value().ToExtString().strip()
                if key and val:
                    out[key.lower()] = val
            except Exception:
                continue
    except Exception:
        pass
    return out


def _build_material_catalog(mat_tool) -> list[dict]:
    """Read all XCAFDoc_Material entries from the document material table."""
    catalog: list[dict] = []
    try:
        seqs = TDF_LabelSequence()
        mat_tool.GetMaterialLabels(seqs)
        for idx in range(1, seqs.Length() + 1):
            ml = seqs.Value(idx)
            mat_attr = XCAFDoc_Material()
            if ml.FindAttribute(XCAFDoc_Material.GetID_s(), mat_attr):
                name = mat_attr.GetName().ToCString().strip() if mat_attr.GetName() else ""
                desc = mat_attr.GetDescription().ToCString().strip() if mat_attr.GetDescription() else ""
                dens = float(mat_attr.GetDensity()) if mat_attr.GetDensity() else None
                catalog.append({"name": name, "description": desc, "density": dens})
    except Exception:
        pass
    return catalog


def _extract_label_metadata(
    label: TDF_Label,
    ref_lbl: TDF_Label,
    material_catalog: list[dict],
) -> Optional[ExtractedMetadata]:
    """Extract optional non-authoritative STEP XCAF metadata from occurrence and product labels."""
    ref_name = _get_label_name(ref_lbl)
    inst_name = _get_label_name(label)
    product_name = ref_name or inst_name or None

    props: dict[str, str] = {}
    if ref_lbl != label:
        props.update(_extract_named_data_strings(ref_lbl))
    props.update(_extract_named_data_strings(label))

    description = (
        props.get("description")
        or props.get("product_description")
        or props.get("desc")
        or None
    )
    revision = (
        props.get("revision")
        or props.get("rev")
        or props.get("product_revision")
        or None
    )
    material = props.get("material") or props.get("mat") or None
    density: Optional[float] = None

    for lbl in (label, ref_lbl):
        try:
            d = float(XCAFDoc_MaterialTool.GetDensityForShape_s(lbl))
            if d > 0.0:
                density = round(d, 6)
                if not material:
                    for entry in material_catalog:
                        ed = entry.get("density")
                        if ed is not None and (abs(float(ed) - d) <= 1e-4 or abs(float(ed) * 1e-3 - d) <= 1e-5) and entry.get("name"):
                            material = entry["name"]
                            if not description and entry.get("description"):
                                description = entry["description"]
                            break
                break
        except Exception:
            continue

    if not any([description, revision, material, density is not None, product_name]):
        return None
    return ExtractedMetadata(
        product_name=product_name,
        description=description,
        revision=revision,
        material=material,
        density=density,
        source="step_xcaf",
    )


def _get_color(color_tool, label: TDF_Label, ref_label: TDF_Label) -> Optional[list[float]]:
    qc = Quantity_Color()
    for lbl in (label, ref_label):
        for ctype in (XCAFDoc_ColorSurf, XCAFDoc_ColorGen, XCAFDoc_ColorCurv):
            if XCAFDoc_ColorTool.GetColor_s(lbl, ctype, qc):
                return [round(qc.Red(), 4), round(qc.Green(), 4), round(qc.Blue(), 4)]
    return None


def _shape_volume_and_bbox(shape: TopoDS_Shape) -> tuple[float, Optional[tuple[np.ndarray, np.ndarray]]]:
    if shape.IsNull():
        return 0.0, None
    props = GProp_GProps()
    try:
        BRepGProp.VolumeProperties_s(shape, props, 0.01, False, True)
    except Exception:
        BRepGProp.VolumeProperties_s(shape, props, False)
    vol = max(0.0, float(props.Mass()))
    box = Bnd_Box()
    BRepBndLib.Add_s(shape, box, True)
    if box.IsVoid():
        return vol, None
    xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
    return vol, (np.array([xmin, ymin, zmin]), np.array([xmax, ymax, zmax]))


def _transform_bbox(
    local_bbox: Optional[tuple[np.ndarray, np.ndarray]], mat: np.ndarray
) -> Optional[BoundingBox]:
    if local_bbox is None:
        return None
    bmin, bmax = local_bbox
    corners = np.array(
        [
            [x, y, z, 1.0]
            for x in (bmin[0], bmax[0])
            for y in (bmin[1], bmax[1])
            for z in (bmin[2], bmax[2])
        ],
        dtype=np.float64,
    )
    transformed = (mat @ corners.T).T[:, :3]
    return BoundingBox(
        min=[round(float(v), 4) for v in transformed.min(axis=0)],
        max=[round(float(v), 4) for v in transformed.max(axis=0)],
    )


def _validate_prototype_shape(shape: TopoDS_Shape) -> list[dict]:
    """Read-only B-Rep, solid, shell-closure, and edge validity checks per unique prototype."""
    if shape.IsNull():
        return [{"check_type": "brep_validity", "severity": "error", "message": "Shape is null."}]
    issues: list[dict] = []
    analyzer = BRepCheck_Analyzer(shape)
    overall_valid = bool(analyzer.IsValid())
    if not overall_valid:
        issues.append({
            "check_type": "brep_validity",
            "severity": "error",
            "message": "B-Rep topology check failed.",
        })

    solid_exp = TopExp_Explorer(shape, TopAbs_SOLID)
    invalid_solids = 0
    while solid_exp.More():
        if not analyzer.IsValid(solid_exp.Current()):
            invalid_solids += 1
        solid_exp.Next()
    if invalid_solids > 0:
        issues.append({
            "check_type": "solid_validity",
            "severity": "error",
            "message": f"{invalid_solids} invalid solid(s) detected.",
        })

    shell_exp = TopExp_Explorer(shape, TopAbs_SHELL)
    open_shells = 0
    while shell_exp.More():
        sh = TopoDS.Shell_s(shell_exp.Current())
        if not sh.Closed():
            open_shells += 1
        shell_exp.Next()
    if open_shells > 0:
        issues.append({
            "check_type": "shell_closure",
            "severity": "warning",
            "message": f"{open_shells} open shell(s) detected (may be surface geometry).",
        })

    if not overall_valid:
        edge_exp = TopExp_Explorer(shape, TopAbs_EDGE)
        invalid_edges = 0
        while edge_exp.More():
            if not analyzer.IsValid(edge_exp.Current()):
                invalid_edges += 1
            edge_exp.Next()
        if invalid_edges > 0:
            issues.append({
                "check_type": "edge_validity",
                "severity": "warning",
                "message": f"{invalid_edges} problematic edge(s) detected.",
            })
    return issues


@dataclass
class PrototypeShape:
    mesh_id: str
    step_name: str
    part_no: str
    shape: TopoDS_Shape
    volume_mm3: float
    local_bbox: Optional[tuple[np.ndarray, np.ndarray]]
    color: Optional[list[float]] = None
    geometry_issues: list[dict] = field(default_factory=list)
    brep_features: Optional[PrototypeBrepFeatures] = None


@dataclass
class ParsedStep:
    file_hash: str
    filename: str
    assembly_name: str
    tree: AssemblyNode
    prototypes: dict[str, PrototypeShape] = field(default_factory=dict)
    leaf_instances: list[AssemblyNode] = field(default_factory=list)
    single_part_subassemblies: list[str] = field(default_factory=list)


def compute_file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()[:16]


def parse_step_file(
    step_path: Path,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> ParsedStep:
    """Parse a STEP file via OpenCascade XCAF into an AssemblyNode tree and prototype shapes."""
    if not step_path.exists():
        raise FileNotFoundError(f"STEP file not found: {step_path}")
    if cancel_check and cancel_check():
        raise RuntimeError("STEP import cancelled by user.")

    if progress_cb:
        progress_cb(5.0, "Hashing STEP file")
    file_hash = compute_file_hash(step_path)

    if cancel_check and cancel_check():
        raise RuntimeError("STEP import cancelled by user.")
    if progress_cb:
        progress_cb(10.0, "Reading STEP geometry & XCAF assembly tree")

    Interface_Static.SetCVal_s("xstep.cascade.unit", "MM")
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    reader = STEPCAFControl_Reader()
    reader.SetColorMode(True)
    reader.SetNameMode(True)
    reader.SetLayerMode(True)
    reader.SetGDTMode(True)
    reader.SetViewMode(False)
    reader.SetPropsMode(True)
    reader.SetSHUOMode(False)
    reader.SetMatMode(True)
    if hasattr(reader, "SetMetaMode"):
        reader.SetMetaMode(True)
    if hasattr(reader, "SetProductMetaMode"):
        reader.SetProductMetaMode(True)

    status = reader.ReadFile(str(step_path))
    if status != IFSelect_RetDone:
        raise ValueError(f"Failed to read STEP file '{step_path.name}' (status={status}).")
    if cancel_check and cancel_check():
        raise RuntimeError("STEP import cancelled by user.")

    if not reader.Transfer(doc):
        raise ValueError(f"Failed to transfer STEP XCAF document for '{step_path.name}'.")
    if cancel_check and cancel_check():
        raise RuntimeError("STEP import cancelled by user.")

    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    mat_tool = XCAFDoc_DocumentTool.MaterialTool_s(doc.Main())
    material_catalog = _build_material_catalog(mat_tool)

    roots = TDF_LabelSequence()
    shape_tool.GetFreeShapes(roots)
    if roots.Length() == 0:
        raise ValueError(f"No free shapes found in '{step_path.name}'.")

    prototypes: dict[str, PrototypeShape] = {}
    leaf_instances: list[AssemblyNode] = []
    single_part_subs: list[str] = []
    seen_single_subs: set[str] = set()
    node_counter = 0

    def get_or_create_prototype(ref_lbl: TDF_Label, step_name: str, color: Optional[list[float]]) -> PrototypeShape:
        if cancel_check and cancel_check():
            raise RuntimeError("STEP import cancelled by user.")
        entry = _get_label_entry(ref_lbl)
        if entry not in prototypes:
            shape = shape_tool.GetShape_s(ref_lbl)
            vol, lbox = _shape_volume_and_bbox(shape)
            mesh_id = hashlib.sha1(f"{entry}:{step_name}".encode("utf-8")).hexdigest()[:12]
            prototypes[entry] = PrototypeShape(
                mesh_id=mesh_id,
                step_name=step_name,
                part_no=normalize_part_no(step_name),
                shape=shape,
                volume_mm3=vol,
                local_bbox=lbox,
                color=color,
                geometry_issues=_validate_prototype_shape(shape),
                brep_features=extract_brep_features(shape, mesh_id, volume_mm3=vol, local_bbox=lbox, cache_dir=CACHE_DIR),
            )
        return prototypes[entry]

    def walk(label: TDF_Label, parent_mat: np.ndarray, is_root: bool = False) -> AssemblyNode:
        nonlocal node_counter
        node_counter += 1
        node_id = f"node_{node_counter}"
        inst_name = _get_label_name(label)

        local_loc = shape_tool.GetLocation_s(label)
        world_mat = parent_mat @ _loc_to_matrix(local_loc)

        ref_lbl = TDF_Label()
        if shape_tool.IsReference_s(label):
            shape_tool.GetReferredShape_s(label, ref_lbl)
        else:
            ref_lbl = label

        ref_name = _get_label_name(ref_lbl)
        step_name = ref_name or inst_name
        part_no = normalize_part_no(step_name)
        color = _get_color(color_tool, label, ref_lbl)
        extracted_meta = _extract_label_metadata(label, ref_lbl, material_catalog)

        is_asm = shape_tool.IsAssembly_s(ref_lbl)
        children_nodes: list[AssemblyNode] = []
        if is_asm:
            comps = TDF_LabelSequence()
            shape_tool.GetComponents_s(ref_lbl, comps)
            for idx in range(1, comps.Length() + 1):
                children_nodes.append(walk(comps.Value(idx), world_mat, is_root=False))

        if is_root and not children_nodes:
            node_type = "assembly"
            root_shape = shape_tool.GetShape_s(ref_lbl)
            solids: list[TopoDS_Shape] = []
            exp = TopExp_Explorer(root_shape, TopAbs_SOLID)
            while exp.More():
                solids.append(TopoDS.Solid_s(exp.Current()))
                exp.Next()
            if len(solids) > 1:
                for s_idx, solid in enumerate(solids, start=1):
                    node_counter += 1
                    cid = f"node_{node_counter}"
                    cname = f"{step_name}_{s_idx}"
                    cpart = f"{part_no}-{s_idx}" if part_no else f"Part-{s_idx}"
                    c_vol, c_lbox = _shape_volume_and_bbox(solid)
                    c_mid = hashlib.sha1(f"{_get_label_entry(ref_lbl)}:{s_idx}:{cname}".encode("utf-8")).hexdigest()[:12]
                    prototypes[f"{_get_label_entry(ref_lbl)}_{s_idx}"] = PrototypeShape(
                        mesh_id=c_mid,
                        step_name=cname,
                        part_no=cpart,
                        shape=solid,
                        volume_mm3=c_vol,
                        local_bbox=c_lbox,
                        color=color,
                        geometry_issues=_validate_prototype_shape(solid),
                        brep_features=extract_brep_features(solid, c_mid, volume_mm3=c_vol, local_bbox=c_lbox, cache_dir=CACHE_DIR),
                    )
                    c_node = AssemblyNode(
                        id=cid,
                        instance_name=cname,
                        step_name=cname,
                        part_no=cpart,
                        node_type="part",
                        transform=[round(float(x), 6) for x in world_mat.ravel().tolist()],
                        color=color,
                        volume_mm3=round(c_vol, 3),
                        bbox=_transform_bbox(c_lbox, world_mat),
                        mesh_id=c_mid,
                        extracted_metadata=extracted_meta,
                        children=[],
                    )
                    children_nodes.append(c_node)
                    leaf_instances.append(c_node)
            else:
                node_counter += 1
                cid = f"node_{node_counter}"
                proto = get_or_create_prototype(ref_lbl, step_name, color)
                c_node = AssemblyNode(
                    id=cid,
                    instance_name=inst_name or step_name,
                    step_name=step_name,
                    part_no=part_no,
                    node_type="part",
                    transform=[round(float(x), 6) for x in world_mat.ravel().tolist()],
                    color=color,
                    volume_mm3=round(proto.volume_mm3, 3),
                    bbox=_transform_bbox(proto.local_bbox, world_mat),
                    mesh_id=proto.mesh_id,
                    extracted_metadata=extracted_meta,
                    children=[],
                )
                children_nodes.append(c_node)
                leaf_instances.append(c_node)
        elif is_root:
            node_type = "assembly"
        elif children_nodes:
            node_type = "subassembly"
            if len(children_nodes) == 1 and part_no and part_no not in seen_single_subs:
                seen_single_subs.add(part_no)
                single_part_subs.append(part_no)
        else:
            node_type = "part"

        mesh_id = None
        vol = 0.0
        bbox = None
        if node_type == "part":
            proto = get_or_create_prototype(ref_lbl, step_name, color)
            mesh_id = proto.mesh_id
            vol = proto.volume_mm3
            bbox = _transform_bbox(proto.local_bbox, world_mat)
        elif children_nodes:
            # Aggregate volume & bbox from children
            vol = sum(c.volume_mm3 for c in children_nodes)
            child_boxes = [c.bbox for c in children_nodes if c.bbox is not None]
            if child_boxes:
                bbox = BoundingBox(
                    min=[min(b.min[i] for b in child_boxes) for i in range(3)],
                    max=[max(b.max[i] for b in child_boxes) for i in range(3)],
                )

        node = AssemblyNode(
            id=node_id,
            instance_name=inst_name or step_name,
            step_name=step_name,
            part_no=part_no,
            node_type=node_type,
            transform=[round(float(x), 6) for x in world_mat.ravel().tolist()],
            color=color,
            volume_mm3=round(vol, 3),
            bbox=bbox,
            mesh_id=mesh_id,
            extracted_metadata=extracted_meta,
            children=children_nodes,
        )
        if node_type == "part":
            leaf_instances.append(node)
        return node

    def _split_compound_node(target: AssemblyNode, ref_shape: TopoDS_Shape, entry_key: str) -> list[AssemblyNode]:
        """Split a multi-solid compound part into individual solid part nodes."""
        solids: list[TopoDS_Shape] = []
        exp = TopExp_Explorer(ref_shape, TopAbs_SOLID)
        while exp.More():
            solids.append(TopoDS.Solid_s(exp.Current()))
            exp.Next()
        if len(solids) <= 1:
            return []
        w_mat = np.array(target.transform, dtype=np.float64).reshape(4, 4)
        base_name = target.step_name or target.part_no or "Part"
        base_pno = target.part_no or base_name
        split_nodes: list[AssemblyNode] = []
        for s_idx, solid in enumerate(solids, start=1):
            nonlocal node_counter
            node_counter += 1
            cid = f"node_{node_counter}"
            cname = f"{base_name}_{s_idx}"
            cpart = f"{base_pno}-{s_idx}" if base_pno else f"Part-{s_idx}"
            c_vol, c_lbox = _shape_volume_and_bbox(solid)
            c_mid = hashlib.sha1(f"{entry_key}:{s_idx}:{cname}".encode("utf-8")).hexdigest()[:12]
            prototypes[f"{entry_key}_{s_idx}"] = PrototypeShape(
                mesh_id=c_mid,
                step_name=cname,
                part_no=cpart,
                shape=solid,
                volume_mm3=c_vol,
                local_bbox=c_lbox,
                color=target.color,
                geometry_issues=_validate_prototype_shape(solid),
                brep_features=extract_brep_features(solid, c_mid, volume_mm3=c_vol, local_bbox=c_lbox, cache_dir=CACHE_DIR),
            )
            c_node = AssemblyNode(
                id=cid,
                instance_name=cname,
                step_name=cname,
                part_no=cpart,
                node_type="part",
                transform=target.transform,
                color=target.color,
                volume_mm3=round(c_vol, 3),
                bbox=_transform_bbox(c_lbox, w_mat),
                mesh_id=c_mid,
                extracted_metadata=target.extracted_metadata,
                children=[],
            )
            split_nodes.append(c_node)
        return split_nodes

    def _recompute_root_metrics(root_node: AssemblyNode) -> None:
        root_node.volume_mm3 = round(sum(c.volume_mm3 for c in root_node.children), 3)
        child_boxes = [c.bbox for c in root_node.children if c.bbox is not None]
        if child_boxes:
            root_node.bbox = BoundingBox(
                min=[min(b.min[i] for b in child_boxes) for i in range(3)],
                max=[max(b.max[i] for b in child_boxes) for i in range(3)],
            )

    identity = np.eye(4, dtype=np.float64)
    if roots.Length() == 1:
        tree = walk(roots.Value(1), identity, is_root=True)
        assembly_name = tree.part_no or tree.step_name or step_path.stem
    else:
        children = [walk(roots.Value(i), identity, is_root=False) for i in range(1, roots.Length() + 1)]
        assembly_name = normalize_part_no(step_path.stem) or step_path.stem
        tree = AssemblyNode(
            id="node_0",
            instance_name=assembly_name,
            step_name=assembly_name,
            part_no=assembly_name,
            node_type="assembly",
            transform=[float(x) for x in identity.ravel().tolist()],
            volume_mm3=round(sum(c.volume_mm3 for c in children), 3),
            children=children,
        )
        _recompute_root_metrics(tree)

    # Unwrap redundant single-child wrapper subassemblies (e.g. Root -> Wrapper.STEP -> Actual Parts/Subs)
    while (
        tree.node_type == "assembly"
        and len(tree.children) == 1
        and tree.children[0].node_type == "subassembly"
        and len(tree.children[0].children) > 0
    ):
        wrapper = tree.children[0]
        tree.children = wrapper.children
        _recompute_root_metrics(tree)

    # If the unwrapped tree still holds only a single leaf part whose shape is a multi-solid compound, split it
    if len(tree.children) == 1 and tree.children[0].node_type == "part":
        sole = tree.children[0]
        proto_entry = next((k for k, v in prototypes.items() if v.mesh_id == sole.mesh_id), None)
        if proto_entry is not None:
            split_children = _split_compound_node(sole, prototypes[proto_entry].shape, proto_entry)
            if split_children:
                prototypes.pop(proto_entry, None)
                leaf_instances[:] = [l for l in leaf_instances if l.id != sole.id]
                leaf_instances.extend(split_children)
                tree.children = split_children
                _recompute_root_metrics(tree)

    if progress_cb:
        progress_cb(35.0, f"Parsed {len(leaf_instances)} part instances ({len(prototypes)} unique)")

    assign_instance_paths(tree)

    return ParsedStep(
        file_hash=file_hash,
        filename=step_path.name,
        assembly_name=assembly_name,
        tree=tree,
        prototypes=prototypes,
        leaf_instances=leaf_instances,
        single_part_subassemblies=single_part_subs,
    )


def assign_instance_paths(node: AssemblyNode, parent_path: str = "", occ_idx: int = 0) -> None:
    """Assign deterministic, unique instance_path strings across the assembly tree."""
    seg = node.part_no or node.step_name or node.id
    cur = seg if not parent_path else f"{parent_path}/{seg}#{occ_idx}"
    node.instance_path = cur
    counts: dict[str, int] = {}
    for child in node.children:
        cseg = child.part_no or child.step_name or child.id
        idx = counts.get(cseg, 0)
        counts[cseg] = idx + 1
        assign_instance_paths(child, cur, idx)


def build_top_level_bom(tree: AssemblyNode) -> list[BomLine]:
    """Build top-level BOM where each direct child (part or sub-assembly) counts as 1 line."""
    counts: dict[tuple[str, str, str], dict] = {}
    for child in tree.children:
        ntype = "subassembly" if child.node_type == "subassembly" else "part"
        key = (child.part_no or child.step_name, child.step_name, ntype)
        if key not in counts:
            counts[key] = {
                "part_no": child.part_no or child.step_name,
                "qty": 0,
                "step_name": child.step_name,
                "node_type": ntype,
                "volume_mm3": child.volume_mm3,
            }
        counts[key]["qty"] += 1
    return [BomLine(**v) for v in counts.values()]


def build_flat_bom(leaf_instances: list[AssemblyNode]) -> list[BomLine]:
    """Build flattened BOM across all leaf parts."""
    counts: dict[tuple[str, str], dict] = {}
    for leaf in leaf_instances:
        key = (leaf.part_no or leaf.step_name, leaf.step_name)
        if key not in counts:
            counts[key] = {
                "part_no": leaf.part_no or leaf.step_name,
                "qty": 0,
                "step_name": leaf.step_name,
                "node_type": "part",
                "volume_mm3": leaf.volume_mm3,
            }
        counts[key]["qty"] += 1
    return [BomLine(**v) for v in counts.values()]
