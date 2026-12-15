import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Canvas, ThreeEvent, useThree } from '@react-three/fiber';
import { GizmoHelper, GizmoViewcube, Html, Line, OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import type { AssemblyNode, AssemblyStep, StepCamera, SubassemblySpec } from '../types';
import { CanvasHUD, HUDSlot } from './CanvasHUD';
import { renderMeshThumbnails } from '../utils/partThumbnails';

const COLOR_OVERVIEW = '#8FA9D0';
const COLOR_BASE = '#8FA9D0';
const COLOR_NEW = '#3F7CCB';
const COLOR_PREV = '#B9BCC1';
const COLOR_HOVER = '#E4572E';
const COLOR_LOCATE = '#FDBA74';
const COLOR_LOCATE_HALO = '#FB923C';
const COLOR_LOCATE_EDGE = '#C2410C';
const COLOR_ARROW = '#E4572E';
const COLOR_EDGE = '#0B2A4A';
const COLOR_GHOST = '#94A3B8';

export interface RecordViewState {
  enabled: boolean;
  sequencedLeafIds: Set<string>;
  justAddedLeafIds: Set<string>;
  highlightedLeafIds: Set<string>;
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
  colorByVerdict?: boolean;
  simVerdictByUnitId?: Record<string, 'green' | 'amber' | 'red'>;
  toolConeByUnitId?: Record<string, { start_offset: number[]; end_offset: number[]; length_mm: number }>;
}

const SIM_VERDICT_COLORS: Record<'green' | 'amber' | 'red', string> = {
  green: '#16a34a',
  amber: '#d97706',
  red: '#dc2626',
};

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
  isLocated,
  hideEdges,
  clipPlane,
  onHover,
  onSelect,
  onContextMenu,
  onDoubleClick,
}: {
  item: InstanceRenderItem;
  asset: MeshAsset;
  isHovered: boolean;
  isSelected: boolean;
  isLocated: boolean;
  hideEdges?: boolean;
  clipPlane?: THREE.Plane | null;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null, altKey?: boolean) => void;
  onContextMenu?: (id: string, clientX: number, clientY: number) => void;
  onDoubleClick?: () => void;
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

  const fillColor = isHovered
    ? COLOR_HOVER
    : isLocated
    ? COLOR_LOCATE
    : isSelected
    ? '#2563EB'
    : item.color;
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
          onSelect(item.node.id, e.altKey);
        }}
        onDoubleClick={(e: ThreeEvent<MouseEvent>) => {
          e.stopPropagation();
          onDoubleClick?.();
        }}
        onContextMenu={(e: ThreeEvent<MouseEvent>) => {
          e.stopPropagation();
          e.nativeEvent.preventDefault();
          onContextMenu?.(item.node.id, e.nativeEvent.clientX, e.nativeEvent.clientY);
        }}
      >
        <meshStandardMaterial
          color={fillColor}
          roughness={0.55}
          metalness={0.08}
          transparent={transparent}
          opacity={item.opacity}
          depthWrite={!transparent}
          side={clipPlane ? THREE.DoubleSide : THREE.FrontSide}
          clippingPlanes={clipPlane ? [clipPlane] : []}
          polygonOffset
          polygonOffsetFactor={1}
          polygonOffsetUnits={1}
        />
      </mesh>
      {isLocated && (
        <mesh
          geometry={asset.geometry}
          scale={[1.018, 1.018, 1.018]}
        >
          <meshBasicMaterial
            color={COLOR_LOCATE_HALO}
            side={THREE.BackSide}
            depthTest={false}
            transparent={true}
            opacity={0.9}
          />
        </mesh>
      )}
      {!hideEdges && (
        <lineSegments geometry={asset.edges}>
          <lineBasicMaterial
            color={isHovered ? '#7C2D12' : isLocated ? COLOR_LOCATE_EDGE : COLOR_EDGE}
            transparent={transparent}
            opacity={transparent ? 0.28 : 1.0}
          />
        </lineSegments>
      )}
    </group>
  );
}

function ExplodeGizmoHandle({
  center,
  removeDir,
  explodeDist,
  collisionFree,
  headSize,
  onDragStateChange,
  onChange,
  onCommit,
  onCancel,
}: {
  center: [number, number, number];
  removeDir: [number, number, number];
  explodeDist: number;
  collisionFree: boolean | null;
  headSize: number;
  onDragStateChange: (dragging: boolean) => void;
  onChange: (dir: [number, number, number], dist: number) => void;
  onCommit: (dir: [number, number, number], dist: number) => void;
  onCancel?: () => void;
}) {
  const { camera, gl } = useThree();
  const draggingRef = useRef(false);
  const baseRef = useRef<{ dir: [number, number, number]; dist: number }>({ dir: removeDir, dist: explodeDist });
  const latestRef = useRef<{ dir: [number, number, number]; dist: number }>({ dir: removeDir, dist: explodeDist });
  const [dragPreview, setDragPreview] = useState<{ dir: [number, number, number]; dist: number } | null>(null);

  const activeDir = dragPreview?.dir ?? removeDir;
  const activeDist = dragPreview?.dist ?? explodeDist;

  const cVec = useMemo(() => new THREE.Vector3(...center), [center]);
  const dVec = useMemo(() => {
    const v = new THREE.Vector3(...activeDir);
    return v.lengthSq() > 1e-6 ? v.normalize() : new THREE.Vector3(0, 1, 0);
  }, [activeDir]);
  const handlePos = useMemo(() => cVec.clone().addScaledVector(dVec, activeDist), [cVec, dVec, activeDist]);

  useEffect(() => {
    baseRef.current = { dir: removeDir, dist: explodeDist };
    if (!draggingRef.current) {
      latestRef.current = { dir: removeDir, dist: explodeDist };
    }
  }, [removeDir, explodeDist]);

  useEffect(() => {
    const dom = gl.domElement;
    const raycaster = new THREE.Raycaster();
    const plane = new THREE.Plane();
    const hitPt = new THREE.Vector3();

    const computeVec = (clientX: number, clientY: number): { dir: [number, number, number]; dist: number } | null => {
      const rect = dom.getBoundingClientRect();
      const ndc = new THREE.Vector2(
        ((clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1,
        -((clientY - rect.top) / Math.max(1, rect.height)) * 2 + 1
      );
      raycaster.setFromCamera(ndc, camera);
      const camDir = new THREE.Vector3();
      camera.getWorldDirection(camDir);
      plane.setFromNormalAndCoplanarPoint(camDir, cVec);
      if (!raycaster.ray.intersectPlane(plane, hitPt)) return null;
      const delta = hitPt.clone().sub(cVec);
      const dist = Math.max(10, Math.round(delta.length()));
      if (delta.lengthSq() < 1e-4) return null;
      delta.normalize();
      // Soft-snap within ~8 deg of cardinal axes for crisp engineering directions
      const cardinals = [
        new THREE.Vector3(1, 0, 0),
        new THREE.Vector3(-1, 0, 0),
        new THREE.Vector3(0, 1, 0),
        new THREE.Vector3(0, -1, 0),
        new THREE.Vector3(0, 0, 1),
        new THREE.Vector3(0, 0, -1),
      ];
      for (const ax of cardinals) {
        if (delta.dot(ax) > 0.99) {
          delta.copy(ax);
          break;
        }
      }
      return {
        dir: [
          Math.round(delta.x * 1000) / 1000,
          Math.round(delta.y * 1000) / 1000,
          Math.round(delta.z * 1000) / 1000,
        ],
        dist,
      };
    };

    const rollbackDrag = () => {
      if (!draggingRef.current) return;
      draggingRef.current = false;
      latestRef.current = baseRef.current;
      setDragPreview(null);
      onDragStateChange(false);
      onCancel?.();
    };

    const onMove = (e: PointerEvent) => {
      if (!draggingRef.current) return;
      const res = computeVec(e.clientX, e.clientY);
      if (res) {
        latestRef.current = res;
        setDragPreview(res);
        onChange(res.dir, res.dist);
      }
    };
    const onUp = () => {
      if (!draggingRef.current) return;
      draggingRef.current = false;
      setDragPreview(null);
      onDragStateChange(false);
      onCommit(latestRef.current.dir, latestRef.current.dist);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && draggingRef.current) {
        e.preventDefault();
        e.stopPropagation();
        rollbackDrag();
      }
    };
    const onBlur = () => rollbackDrag();

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('keydown', onKeyDown, true);
    window.addEventListener('blur', onBlur);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('keydown', onKeyDown, true);
      window.removeEventListener('blur', onBlur);
      if (draggingRef.current) rollbackDrag();
    };
  }, [camera, gl, cVec, onChange, onCommit, onCancel, onDragStateChange]);

  const col = collisionFree === true ? '#16A34A' : collisionFree === false ? '#DC2626' : '#E4572E';
  return (
    <group>
      <Line points={[center, [handlePos.x, handlePos.y, handlePos.z]]} color={col} lineWidth={3} />
      <mesh
        position={handlePos}
        onPointerDown={(e: ThreeEvent<PointerEvent>) => {
          e.stopPropagation();
          draggingRef.current = true;
          onDragStateChange(true);
        }}
      >
        <sphereGeometry args={[Math.max(14, headSize * 0.6), 16, 16]} />
        <meshBasicMaterial color={col} />
      </mesh>
    </group>
  );
}


function AutoFitCamera({
  bounds,
  fitKey,
  autoFrame,
  resetSignal,
  focusBounds,
  focusSignal,
  controlsEnabled,
  onRegisterGl,
}: {
  bounds: THREE.Box3 | null;
  fitKey: string;
  autoFrame: boolean;
  resetSignal: number;
  focusBounds: THREE.Box3 | null;
  focusSignal: number;
  controlsEnabled: boolean;
  onRegisterGl: (gl: THREE.WebGLRenderer, scene: THREE.Scene, camera: THREE.Camera, target?: THREE.Vector3) => void;
}) {
  const { camera, size, gl, scene } = useThree();
  const controlsRef = useRef<any>(null);
  const lastFitRef = useRef<string>('');
  const lastFocusRef = useRef<number>(0);
  const halfHRef = useRef<number>(400);

  useEffect(() => {
    onRegisterGl(gl, scene, camera, controlsRef.current?.target);
  }, [gl, scene, camera, onRegisterGl]);

  // Fit camera when model/subassembly/reset changes
  useEffect(() => {
    if (!bounds || bounds.isEmpty()) return;
    const triggerKey = `${fitKey}:${resetSignal}`;
    const shouldFit = autoFrame || lastFitRef.current !== triggerKey;
    if (!shouldFit) return;
    lastFitRef.current = triggerKey;

    const center = new THREE.Vector3();
    const boxSize = new THREE.Vector3();
    bounds.getCenter(center);
    bounds.getSize(boxSize);
    const maxDim = Math.max(boxSize.x, boxSize.y, boxSize.z, 100);
    const dist = maxDim * 2.2;
    const halfH = maxDim * 0.85;
    halfHRef.current = halfH;

    camera.position.set(center.x - dist * 0.65, center.y + dist * 0.45, center.z + dist * 0.72);
    camera.up.set(0, 1, 0);
    camera.lookAt(center);

    if (camera instanceof THREE.OrthographicCamera) {
      const aspect = size.width / Math.max(1, size.height);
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
  }, [bounds, fitKey, autoFrame, resetSignal, camera, size.width, size.height]);

  // Fit camera cleanly onto selected part / subset while preserving current view angle
  useEffect(() => {
    if (focusSignal === 0 || focusSignal === lastFocusRef.current) return;
    lastFocusRef.current = focusSignal;
    const targetBox = focusBounds && !focusBounds.isEmpty() ? focusBounds : bounds;
    if (!targetBox || targetBox.isEmpty()) return;

    const center = new THREE.Vector3();
    const boxSize = new THREE.Vector3();
    targetBox.getCenter(center);
    targetBox.getSize(boxSize);
    const maxDim = Math.max(boxSize.x, boxSize.y, boxSize.z, 40);
    const dist = maxDim * 2.4;
    const halfH = maxDim * 0.95;
    halfHRef.current = halfH;

    const oldTarget = controlsRef.current ? controlsRef.current.target.clone() : new THREE.Vector3();
    const viewDir = camera.position.clone().sub(oldTarget);
    if (viewDir.lengthSq() < 1e-4) viewDir.set(-0.65, 0.45, 0.72);
    viewDir.normalize();

    camera.position.copy(center).addScaledVector(viewDir, dist);
    camera.lookAt(center);
    if (camera instanceof THREE.OrthographicCamera) {
      const aspect = size.width / Math.max(1, size.height);
      camera.top = halfH;
      camera.bottom = -halfH;
      camera.left = -halfH * aspect;
      camera.right = halfH * aspect;
      camera.zoom = 1;
      camera.near = -Math.max(dist * 6, 2000);
      camera.far = Math.max(dist * 10, 4000);
      camera.updateProjectionMatrix();
    }
    if (controlsRef.current) {
      controlsRef.current.target.copy(center);
      controlsRef.current.update();
    }
  }, [focusSignal, focusBounds, bounds, camera, size.width, size.height]);

  // Preserve zoom & camera angle while keeping orthographic aspect undistorted on viewport resize
  useEffect(() => {
    if (!(camera instanceof THREE.OrthographicCamera)) return;
    const aspect = size.width / Math.max(1, size.height);
    const halfH = halfHRef.current;
    camera.top = halfH;
    camera.bottom = -halfH;
    camera.left = -halfH * aspect;
    camera.right = halfH * aspect;
    camera.updateProjectionMatrix();
  }, [camera, size.width, size.height]);

  return <OrbitControls ref={controlsRef} makeDefault enabled={controlsEnabled} enableDamping dampingFactor={0.08} />;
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
  fileHash: string;
  upAxis?: string;
  tree: AssemblyNode;
  glbFiles: Record<string, string>;
  activeSubassembly: SubassemblySpec | null;
  activeStep: AssemblyStep | null;
  previousLeafIds: Set<string>;
  prevMode: 'grey' | 'transparent';
  explodeFactor: number;
  hoveredId: string | null;
  selectedId: string | null;
  hiddenLeafIds?: Set<string>;
  isolatedLeafIds?: Set<string> | null;
  suppressedLeafIds?: Set<string>;
  reachableLeafIds?: Set<string>;
  fitSelectedSeq?: number;
  gizmoSpec?: {
    unitId: string;
    center: [number, number, number];
    removeDir: [number, number, number];
    explodeDist: number;
    collisionFree: boolean | null;
    blockingPartNos?: string[];
  } | null;
  onGizmoChange?: (unitId: string, dir: [number, number, number], dist: number) => void;
  onGizmoCommit?: (unitId: string, dir: [number, number, number], dist: number) => void;
  onGizmoCancel?: (unitId: string) => void;
  onFitSelected?: () => void;
  onDoubleClick?: () => void;
  locateUnitId?: string | null;
  locatedLeafIds?: Set<string>;
  locateStepIdx?: number | null;
  locateStepTitle?: string | null;
  onGoToStep?: (idx: number) => void;
  onHideLeaf?: (id: string) => void;
  onIsolateLeaf?: (id: string) => void;
  onShowAllLeaves?: () => void;
  onLocateInTree?: (id: string) => void;
  onShowHelp?: () => void;
  onMeshesSettled?: (fileHash: string) => void;
  onMeshLoadingChange?: (state: { loaded: number; total: number } | null) => void;
  onThumbnailsReady?: (thumbnails: Record<string, string>) => void;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
  recordState?: RecordViewState;
  playbackState?: BuildPlaybackState;
  onCaptureReady?: (captureFn: (() => string | null) | null) => void;
  onCaptureCameraReady?: (camFn: (() => StepCamera | null) | null) => void;
  // HUD slots for overlay positioning (managed by CanvasHUD)
  hudTopLeft?: React.ReactNode;
  hudTopCenter?: React.ReactNode;
  hudTopRight?: React.ReactNode;
  hudBottomLeft?: React.ReactNode;
  hudBottomCenter?: React.ReactNode;
  hudBottomRight?: React.ReactNode;
}> = ({
  fileHash,
  upAxis,
  tree,
  glbFiles,
  activeSubassembly,
  activeStep,
  previousLeafIds,
  prevMode,
  explodeFactor,
  hoveredId,
  selectedId,
  hiddenLeafIds,
  isolatedLeafIds,
  suppressedLeafIds,
  reachableLeafIds,
  fitSelectedSeq = 0,
  gizmoSpec,
  onGizmoChange,
  onGizmoCommit,
  onGizmoCancel,
  onFitSelected,
  onDoubleClick,
  locateUnitId,
  locatedLeafIds,
  locateStepIdx,
  locateStepTitle,
  onGoToStep,
  onHideLeaf,
  onIsolateLeaf,
  onShowAllLeaves,
  onLocateInTree,
  onShowHelp,
  onMeshesSettled,
  onMeshLoadingChange,
  onThumbnailsReady,
  onHover,
  onSelect,
  recordState,
  playbackState,
  onCaptureReady,
  onCaptureCameraReady,
  hudTopLeft,
  hudTopCenter,
  hudTopRight,
  hudBottomLeft,
  hudBottomCenter,
  hudBottomRight,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const [assets, setAssets] = useState<Map<string, MeshAsset>>(new Map());
  const assetsRef = useRef<Map<string, MeshAsset>>(new Map());
  const [settledCount, setSettledCount] = useState(0);
  const [resetSignal, setResetSignal] = useState(0);
  const [internalFocusSeq, setInternalFocusSeq] = useState(0);
  const [shiftHeld, setShiftHeld] = useState(false);
  const [draggingGizmo, setDraggingGizmo] = useState(false);
  const [showSectionUI, setShowSectionUI] = useState(false);
  const [sectionAxis, setSectionAxis] = useState<'off' | 'x' | 'y' | 'z'>('off');
  const [sectionFrac, setSectionFrac] = useState(0.5);
  const [sectionFlip, setSectionFlip] = useState(false);
  const [boxRect, setBoxRect] = useState<{ x1: number; y1: number; x2: number; y2: number } | null>(null);
  const [contextMenu, setContextMenu] = useState<{ leafId: string; x: number; y: number } | null>(null);
  const glStateRef = useRef<{ gl: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.Camera; target?: THREE.Vector3 } | null>(null);
  const settledNotifiedHashRef = useRef<string>('');

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      setShiftHeld(e.shiftKey);
      if (e.key === 'Escape') setContextMenu(null);
    };
    const onPointerUp = () => setBoxRect(null);
    const onWinClick = () => setContextMenu(null);
    window.addEventListener('keydown', onKey);
    window.addEventListener('keyup', onKey);
    window.addEventListener('pointerup', onPointerUp);
    window.addEventListener('click', onWinClick);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('keyup', onKey);
      window.removeEventListener('pointerup', onPointerUp);
      window.removeEventListener('click', onWinClick);
    };
  }, []);

  useEffect(() => {
    if (!onCaptureReady) return;
    onCaptureReady(() => {
      const st = glStateRef.current;
      if (!st) return null;
      st.gl.render(st.scene, st.camera);
      return st.gl.domElement.toDataURL('image/png');
    });
    return () => onCaptureReady(null);
  }, [onCaptureReady]);

  useEffect(() => {
    if (!onCaptureCameraReady) return;
    onCaptureCameraReady(() => {
      const st = glStateRef.current;
      if (!st) return null;
      const p = st.camera.position;
      const t = st.target ?? new THREE.Vector3();
      const z = st.camera instanceof THREE.OrthographicCamera ? st.camera.zoom : 1.0;
      return {
        position: [Math.round(p.x * 100) / 100, Math.round(p.y * 100) / 100, Math.round(p.z * 100) / 100],
        target: [Math.round(t.x * 100) / 100, Math.round(t.y * 100) / 100, Math.round(t.z * 100) / 100],
        zoom: z,
      };
    });
    return () => onCaptureCameraReady(null);
  }, [onCaptureCameraReady]);

  useEffect(() => {
    let cancelled = false;
    const loader = new GLTFLoader();
    const entries = Object.entries(glbFiles);
    const loaded = new Map<string, MeshAsset>();
    setSettledCount(0);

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
                if (!cancelled) setSettledCount((c) => c + 1);
                resolve();
              },
              undefined,
              () => {
                if (!cancelled) setSettledCount((c) => c + 1);
                resolve();
              }
            );
          })
      )
    ).then(() => {
      if (cancelled) {
        loaded.forEach((a) => {
          a.geometry.dispose();
          a.edges.dispose();
        });
        return;
      }
      assetsRef.current.forEach((a) => {
        a.geometry.dispose();
        a.edges.dispose();
      });
      assetsRef.current = loaded;
      setAssets(loaded);
      if (onThumbnailsReady) {
        requestAnimationFrame(() => {
          if (!cancelled) onThumbnailsReady(renderMeshThumbnails(loaded));
        });
      }
    });

    return () => {
      cancelled = true;
    };
  }, [glbFiles]);

  useEffect(() => {
    return () => {
      assetsRef.current.forEach((a) => {
        a.geometry.dispose();
        a.edges.dispose();
      });
      assetsRef.current = new Map();
    };
  }, []);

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
            const sv = playbackState.colorByVerdict ? playbackState.simVerdictByUnitId?.[sp.unit_id] : undefined;
            const pColor = sv ? SIM_VERDICT_COLORS[sv] : (isMoving ? COLOR_NEW : COLOR_PREV);
            outItems.push({ node, matrix: m, color: pColor, opacity: 1.0 });
          }

          if (isMoving) {
            const c = new THREE.Vector3(...sp.center);
            const curPos = c.clone().add(offset);
            if (playbackState.showArrows && offsetScale > 0.04 && sp.explode_dist > 10) {
              const d = new THREE.Vector3(...sp.remove_dir).normalize().negate();
              arrowList.push({
                id: sp.unit_id,
                start: [curPos.x, curPos.y, curPos.z],
                end: [c.x, c.y, c.z],
                dir: [d.x, d.y, d.z],
              });
            }
            const tc = playbackState.toolConeByUnitId?.[sp.unit_id];
            if (tc) {
              const ts = new THREE.Vector3(...tc.start_offset).add(c);
              const te = new THREE.Vector3(...tc.end_offset).add(c);
              const td = te.clone().sub(ts).normalize();
              arrowList.push({
                id: `cone_${sp.unit_id}`,
                start: [te.x, te.y, te.z],
                end: [ts.x, ts.y, ts.z],
                dir: [td.x, td.y, td.z],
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
              const sv = playbackState.colorByVerdict ? playbackState.simVerdictByUnitId?.[sp.unit_id] : undefined;
              const pColor = sv ? SIM_VERDICT_COLORS[sv] : (isMoving ? COLOR_NEW : COLOR_PREV);
              outItems.push({ node, matrix: m, color: pColor, opacity: 1.0 });
            }
            if (isMoving) {
              const c = new THREE.Vector3(...sp.center);
              const curPos = c.clone().add(offset);
              if (playbackState.showArrows && offsetScale > 0.04 && sp.explode_dist > 10) {
                const d = new THREE.Vector3(...sp.remove_dir).normalize().negate();
                arrowList.push({
                  id: sp.unit_id,
                  start: [curPos.x, curPos.y, curPos.z],
                  end: [c.x, c.y, c.z],
                  dir: [d.x, d.y, d.z],
                });
              }
              const tc = playbackState.toolConeByUnitId?.[sp.unit_id];
              if (tc) {
                const ts = new THREE.Vector3(...tc.start_offset).add(c);
                const te = new THREE.Vector3(...tc.end_offset).add(c);
                const td = te.clone().sub(ts).normalize();
                arrowList.push({
                  id: `cone_${sp.unit_id}`,
                  start: [te.x, te.y, te.z],
                  end: [ts.x, ts.y, ts.z],
                  dir: [td.x, td.y, td.z],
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

        const isLocate = recordState.highlightedLeafIds.has(node.id);
        const isJust = recordState.justAddedLeafIds.has(node.id);
        const isSeq = recordState.sequencedLeafIds.has(node.id);
        const isReachable = !!reachableLeafIds?.has(node.id) && !isSeq;
        if (!isLocate && !isJust && !isSeq && !isReachable && !recordState.showGhosts) continue;

        const m = new THREE.Matrix4().fromArray(node.transform).transpose();
        const color = isLocate ? COLOR_LOCATE : isJust ? COLOR_NEW : isSeq ? COLOR_PREV : isReachable ? '#10B981' : COLOR_GHOST;
        const opacity =
          isLocate || isJust || isSeq
            ? recordState.xrayMode && !isJust && !isLocate
              ? 0.45
              : 1.0
            : isReachable
            ? 0.42
            : recordState.xrayMode
            ? 0.22
            : 0.14;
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
        if (explodeFactor > 0.05 && sp.explode_dist > 10) {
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
          if (explodeFactor > 0 && sp.explode_dist > 0) {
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
        color: reachableLeafIds?.has(node.id) ? '#10B981' : COLOR_OVERVIEW,
        opacity: 1.0,
      })),
      arrows: arrowList,
      activeLabels: labelList,
    };
  }, [tree, activeSubassembly, activeStep, previousLeafIds, prevMode, explodeFactor, recordState, playbackState, reachableLeafIds]);

  const effectiveHidden = recordState?.enabled ? recordState.hiddenLeafIds : hiddenLeafIds;
  const effectiveIsolated = recordState?.enabled ? recordState.isolatedLeafIds : isolatedLeafIds;

  const visibleItems = useMemo(() => {
    if (!effectiveHidden?.size && !effectiveIsolated && !suppressedLeafIds?.size) return items;
    return items.filter((it) => {
      if (suppressedLeafIds?.has(it.node.id)) return false;
      if (effectiveHidden?.has(it.node.id)) return false;
      if (effectiveIsolated && !effectiveIsolated.has(it.node.id)) return false;
      return true;
    });
  }, [items, effectiveHidden, effectiveIsolated, suppressedLeafIds]);

  const focusTargetBounds = useMemo(() => {
    const idsToFrame = new Set<string>();
    if (selectedId) idsToFrame.add(selectedId);
    if (recordState?.enabled) {
      recordState.highlightedLeafIds.forEach((lid) => idsToFrame.add(lid));
    }
    if (idsToFrame.size === 0) return null;
    const box = new THREE.Box3();
    for (const it of visibleItems) {
      if (idsToFrame.has(it.node.id) && it.node.bbox) {
        box.expandByPoint(new THREE.Vector3(...it.node.bbox.min));
        box.expandByPoint(new THREE.Vector3(...it.node.bbox.max));
      }
    }
    return box.isEmpty() ? null : box;
  }, [selectedId, recordState?.enabled, recordState?.highlightedLeafIds, visibleItems]);

  const modelBounds = useMemo(() => {
    const box = new THREE.Box3();
    for (const node of collectLeaves(tree)) {
      if (node.bbox) {
        box.expandByPoint(new THREE.Vector3(...node.bbox.min));
        box.expandByPoint(new THREE.Vector3(...node.bbox.max));
      }
    }
    return box.isEmpty() ? null : box;
  }, [tree]);

  const clipPlane = useMemo(() => {
    if (sectionAxis === 'off' || !modelBounds) return null;
    const idx = sectionAxis === 'x' ? 0 : sectionAxis === 'y' ? 1 : 2;
    const minV = modelBounds.min.getComponent(idx);
    const maxV = modelBounds.max.getComponent(idx);
    const cutVal = minV + (maxV - minV) * sectionFrac;
    const n = new THREE.Vector3(
      sectionAxis === 'x' ? 1 : 0,
      sectionAxis === 'y' ? 1 : 0,
      sectionAxis === 'z' ? 1 : 0
    );
    if (sectionFlip) n.negate();
    const pt = new THREE.Vector3();
    pt.setComponent(idx, cutVal);
    return new THREE.Plane().setFromNormalAndCoplanarPoint(n, pt);
  }, [sectionAxis, sectionFrac, sectionFlip, modelBounds]);

  const activeBounds = useMemo(() => {
    if (!(playbackState?.enabled && playbackState.autoFrame) && !activeSubassembly) {
      return modelBounds;
    }
    const box = new THREE.Box3();
    for (const i of items) {
      if (i.node.bbox) {
        box.expandByPoint(new THREE.Vector3(...i.node.bbox.min));
        box.expandByPoint(new THREE.Vector3(...i.node.bbox.max));
      }
    }
    for (const a of arrows) {
      box.expandByPoint(new THREE.Vector3(...a.start));
      box.expandByPoint(new THREE.Vector3(...a.end));
    }
    return box.isEmpty() ? modelBounds : box;
  }, [modelBounds, items, arrows, playbackState?.enabled, playbackState?.autoFrame, activeSubassembly]);

  const arrowHeadSize = useMemo(() => {
    if (!activeBounds) return 24;
    const s = new THREE.Vector3();
    activeBounds.getSize(s);
    return Math.max(18, Math.min(60, s.length() * 0.018));
  }, [activeBounds]);

  const hoveredNode = useMemo(
    () => visibleItems.find((i) => i.node.id === hoveredId)?.node ?? null,
    [visibleItems, hoveredId]
  );

  const contextNode = useMemo(
    () => (contextMenu ? visibleItems.find((i) => i.node.id === contextMenu.leafId)?.node ?? null : null),
    [visibleItems, contextMenu]
  );

  const totalMeshes = Object.keys(glbFiles).length;
  const fitKey = `${fileHash}:${upAxis ?? '+Y'}:${activeSubassembly?.part_no ?? ''}`;

  useEffect(() => {
    onMeshLoadingChange?.(
      totalMeshes > 0 && settledCount < totalMeshes ? { loaded: settledCount, total: totalMeshes } : null
    );
    return () => onMeshLoadingChange?.(null);
  }, [onMeshLoadingChange, settledCount, totalMeshes]);

  useEffect(() => {
    if (totalMeshes > 0 && settledCount >= totalMeshes && settledNotifiedHashRef.current !== fileHash) {
      settledNotifiedHashRef.current = fileHash;
      const timer = setTimeout(() => {
        onMeshesSettled?.(fileHash);
      }, 350);
      return () => clearTimeout(timer);
    }
  }, [fileHash, totalMeshes, settledCount, onMeshesSettled]);

  return (
    <div
      ref={containerRef}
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
        gl={{ antialias: true, preserveDrawingBuffer: true, localClippingEnabled: true }}
        onPointerMissed={() => onSelect(null)}
      >
        <color attach="background" args={['#F4F7FB']} />
        <ambientLight intensity={0.72} />
        <directionalLight position={[1200, 1800, 1500]} intensity={0.85} />
        <directionalLight position={[-1200, -800, -1000]} intensity={0.35} />
        <directionalLight position={[0, -1200, 1000]} intensity={0.25} />

        <AutoFitCamera
          bounds={activeBounds}
          fitKey={fitKey}
          autoFrame={!!(playbackState?.enabled && playbackState.autoFrame)}
          resetSignal={resetSignal}
          focusBounds={focusTargetBounds}
          focusSignal={fitSelectedSeq + internalFocusSeq}
          controlsEnabled={!boxRect && !draggingGizmo && !(recordState?.enabled && shiftHeld)}
          onRegisterGl={(gl, scene, camera, target) => {
            glStateRef.current = { gl, scene, camera, target };
          }}
        />
        <GizmoHelper alignment="bottom-right" margin={[62, 62]}>
          <GizmoViewcube
            color="#e2e8f0"
            strokeColor="#334155"
            textColor="#0B2A4A"
            hoverColor="#3F7CCB"
            opacity={0.96}
          />
        </GizmoHelper>
        {recordState?.enabled && (
          <BoxSelectHelper items={visibleItems} boxRect={boxRect} onComplete={recordState.onBoxSelectLeafIds} />
        )}

        {visibleItems.map((item) => {
          const asset = item.node.mesh_id ? assets.get(item.node.mesh_id) : undefined;
          if (!asset) return null;
          return (
            <PartMesh
              key={item.node.id}
              item={item}
              asset={asset}
              isHovered={hoveredId === item.node.id}
              isSelected={selectedId === item.node.id}
              isLocated={locatedLeafIds?.has(item.node.id) ?? false}
              hideEdges={!!(playbackState?.enabled && playbackState.isPlaying && item.color === COLOR_PREV)}
              clipPlane={clipPlane}
              onHover={onHover}
              onDoubleClick={onDoubleClick}
              onSelect={(id, altKey) => {
                setContextMenu(null);
                if (recordState?.enabled && id && !boxRect && !altKey) {
                  recordState.onRecordClick(id);
                } else {
                  onSelect(id);
                }
              }}
              onContextMenu={(id, clientX, clientY) => {
                onSelect(id);
                const rect = containerRef.current?.getBoundingClientRect();
                if (!rect) return;
                const x = Math.min(Math.max(8, clientX - rect.left), Math.max(8, rect.width - 190));
                const y = Math.min(Math.max(8, clientY - rect.top), Math.max(8, rect.height - 210));
                setContextMenu({ leafId: id, x, y });
              }}
            />
          );
        })}

        {arrows.map((a) => (
          <ExplodeArrow key={a.id} arrow={a} headSize={arrowHeadSize} />
        ))}

        {gizmoSpec && onGizmoChange && onGizmoCommit && (
          <ExplodeGizmoHandle
            center={gizmoSpec.center}
            removeDir={gizmoSpec.removeDir}
            explodeDist={gizmoSpec.explodeDist}
            collisionFree={gizmoSpec.collisionFree}
            headSize={arrowHeadSize}
            onDragStateChange={setDraggingGizmo}
            onChange={(dir, dist) => onGizmoChange(gizmoSpec.unitId, dir, dist)}
            onCommit={(dir, dist) => onGizmoCommit(gizmoSpec.unitId, dir, dist)}
            onCancel={() => onGizmoCancel?.(gizmoSpec.unitId)}
          />
        )}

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

      <div className="absolute top-3 right-3 flex items-center bg-white/95 backdrop-blur border border-slate-200 rounded-lg shadow-sm overflow-hidden divide-x divide-slate-200">
        <button
          onClick={() => setShowSectionUI((v) => !v)}
          className={`px-2.5 py-1.5 text-xs font-semibold transition-colors ${
            sectionAxis !== 'off'
              ? 'bg-[#0B2A4A] text-white'
              : 'hover:bg-slate-100 text-[#0B2A4A]'
          }`}
          title="3D Section Cut Plane (C4)"
        >
          Section{sectionAxis !== 'off' ? `: ${sectionAxis.toUpperCase()}` : ''}
        </button>
        <button
          onClick={() => {
            if (onFitSelected) onFitSelected();
            else setInternalFocusSeq((s) => s + 1);
          }}
          disabled={!selectedId && !(recordState?.enabled && recordState.highlightedLeafIds.size > 0)}
          className="px-2.5 py-1.5 text-xs font-semibold hover:bg-slate-100 text-[#0B2A4A] disabled:opacity-40"
          title="Fit camera to selected part (F)"
        >
          Fit Selected
        </button>
        <button
          onClick={() => setResetSignal((s) => s + 1)}
          className="px-2.5 py-1.5 text-xs font-semibold hover:bg-slate-100 text-[#0B2A4A]"
          title="Reset isometric view"
        >
          Reset Iso View
        </button>
        {onShowHelp && (
          <button
            onClick={onShowHelp}
            className="px-2.5 py-1.5 text-xs font-bold hover:bg-slate-100 text-[#0B2A4A]"
            title="Keyboard shortcuts (?)"
          >
            ?
          </button>
        )}
      </div>

      {showSectionUI && (
        <div className="absolute top-11 right-3 z-30 bg-white/95 border border-slate-300 rounded-lg shadow-md p-2.5 text-xs w-56 space-y-2">
          <div className="font-bold text-[#0B2A4A] flex items-center justify-between">
            <span>Section Cut Plane</span>
            <button onClick={() => setShowSectionUI(false)} className="text-slate-400 hover:text-slate-700">
              ×
            </button>
          </div>
          <div className="grid grid-cols-4 gap-1">
            {(['off', 'x', 'y', 'z'] as const).map((ax) => (
              <button
                key={ax}
                onClick={() => setSectionAxis(ax)}
                className={`py-1 rounded border font-semibold uppercase ${
                  sectionAxis === ax ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]' : 'bg-white border-slate-300'
                }`}
              >
                {ax}
              </button>
            ))}
          </div>
          {sectionAxis !== 'off' && (
            <div className="space-y-1.5">
              <input
                type="range"
                min={0.02}
                max={0.98}
                step={0.02}
                value={sectionFrac}
                onChange={(e) => setSectionFrac(parseFloat(e.target.value))}
                className="w-full accent-[#E4572E]"
              />
              <button
                onClick={() => setSectionFlip((f) => !f)}
                className="w-full py-1 rounded border border-slate-300 hover:bg-slate-100 font-semibold"
              >
                Flip Cut Side
              </button>
            </div>
          )}
        </div>
      )}

      {contextMenu && contextNode && (
        <div
          className="absolute z-40 w-44 rounded-lg border border-slate-200 bg-white shadow-lg py-1 text-xs text-slate-800"
          style={{ left: contextMenu.x, top: contextMenu.y }}
          onClick={(e) => e.stopPropagation()}
        >
          <div className="px-2.5 py-1 font-bold text-[#0B2A4A] border-b border-slate-100 truncate">
            {contextNode.part_no || contextNode.step_name}
          </div>
          <button
            onClick={() => {
              if (onFitSelected) onFitSelected();
              else setInternalFocusSeq((s) => s + 1);
              setContextMenu(null);
            }}
            className="w-full px-2.5 py-1.5 text-left hover:bg-slate-100 flex items-center justify-between"
          >
            <span>Fit Selected</span>
            <span className="text-[10px] text-slate-400">F</span>
          </button>
          {onLocateInTree && (
            <button
              onClick={() => {
                onLocateInTree(contextNode.id);
                setContextMenu(null);
              }}
              className="w-full px-2.5 py-1.5 text-left hover:bg-slate-100"
            >
              Locate in Tree
            </button>
          )}
          {recordState?.enabled && (
            <button
              onClick={() => {
                recordState.onRecordClick(contextNode.id);
                setContextMenu(null);
              }}
              className="w-full px-2.5 py-1.5 text-left hover:bg-blue-50 text-[#0B2A4A] font-semibold"
            >
              Add to Active Step
            </button>
          )}
          {onHideLeaf && (
            <button
              onClick={() => {
                onHideLeaf(contextNode.id);
                setContextMenu(null);
              }}
              className="w-full px-2.5 py-1.5 text-left hover:bg-slate-100 flex items-center justify-between"
            >
              <span>Hide Part</span>
              <span className="text-[10px] text-slate-400">H</span>
            </button>
          )}
          {onIsolateLeaf && (
            <button
              onClick={() => {
                onIsolateLeaf(contextNode.id);
                setContextMenu(null);
              }}
              className="w-full px-2.5 py-1.5 text-left hover:bg-slate-100 flex items-center justify-between"
            >
              <span>Isolate Part</span>
              <span className="text-[10px] text-slate-400">I</span>
            </button>
          )}
          {((effectiveHidden?.size ?? 0) > 0 || effectiveIsolated) && onShowAllLeaves && (
            <button
              onClick={() => {
                onShowAllLeaves();
                setContextMenu(null);
              }}
              className="w-full px-2.5 py-1.5 text-left hover:bg-slate-100 border-t border-slate-100 flex items-center justify-between"
            >
              <span>Show All Parts</span>
              <span className="text-[10px] text-slate-400">U</span>
            </button>
          )}
        </div>
      )}

      {gizmoSpec && gizmoSpec.collisionFree !== null && (
        <div
          className={`absolute bottom-3 left-1/2 -translate-x-1/2 px-3 py-1 rounded-full border shadow-sm text-xs font-semibold ${
            gizmoSpec.collisionFree
              ? 'bg-emerald-50 border-emerald-300 text-emerald-900'
              : 'bg-red-50 border-red-300 text-red-900'
          }`}
        >
          {gizmoSpec.collisionFree
            ? '3D Path Check: Clear path'
            : `3D Path Blocked${
                gizmoSpec.blockingPartNos && gizmoSpec.blockingPartNos.length > 0
                  ? `: hits ${gizmoSpec.blockingPartNos.join(', ')}`
                  : ''
              }`}
        </div>
      )}

      {hoveredNode && (
        <div className="absolute bottom-3 left-3 px-3 py-1.5 bg-[#FBF3D5] border border-[#0B2A4A] rounded shadow-sm text-xs text-[#0B2A4A]">
          <span className="font-bold">{hoveredNode.part_no}</span>
          <span className="ml-2 text-slate-600">{hoveredNode.step_name}</span>
        </div>
      )}

      <CanvasHUD
        topLeft={hudTopLeft}
        topCenter={hudTopCenter}
        topRight={hudTopRight}
        bottomLeft={hudBottomLeft}
        bottomCenter={hudBottomCenter}
        bottomRight={hudBottomRight}
      />

    </div>
  );
};
