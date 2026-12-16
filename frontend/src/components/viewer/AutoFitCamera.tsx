import React, { useEffect, useRef } from 'react';
import { useThree } from '@react-three/fiber';
import { OrbitControls } from '@react-three/drei';
import * as THREE from 'three';

export function AutoFitCamera({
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
