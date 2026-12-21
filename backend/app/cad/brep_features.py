"""Prototype-cached B-Rep face and feature analysis (unit-normalized to mm)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Literal, Optional

import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp, BRepGProp_Face
from OCP.BRepTools import BRepTools
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import (
    GeomAbs_Cone,
    GeomAbs_Cylinder,
    GeomAbs_Plane,
    GeomAbs_Sphere,
    GeomAbs_Torus,
)
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from OCP.TopoDS import TopoDS, TopoDS_Shape
from OCP.gp import gp_Pnt, gp_Vec
from pydantic import BaseModel, Field

from ..core.config import CACHE_DIR
from ..core.io_utils import atomic_write_text
from ..core.runtime import main_attr

BREP_FEATURES_VERSION = 1
_CACHE_LOCK = threading.RLock()
_MEMORY_CACHE: dict[tuple[str, float], PrototypeBrepFeatures] = {}


class CylindricalFeature(BaseModel):
    radius_mm: float
    axis_dir: list[float]
    origin_mm: list[float]
    axial_extent_mm: float = 0.0
    area_mm2: float = 0.0
    surface_sense: Literal["internal", "external", "unknown"] = "unknown"
    through_hole: Optional[bool] = None
    adjacent_face_count: int = 0


class PlanarFeature(BaseModel):
    normal: list[float]
    origin_mm: list[float]
    area_mm2: float = 0.0
    offset_mm: float = 0.0


class PrototypeBrepFeatures(BaseModel):
    schema_version: int = BREP_FEATURES_VERSION
    mesh_id: str
    surface_area_mm2: float = 0.0
    volume_mm3: float = 0.0
    face_counts: dict[str, int] = Field(default_factory=dict)
    cylinders: list[CylindricalFeature] = Field(default_factory=list)
    planes: list[PlanarFeature] = Field(default_factory=list)
    principal_inertia: list[float] = Field(default_factory=list)
    hole_diameters_mm: list[float] = Field(default_factory=list)


def clear_brep_feature_cache() -> None:
    """Clear in-memory prototype B-Rep feature cache (for tests)."""
    with _CACHE_LOCK:
        _MEMORY_CACHE.clear()


def get_cached_brep_features(
    mesh_id: Optional[str],
    cache_dir: Optional[Path] = None,
) -> Optional[PrototypeBrepFeatures]:
    """Return cached PrototypeBrepFeatures for `mesh_id` from memory or disk cache."""
    if not mesh_id:
        return None
    with _CACHE_LOCK:
        for (mid, _), feat in _MEMORY_CACHE.items():
            if mid == mesh_id:
                return feat

    eff_cache_dir = cache_dir if cache_dir is not None else main_attr("CACHE_DIR", CACHE_DIR)
    if eff_cache_dir is not None:
        disk_path = Path(eff_cache_dir) / "brep_features" / f"{mesh_id}.json"
        if disk_path.exists():
            try:
                loaded = PrototypeBrepFeatures.model_validate_json(disk_path.read_text(encoding="utf-8"))
                if loaded.schema_version == BREP_FEATURES_VERSION:
                    with _CACHE_LOCK:
                        _MEMORY_CACHE[(mesh_id, 1.0)] = loaded
                    return loaded
            except Exception:
                pass
    return None


def _normal_transform_matrix(mat4: np.ndarray) -> np.ndarray:
    """Return 3x3 normal matrix: rotation for rigid transforms, inverse-transpose for general affine."""
    rot = mat4[:3, :3]
    if float(np.linalg.norm(rot.T @ rot - np.eye(3))) <= 1e-3:
        return rot
    try:
        return np.linalg.inv(rot).T
    except np.linalg.LinAlgError:
        return rot


def _line_distance(p1: np.ndarray, d1: np.ndarray, p2: np.ndarray, d2: np.ndarray) -> float:
    """Shortest Euclidean distance between two infinite 3D lines."""
    cross = np.cross(d1, d2)
    cn = float(np.linalg.norm(cross))
    diff = p2 - p1
    if cn > 1e-6:
        return float(abs(np.dot(diff, cross)) / cn)
    # Parallel lines
    perp = diff - float(np.dot(diff, d1)) * d1
    return float(np.linalg.norm(perp))


def infer_pair_mate_evidence(
    feat_a: PrototypeBrepFeatures,
    transform_a: list[float],
    feat_b: PrototypeBrepFeatures,
    transform_b: list[float],
    *,
    fit_tol_mm: float = 0.5,
) -> dict:
    """
    Evaluate coaxial cylindrical and opposing planar mate evidence between two spatially adjacent instances.
    Uses proper normal transforms (inverse-transpose for general affine) and returns evidence tags + score.
    """
    ma = np.asarray(transform_a, dtype=np.float64).reshape(4, 4)
    mb = np.asarray(transform_b, dtype=np.float64).reshape(4, 4)
    na_mat = _normal_transform_matrix(ma)
    nb_mat = _normal_transform_matrix(mb)
    tol = max(0.1, float(fit_tol_mm))

    evidence: list[str] = []
    coaxial_match = False
    coaxial_int_ext = False
    planar_match = False
    best_axis: Optional[list[float]] = None
    candidate_axes: list[list[float]] = []

    def _add_candidate_axis(vec: np.ndarray) -> None:
        nrm = float(np.linalg.norm(vec))
        if nrm < 1e-9:
            return
        u = vec / nrm
        for existing in candidate_axes:
            if abs(float(np.dot(u, np.asarray(existing, dtype=np.float64)))) > 0.995:
                return
        candidate_axes.append([round(float(v), 4) for v in u])

    # 1. Coaxial cylindrical mate check
    for ca in feat_a.cylinders[:32]:
        da = ma[:3, :3] @ np.asarray(ca.axis_dir, dtype=np.float64)
        da_n = float(np.linalg.norm(da))
        if da_n < 1e-9:
            continue
        da = da / da_n
        oa = ma[:3, :3] @ np.asarray(ca.origin_mm, dtype=np.float64) + ma[:3, 3]
        for cb in feat_b.cylinders[:32]:
            db = mb[:3, :3] @ np.asarray(cb.axis_dir, dtype=np.float64)
            db_n = float(np.linalg.norm(db))
            if db_n < 1e-9:
                continue
            db = db / db_n
            if abs(float(np.dot(da, db))) < 0.998:
                continue
            ob = mb[:3, :3] @ np.asarray(cb.origin_mm, dtype=np.float64) + mb[:3, 3]
            axis_dist = _line_distance(oa, da, ob, db)
            if axis_dist > tol:
                continue
            r_min = min(ca.radius_mm, cb.radius_mm)
            if abs(ca.radius_mm - cb.radius_mm) > max(tol, 0.25 * max(r_min, 0.5)):
                continue
            coaxial_match = True
            best_axis = [round(float(v), 4) for v in da]
            _add_candidate_axis(da)
            if {ca.surface_sense, cb.surface_sense} == {"internal", "external"}:
                coaxial_int_ext = True
            break
        if coaxial_int_ext:
            break

    if coaxial_match:
        evidence.append("coaxial_cylinder_match")
    if coaxial_int_ext:
        evidence.append("coaxial_internal_external")

    # 2. Opposing planar mate check
    for pa in feat_a.planes[:24]:
        if pa.area_mm2 < 1.0:
            continue
        na = na_mat @ np.asarray(pa.normal, dtype=np.float64)
        na_n = float(np.linalg.norm(na))
        if na_n < 1e-9:
            continue
        na = na / na_n
        oa = ma[:3, :3] @ np.asarray(pa.origin_mm, dtype=np.float64) + ma[:3, 3]
        for pb in feat_b.planes[:24]:
            if pb.area_mm2 < 1.0:
                continue
            nb = nb_mat @ np.asarray(pb.normal, dtype=np.float64)
            nb_n = float(np.linalg.norm(nb))
            if nb_n < 1e-9:
                continue
            nb = nb / nb_n
            if float(np.dot(na, nb)) > -0.995:
                continue
            ob = mb[:3, :3] @ np.asarray(pb.origin_mm, dtype=np.float64) + mb[:3, 3]
            sep = abs(float(np.dot(ob - oa, na)))
            if sep <= tol:
                planar_match = True
                _add_candidate_axis(na)
                break
        if planar_match:
            break

    if planar_match:
        evidence.append("opposing_planar_face")

    score = 0.0
    if coaxial_int_ext:
        score += 0.55
    elif coaxial_match:
        score += 0.35
    if planar_match:
        score += 0.30

    return {
        "coaxial": coaxial_match,
        "coaxial_internal_external": coaxial_int_ext,
        "planar_mate": planar_match,
        "axis": best_axis,
        "candidate_axes": candidate_axes,
        "evidence": evidence,
        "score": round(min(0.95, score), 3),
    }


def compute_shape_fingerprint(
    features: PrototypeBrepFeatures,
    local_bbox: Optional[tuple[np.ndarray, np.ndarray]] = None,
) -> dict:
    """Compute a transform-invariant geometric fingerprint for prototype similarity retrieval."""
    sorted_dims: list[float] = []
    if local_bbox is not None:
        span = np.abs(np.asarray(local_bbox[1], dtype=np.float64) - np.asarray(local_bbox[0], dtype=np.float64))
        sorted_dims = [round(float(v), 4) for v in sorted(span.tolist())]

    total_faces = max(1, sum(int(v) for v in features.face_counts.values()))
    face_hist = {
        k: round(float(features.face_counts.get(k, 0)) / total_faces, 4)
        for k in ("plane", "cylinder", "cone", "torus", "sphere", "other")
    }

    inertia_ratios: list[float] = []
    if features.principal_inertia and features.principal_inertia[0] > 1e-9:
        i0 = float(features.principal_inertia[0])
        inertia_ratios = [round(float(v) / i0, 4) for v in features.principal_inertia[:3]]

    hole_count = sum(1 for c in features.cylinders if c.surface_sense == "internal")
    return {
        "mesh_id": features.mesh_id,
        "sorted_bbox_mm": sorted_dims,
        "volume_mm3": round(float(features.volume_mm3), 3),
        "surface_area_mm2": round(float(features.surface_area_mm2), 3),
        "face_hist": face_hist,
        "hole_count": hole_count,
        "hole_diameters_mm": list(features.hole_diameters_mm),
        "inertia_ratios": inertia_ratios,
    }


def _has_closed_solid(shape: TopoDS_Shape) -> bool:
    solid_exp = TopExp_Explorer(shape, TopAbs_SOLID)
    if solid_exp.More():
        return True
    shell_exp = TopExp_Explorer(shape, TopAbs_SHELL)
    while shell_exp.More():
        if TopoDS.Shell_s(shell_exp.Current()).Closed():
            return True
        shell_exp.Next()
    return False


def _face_adjacency_counts(shape: TopoDS_Shape) -> dict[int, int]:
    """Count distinct adjacent faces per face hash via shared edges."""
    counts: dict[int, int] = {}
    try:
        edge_to_faces = TopTools_IndexedDataMapOfShapeListOfShape()
        TopExp.MapShapesAndAncestors_s(shape, TopAbs_EDGE, TopAbs_FACE, edge_to_faces)
        face_neighbors: dict[int, set[int]] = {}
        for idx in range(1, edge_to_faces.Extent() + 1):
            flist = edge_to_faces.FindFromIndex(idx)
            f_hashes = []
            it = flist.begin()
            while it != flist.end():
                f_hashes.append(it.Value().HashCode(2_147_483_647))
                it.Next()
            for fh in f_hashes:
                s = face_neighbors.setdefault(fh, set())
                for other in f_hashes:
                    if other != fh:
                        s.add(other)
        counts = {fh: len(nbs) for fh, nbs in face_neighbors.items()}
    except Exception:
        pass
    return counts


def extract_brep_features(
    shape: TopoDS_Shape,
    mesh_id: str,
    *,
    volume_mm3: float = 0.0,
    local_bbox: Optional[tuple[np.ndarray, np.ndarray]] = None,
    unit_scale_to_mm: float = 1.0,
    cache_dir: Optional[Path] = None,
) -> PrototypeBrepFeatures:
    """
    Extract unit-normalized (mm) B-Rep surface and topological features once per unique `mesh_id`.
    Does not mutate `shape`.
    """
    scale = float(unit_scale_to_mm) if unit_scale_to_mm > 0 else 1.0
    cache_key = (mesh_id, round(scale, 6))
    with _CACHE_LOCK:
        cached = _MEMORY_CACHE.get(cache_key)
        if cached is not None:
            return cached

    disk_path: Optional[Path] = None
    if cache_dir is not None:
        disk_path = Path(cache_dir) / "brep_features" / f"{mesh_id}.json"
        if disk_path.exists():
            try:
                loaded = PrototypeBrepFeatures.model_validate_json(disk_path.read_text(encoding="utf-8"))
                if loaded.schema_version == BREP_FEATURES_VERSION:
                    with _CACHE_LOCK:
                        _MEMORY_CACHE[cache_key] = loaded
                    return loaded
            except Exception:
                pass

    face_counts = {
        "plane": 0,
        "cylinder": 0,
        "cone": 0,
        "torus": 0,
        "sphere": 0,
        "other": 0,
    }
    cylinders: list[CylindricalFeature] = []
    planes: list[PlanarFeature] = []
    total_area_mm2 = 0.0

    if shape.IsNull():
        res = PrototypeBrepFeatures(mesh_id=mesh_id, volume_mm3=round(float(volume_mm3), 3), face_counts=face_counts)
        with _CACHE_LOCK:
            _MEMORY_CACHE[cache_key] = res
        return res

    is_closed = _has_closed_solid(shape)
    adj_counts = _face_adjacency_counts(shape)
    area_scale = scale * scale

    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        s_props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, s_props)
        f_area = max(0.0, float(s_props.Mass())) * area_scale
        total_area_mm2 += f_area

        surf = BRepAdaptor_Surface(face)
        stype = surf.GetType()
        if stype == GeomAbs_Plane:
            face_counts["plane"] += 1
            pln = surf.Plane()
            ax = pln.Axis()
            d = ax.Direction()
            loc = ax.Location()
            n_vec = np.array([d.X(), d.Y(), d.Z()], dtype=np.float64)
            # Flip normal if face is reversed relative to underlying plane
            try:
                u1, u2, v1, v2 = BRepTools.UVBounds_s(face)
                pnt = gp_Pnt()
                norm_v = gp_Vec()
                BRepGProp_Face(face).Normal(0.5 * (u1 + u2), 0.5 * (v1 + v2), pnt, norm_v)
                mag = norm_v.Magnitude()
                if mag > 1e-9:
                    n_vec = np.array([norm_v.X() / mag, norm_v.Y() / mag, norm_v.Z() / mag], dtype=np.float64)
            except Exception:
                pass
            orig = np.array([loc.X() * scale, loc.Y() * scale, loc.Z() * scale], dtype=np.float64)
            offset = float(np.dot(n_vec, orig))
            planes.append(
                PlanarFeature(
                    normal=[round(float(v), 6) for v in n_vec],
                    origin_mm=[round(float(v), 4) for v in orig],
                    area_mm2=round(f_area, 4),
                    offset_mm=round(offset, 4),
                )
            )
        elif stype == GeomAbs_Cylinder:
            face_counts["cylinder"] += 1
            cyl = surf.Cylinder()
            radius_mm = float(cyl.Radius()) * scale
            ax = cyl.Axis()
            d = ax.Direction()
            loc = ax.Location()
            axis_dir = np.array([d.X(), d.Y(), d.Z()], dtype=np.float64)
            axis_norm = float(np.linalg.norm(axis_dir))
            if axis_norm > 1e-9:
                axis_dir = axis_dir / axis_norm
            origin_mm = np.array([loc.X() * scale, loc.Y() * scale, loc.Z() * scale], dtype=np.float64)

            try:
                u1, u2, v1, v2 = BRepTools.UVBounds_s(face)
                axial_extent_mm = abs(float(v2 - v1)) * scale
                pnt = gp_Pnt()
                norm_v = gp_Vec()
                BRepGProp_Face(face).Normal(0.5 * (u1 + u2), 0.5 * (v1 + v2), pnt, norm_v)
                p_mm = np.array([pnt.X() * scale, pnt.Y() * scale, pnt.Z() * scale], dtype=np.float64)
                n_vec = np.array([norm_v.X(), norm_v.Y(), norm_v.Z()], dtype=np.float64)
                delta = p_mm - origin_mm
                radial = delta - float(np.dot(delta, axis_dir)) * axis_dir
                dot_val = float(np.dot(radial, n_vec))
                if is_closed and abs(dot_val) > 1e-9:
                    sense: Literal["internal", "external", "unknown"] = "external" if dot_val > 0 else "internal"
                else:
                    sense = "unknown"
            except Exception:
                axial_extent_mm = 0.0
                sense = "unknown"

            through_hole: Optional[bool] = None
            if sense == "internal" and local_bbox is not None and axial_extent_mm > 1e-6:
                bmin = local_bbox[0] * scale
                bmax = local_bbox[1] * scale
                span_along_axis = float(np.sum(np.abs(axis_dir) * (bmax - bmin)))
                if span_along_axis > 1e-6:
                    through_hole = axial_extent_mm >= 0.95 * span_along_axis

            try:
                fh = face.HashCode(2_147_483_647)
                adj_n = int(adj_counts.get(fh, 0))
            except Exception:
                adj_n = 0

            cylinders.append(
                CylindricalFeature(
                    radius_mm=round(radius_mm, 4),
                    axis_dir=[round(float(v), 6) for v in axis_dir],
                    origin_mm=[round(float(v), 4) for v in origin_mm],
                    axial_extent_mm=round(axial_extent_mm, 4),
                    area_mm2=round(f_area, 4),
                    surface_sense=sense,
                    through_hole=through_hole,
                    adjacent_face_count=adj_n,
                )
            )
        elif stype == GeomAbs_Cone:
            face_counts["cone"] += 1
        elif stype == GeomAbs_Torus:
            face_counts["torus"] += 1
        elif stype == GeomAbs_Sphere:
            face_counts["sphere"] += 1
        else:
            face_counts["other"] += 1

        exp.Next()

    # Principal inertia moments (sorted descending, scale^5 for volume*length^2)
    principal_inertia: list[float] = []
    try:
        v_props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, v_props, 0.01, False, True)
        i1, i2, i3 = v_props.PrincipalProperties().Moments()
        s5 = scale ** 5
        principal_inertia = sorted([round(float(i1) * s5, 3), round(float(i2) * s5, 3), round(float(i3) * s5, 3)], reverse=True)
    except Exception:
        principal_inertia = []

    hole_diams = sorted({round(2.0 * c.radius_mm, 3) for c in cylinders if c.surface_sense == "internal"})
    # Keep top planes sorted by area to bound payload size on huge parts
    planes.sort(key=lambda p: p.area_mm2, reverse=True)
    cylinders.sort(key=lambda c: c.area_mm2, reverse=True)

    res = PrototypeBrepFeatures(
        mesh_id=mesh_id,
        surface_area_mm2=round(total_area_mm2, 3),
        volume_mm3=round(float(volume_mm3) * (scale ** 3), 3),
        face_counts=face_counts,
        cylinders=cylinders[:128],
        planes=planes[:128],
        principal_inertia=principal_inertia,
        hole_diameters_mm=hole_diams,
    )
    with _CACHE_LOCK:
        _MEMORY_CACHE[cache_key] = res
    if disk_path is not None:
        try:
            disk_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(disk_path, res.model_dump_json(indent=2))
        except Exception:
            pass
    return res
