import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, ThreeEvent, useThree } from '@react-three/fiber';
import { Html, Line, OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import type { AssemblyNode, AssemblyStep, SubassemblySpec } from '../types';

const COLOR_OVERVIEW = '#8FA9D0';
const COLOR_BASE = '#8FA9D0';
const COLOR_NEW = '#3F7CCB';
const COLOR_PREV = '#B9BCC1';
const COLOR_HOVER = '#E4572E';
const COLOR_ARROW = '#E4572E';
const COLOR_EDGE = '#0B2A4A';
const COLOR_GHOST = '#94A3B8';

export interface RecordViewState {
  enabled: boolean;
  sequencedLeafIds: Set<string>;
  justAddedLeafIds: Set<string>;
  hiddenLeafIds: Set<string>;
  isolatedLeafIds: Set<string> | null;
  showGhosts: boolean;
  xrayMode: boolean;
  onRecordClick: (leafId: string) => void;
  onBoxSelectLeafIds: (leafIds: string[]) => void;
}

export interface BuildPlaybackState {
  enabled: boolean;
  mode: 'part' | 'step';
  cursor: number;
  steps: AssemblyStep[];
  isPlaying: boolean;
  showArrows: boolean;
  showLabels: boolean;
  autoFrame: boolean;
}

function easeOutCubic(t: number): number {
  const u = Math.max(0, Math.min(1, t));
  return 1 - Math.pow(1 - u, 3);
}

interface MeshAsset {
  geometry: THREE.BufferGeometry;
  edges: THREE.EdgesGeometry;
}

function collectLeaves(node: AssemblyNode): AssemblyNode[] {
  if (node.node_type === 'part') return [node];
  return node.children.flatMap(collectLeaves);
}

interface InstanceRenderItem {
  node: AssemblyNode;
  matrix: THREE.Matrix4;
  color: string;
  opacity: number;
}

interface ArrowSpec {
  id: string;
  start: [number, number, number];
  end: [number, number, number];
  dir: [number, number, number];
}

function ExplodeArrow({ arrow, headSize }: { arrow: ArrowSpec; headSize: number }) {
  const endVec = useMemo(() => new THREE.Vector3(...arrow.end), [arrow.end]);
  const dirVec = useMemo(() => new THREE.Vector3(...arrow.dir).normalize(), [arrow.dir]);
  const quat = useMemo(() => {
    const q = new THREE.Quaternion();
    q.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dirVec);
    return q;
  }, [dirVec]);

  const conePos = useMemo(
    () => endVec.clone().sub(dirVec.clone().multiplyScalar(headSize * 0.5)),
    [endVec, dirVec, headSize]
  );

  return (
    <group>
      <Line
        points={[arrow.start, arrow.end]}
        color={COLOR_ARROW}
        lineWidth={2}
        dashed
        dashSize={headSize * 0.9}
        gapSize={headSize * 0.55}
      />
      <mesh position={conePos} quaternion={quat}>
        <coneGeometry args={[headSize * 0.42, headSize, 12]} />
        <meshBasicMaterial color={COLOR_ARROW} />
      </mesh>
    </group>
  );
}

function PartMesh({
  item,
  asset,
  isHovered,
  isSelected,
  hideEdges,
  onHover,
  onSelect,
}: {
  item: InstanceRenderItem;
  asset: MeshAsset;
  isHovered: boolean;
  isSelected: boolean;
  hideEdges?: boolean;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
}) {
  const { pos, quat, scale } = useMemo(() => {
    const p = new THREE.Vector3();
    const q = new THREE.Quaternion();
    const s = new THREE.Vector3();
    item.matrix.decompose(p, q, s);
    return {
      pos: [p.x, p.y, p.z] as [number, number, number],
      quat: q,
      scale: [s.x, s.y, s.z] as [number, number, number],
    };
  }, [item.matrix]);

  const fillColor = isHovered ? COLOR_HOVER : isSelected ? '#2563EB' : item.color;
  const transparent = item.opacity < 1.0;

  return (
    <group position={pos} quaternion={quat} scale={scale}>
      <mesh
        geometry={asset.geometry}
        onPointerOver={(e: ThreeEvent<PointerEvent>) => {
          e.stopPropagation();
          onHover(item.node.id);
        }}
        onPointerOut={(e: ThreeEvent<PointerEvent>) => {
          e.stopPropagation();
          onHover(null);
        }}
        onClick={(e: ThreeEvent<MouseEvent>) => {
          e.stopPropagation();
          onSelect(item.node.id);
        }}
      >
        <meshStandardMaterial
          color={fillColor}
          roughness={0.55}
          metalness={0.08}
          transparent={transparent}
          opacity={item.opacity}
          depthWrite={!transparent}
          polygonOffset
          polygonOffsetFactor={1}
          polygonOffsetUnits={1}
        />
      </mesh>
      {!hideEdges && (
        <lineSegments geometry={asset.edges}>
          <lineBasicMaterial
            color={isHovered ? '#7C2D12' : COLOR_EDGE}
            transparent={transparent}
            opacity={transparent ? 0.28 : 1.0}
          />
        </lineSegments>
      )}
    </group>
  );
}

function AutoFitCamera({
  bounds,
  resetSignal,
}: {
  bounds: THREE.Box3 | null;
  resetSignal: number;
}) {
  const { camera, size } = useThree();
  const controlsRef = useRef<any>(null);

  useEffect(() => {
    if (!bounds || bounds.isEmpty()) return;
    const center = new THREE.Vector3();
    const boxSize = new THREE.Vector3();
    bounds.getCenter(center);
    bounds.getSize(boxSize);
    const maxDim = Math.max(boxSize.x, boxSize.y, boxSize.z, 100);
    const dist = maxDim * 2.2;

    camera.position.set(center.x - dist * 0.65, center.y + dist * 0.45, center.z + dist * 0.72);
    camera.up.set(0, 1, 0);
    camera.lookAt(center);

    if (camera instanceof THREE.OrthographicCamera) {
      const aspect = size.width / Math.max(1, size.height);
      const halfH = maxDim * 0.85;
      camera.top = halfH;
      camera.bottom = -halfH;
      camera.left = -halfH * aspect;
      camera.right = halfH * aspect;
      camera.zoom = 1;
      camera.near = -dist * 4;
      camera.far = dist * 6;
      camera.updateProjectionMatrix();
    }
    if (controlsRef.current) {
      controlsRef.current.target.copy(center);
      controlsRef.current.update();
    }
  }, [bounds, resetSignal, camera, size.width, size.height]);

  return <OrbitControls ref={controlsRef} makeDefault enableDamping dampingFactor={0.08} />;
}

function BoxSelectHelper({
  items,
  boxRect,
  onComplete,
}: {
  items: InstanceRenderItem[];
  boxRect: { x1: number; y1: number; x2: number; y2: number } | null;
  onComplete: (leafIds: string[]) => void;
}) {
  const { camera, size } = useThree();
  const prevBoxRef = useRef<typeof boxRect>(null);

  useEffect(() => {
    if (prevBoxRef.current && !boxRect) {
      const r = prevBoxRef.current;
      const minX = Math.min(r.x1, r.x2);
      const maxX = Math.max(r.x1, r.x2);
      const minY = Math.min(r.y1, r.y2);
      const maxY = Math.max(r.y1, r.y2);
      if (maxX - minX > 8 && maxY - minY > 8) {
        const picked: string[] = [];
        const v = new THREE.Vector3();
        for (const item of items) {
          if (item.node.bbox) {
            v.set(
              0.5 * (item.node.bbox.min[0] + item.node.bbox.max[0]),
              0.5 * (item.node.bbox.min[1] + item.node.bbox.max[1]),
              0.5 * (item.node.bbox.min[2] + item.node.bbox.max[2])
            );
          } else {
            v.setFromMatrixPosition(item.matrix);
          }
          v.project(camera);
          const sx = (v.x * 0.5 + 0.5) * size.width;
          const sy = (-v.y * 0.5 + 0.5) * size.height;
          if (sx >= minX && sx <= maxX && sy >= minY && sy <= maxY) {
            picked.push(item.node.id);
          }
        }
        if (picked.length > 0) onComplete(picked);
      }
    }
    prevBoxRef.current = boxRect;
  }, [boxRect, items, camera, size.width, size.height, onComplete]);

  return null;
}

export const CadViewer: React.FC<{
  tree: AssemblyNode;
  glbFiles: Record<string, string>;
  activeSubassembly: SubassemblySpec | null;
  activeStep: AssemblyStep | null;
  previousLeafIds: Set<string>;
  prevMode: 'grey' | 'transparent';
  explodeFactor: number;
  hoveredId: string | null;
  selectedId: string | null;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
  recordState?: RecordViewState;
  playbackState?: BuildPlaybackState;
}> = ({
  tree,
  glbFiles,
  activeSubassembly,
  activeStep,
  previousLeafIds,
  prevMode,
  explodeFactor,
  hoveredId,
  selectedId,
  onHover,
  onSelect,
  recordState,
  playbackState,
}) => {
  const [assets, setAssets] = useState<Map<string, MeshAsset>>(new Map());
  const [resetSignal, setResetSignal] = useState(0);
  const [boxRect, setBoxRect] = useState<{ x1: number; y1: number; x2: number; y2: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    const loader = new GLTFLoader();
    const entries = Object.entries(glbFiles);
    const loaded = new Map<string, MeshAsset>();

    Promise.all(
      entries.map(
        ([meshId, url]) =>
          new Promise<void>((resolve) => {
            loader.load(
              url,
              (gltf) => {
                const geoms: THREE.BufferGeometry[] = [];
                gltf.scene.traverse((obj) => {
                  if ((obj as THREE.Mesh).isMesh) {
                    const g = (obj as THREE.Mesh).geometry.clone();
                    g.deleteAttribute('color');
                    geoms.push(g);
                  }
                });
                if (geoms.length > 0) {
                  const merged = geoms.length === 1 ? geoms[0] : mergeGeometries(geoms, false);
                  if (merged) {
                    merged.computeVertexNormals();
                    const edges = new THREE.EdgesGeometry(merged, 24);
                    loaded.set(meshId, { geometry: merged, edges });
                  }
                }
                resolve();
              },
              undefined,
              () => resolve()
            );
          })
      )
    ).then(() => {
      if (!cancelled) setAssets(loaded);
    });

    return () => {
      cancelled = true;
    };
  }, [glbFiles]);

  const { items, arrows, activeLabels } = useMemo(() => {
    const allLeaves = collectLeaves(tree);
    const arrowList: ArrowSpec[] = [];
    const labelList: { id: string; part_no: string; pos: [number, number, number] }[] = [];

    if (playbackState?.enabled) {
      const leafById = new Map(allLeaves.map((n) => [n.id, n]));
      const outItems: InstanceRenderItem[] = [];
      const cur = playbackState.cursor;

      if (playbackState.mode === 'part') {
        const flat: { stepIdx: number; sp: typeof playbackState.steps[0]['parts'][0] }[] = [];
        playbackState.steps.forEach((st, sIdx) => {
          for (const sp of st.parts) flat.push({ stepIdx: sIdx, sp });
        });
        const activeIdx = Math.floor(cur);
        const frac = cur - activeIdx;
        const slideFactor = cur >= flat.length ? 0 : 1 - easeOutCubic(frac);

        flat.forEach(({ sp }, idx) => {
          if (idx > activeIdx) return;
          const isMoving = idx === activeIdx && cur < flat.length;
          const offsetScale = isMoving ? slideFactor : 0;
          const offset = new THREE.Vector3(...sp.remove_dir)
            .normalize()
            .multiplyScalar(sp.explode_dist * offsetScale);

          for (const lid of sp.leaf_ids) {
            const node = leafById.get(lid);
            if (!node) continue;
            const m = new THREE.Matrix4().fromArray(node.transform).transpose();
            if (offsetScale > 0.001) {
              m.premultiply(new THREE.Matrix4().makeTranslation(offset.x, offset.y, offset.z));
            }
            outItems.push({ node, matrix: m, color: isMoving ? COLOR_NEW : COLOR_PREV, opacity: 1.0 });
          }

          if (isMoving) {
            const c = new THREE.Vector3(...sp.center);
            const curPos = c.clone().add(offset);
            if (playbackState.showArrows && offsetScale > 0.04) {
              const d = new THREE.Vector3(...sp.remove_dir).normalize().negate();
              arrowList.push({
                id: sp.unit_id,
                start: [curPos.x, curPos.y, curPos.z],
                end: [c.x, c.y, c.z],
                dir: [d.x, d.y, d.z],
              });
            }
            if (playbackState.showLabels) {
              labelList.push({ id: sp.unit_id, part_no: sp.part_no, pos: [curPos.x, curPos.y, curPos.z] });
            }
          }
        });
      } else {
        const activeStepIdx = Math.floor(cur);
        const frac = cur - activeStepIdx;
        const slideFactor = cur >= playbackState.steps.length ? 0 : 1 - easeOutCubic(frac);
        const seenLabelPn = new Set<string>();

        playbackState.steps.forEach((st, sIdx) => {
          if (sIdx > activeStepIdx) return;
          const isMoving = sIdx === activeStepIdx && cur < playbackState.steps.length;
          const offsetScale = isMoving ? slideFactor : 0;
          for (const sp of st.parts) {
            const offset = new THREE.Vector3(...sp.remove_dir)
              .normalize()
              .multiplyScalar(sp.explode_dist * offsetScale);
            for (const lid of sp.leaf_ids) {
              const node = leafById.get(lid);
              if (!node) continue;
              const m = new THREE.Matrix4().fromArray(node.transform).transpose();
              if (offsetScale > 0.001) {
                m.premultiply(new THREE.Matrix4().makeTranslation(offset.x, offset.y, offset.z));
              }
              outItems.push({ node, matrix: m, color: isMoving ? COLOR_NEW : COLOR_PREV, opacity: 1.0 });
            }
            if (isMoving) {
              const c = new THREE.Vector3(...sp.center);
              const curPos = c.clone().add(offset);
              if (playbackState.showArrows && offsetScale > 0.04) {
                const d = new THREE.Vector3(...sp.remove_dir).normalize().negate();
                arrowList.push({
                  id: sp.unit_id,
                  start: [curPos.x, curPos.y, curPos.z],
                  end: [c.x, c.y, c.z],
                  dir: [d.x, d.y, d.z],
                });
              }
              if (playbackState.showLabels && !seenLabelPn.has(sp.part_no)) {
                seenLabelPn.add(sp.part_no);
                labelList.push({ id: sp.unit_id, part_no: sp.part_no, pos: [curPos.x, curPos.y, curPos.z] });
              }
            }
          }
        });
      }
      return { items: outItems, arrows: arrowList, activeLabels: labelList };
    }

    if (recordState?.enabled) {
      const outItems: InstanceRenderItem[] = [];
      for (const node of allLeaves) {
        if (recordState.hiddenLeafIds.has(node.id)) continue;
        if (recordState.isolatedLeafIds && !recordState.isolatedLeafIds.has(node.id)) continue;

        const isJust = recordState.justAddedLeafIds.has(node.id);
        const isSeq = recordState.sequencedLeafIds.has(node.id);
        if (!isJust && !isSeq && !recordState.showGhosts) continue;

        const m = new THREE.Matrix4().fromArray(node.transform).transpose();
        const color = isJust ? COLOR_NEW : isSeq ? COLOR_PREV : COLOR_GHOST;
        const opacity = isJust || isSeq ? (recordState.xrayMode && !isJust ? 0.45 : 1.0) : recordState.xrayMode ? 0.22 : 0.14;
        outItems.push({ node, matrix: m, color, opacity });
      }
      return { items: outItems, arrows: arrowList, activeLabels: labelList };
    }

    if (activeSubassembly) {
      const subPartMap = new Map(activeSubassembly.parts.map((p) => [p.node_id, p]));
      const outItems = allLeaves
        .filter((n) => subPartMap.has(n.id))
        .map((node) => {
          const spec = subPartMap.get(node.id)!;
          const m = new THREE.Matrix4().fromArray(node.transform).transpose();
          if (!spec.is_base && explodeFactor > 0) {
            const offset = new THREE.Vector3(...spec.explode_dir).multiplyScalar(
              spec.explode_dist * explodeFactor
            );
            m.premultiply(new THREE.Matrix4().makeTranslation(offset.x, offset.y, offset.z));
          }
          return { node, matrix: m, color: spec.is_base ? COLOR_BASE : COLOR_NEW, opacity: 1.0 };
        });
      return { items: outItems, arrows: arrowList, activeLabels: labelList };
    }

    if (activeStep) {
      const newLeafToPart = new Map<string, typeof activeStep.parts[number]>();
      for (const sp of activeStep.parts) {
        for (const lid of sp.leaf_ids) {
          newLeafToPart.set(lid, sp);
        }
        if (explodeFactor > 0.05) {
          const c = new THREE.Vector3(...sp.center);
          const d = new THREE.Vector3(...sp.remove_dir).normalize();
          const start = c.clone().addScaledVector(d, sp.explode_dist * explodeFactor);
          const installDir = d.clone().negate();
          arrowList.push({
            id: sp.unit_id,
            start: [start.x, start.y, start.z],
            end: [c.x, c.y, c.z],
            dir: [installDir.x, installDir.y, installDir.z],
          });
        }
      }

      const outItems: InstanceRenderItem[] = [];
      for (const node of allLeaves) {
        const sp = newLeafToPart.get(node.id);
        if (sp) {
          const m = new THREE.Matrix4().fromArray(node.transform).transpose();
          if (explodeFactor > 0) {
            const offset = new THREE.Vector3(...sp.remove_dir)
              .normalize()
              .multiplyScalar(sp.explode_dist * explodeFactor);
            m.premultiply(new THREE.Matrix4().makeTranslation(offset.x, offset.y, offset.z));
          }
          outItems.push({ node, matrix: m, color: COLOR_NEW, opacity: 1.0 });
        } else if (previousLeafIds.has(node.id)) {
          const m = new THREE.Matrix4().fromArray(node.transform).transpose();
          outItems.push({
            node,
            matrix: m,
            color: COLOR_PREV,
            opacity: prevMode === 'transparent' ? 0.25 : 1.0,
          });
        }
      }
      return { items: outItems, arrows: arrowList, activeLabels: labelList };
    }

    return {
      items: allLeaves.map((node) => ({
        node,
        matrix: new THREE.Matrix4().fromArray(node.transform).transpose(),
        color: COLOR_OVERVIEW,
        opacity: 1.0,
      })),
      arrows: arrowList,
      activeLabels: labelList,
    };
  }, [tree, activeSubassembly, activeStep, previousLeafIds, prevMode, explodeFactor, recordState, playbackState]);

  const bounds = useMemo(() => {
    const box = new THREE.Box3();
    // In playback without autoFrame, keep full model bounds so camera stays steady from empty scene
    const sourceLeaves =
      playbackState?.enabled && !playbackState.autoFrame ? collectLeaves(tree) : items.map((i) => i.node);
    for (const node of sourceLeaves) {
      if (node.bbox) {
        box.expandByPoint(new THREE.Vector3(...node.bbox.min));
        box.expandByPoint(new THREE.Vector3(...node.bbox.max));
      }
    }
    for (const a of arrows) {
      box.expandByPoint(new THREE.Vector3(...a.start));
      box.expandByPoint(new THREE.Vector3(...a.end));
    }
    return box.isEmpty() ? null : box;
  }, [items, arrows, tree, playbackState?.enabled, playbackState?.autoFrame]);

  const arrowHeadSize = useMemo(() => {
    if (!bounds) return 24;
    const s = new THREE.Vector3();
    bounds.getSize(s);
    return Math.max(18, Math.min(60, s.length() * 0.018));
  }, [bounds]);

  const hoveredNode = useMemo(
    () => items.find((i) => i.node.id === hoveredId)?.node ?? null,
    [items, hoveredId]
  );

  return (
    <div
      className="relative w-full h-full bg-white select-none"
      onPointerDown={(e) => {
        if (recordState?.enabled && e.shiftKey) {
          const rect = e.currentTarget.getBoundingClientRect();
          const x = e.clientX - rect.left;
          const y = e.clientY - rect.top;
          setBoxRect({ x1: x, y1: y, x2: x, y2: y });
        }
      }}
      onPointerMove={(e) => {
        if (boxRect) {
          const rect = e.currentTarget.getBoundingClientRect();
          setBoxRect((prev) => (prev ? { ...prev, x2: e.clientX - rect.left, y2: e.clientY - rect.top } : null));
        }
      }}
      onPointerUp={() => {
        if (boxRect) setBoxRect(null);
      }}
    >
      <Canvas
        orthographic
        dpr={[1, 2]}
        gl={{ antialias: true, preserveDrawingBuffer: true }}
        onPointerMissed={() => onSelect(null)}
      >
        <color attach="background" args={['#ffffff']} />
        <ambientLight intensity={0.72} />
        <directionalLight position={[1200, 1800, 1500]} intensity={0.85} />
        <directionalLight position={[-1200, -800, -1000]} intensity={0.35} />
        <directionalLight position={[0, -1200, 1000]} intensity={0.25} />

        <AutoFitCamera bounds={bounds} resetSignal={resetSignal} />
        {recordState?.enabled && (
          <BoxSelectHelper items={items} boxRect={boxRect} onComplete={recordState.onBoxSelectLeafIds} />
        )}

        {items.map((item) => {
          const asset = item.node.mesh_id ? assets.get(item.node.mesh_id) : undefined;
          if (!asset) return null;
          return (
            <PartMesh
              key={item.node.id}
              item={item}
              asset={asset}
              isHovered={hoveredId === item.node.id}
              isSelected={selectedId === item.node.id}
              hideEdges={!!(playbackState?.enabled && playbackState.isPlaying && item.color === COLOR_PREV)}
              onHover={onHover}
              onSelect={(id) => {
                if (recordState?.enabled && id && !boxRect) {
                  recordState.onRecordClick(id);
                } else {
                  onSelect(id);
                }
              }}
            />
          );
        })}

        {arrows.map((a) => (
          <ExplodeArrow key={a.id} arrow={a} headSize={arrowHeadSize} />
        ))}

        {activeLabels.map((lbl) => (
          <Html key={lbl.id} position={lbl.pos} center style={{ pointerEvents: 'none' }}>
            <div className="px-1.5 py-0.5 rounded bg-[#FBF3D5] border border-[#0B2A4A] text-[#0B2A4A] text-[10px] font-bold shadow-sm whitespace-nowrap">
              {lbl.part_no}
            </div>
          </Html>
        ))}
      </Canvas>

      {boxRect && (
        <div
          className="absolute border-2 border-dashed border-[#3F7CCB] bg-[#3F7CCB]/10 pointer-events-none"
          style={{
            left: Math.min(boxRect.x1, boxRect.x2),
            top: Math.min(boxRect.y1, boxRect.y2),
            width: Math.abs(boxRect.x2 - boxRect.x1),
            height: Math.abs(boxRect.y2 - boxRect.y1),
          }}
        />
      )}

      <div className="absolute top-3 right-3 flex items-center gap-2">
        <button
          onClick={() => setResetSignal((s) => s + 1)}
          className="px-2.5 py-1 text-xs font-semibold bg-white/95 border border-slate-300 rounded shadow-sm hover:bg-slate-100 text-[#0B2A4A]"
        >
          Reset Iso View
        </button>
      </div>

      {hoveredNode && (
        <div className="absolute bottom-3 left-3 px-3 py-1.5 bg-[#FBF3D5] border border-[#0B2A4A] rounded shadow-sm text-xs text-[#0B2A4A]">
          <span className="font-bold">{hoveredNode.part_no}</span>
          <span className="ml-2 text-slate-600">{hoveredNode.step_name}</span>
        </div>
      )}

      {assets.size < Object.keys(glbFiles).length && (
        <div className="absolute top-3 left-3 px-2.5 py-1 bg-slate-900/80 text-white text-xs rounded">
          Loading meshes {assets.size}/{Object.keys(glbFiles).length}...
        </div>
      )}
    </div>
  );
};
