import React, { useMemo } from 'react';
import { Line } from '@react-three/drei';
import * as THREE from 'three';
import { ArrowSpec, COLOR_ARROW } from './types';

export function ExplodeArrow({ arrow, headSize }: { arrow: ArrowSpec; headSize: number }) {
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
