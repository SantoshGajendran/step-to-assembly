"""A3 landscape vector PDF, PNG, and BOM CSV/XLSX exporters."""

from __future__ import annotations

import base64
import csv
import io
import json
import zipfile
from datetime import date
from pathlib import Path
from typing import Callable, Literal, Optional

import fitz
import numpy as np
import openpyxl
import trimesh
from openpyxl.styles import Font, PatternFill
from playwright.sync_api import sync_playwright

from .models import AssemblyNode, ImportResult


def _collect_leaves(node: AssemblyNode) -> list[AssemblyNode]:
    if node.node_type == "part":
        return [node]
    out: list[AssemblyNode] = []
    for c in node.children:
        out.extend(_collect_leaves(c))
    return out


def _translate_matrix(mat_list: list[float], dx: float, dy: float, dz: float) -> list[float]:
    m = np.array(mat_list, dtype=np.float64).reshape(4, 4)
    m[0, 3] += dx
    m[1, 3] += dy
    m[2, 3] += dz
    return m.ravel().tolist()


def _resolve_steps_for_export(
    result: ImportResult,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
):
    """Return (active_steps, source_label) for PDF export."""
    if (
        sequence_source == "recorded"
        and result.recorded_sequence is not None
        and len(result.recorded_sequence.steps) > 0
    ):
        from .models import AssemblyStep, BomLine

        resolved: list[AssemblyStep] = []
        for idx, st in enumerate(result.recorded_sequence.steps, start=1):
            bom_counts: dict[tuple[str, str], dict] = {}
            for p in st.parts:
                key = (p.part_no, p.step_name)
                if key not in bom_counts:
                    bom_counts[key] = {
                        "part_no": p.part_no,
                        "qty": 0,
                        "step_name": p.step_name,
                        "node_type": "subassembly" if p.node_type == "subassembly" else "part",
                        "volume_mm3": 0.0,
                    }
                bom_counts[key]["qty"] += 1
            title = (st.title or "").strip()
            if not title:
                pns = ", ".join(list(dict.fromkeys(p.part_no for p in st.parts))[:3])
                title = f"Step {idx} - {pns or 'Assembly'}"
            resolved.append(
                AssemblyStep(
                    step_number=idx,
                    title=title,
                    notes=st.notes or f"PRELIMINARY: Install {', '.join(k[0] for k in bom_counts)}.",
                    bom=[BomLine(**v) for v in bom_counts.values()],
                    parts=st.parts,
                )
            )
        return resolved, "My clicked sequence"
    return result.steps, "Automatic"


def build_sheet_specs(
    result: ImportResult,
    lock_camera: bool = False,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
) -> list[dict]:
    """Build ordered sheet specification dicts (Overview, Sub-assemblies, Steps, Rear view)."""
    all_leaves = _collect_leaves(result.tree)
    leaf_by_id = {l.id: l for l in all_leaves}
    today_str = date.today().isoformat()
    active_steps, _ = _resolve_steps_for_export(result, sequence_source)

    total_sheets = 1 + len(result.subassemblies) + len(active_steps) + 1
    specs: list[dict] = []

    # Sheet 1: Overview — order top-level BOM by installation sequence
    bom_by_key = {(b.part_no, b.step_name): b for b in result.top_level_bom}
    ordered_bom = []
    seen_bom_keys = set()
    for st in active_steps:
        for sp in st.parts:
            k = (sp.part_no, sp.step_name)
            if k in bom_by_key and k not in seen_bom_keys:
                seen_bom_keys.add(k)
                ordered_bom.append(bom_by_key[k])
    for b in result.top_level_bom:
        k = (b.part_no, b.step_name)
        if k not in seen_bom_keys:
            seen_bom_keys.add(k)
            ordered_bom.append(b)

    overview_notes = [
        f"Build order: sub-assemblies (sheets 2-{1 + len(result.subassemblies)}), then main steps 1-{len(active_steps)}."
    ]
    if result.checks.single_part_subassemblies:
        overview_notes.append(
            "Single-part sub-assemblies (no exploded sheet): "
            + ", ".join(result.checks.single_part_subassemblies)
            + "."
        )
    for d in result.checks.duplicates:
        overview_notes.append(d.message)

    specs.append(
        {
            "sheet_num": 1,
            "total_sheets": total_sheets,
            "title": f"{result.assembly_name} - Assembly Overview",
            "subtitle": "Top-level bill of materials (sub-assemblies count as one line)",
            "assembly_name": result.assembly_name,
            "filename": result.filename,
            "date_str": today_str,
            "units": result.units,
            "bom": [b.model_dump() for b in ordered_bom],
            "notes": overview_notes,
            "fixed_quadrant": 0,
            "auto_quadrant": False,
            "instances": [
                {
                    "mesh_id": l.mesh_id,
                    "transform": l.transform,
                    "role": "overview",
                    "label_id": 0,
                    "part_no": l.part_no,
                }
                for l in all_leaves
                if l.mesh_id
            ],
            "arrows": [],
        }
    )

    # Sheets 2..k: Multi-part sub-assemblies
    sheet_idx = 2
    for sub in result.subassemblies:
        sub_instances = []
        sub_arrows = []
        label_counter = 1
        for sp in sub.parts:
            leaf = leaf_by_id.get(sp.node_id)
            if not leaf or not leaf.mesh_id:
                continue
            if sp.is_base:
                tr = leaf.transform
                role = "overview"  # light blue
            else:
                dx, dy, dz = (v * sp.explode_dist * 0.85 for v in sp.explode_dir)
                tr = _translate_matrix(leaf.transform, dx, dy, dz)
                role = "new"  # blue
                if leaf.bbox:
                    c = [0.5 * (leaf.bbox.min[i] + leaf.bbox.max[i]) for i in range(3)]
                    sub_arrows.append(
                        {"start": [c[0] + dx, c[1] + dy, c[2] + dz], "end": c}
                    )
            sub_instances.append(
                {
                    "mesh_id": leaf.mesh_id,
                    "transform": tr,
                    "role": role,
                    "label_id": label_counter,
                    "part_no": sp.part_no,
                }
            )
            label_counter += 1

        specs.append(
            {
                "sheet_num": sheet_idx,
                "total_sheets": total_sheets,
                "title": f"Sub-assembly {sub.part_no}",
                "subtitle": f"STEP name: {sub.step_name}  |  quantity per {result.assembly_name}: {sub.qty_per_top_level}",
                "assembly_name": result.assembly_name,
                "filename": result.filename,
                "date_str": today_str,
                "units": result.units,
                "bom": [b.model_dump() for b in sub.bom],
                "notes": sub.notes,
                "fixed_quadrant": 0,
                "auto_quadrant": not lock_camera,
                "instances": sub_instances,
                "arrows": sub_arrows,
            }
        )
        sheet_idx += 1

    # Main Steps 1..M
    prev_leaf_ids: set[str] = set()
    for step in active_steps:
        step_instances = []
        step_arrows = []
        new_leaf_map = {}
        label_counter = 1

        # Group by unique part_no installation order so identical parts align & later parts sit higher
        part_ranks: dict[str, int] = {}
        for sp in step.parts:
            if sp.part_no not in part_ranks:
                part_ranks[sp.part_no] = len(part_ranks)

        for p_idx, sp in enumerate(step.parts):
            rdir = list(sp.remove_dir)
            # Ensure vertical moves explode upward (+Y) so install arrows point top-to-down (-Y)
            if rdir[1] < -0.25:
                rdir = [rdir[0], abs(rdir[1]), rdir[2]]
            rank = part_ranks[sp.part_no]
            stagger_mult = 0.0 if (step.step_number == 1 and rank == 0) else (0.55 + 0.55 * (rank - (1 if step.step_number == 1 else 0)))
            eff_dist = sp.explode_dist * stagger_mult
            dx, dy, dz = (v * eff_dist for v in rdir)
            c = sp.center
            if eff_dist > 10.0:
                step_arrows.append({"start": [c[0] + dx, c[1] + dy, c[2] + dz], "end": c})
            lid_id = label_counter
            label_counter += 1
            for lid in sp.leaf_ids:
                new_leaf_map[lid] = (sp, (dx, dy, dz), lid_id)

        for l in all_leaves:
            if not l.mesh_id:
                continue
            if l.id in new_leaf_map:
                sp, (dx, dy, dz), lid_id = new_leaf_map[l.id]
                step_instances.append(
                    {
                        "mesh_id": l.mesh_id,
                        "transform": _translate_matrix(l.transform, dx, dy, dz),
                        "role": "new",
                        "label_id": lid_id,
                        "part_no": sp.part_no,
                    }
                )
            elif l.id in prev_leaf_ids:
                step_instances.append(
                    {
                        "mesh_id": l.mesh_id,
                        "transform": l.transform,
                        "role": "prev",
                        "label_id": 0,
                        "part_no": l.part_no,
                    }
                )

        specs.append(
            {
                "sheet_num": sheet_idx,
                "total_sheets": total_sheets,
                "title": step.title,
                "subtitle": f"Main assembly step {step.step_number} of {len(active_steps)}",
                "assembly_name": result.assembly_name,
                "filename": result.filename,
                "date_str": today_str,
                "units": result.units,
                "bom": [b.model_dump() for b in step.bom],
                "notes": [step.notes],
                "fixed_quadrant": 0,
                "auto_quadrant": not lock_camera,
                "instances": step_instances,
                "arrows": step_arrows,
            }
        )
        sheet_idx += 1
        prev_leaf_ids.update(new_leaf_map.keys())

    # Final sheet: Completed Assembly (rear view)
    specs.append(
        {
            "sheet_num": total_sheets,
            "total_sheets": total_sheets,
            "title": f"{result.assembly_name} - Completed Assembly (rear view)",
            "subtitle": "",
            "assembly_name": result.assembly_name,
            "filename": result.filename,
            "date_str": today_str,
            "units": result.units,
            "bom": [],
            "notes": [
                "Front view: see sheet 1.",
                "Check all fasteners tight, doors aligned, panels flush.",
            ],
            "fixed_quadrant": 2,
            "auto_quadrant": False,
            "instances": [
                {
                    "mesh_id": l.mesh_id,
                    "transform": l.transform,
                    "role": "overview",
                    "label_id": 0,
                    "part_no": l.part_no,
                }
                for l in all_leaves
                if l.mesh_id
            ],
            "arrows": [],
        }
    )
    return specs


def _parse_page_range(page_range: Optional[str], total_sheets: int) -> set[int]:
    if not page_range or page_range.strip().lower() in ("all", "*"):
        return set(range(1, total_sheets + 1))
    selected: set[int] = set()
    for part in page_range.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            lo, hi = max(1, int(a)), min(total_sheets, int(b))
            selected.update(range(lo, hi + 1))
        elif part.isdigit():
            v = int(part)
            if 1 <= v <= total_sheets:
                selected.add(v)
    return selected or set(range(1, total_sheets + 1))


def export_pdf_and_pngs(
    result: ImportResult,
    base_url: str,
    cache_dir: Path,
    export_pngs: bool = False,
    lock_camera: bool = False,
    output_dir: Optional[Path] = None,
    filename: Optional[str] = None,
    page_range: Optional[str] = None,
    step_number: Optional[int] = None,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> tuple[Path, Optional[Path]]:
    """Render selected sheets via headless Chromium/Edge + Three.js into A3 landscape vector PDF."""
    out_dir = output_dir if output_dir is not None else (cache_dir / result.file_hash / "exports")
    out_dir.mkdir(parents=True, exist_ok=True)
    pdf_name = filename or f"{result.assembly_name}_Assembly_Steps.pdf"
    if not pdf_name.lower().endswith(".pdf"):
        pdf_name += ".pdf"
    pdf_path = out_dir / pdf_name
    png_zip_path = out_dir / f"{result.assembly_name}_Sheets_PNG.zip" if export_pngs else None

    all_specs = build_sheet_specs(result, lock_camera=lock_camera, sequence_source=sequence_source)
    _, src_label = _resolve_steps_for_export(result, sequence_source)
    if step_number is not None:
        target_sheet = 1 + len(result.subassemblies) + step_number
        specs = [s for s in all_specs if s["sheet_num"] == target_sheet]
    else:
        allowed = _parse_page_range(page_range, len(all_specs))
        specs = [s for s in all_specs if s["sheet_num"] in allowed]

    if not specs:
        specs = all_specs

    page_w = "297mm" if result.settings.page_size == "A4" else "420mm"
    page_h = "210mm" if result.settings.page_size == "A4" else "297mm"

    merged_doc = fitz.open()
    png_files: list[tuple[str, bytes]] = []

    if progress_cb:
        progress_cb(5.0, "Starting headless renderer")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            channel="msedge",
            headless=True,
            args=["--enable-webgl", "--use-gl=angle"],
        )
        page = browser.new_page(viewport={"width": 1587, "height": 1123})
        page.goto(f"{base_url}/sheet-renderer/sheet_renderer.html", wait_until="networkidle")
        if progress_cb:
            progress_cb(15.0, "Preloading 3D meshes")
        page.evaluate("async (glbFiles) => await window.preloadMeshes(glbFiles)", result.glb_files)

        total = len(specs)
        for idx, spec in enumerate(specs):
            page.evaluate("async (s) => await window.renderSheet(s)", spec)
            page_pdf_bytes = page.pdf(
                width=page_w,
                height=page_h,
                print_background=True,
                margin={"top": "0mm", "right": "0mm", "bottom": "0mm", "left": "0mm"},
            )
            sub_doc = fitz.open(stream=page_pdf_bytes, filetype="pdf")
            merged_doc.insert_pdf(sub_doc)
            sub_doc.close()

            if export_pngs:
                png_bytes = page.screenshot(type="png")
                png_files.append((f"sheet_{spec['sheet_num']:02d}.png", png_bytes))
            if progress_cb:
                pct = 20.0 + 75.0 * ((idx + 1) / total)
                progress_cb(pct, f"Rendered sheet {spec['sheet_num']} ({idx + 1}/{total})")

        browser.close()

    merged_doc.set_metadata(
        {
            "title": f"{result.assembly_name} - Assembly Sequence",
            "subject": f"Sequence source: {src_label}",
            "keywords": f"STEP-to-Assembly, Sequence source: {src_label}",
            "creator": "STEP-to-Assembly",
        }
    )
    merged_doc.save(str(pdf_path))
    merged_doc.close()

    if export_pngs and png_zip_path is not None:
        with zipfile.ZipFile(png_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname, data in png_files:
                zf.writestr(fname, data)

    if progress_cb:
        progress_cb(100.0, f"Saved {pdf_path.name}")
    return pdf_path, png_zip_path


def export_interactive_html(result: ImportResult, cache_dir: Path, out_dir: Path) -> Path:
    """Export a standalone offline interactive 3D HTML file with embedded meshes & steps."""
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / f"{result.assembly_name}_3D_Interactive.html"

    # Embed compact mesh JSON (vertices + faces) per unique mesh_id
    mesh_dir = cache_dir / result.file_hash / "meshes"
    meshes_json: dict[str, dict] = {}
    for mid in result.glb_files:
        p = mesh_dir / f"{mid}.glb"
        if p.exists():
            m = trimesh.load(str(p), force="mesh")
            if isinstance(m, trimesh.Trimesh):
                meshes_json[mid] = {
                    "v": np.round(m.vertices, 2).ravel().tolist(),
                    "f": m.faces.ravel().tolist(),
                }

    leaves = _collect_leaves(result.tree)
    instances = [
        {"id": l.id, "part_no": l.part_no, "step_name": l.step_name, "mesh_id": l.mesh_id, "transform": l.transform}
        for l in leaves
        if l.mesh_id in meshes_json
    ]
    payload = {
        "assembly_name": result.assembly_name,
        "meshes": meshes_json,
        "instances": instances,
        "steps": [s.model_dump() for s in result.steps],
    }

    three_path = Path(__file__).resolve().parents[2] / "frontend" / "node_modules" / "three" / "build" / "three.module.min.js"
    three_b64 = base64.b64encode(three_path.read_bytes()).decode("ascii") if three_path.exists() else ""

    html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>{result.assembly_name} — Interactive 3D Assembly</title>
  <style>
    * {{ box-sizing: border-box; font-family: Inter, Segoe UI, Arial, sans-serif; }}
    body {{ margin: 0; display: flex; flex-direction: column; height: 100vh; overflow: hidden; }}
    header {{ background: #0B2A4A; color: #fff; padding: 10px 16px; display: flex; justify-content: space-between; align-items: center; font-size: 13px; font-weight: 700; }}
    #wrap {{ flex: 1; position: relative; }}
    canvas {{ width: 100%; height: 100%; display: block; }}
    #bar {{ background: #f8fafc; border-top: 1px solid #cbd5e1; padding: 8px 14px; display: flex; gap: 6px; overflow-x: auto; align-items: center; }}
    button {{ padding: 5px 10px; border: 1px solid #cbd5e1; background: #fff; border-radius: 4px; cursor: pointer; font-size: 12px; font-weight: 600; }}
    button.active {{ background: #3F7CCB; color: #fff; border-color: #3F7CCB; }}
    #info {{ position: absolute; top: 12px; left: 12px; background: rgba(255,255,255,0.95); border: 1px solid #0B2A4A; border-radius: 6px; padding: 8px 12px; font-size: 12px; max-width: 360px; }}
  </style>
</head>
<body>
  <header><span>{result.assembly_name} — Standalone Interactive 3D</span><span>Drag to Orbit • Scroll to Zoom</span></header>
  <div id="wrap"><div id="info">Overview — {len(instances)} parts</div></div>
  <div id="bar"><button class="active" data-step="-1">Overview</button></div>
  <script type="module">
    import * as THREE from "data:text/javascript;base64,{three_b64}";
    const DATA = {json.dumps(payload)};
    const wrap = document.getElementById('wrap');
    const renderer = new THREE.WebGLRenderer({{ antialias: true }});
    renderer.setSize(wrap.clientWidth, wrap.clientHeight);
    renderer.setClearColor(0xffffff, 1);
    wrap.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.add(new THREE.AmbientLight(0xffffff, 0.75));
    const dl = new THREE.DirectionalLight(0xffffff, 0.85); dl.position.set(1200, 1800, 1500); scene.add(dl);
    const dl2 = new THREE.DirectionalLight(0xffffff, 0.35); dl2.position.set(-1200, -800, -1000); scene.add(dl2);

    const geoms = new Map();
    for (const [mid, m] of Object.entries(DATA.meshes)) {{
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.Float32BufferAttribute(m.v, 3));
      g.setIndex(m.f);
      g.computeVertexNormals();
      geoms.set(mid, g);
    }}

    const group = new THREE.Group();
    scene.add(group);
    const meshById = new Map();
    const bounds = new THREE.Box3();
    for (const inst of DATA.instances) {{
      const g = geoms.get(inst.mesh_id); if (!g) continue;
      const mat = new THREE.MeshStandardMaterial({{ color: 0x8FA9D0, roughness: 0.55 }});
      const mesh = new THREE.Mesh(g, mat);
      const m4 = new THREE.Matrix4().fromArray(inst.transform).transpose();
      m4.decompose(mesh.position, mesh.quaternion, mesh.scale);
      mesh.userData = {{ origPos: mesh.position.clone() }};
      group.add(mesh);
      meshById.set(inst.id, mesh);
      bounds.expandByObject(mesh);
    }}

    const center = new THREE.Vector3(); const size = new THREE.Vector3();
    bounds.getCenter(center); bounds.getSize(size);
    const maxDim = Math.max(size.x, size.y, size.z, 100);
    const camera = new THREE.PerspectiveCamera(35, wrap.clientWidth / wrap.clientHeight, 1, maxDim * 20);
    let theta = -0.7, phi = 1.1, radius = maxDim * 2.1;
    function updateCam() {{
      camera.position.set(
        center.x + radius * Math.sin(phi) * Math.sin(theta),
        center.y + radius * Math.cos(phi),
        center.z + radius * Math.sin(phi) * Math.cos(theta)
      );
      camera.lookAt(center);
    }}
    updateCam();

    let dragging = false, lx = 0, ly = 0;
    renderer.domElement.addEventListener('pointerdown', e => {{ dragging = true; lx = e.clientX; ly = e.clientY; }});
    window.addEventListener('pointerup', () => dragging = false);
    window.addEventListener('pointermove', e => {{
      if (!dragging) return;
      theta -= (e.clientX - lx) * 0.008;
      phi = Math.max(0.15, Math.min(Math.PI - 0.15, phi - (e.clientY - ly) * 0.008));
      lx = e.clientX; ly = e.clientY; updateCam();
    }});
    renderer.domElement.addEventListener('wheel', e => {{ radius = Math.max(maxDim * 0.4, Math.min(maxDim * 6, radius * (1 + e.deltaY * 0.001))); updateCam(); }});

    function showStep(idx) {{
      document.querySelectorAll('#bar button').forEach(b => b.classList.toggle('active', parseInt(b.dataset.step) === idx));
      if (idx < 0) {{
        document.getElementById('info').textContent = `Overview — ${{DATA.instances.length}} parts`;
        for (const m of meshById.values()) {{ m.visible = true; m.material.color.setHex(0x8FA9D0); m.position.copy(m.userData.origPos); }}
        return;
      }}
      const s = DATA.steps[idx];
      document.getElementById('info').innerHTML = `<strong>${{s.title}}</strong><br>${{s.notes}}`;
      const prev = new Set();
      for (let i = 0; i < idx; i++) for (const p of DATA.steps[i].parts) for (const lid of p.leaf_ids) prev.add(lid);
      const curMap = new Map();
      for (const p of s.parts) for (const lid of p.leaf_ids) curMap.set(lid, p);
      for (const [id, m] of meshById.entries()) {{
        if (curMap.has(id)) {{
          const sp = curMap.get(id);
          m.visible = true; m.material.color.setHex(0x3F7CCB);
          m.position.copy(m.userData.origPos).add(new THREE.Vector3(...sp.remove_dir).multiplyScalar(sp.explode_dist * 0.7));
        }} else if (prev.has(id)) {{
          m.visible = true; m.material.color.setHex(0xB9BCC1); m.position.copy(m.userData.origPos);
        }} else {{
          m.visible = false;
        }}
      }}
    }}

    const bar = document.getElementById('bar');
    bar.querySelector('button').onclick = () => showStep(-1);
    DATA.steps.forEach((s, i) => {{
      const b = document.createElement('button');
      b.dataset.step = i; b.textContent = `S${{s.step_number}}`;
      b.onclick = () => showStep(i);
      bar.appendChild(b);
    }});

    (function animate() {{ requestAnimationFrame(animate); renderer.render(scene, camera); }})();
  </script>
</body>
</html>"""
    html_path.write_text(html, encoding="utf-8")
    return html_path



def export_bom_csv_bytes(result: ImportResult) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Part No.", "Qty", "STEP name", "Type"])
    for b in result.top_level_bom:
        writer.writerow([b.part_no, b.qty, b.step_name, b.node_type])
    return buf.getvalue().encode("utf-8")


def export_bom_xlsx_bytes(result: ImportResult) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Top-Level BOM"
    headers = ["Part No.", "Qty", "STEP name", "Type"]
    ws.append(headers)
    fill = PatternFill(start_color="0B2A4A", end_color="0B2A4A", fill_type="solid")
    font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = fill
        cell.font = font
    for b in result.top_level_bom:
        ws.append([b.part_no, b.qty, b.step_name, b.node_type])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
