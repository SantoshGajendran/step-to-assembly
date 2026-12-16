import { useEffect, useRef } from 'react';
import { useThree } from '@react-three/fiber';
import * as THREE from 'three';
import { InstanceRenderItem } from './types';

export function BoxSelectHelper({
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
