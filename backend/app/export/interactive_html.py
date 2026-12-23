"""Standalone offline Three.js interactive 3D HTML instruction exporter."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
from typing import Literal, Optional

import numpy as np

from ..cad.geometry_utils import collect_extracted_metadata_by_part_no, resolve_effective_part_meta
from ..core.io_utils import atomic_write_text, sanitize_export_filename
from ..models import ImportResult
from ..simulator import compute_simulation_badge, load_simulation_report
from .sheet_planner import _build_export_provenance_lines, _collect_leaves, _resolve_steps_for_export

def _find_three_module_path() -> Optional[Path]:
    root = Path(__file__).resolve().parents[3]
    candidates = [
        root / "three" / "build" / "three.module.min.js",
        root / "frontend" / "node_modules" / "three" / "build" / "three.module.min.js",
        root / "three" / "build" / "three.module.js",
        root / "frontend" / "node_modules" / "three" / "build" / "three.module.js",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def export_interactive_html(
    result: ImportResult,
    cache_dir: Path,
    out_dir: Path,
    sequence_source: Literal["automatic", "recorded"] = "automatic",
) -> Path:
    """Export standalone offline interactive 3D HTML with pan/orbit/touch, edges, and active sequence."""
    import html as html_lib
    import trimesh

    out_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = re.sub(r"[^\w.\- ()]", "_", result.assembly_name or "").strip() or "assembly"
    html_path = out_dir / f"{safe_stem}_3D_Interactive.html"

    active_steps, src_label = _resolve_steps_for_export(result, sequence_source)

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

    suppressed = set(result.settings.suppressed_leaf_ids or [])
    leaves = [l for l in _collect_leaves(result.tree) if l.id not in suppressed]
    instances = [
        {"id": l.id, "part_no": l.part_no, "step_name": l.step_name, "mesh_id": l.mesh_id, "transform": l.transform}
        for l in leaves
        if l.mesh_id in meshes_json
    ]
    extracted_map = collect_extracted_metadata_by_part_no(result.tree)
    part_meta_payload = {k: v.model_dump() for k, v in (result.settings.part_metadata or {}).items()}
    for b in result.top_level_bom:
        if b.part_no and b.part_no not in part_meta_payload:
            eff = resolve_effective_part_meta(b.part_no, result.settings.part_metadata, extracted_map)
            if eff["material"]:
                part_meta_payload[b.part_no] = eff
        elif b.part_no in part_meta_payload and not part_meta_payload[b.part_no].get("material"):
            eff = resolve_effective_part_meta(b.part_no, result.settings.part_metadata, extracted_map)
            if eff["material"]:
                part_meta_payload[b.part_no]["material"] = eff["material"]

    payload = {
        "assembly_name": result.assembly_name,
        "sequence_source": src_label,
        "meshes": meshes_json,
        "instances": instances,
        "steps": [s.model_dump() for s in active_steps],
        "part_metadata": part_meta_payload,
        "doc_number": result.settings.doc_number or "",
        "revision": result.settings.revision or (result.tree.extracted_metadata.revision if result.tree.extracted_metadata else None) or "",
    }
    safe_payload_json = (
        json.dumps(payload)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )

    three_path = _find_three_module_path()
    if three_path is None:
        raise RuntimeError("Interactive HTML export requires Three.js (three.module.js not found).")
    three_b64 = base64.b64encode(three_path.read_bytes()).decode("ascii")
    safe_title = html_lib.escape(result.assembly_name)
    sim_badge = compute_simulation_badge(
        result.tree,
        active_steps,
        result.settings,
        load_simulation_report(cache_dir, result.file_hash),
    )
    badge_cls = "badge" if sim_badge.status == "passed" else "badge warn"
    badge_hash = sim_badge.step_state_hash or sim_badge.saved_state_hash
    badge_title = html_lib.escape(" | ".join(sim_badge.assumptions) if sim_badge.assumptions else sim_badge.label)
    badge_html = (
        f'<div class="{badge_cls}" title="{badge_title}" data-sim-status="{html_lib.escape(sim_badge.status)}">'
        f'{html_lib.escape(sim_badge.label)} ({html_lib.escape(badge_hash)})</div>'
    )
    prov_lines = _build_export_provenance_lines(result, cache_dir, sequence_source, active_steps)
    prov_html = (
        f'<div class="badge" style="display:block;white-space:normal;">{html_lib.escape(prov_lines[0])}</div>'
        if (sequence_source == "recorded" and result.recorded_sequence and result.recorded_sequence.provenance and prov_lines)
        else ""
    )
    sim_report = load_simulation_report(cache_dir, result.file_hash)
    unchecked_items = getattr(sim_report, "unchecked_items", []) if sim_report else []
    unchecked_html = ""
    if unchecked_items:
        rows = "".join(
            "<li>"
            f"{html_lib.escape(str(item.get('unit_id', '')))}: "
            f"{html_lib.escape(str(item.get('reason', 'unchecked')))}"
            "</li>"
            for item in unchecked_items
        )
        unchecked_html = f"<div class='unchecked'><strong>Unchecked items</strong><ul>{rows}</ul></div>"

    html = f"""<!doctype html>
<html lang="{html_lib.escape(result.settings.export_language or 'en')}">
<head>
  <meta charset="UTF-8" />
  <title>{safe_title} — Interactive 3D SOP</title>
  <style>
    * {{ box-sizing: border-box; font-family: Inter, Segoe UI, Arial, sans-serif; }}
    body {{ margin: 0; display: flex; flex-direction: column; height: 100vh; overflow: hidden; background: #f8fafc; }}
    header {{ background: #0B2A4A; color: #fff; padding: 10px 16px; display: flex; justify-content: space-between; align-items: center; font-size: 13px; font-weight: 700; }}
    #main {{ flex: 1; display: flex; min-height: 0; }}
    #wrap {{ flex: 1; position: relative; touch-action: none; background: #fff; }}
    #sopPanel {{ width: 320px; border-left: 1px solid #cbd5e1; background: #fff; padding: 12px; overflow: auto; font-size: 12px; display: flex; flex-direction: column; gap: 10px; }}
    .badge {{ display: inline-block; padding: 2px 6px; border: 1px solid #0B2A4A; border-radius: 4px; background: #f1f5f9; font-size: 10px; font-weight: 700; color: #0B2A4A; margin: 2px 4px 2px 0; }}
    .badge.warn {{ border-color: #991b1b; background: #fef2f2; color: #991b1b; }}
    .unchecked {{ margin: 6px 0; padding: 6px; border: 1px solid #d97706; background: #fffbeb; border-radius: 4px; font-size: 10px; }}
    .unchecked ul {{ margin: 4px 0 0 16px; padding: 0; }}
    table.bom {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
    table.bom th {{ background: #0B2A4A; color: #fff; text-align: left; padding: 4px 6px; }}
    table.bom td {{ border-bottom: 1px solid #e2e8f0; padding: 4px 6px; }}
    canvas {{ width: 100%; height: 100%; display: block; }}
    #bar {{ background: #f8fafc; border-top: 1px solid #cbd5e1; padding: 8px 14px; display: flex; gap: 6px; overflow-x: auto; align-items: center; }}
    button {{ padding: 5px 10px; border: 1px solid #cbd5e1; background: #fff; border-radius: 4px; cursor: pointer; font-size: 12px; font-weight: 600; }}
    button.active {{ background: #3F7CCB; color: #fff; border-color: #3F7CCB; }}
    #info {{ position: absolute; top: 12px; left: 12px; background: rgba(255,255,255,0.95); border: 1px solid #0B2A4A; border-radius: 6px; padding: 8px 12px; font-size: 12px; max-width: 360px; }}
    #resetBtn {{ position: absolute; top: 12px; right: 12px; background: rgba(255,255,255,0.95); border: 1px solid #cbd5e1; color: #0B2A4A; }}
    .ctrl-group {{ display: flex; align-items: center; gap: 6px; font-size: 11px; margin-left: auto; }}
  </style>
</head>
<body>
  <header><span id="hdrTitle">{safe_title} — Interactive 3D SOP</span><span>Drag: Orbit • Right/Shift+Drag: Pan • Scroll: Zoom</span></header>
  <div id="main">
    <div id="wrap"><div id="info">Overview — {len(instances)} parts</div><button id="resetBtn">Reset View</button></div>
    <aside id="sopPanel">
      {badge_html}
      {prov_html}
      {unchecked_html}
      <div><strong id="sopTitle">Assembly Overview</strong><div id="sopMeta" style="margin-top:4px;"></div></div>
      <div id="sopNotes" style="color:#334155;"></div>
      <table class="bom"><thead><tr><th>Part No.</th><th>Qty</th><th>Material/Spec</th></tr></thead><tbody id="sopBom"></tbody></table>
    </aside>
  </div>
  <div id="bar">
    <button id="playBtn">Play</button>
    <button class="active" data-step="-1">Overview</button>
    <span class="ctrl-group">Explode <input id="explodeSlider" type="range" min="0" max="1" step="0.05" value="1" /></span>
  </div>
  <script type="module">
    import * as THREE from "data:text/javascript;base64,{three_b64}";
    const DATA = {safe_payload_json};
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
      geoms.set(mid, {{ geom: g, edges: new THREE.EdgesGeometry(g, 24) }});
    }}

    const group = new THREE.Group();
    scene.add(group);
    const meshById = new Map();
    const bounds = new THREE.Box3();
    for (const inst of DATA.instances) {{
      const asset = geoms.get(inst.mesh_id); if (!asset) continue;
      const mat = new THREE.MeshStandardMaterial({{ color: 0x8FA9D0, roughness: 0.55, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }});
      const mesh = new THREE.Mesh(asset.geom, mat);
      const m4 = new THREE.Matrix4().fromArray(inst.transform).transpose();
      m4.decompose(mesh.position, mesh.quaternion, mesh.scale);
      const edge = new THREE.LineSegments(asset.edges, new THREE.LineBasicMaterial({{ color: 0x0B2A4A }}));
      mesh.add(edge);
      mesh.userData = {{ origPos: mesh.position.clone() }};
      group.add(mesh);
      meshById.set(inst.id, mesh);
      bounds.expandByObject(mesh);
    }}

    const baseCenter = new THREE.Vector3(); const size = new THREE.Vector3();
    bounds.getCenter(baseCenter); bounds.getSize(size);
    const maxDim = Math.max(size.x, size.y, size.z, 100);
    const camera = new THREE.PerspectiveCamera(35, wrap.clientWidth / wrap.clientHeight, 1, maxDim * 20);
    let target = baseCenter.clone(), theta = -0.7, phi = 1.1, radius = maxDim * 2.1;
    function updateCam() {{
      camera.position.set(
        target.x + radius * Math.sin(phi) * Math.sin(theta),
        target.y + radius * Math.cos(phi),
        target.z + radius * Math.sin(phi) * Math.cos(theta)
      );
      camera.lookAt(target);
    }}
    updateCam();

    document.getElementById('resetBtn').onclick = () => {{
      target.copy(baseCenter); theta = -0.7; phi = 1.1; radius = maxDim * 2.1; updateCam();
    }};
    window.addEventListener('resize', () => {{
      camera.aspect = wrap.clientWidth / Math.max(1, wrap.clientHeight);
      camera.updateProjectionMatrix();
      renderer.setSize(wrap.clientWidth, wrap.clientHeight);
    }});

    let dragMode = null, lx = 0, ly = 0;
    renderer.domElement.addEventListener('contextmenu', e => e.preventDefault());
    renderer.domElement.addEventListener('pointerdown', e => {{
      dragMode = (e.button === 2 || e.shiftKey) ? 'pan' : 'orbit';
      lx = e.clientX; ly = e.clientY;
    }});
    window.addEventListener('pointerup', () => dragMode = null);
    window.addEventListener('pointermove', e => {{
      if (!dragMode) return;
      const dx = e.clientX - lx, dy = e.clientY - ly;
      if (dragMode === 'orbit') {{
        theta -= dx * 0.008;
        phi = Math.max(0.15, Math.min(Math.PI - 0.15, phi - dy * 0.008));
      }} else {{
        const panScale = radius * 0.0012;
        const right = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 0);
        const up = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1);
        target.addScaledVector(right, -dx * panScale).addScaledVector(up, dy * panScale);
      }}
      lx = e.clientX; ly = e.clientY; updateCam();
    }});
    renderer.domElement.addEventListener('wheel', e => {{
      e.preventDefault();
      radius = Math.max(maxDim * 0.4, Math.min(maxDim * 6, radius * (1 + e.deltaY * 0.001)));
      updateCam();
    }}, {{ passive: false }});

    let currentIdx = -1;
    let explodeFactor = 1.0;
    let playTimer = null;

    function showStep(idx) {{
      currentIdx = idx;
      document.querySelectorAll('#bar button[data-step]').forEach(b => b.classList.toggle('active', parseInt(b.dataset.step) === idx));
      const infoEl = document.getElementById('info');
      const sopTitle = document.getElementById('sopTitle');
      const sopMeta = document.getElementById('sopMeta');
      const sopNotes = document.getElementById('sopNotes');
      const sopBom = document.getElementById('sopBom');
      infoEl.textContent = '';
      sopMeta.textContent = '';
      sopBom.textContent = '';

      if (idx < 0) {{
        infoEl.textContent = `Overview — ${{DATA.instances.length}} parts (${{DATA.sequence_source}})`;
        sopTitle.textContent = `${{DATA.assembly_name}} — Overview`;
        sopNotes.textContent = DATA.doc_number ? `Doc: ${{DATA.doc_number}} ${{DATA.revision || ''}}` : '';
        for (const m of meshById.values()) {{ m.visible = true; m.material.color.setHex(0x8FA9D0); m.position.copy(m.userData.origPos); }}
        return;
      }}
      const s = DATA.steps[idx];
      const stTitle = document.createElement('strong'); stTitle.textContent = s.title;
      const br = document.createElement('br');
      const stNotes = document.createTextNode(s.notes || '');
      infoEl.appendChild(stTitle); infoEl.appendChild(br); infoEl.appendChild(stNotes);

      sopTitle.textContent = s.title;
      sopNotes.style.whiteSpace = 'pre-line';
      sopNotes.textContent = s.notes || '';
      const addBadge = (txt, warn) => {{
        const sp = document.createElement('span');
        sp.className = 'badge' + (warn ? ' warn' : '');
        sp.textContent = txt;
        sopMeta.appendChild(sp);
      }};
      if (s.tools_required && s.tools_required.length) addBadge('Tools: ' + s.tools_required.join(', '), false);
      if (s.torque_spec) addBadge('Torque: ' + s.torque_spec, false);
      if (s.estimated_minutes) addBadge(s.estimated_minutes + ' min', false);
      if (s.safety_warning) addBadge('Safety: ' + s.safety_warning, true);

      for (const b of (s.bom || [])) {{
        const tr = document.createElement('tr');
        const td1 = document.createElement('td'); td1.textContent = b.part_no;
        const td2 = document.createElement('td'); td2.textContent = String(b.qty);
        const pm = (DATA.part_metadata || {{}})[b.part_no] || {{}};
        const td3 = document.createElement('td'); td3.textContent = [pm.material, pm.finish, pm.vendor].filter(Boolean).join(' / ') || '-';
        tr.appendChild(td1); tr.appendChild(td2); tr.appendChild(td3);
        sopBom.appendChild(tr);
      }}

      const prev = new Set();
      for (let i = 0; i < idx; i++) for (const p of DATA.steps[i].parts) for (const lid of p.leaf_ids) prev.add(lid);
      const curMap = new Map();
      for (const p of s.parts) for (const lid of p.leaf_ids) curMap.set(lid, p);
      for (const [id, m] of meshById.entries()) {{
        if (curMap.has(id)) {{
          const sp = curMap.get(id);
          m.visible = true; m.material.color.setHex(0x3F7CCB);
          m.position.copy(m.userData.origPos).add(new THREE.Vector3(...sp.remove_dir).multiplyScalar(sp.explode_dist * explodeFactor));
        }} else if (prev.has(id)) {{
          m.visible = true; m.material.color.setHex(0xB9BCC1); m.position.copy(m.userData.origPos);
        }} else {{
          m.visible = false;
        }}
      }}
    }}

    const bar = document.getElementById('bar');
    const slider = document.getElementById('explodeSlider');
    bar.querySelector('button[data-step="-1"]').onclick = () => showStep(-1);
    DATA.steps.forEach((s, i) => {{
      const b = document.createElement('button');
      b.dataset.step = i; b.textContent = `S${{s.step_number}}`;
      b.onclick = () => showStep(i);
      bar.insertBefore(b, slider.parentElement);
    }});
    slider.oninput = (e) => {{
      explodeFactor = parseFloat(e.target.value) || 0;
      if (currentIdx >= 0) showStep(currentIdx);
    }};
    const playBtn = document.getElementById('playBtn');
    playBtn.onclick = () => {{
      if (playTimer) {{
        clearInterval(playTimer); playTimer = null; playBtn.textContent = 'Play'; return;
      }}
      if (currentIdx < 0) showStep(0);
      playBtn.textContent = 'Pause';
      playTimer = setInterval(() => {{
        const nxt = currentIdx + 1;
        if (nxt >= DATA.steps.length) {{
          clearInterval(playTimer); playTimer = null; playBtn.textContent = 'Play'; return;
        }}
        showStep(nxt);
      }}, 1600);
    }};

    (function animate() {{ requestAnimationFrame(animate); renderer.render(scene, camera); }})();
  </script>
</body>
</html>"""
    atomic_write_text(html_path, html)
    return html_path


