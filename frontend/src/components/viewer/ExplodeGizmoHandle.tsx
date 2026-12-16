import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ThreeEvent, useThree } from '@react-three/fiber';
import { Line } from '@react-three/drei';
import * as THREE from 'three';

export function ExplodeGizmoHandle({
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
  const onDragStateChangeRef = useRef(onDragStateChange);
  const onChangeRef = useRef(onChange);
  const onCommitRef = useRef(onCommit);
  const onCancelRef = useRef(onCancel);
  onDragStateChangeRef.current = onDragStateChange;
  onChangeRef.current = onChange;
  onCommitRef.current = onCommit;
  onCancelRef.current = onCancel;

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
      onDragStateChangeRef.current(false);
      onCancelRef.current?.();
    };

    const onMove = (e: PointerEvent) => {
      if (!draggingRef.current) return;
      const res = computeVec(e.clientX, e.clientY);
      if (res) {
        latestRef.current = res;
        setDragPreview(res);
        onChangeRef.current(res.dir, res.dist);
      }
    };
    const onUp = () => {
      if (!draggingRef.current) return;
      draggingRef.current = false;
      setDragPreview(null);
      onDragStateChangeRef.current(false);
      onCommitRef.current(latestRef.current.dir, latestRef.current.dist);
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
    };
  }, [camera, gl, cVec]);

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
