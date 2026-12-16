"""Pure-Python ECMA-363 (U3D) binary writer + mesh quality decimation & size estimator."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Literal

import numpy as np
import trimesh

from .models import AssemblyNode, ImportResult

QualityTier = Literal["low", "medium", "high"]

QUALITY_CONFIG = {
    "low": {"max_tris_per_part": 1200, "voxel_ratio": 0.035},
    "medium": {"max_tris_per_part": 5000, "voxel_ratio": 0.015},
    "high": {"max_tris_per_part": 0, "voxel_ratio": 0.0},
}


def decimate_mesh_to(mesh: trimesh.Trimesh, max_tris: int, max_reduction: float = 0.97) -> trimesh.Trimesh:
    """Thin-wall-guarded quadric mesh decimation to `max_tris` via fast-simplification."""
    if max_tris <= 0 or len(mesh.faces) <= max_tris:
        return mesh

    orig_bounds = mesh.bounds
    orig_spans = np.maximum(0.0, orig_bounds[1] - orig_bounds[0])
    orig_min_thickness = float(np.min(orig_spans))

    try:
        import fast_simplification

        target_reduction = max(0.05, min(max_reduction, 1.0 - (max_tris / float(len(mesh.faces)))))
        verts_in = np.asarray(mesh.vertices, dtype=np.float32)
        faces_in = np.asarray(mesh.faces, dtype=np.int32)
        new_verts, new_faces = fast_simplification.simplify(
            verts_in, faces_in, target_reduction=target_reduction
        )
        if len(new_faces) < 4:
            return mesh
        out = trimesh.Trimesh(vertices=new_verts, faces=new_faces, process=False)
        new_spans = np.maximum(0.0, out.bounds[1] - out.bounds[0])
        new_min_thickness = float(np.min(new_spans))
        if orig_min_thickness > 1e-3 and new_min_thickness < 0.65 * orig_min_thickness:
            # Guard against thin-walled sheet metal collapsing
            return mesh
        return out
    except Exception:
        return mesh


def decimate_mesh(mesh: trimesh.Trimesh, quality: QualityTier) -> trimesh.Trimesh:
    """Thin-wall-guarded quadric mesh decimation for U3D quality tiers."""
    return decimate_mesh_to(mesh, QUALITY_CONFIG[quality]["max_tris_per_part"])


def estimate_3d_pdf_metrics(
    result: ImportResult,
    cache_dir: Path,
    quality: QualityTier = "medium",
) -> dict:
    """Estimate triangle count and compressed 3D PDF size for the selected quality tier."""
    mesh_dir = cache_dir / result.file_hash / "meshes"
    unique_tris = 0
    decimated_tris = 0
    cfg = QUALITY_CONFIG[quality]
    max_tris = cfg["max_tris_per_part"]

    mesh_tri_counts: dict[str, int] = {}
    for mid in result.glb_files:
        p = mesh_dir / f"{mid}.glb"
        if not p.exists():
            continue
        m = trimesh.load(str(p), force="mesh")
        if isinstance(m, trimesh.Trimesh):
            n_f = len(m.faces)
            unique_tris += n_f
            est_f = min(n_f, max_tris) if max_tris > 0 else n_f
            decimated_tris += est_f
            mesh_tri_counts[mid] = est_f

    # Count instanced triangles across tree
    total_inst_tris = 0

    def _walk(node: AssemblyNode):
        nonlocal total_inst_tris
        if node.node_type == "part" and node.mesh_id:
            total_inst_tris += mesh_tri_counts.get(node.mesh_id, 0)
        for c in node.children:
            _walk(c)

    _walk(result.tree)
    # Zlib-compressed U3D averages ~18 bytes per unique triangle + ~50KB overhead
    est_bytes = int(decimated_tris * 18 + 65_000)
    est_mb = round(est_bytes / (1024 * 1024), 2)
    return {
        "quality": quality,
        "unique_triangles": decimated_tris,
        "instanced_triangles": total_inst_tris,
        "estimated_size_mb": max(0.05, est_mb),
        "warning": (
            f"High triangle count ({total_inst_tris:,} tris) — consider Medium or Low quality."
            if total_inst_tris > 300_000
            else None
        ),
    }


class _BitWriter:
    """ECMA-363 LSB-first bitstream writer (Context=0 uncompressed symbols)."""

    def __init__(self):
        self._buf = bytearray()
        self._cur = 0
        self._bit = 0

    def write_bits(self, val: int, count: int) -> None:
        for i in range(count):
            if (val >> i) & 1:
                self._cur |= 1 << self._bit
            self._bit += 1
            if self._bit == 8:
                self._buf.append(self._cur)
                self._cur = 0
                self._bit = 0

    def write_u8(self, v: int) -> None:
        self.write_bits(v & 0xFF, 8)

    def write_u16(self, v: int) -> None:
        self.write_bits(v & 0xFFFF, 16)

    def write_u32(self, v: int) -> None:
        self.write_bits(v & 0xFFFFFFFF, 32)

    def write_f32(self, v: float) -> None:
        b = struct.pack("<f", float(v))
        for byte in b:
            self.write_u8(byte)

    def write_compressed_u32(self, v: int) -> None:
        # Context 0 (uncompressed): 16-bit/32-bit raw value
        self.write_u32(v)

    def write_compressed_u16(self, v: int) -> None:
        self.write_u16(v)

    def write_compressed_u8(self, v: int) -> None:
        self.write_u8(v)

    def align_to_byte(self) -> None:
        if self._bit > 0:
            self._buf.append(self._cur)
            self._cur = 0
            self._bit = 0

    def to_bytes(self) -> bytes:
        self.align_to_byte()
        return bytes(self._buf)


def _u3d_str(s: str) -> bytes:
    enc = s.encode("utf-8", errors="replace")
    if len(enc) > 65535:
        enc = enc[:65535]
    return struct.pack("<H", len(enc)) + enc


def _u3d_block(block_type: int, data: bytes, meta: bytes = b"") -> bytes:
    hdr = struct.pack("<III", block_type, len(data), len(meta))
    pad_data = b"\x00" * ((4 - (len(data) % 4)) % 4)
    pad_meta = b"\x00" * ((4 - (len(meta) % 4)) % 4)
    return hdr + data + pad_data + meta + pad_meta


def _mat4_to_u3d_floats(mat_row_major: list[float]) -> bytes:
    # U3D stores 4x4 matrices in column-major order
    m = np.array(mat_row_major, dtype=np.float32).reshape(4, 4).T
    return struct.pack("<16f", *m.ravel().tolist())


def _node_u3d_name(node: AssemblyNode) -> str:
    base = node.part_no or node.step_name or node.id
    return f"{base} [{node.id}]"


def build_u3d_bytes(
    result: ImportResult,
    cache_dir: Path,
    quality: QualityTier = "medium",
) -> tuple[bytes, dict[str, str]]:
    """
    Build a complete ECMA-363 U3D binary from cached GLB meshes and AssemblyNode tree.
    Returns (u3d_bytes, node_id_to_u3d_name_map).
    """
    mesh_dir = cache_dir / result.file_hash / "meshes"
    meshes: dict[str, trimesh.Trimesh] = {}
    for mid in result.glb_files:
        p = mesh_dir / f"{mid}.glb"
        if p.exists():
            m = trimesh.load(str(p), force="mesh")
            if isinstance(m, trimesh.Trimesh) and len(m.faces) > 0:
                m = decimate_mesh(m, quality)
                m.fix_normals()
                meshes[mid] = m

    if not meshes:
        raise ValueError("No valid meshes available for U3D generation.")

    decl_blocks: list[bytes] = []
    cont_blocks: list[bytes] = []
    node_name_map: dict[str, str] = {}

    # Priority update block
    decl_blocks.append(_u3d_block(0xFFFFFF15, struct.pack("<I", 0)))

    # Default material + shader (light blue #8FA9D0)
    mat_name = "Mat_Default"
    mat_data = (
        _u3d_str(mat_name)
        + struct.pack("<I", 0x3F)
        + struct.pack("<3f", 0.25, 0.30, 0.38)  # Ambient
        + struct.pack("<3f", 0.56, 0.66, 0.82)  # Diffuse (#8FA9D0)
        + struct.pack("<3f", 0.15, 0.15, 0.15)  # Specular
        + struct.pack("<3f", 0.0, 0.0, 0.0)     # Emissive
        + struct.pack("<ff", 0.0, 1.0)          # Reflectivity, Opacity
    )
    decl_blocks.append(_u3d_block(0xFFFFFF54, mat_data))

    shader_name = "Shader_Default"
    shader_data = (
        _u3d_str(shader_name)
        + struct.pack("<IfIIIII", 1, 0.0, 0x0617, 0x0606, 1, 0, 0)
        + _u3d_str(mat_name)
    )
    decl_blocks.append(_u3d_block(0xFFFFFF53, shader_data))

    # Mesh resource declarations + base mesh continuation blocks
    for mid, m in meshes.items():
        res_name = f"Mesh_{mid}"
        verts = np.asarray(m.vertices, dtype=np.float32)
        norms = np.asarray(m.vertex_normals, dtype=np.float32)
        faces = np.asarray(m.faces, dtype=np.int32)
        n_v = len(verts)
        n_f = len(faces)
        n_n = len(norms)

        # CLOD Mesh Declaration (0xFFFFFF31)
        mdecl = bytearray()
        mdecl += _u3d_str(res_name)
        mdecl += struct.pack("<I", 0)  # ChainIndex
        mdecl += struct.pack("<IIIIIIII", 0, n_f, n_v, n_n, 0, 0, 0, 1)  # MaxMeshDesc
        mdecl += struct.pack("<III", 0, 0, 0)  # ShadingDesc
        mdecl += struct.pack("<II", n_v, n_v)  # MinRes, MaxRes (all in base mesh)
        mdecl += struct.pack("<III", 1000, 1000, 1000)  # Quality factors
        mdecl += struct.pack("<5f", 1e-4, 1e-4, 1e-4, 1e-4, 1e-4)  # InverseQuant
        mdecl += struct.pack("<3f", 0.5, 0.5, 0.985)  # ResourceParams
        mdecl += struct.pack("<I", 0)  # BoneCount
        decl_blocks.append(_u3d_block(0xFFFFFF31, bytes(mdecl)))

        # Shading Modifier (0xFFFFFF45) attached to Mesh resource
        smod = (
            _u3d_str(res_name)
            + struct.pack("<III", 1, 1, 1)
            + struct.pack("<I", 1)
            + _u3d_str(shader_name)
        )
        decl_blocks.append(_u3d_block(0xFFFFFF45, smod))

        # Base Mesh Continuation Block (0xFFFFFF3B)
        bw = _BitWriter()
        bw.write_u32(0)  # ChainIndex
        bw.write_u32(n_f)
        bw.write_u32(n_v)
        bw.write_u32(n_n)
        bw.write_u32(0)  # DiffuseColorCount
        bw.write_u32(0)  # SpecularColorCount
        bw.write_u32(0)  # TexCoordCount
        for v in verts:
            bw.write_f32(v[0]); bw.write_f32(v[1]); bw.write_f32(v[2])
        for n in norms:
            bw.write_f32(n[0]); bw.write_f32(n[1]); bw.write_f32(n[2])
        for f in faces:
            bw.write_compressed_u32(0)  # ShadingID
            for vi in f:
                bw.write_compressed_u32(int(vi))  # PosIdx
                bw.write_compressed_u32(int(vi))  # NormIdx
        cont_data = _u3d_str(res_name) + bw.to_bytes()
        cont_blocks.append(_u3d_block(0xFFFFFF3B, cont_data))

    # Walk AssemblyNode tree -> GroupNode / ModelNode hierarchy
    identity = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]

    def _emit_node(node: AssemblyNode, parent_name: str, is_root: bool = False):
        uname = _node_u3d_name(node)
        node_name_map[node.id] = uname
        if node.node_type in ("assembly", "subassembly"):
            # GroupNode (0xFFFFFF21) — leaf transforms are already world-space, so group uses identity
            gdata = (
                _u3d_str(uname)
                + struct.pack("<I", 1)
                + _u3d_str(parent_name)
                + _mat4_to_u3d_floats(identity)
            )
            decl_blocks.append(_u3d_block(0xFFFFFF21, gdata))
            for child in node.children:
                _emit_node(child, uname, is_root=False)
        elif node.node_type == "part" and node.mesh_id in meshes:
            # ModelNode (0xFFFFFF22)
            mdata = (
                _u3d_str(uname)
                + struct.pack("<I", 1)
                + _u3d_str(parent_name)
                + _mat4_to_u3d_floats(node.transform)
                + _u3d_str(f"Mesh_{node.mesh_id}")
                + struct.pack("<I", 3)  # Visibility: front + back
            )
            decl_blocks.append(_u3d_block(0xFFFFFF22, mdata))

    _emit_node(result.tree, "", is_root=True)

    decl_bytes = b"".join(decl_blocks)
    cont_bytes = b"".join(cont_blocks)

    # Header block (0x00443355)
    # 24-byte header + 12-byte block header = 36 bytes
    decl_size = 36 + len(decl_bytes)
    total_size = decl_size + len(cont_bytes)
    hdr_payload = struct.pack("<HHIIQI", 0, 0, 0, decl_size, total_size, 106)
    hdr_block = _u3d_block(0x00443355, hdr_payload)

    return hdr_block + decl_bytes + cont_bytes, node_name_map
