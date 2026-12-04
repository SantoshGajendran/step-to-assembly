import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, useThree } from '@react-three/fiber';
import { Line, OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import {
  ChevronLeft,
  ChevronRight,
  Crosshair,
  Layers,
  Maximize2,
  Moon,
  Navigation,
  Plus,
  Sun,
  X,
} from 'lucide-react';
import type { AssemblyNode, StepPart } from '../types';
import type { ComponentEntry } from '../utils/componentIndex';

interface PartMetaResponse {
  mesh_id: string;
  triangle_count: number;
  hole_count: number;
  area_mm2: number;
  is_heavy_lod: boolean;
  material: string | null;
  mass_g: number | null;
}

const previewLoader = new GLTFLoader();
const geoCache = new Map<string, THREE.BufferGeometry>();

function usePartGeometry(url: string | null): THREE.BufferGeometry | null {
  const [geo, setGeo] = useState<THREE.BufferGeometry | null>(() =>
    url && geoCache.has(url) ? geoCache.get(url)! : null
  );

  useEffect(() => {
    if (!url) {
      setGeo(null);
      return;
    }
    if (geoCache.has(url)) {
      setGeo(geoCache.get(url)!);
      return;
    }
    let alive = true;
    previewLoader.load(
      url,
      (gltf) => {
        if (!alive) return;
        let found: THREE.BufferGeometry | null = null;
        gltf.scene.traverse((obj) => {
          if (!found && (obj as THREE.Mesh).isMesh) {
            found = (obj as THREE.Mesh).geometry.clone();
          }
        });
        if (found) {
          geoCache.set(url, found);
          setGeo(found);
        }
      },
      undefined,
      () => {
        if (alive) setGeo(null);
      }
    );
    return () => {
      alive = false;
    };
  }, [url]);

  return geo;
}

function collectLeafNodes(node: AssemblyNode, out: AssemblyNode[] = []): AssemblyNode[] {
  if (node.node_type === 'part') out.push(node);
  for (const c of node.children) collectLeafNodes(c, out);
  return out;
}

const PreviewLeafMesh: React.FC<{
  fileHash: string;
  node: AssemblyNode;
  glbFiles: Record<string, string>;
  color: string;
  opacity?: number;
  showEdges?: boolean;
}> = ({ fileHash, node, glbFiles, color, opacity = 1, showEdges = true }) => {
  const url = node.mesh_id ? glbFiles[node.mesh_id] ?? null : null;
  const geo = usePartGeometry(url);

  const matrix = useMemo(
    () => new THREE.Matrix4().fromArray(node.transform).transpose(),
    [node.transform]
  );

  const edgesGeo = useMemo(() => {
    if (!geo || !showEdges) return null;
    const triCount = geo.index ? geo.index.count / 3 : (geo.attributes.position?.count ?? 0) / 3;
    // LOD: skip expensive edge extraction on heavy perforated panels
    if (triCount > 25000) return null;
    return new THREE.EdgesGeometry(geo, 26);
  }, [geo, showEdges]);

  useEffect(() => {
    return () => {
      edgesGeo?.dispose();
    };
  }, [edgesGeo]);

  if (!geo) return null;

  return (
    <group matrixAutoUpdate={false} matrix={matrix}>
      <mesh geometry={geo}>
        <meshStandardMaterial
          color={color}
          roughness={0.48}
          metalness={0.14}
          transparent={opacity < 1}
          opacity={opacity}
          depthWrite={opacity >= 1}
        />
      </mesh>
      {edgesGeo && (
        <lineSegments geometry={edgesGeo}>
          <lineBasicMaterial color="#0B2A4A" opacity={opacity * 0.7} transparent />
        </lineSegments>
      )}
    </group>
  );
};

const PreviewCameraRig: React.FC<{
  targetBox: { center: [number, number, number]; diag: number };
  fitSignal: number;
  controlsRef: React.MutableRefObject<any>;
}> = ({ targetBox, fitSignal, controlsRef }) => {
  const { camera } = useThree();
  useEffect(() => {
    const [cx, cy, cz] = targetBox.center;
    const dist = Math.max(40, targetBox.diag * 1.45);
    camera.position.set(cx + dist * 0.75, cy + dist * 0.58, cz + dist * 0.75);
    camera.near = Math.max(0.5, dist * 0.005);
    camera.far = Math.max(10000, dist * 20);
    camera.updateProjectionMatrix();
    if (controlsRef.current) {
      controlsRef.current.target.set(cx, cy, cz);
      controlsRef.current.update();
    }
  }, [targetBox, fitSignal, camera, controlsRef]);
  return null;
};

export const PartPreviewPanel: React.FC<{
  fileHash: string;
  entry: ComponentEntry;
  node: AssemblyNode;
  tree: AssemblyNode;
  glbFiles: Record<string, string>;
  stepPart: StepPart | null;
  resultIndex: number;
  resultTotal: number;
  onPrev: () => void;
  onNext: () => void;
  onAddToSequence: (entry: ComponentEntry) => void;
  onFocusInMainView: (entry: ComponentEntry) => void;
  onClose: () => void;
}> = ({
  fileHash,
  entry,
  node,
  tree,
  glbFiles,
  stepPart,
  resultIndex,
  resultTotal,
  onPrev,
  onNext,
  onAddToSequence,
  onFocusInMainView,
  onClose,
}) => {
  const [darkBg, setDarkBg] = useState(false);
  const [showInContext, setShowInContext] = useState(false);
  const [showInstallArrow, setShowInstallArrow] = useState(true);
  const [fitSignal, setFitSignal] = useState(0);
  const [meta, setMeta] = useState<PartMetaResponse | null>(null);
  const controlsRef = useRef<any>(null);

  useEffect(() => {
    setMeta(null);
    if (!entry.meshId) return;
    let alive = true;
    fetch(`/api/cache/${fileHash}/part-meta/${entry.meshId}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (alive && d) setMeta(d);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [fileHash, entry.meshId]);

  const partLeaves = useMemo(() => collectLeafNodes(node, []), [node]);
  const allTreeLeaves = useMemo(() => collectLeafNodes(tree, []), [tree]);
  const partLeafSet = useMemo(() => new Set(partLeaves.map((l) => l.id)), [partLeaves]);

  const contextLeaves = useMemo(() => {
    if (!showInContext) return [];
    // Limit ultra-large context clouds slightly for smooth preview FPS
    return allTreeLeaves.filter((l) => !partLeafSet.has(l.id));
  }, [showInContext, allTreeLeaves, partLeafSet]);

  const targetBox = useMemo(() => {
    const b = showInContext && tree.bbox ? tree.bbox : node.bbox;
    if (!b) {
      return { center: entry.center, diag: 200 };
    }
    const cx = 0.5 * (b.min[0] + b.max[0]);
    const cy = 0.5 * (b.min[1] + b.max[1]);
    const cz = 0.5 * (b.min[2] + b.max[2]);
    const dx = b.max[0] - b.min[0];
    const dy = b.max[1] - b.min[1];
    const dz = b.max[2] - b.min[2];
    return {
      center: [cx, cy, cz] as [number, number, number],
      diag: Math.max(30, Math.hypot(dx, dy, dz)),
    };
  }, [showInContext, tree.bbox, node.bbox, entry.center]);

  const installArrow = useMemo(() => {
    if (!showInstallArrow || !stepPart) return null;
    const rawDir = stepPart.remove_dir;
    const dir = new THREE.Vector3(
      rawDir[0],
      rawDir[1] < -0.25 ? Math.abs(rawDir[1]) : rawDir[1],
      rawDir[2]
    ).normalize();
    const dist = Math.max(80, Math.min(600, stepPart.explode_dist || 200));
    const end = new THREE.Vector3(...entry.center);
    const start = end.clone().addScaledVector(dir, dist);
    const installDir = dir.clone().negate();
    const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), installDir);
    return {
      start: [start.x, start.y, start.z] as [number, number, number],
      end: [end.x, end.y, end.z] as [number, number, number],
      quaternion: q,
      headSize: Math.max(12, targetBox.diag * 0.045),
    };
  }, [showInstallArrow, stepPart, entry.center, targetBox.diag]);

  const [dx, dy, dz] = entry.dimsMm;
  const mmToIn = (v: number) => (v / 25.4).toFixed(2);

  // Exploded child summary for sub-assemblies
  const subChildrenSummary = useMemo(() => {
    if (node.node_type !== 'subassembly' || node.children.length === 0) return [];
    const counts = new Map<string, { partNo: string; stepName: string; qty: number; role: string }>();
    for (const ch of partLeaves) {
      const pn = ch.part_no || ch.step_name;
      const prev = counts.get(pn);
      if (prev) prev.qty += 1;
      else counts.set(pn, { partNo: pn, stepName: ch.step_name, qty: 1, role: ch.role || 'part' });
    }
    return Array.from(counts.values());
  }, [node, partLeaves]);

  return (
    <div
      data-testid="part-preview-panel"
      className="w-[340px] shrink-0 bg-white border-r border-slate-200 flex flex-col min-h-0 shadow-sm"
    >
      {/* Header */}
      <div className="px-3 py-2 border-b border-slate-200 bg-slate-50 flex items-center justify-between gap-2">
        <div className="min-w-0">
          <div className="text-xs font-bold text-[#0B2A4A] truncate font-mono">{entry.partNo}</div>
          <div className="text-[11px] text-slate-500 truncate">{entry.stepName}</div>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            title="Previous result"
            disabled={resultIndex <= 0}
            onClick={onPrev}
            className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-40"
          >
            <ChevronLeft size={13} />
          </button>
          <span className="text-[10px] font-semibold text-slate-600 px-1">
            {resultTotal > 0 ? `${resultIndex + 1}/${resultTotal}` : '—'}
          </span>
          <button
            type="button"
            title="Next result"
            disabled={resultIndex < 0 || resultIndex >= resultTotal - 1}
            onClick={onNext}
            className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-40"
          >
            <ChevronRight size={13} />
          </button>
          <button
            type="button"
            title="Close preview"
            onClick={onClose}
            className="p-1 rounded hover:bg-slate-200 text-slate-600"
          >
            <X size={13} />
          </button>
        </div>
      </div>

      {/* 3D Preview Viewport */}
      <div
        className={`relative h-[220px] border-b border-slate-200 ${
          darkBg ? 'bg-slate-900' : 'bg-white'
        }`}
      >
        <Canvas dpr={[1, 2]} camera={{ fov: 36, near: 0.5, far: 50000 }}>
          <color attach="background" args={[darkBg ? '#0F172A' : '#FFFFFF']} />
          <ambientLight intensity={0.72} />
          <directionalLight position={[1200, 1800, 1400]} intensity={0.95} />
          <directionalLight position={[-1000, -800, -1000]} intensity={0.35} />
          <PreviewCameraRig targetBox={targetBox} fitSignal={fitSignal} controlsRef={controlsRef} />
          <OrbitControls ref={controlsRef} makeDefault enableDamping dampingFactor={0.12} />

          {partLeaves.map((leaf) => (
            <PreviewLeafMesh
              key={leaf.id}
              fileHash={fileHash}
              node={leaf}
              glbFiles={glbFiles}
              color="#2B5B84"
              opacity={1}
              showEdges={true}
            />
          ))}

          {contextLeaves.map((leaf) => (
            <PreviewLeafMesh
              key={`ctx_${leaf.id}`}
              fileHash={fileHash}
              node={leaf}
              glbFiles={glbFiles}
              color="#94A3B8"
              opacity={0.14}
              showEdges={false}
            />
          ))}

          {showInContext && (
            <mesh position={entry.center}>
              <sphereGeometry args={[Math.max(10, targetBox.diag * 0.015), 16, 16]} />
              <meshBasicMaterial color="#F97316" />
            </mesh>
          )}

          {installArrow && (
            <group>
              <Line
                points={[installArrow.start, installArrow.end]}
                color="#E4572E"
                lineWidth={2}
                dashed
                dashSize={installArrow.headSize * 0.9}
                gapSize={installArrow.headSize * 0.5}
              />
              <mesh position={installArrow.end} quaternion={installArrow.quaternion}>
                <coneGeometry args={[installArrow.headSize * 0.42, installArrow.headSize, 12]} />
                <meshBasicMaterial color="#E4572E" />
              </mesh>
            </group>
          )}
        </Canvas>

        {/* Viewport toolbar */}
        <div className="absolute top-2 right-2 flex items-center gap-1">
          <button
            type="button"
            title="Fit to part"
            onClick={() => setFitSignal((s) => s + 1)}
            className="p-1 rounded bg-white/90 border border-slate-300 text-slate-700 hover:bg-white shadow-sm"
          >
            <Maximize2 size={12} />
          </button>
          <button
            type="button"
            title={darkBg ? 'White background' : 'Dark background'}
            onClick={() => setDarkBg((b) => !b)}
            className="p-1 rounded bg-white/90 border border-slate-300 text-slate-700 hover:bg-white shadow-sm"
          >
            {darkBg ? <Sun size={12} /> : <Moon size={12} />}
          </button>
        </div>

        <div className="absolute bottom-2 left-2 flex items-center gap-1">
          <button
            type="button"
            onClick={() => setShowInContext((v) => !v)}
            className={`px-2 py-0.5 rounded text-[10px] font-semibold border shadow-sm ${
              showInContext
                ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                : 'bg-white/90 text-slate-700 border-slate-300'
            }`}
          >
            Show in context
          </button>
          <button
            type="button"
            onClick={() => setShowInstallArrow((v) => !v)}
            className={`px-2 py-0.5 rounded text-[10px] font-semibold border shadow-sm inline-flex items-center gap-0.5 ${
              showInstallArrow
                ? 'bg-[#E4572E] text-white border-[#E4572E]'
                : 'bg-white/90 text-slate-700 border-slate-300'
            }`}
          >
            <Navigation size={10} /> Install dir
          </button>
        </div>
      </div>

      {/* Metadata & Actions */}
      <div className="flex-1 min-h-0 overflow-y-auto p-3 space-y-2.5 text-xs">
        <div className="flex flex-wrap gap-1.5">
          <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 text-[10px] font-semibold uppercase">
            {entry.role}
          </span>
          <span className="px-1.5 py-0.5 rounded bg-blue-50 text-blue-800 text-[10px] font-semibold">
            Qty ×{entry.identicalCount}
          </span>
          <span
            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold ${
              entry.seqPos !== null
                ? 'bg-emerald-100 text-emerald-800'
                : 'bg-amber-50 text-amber-800 border border-amber-200'
            }`}
          >
            {entry.seqPos !== null
              ? `Seq #${entry.seqPos} · Step ${entry.stepNumber}`
              : 'Not sequenced'}
          </span>
          {meta?.is_heavy_lod && (
            <span className="px-1.5 py-0.5 rounded bg-purple-50 text-purple-700 text-[10px] font-semibold">
              LOD ({meta.triangle_count.toLocaleString()} tris)
            </span>
          )}
        </div>

        <div className="grid grid-cols-2 gap-2 p-2 rounded bg-slate-50 border border-slate-200 text-[11px]">
          <div>
            <div className="text-slate-400 text-[10px]">Dimensions (mm)</div>
            <div className="font-mono font-semibold text-slate-800">
              {dx.toFixed(1)} × {dy.toFixed(1)} × {dz.toFixed(1)}
            </div>
            <div className="text-slate-500 text-[10px] font-mono">
              ({mmToIn(dx)} × {mmToIn(dy)} × {mmToIn(dz)} in)
            </div>
          </div>
          <div>
            <div className="text-slate-400 text-[10px]">Volume / Holes</div>
            <div className="font-mono font-semibold text-slate-800">
              {(entry.volumeMm3 / 1000).toFixed(1)} cm³
            </div>
            <div className="text-slate-500 text-[10px]">
              Holes: {meta ? meta.hole_count : '…'}
              {meta?.mass_g ? ` · ${(meta.mass_g / 1000).toFixed(2)} kg` : ''}
            </div>
          </div>
          <div className="col-span-2">
            <div className="text-slate-400 text-[10px]">Position (X, Y, Z mm)</div>
            <div className="font-mono text-slate-700">
              ({entry.center[0].toFixed(1)}, {entry.center[1].toFixed(1)}, {entry.center[2].toFixed(1)})
            </div>
          </div>
          <div className="col-span-2">
            <div className="text-slate-400 text-[10px]">Sub-assembly</div>
            <div className="font-medium text-slate-700 truncate">{entry.subassemblyName}</div>
          </div>
        </div>

        {/* Sub-assembly exploded child list */}
        {subChildrenSummary.length > 0 && (
          <div className="space-y-1">
            <div className="text-[11px] font-bold text-slate-700 flex items-center gap-1">
              <Layers size={12} /> Sub-assembly parts ({subChildrenSummary.length} unique)
            </div>
            <div className="max-h-32 overflow-y-auto border border-slate-200 rounded divide-y divide-slate-100 text-[11px]">
              {subChildrenSummary.map((c) => (
                <div key={c.partNo} className="px-2 py-1 flex items-center justify-between gap-2">
                  <span className="font-mono font-semibold text-slate-800 truncate">{c.partNo}</span>
                  <span className="text-slate-500 shrink-0">
                    ×{c.qty} · {c.role}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Preview Actions */}
        <div className="pt-1 flex gap-2">
          <button
            type="button"
            onClick={() => onAddToSequence(entry)}
            className="flex-1 px-2.5 py-1.5 rounded bg-[#0B2A4A] hover:bg-[#133d68] text-white font-semibold text-xs inline-flex items-center justify-center gap-1"
          >
            <Plus size={13} /> Add to sequence
          </button>
          <button
            type="button"
            onClick={() => onFocusInMainView(entry)}
            className="px-2.5 py-1.5 rounded border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 font-semibold text-xs inline-flex items-center gap-1"
            title="Focus in main 3D view"
          >
            <Crosshair size={13} /> Focus
          </button>
        </div>
      </div>
    </div>
  );
};
