"""OpenCascade BRepMesh tessellation -> trimesh GLB export with file-hash cache."""

from __future__ import annotations

import os
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import trimesh
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from .step_parser import PrototypeShape


def _tessellate_shape_to_trimesh(
    proto: PrototypeShape,
    linear_deflection: float = 0.5,
    angular_deflection: float = 0.35,
) -> Optional[trimesh.Trimesh]:
    shape = proto.shape
    if shape.IsNull():
        return None

    # Adaptive deflection for very small or very large parts
    if proto.local_bbox is not None:
        diag = float(np.linalg.norm(proto.local_bbox[1] - proto.local_bbox[0]))
        if diag > 0:
            linear_deflection = max(0.05, min(2.0, diag * 0.002))

    BRepMesh_IncrementalMesh(shape, linear_deflection, False, angular_deflection, True)

    vertices_list: list[np.ndarray] = []
    faces_list: list[np.ndarray] = []
    vert_offset = 0

    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face_s(exp.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is not None and tri.NbNodes() > 0 and tri.NbTriangles() > 0:
            trsf = loc.Transformation()
            nb_nodes = tri.NbNodes()
            pts = np.empty((nb_nodes, 3), dtype=np.float32)
            for i in range(1, nb_nodes + 1):
                p = tri.Node(i).Transformed(trsf)
                pts[i - 1, 0] = p.X()
                pts[i - 1, 1] = p.Y()
                pts[i - 1, 2] = p.Z()

            nb_tris = tri.NbTriangles()
            tris = np.empty((nb_tris, 3), dtype=np.int32)
            reversed_face = face.Orientation() == TopAbs_REVERSED
            for i in range(1, nb_tris + 1):
                t = tri.Triangle(i)
                n1, n2, n3 = t.Get()
                if reversed_face:
                    tris[i - 1] = [n1 - 1 + vert_offset, n3 - 1 + vert_offset, n2 - 1 + vert_offset]
                else:
                    tris[i - 1] = [n1 - 1 + vert_offset, n2 - 1 + vert_offset, n3 - 1 + vert_offset]

            vertices_list.append(pts)
            faces_list.append(tris)
            vert_offset += nb_nodes
        exp.Next()

    if not vertices_list:
        return None

    verts = np.vstack(vertices_list)
    faces = np.vstack(faces_list)
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    if proto.color:
        rgba = [int(c * 255) for c in proto.color] + [255]
        mesh.visual.face_colors = np.tile(rgba, (len(faces), 1))
    return mesh


def export_prototypes_to_glb(
    prototypes: dict[str, PrototypeShape],
    cache_dir: Path,
    file_hash: str,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict[str, str]:
    """Tessellate unique prototype shapes in parallel and export GLBs atomically into cache/<hash>/meshes/."""
    mesh_dir = cache_dir / file_hash / "meshes"
    mesh_dir.mkdir(parents=True, exist_ok=True)

    glb_map: dict[str, str] = {}
    items = list(prototypes.values())
    total = max(1, len(items))

    def _work(proto: PrototypeShape) -> tuple[str, bool]:
        if cancel_check and cancel_check():
            raise RuntimeError("STEP import cancelled by user.")
        glb_path = mesh_dir / f"{proto.mesh_id}.glb"
        if not glb_path.exists():
            mesh = _tessellate_shape_to_trimesh(proto)
            if mesh is not None:
                tmp_glb = mesh_dir / f".{proto.mesh_id}.{uuid.uuid4().hex[:8]}.glb"
                try:
                    mesh.export(str(tmp_glb), file_type="glb")
                    os.replace(tmp_glb, glb_path)
                finally:
                    if tmp_glb.exists():
                        tmp_glb.unlink(missing_ok=True)
        return proto.mesh_id, glb_path.exists()

    done_cnt = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_work, p) for p in items]
        for fut in as_completed(futures):
            if cancel_check and cancel_check():
                for pending in futures:
                    pending.cancel()
                raise RuntimeError("STEP import cancelled by user.")
            mid, ok = fut.result()
            if ok:
                glb_map[mid] = f"/api/cache/{file_hash}/meshes/{mid}.glb"
            done_cnt += 1
            if progress_cb and (done_cnt % 5 == 0 or done_cnt == total):
                pct = 40.0 + 45.0 * (done_cnt / total)
                progress_cb(pct, f"Tessellated {done_cnt}/{total} unique parts")

    return glb_map
