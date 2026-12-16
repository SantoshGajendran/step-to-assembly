import React, { useMemo } from 'react';
import { ThreeEvent } from '@react-three/fiber';
import * as THREE from 'three';
import {
  COLOR_EDGE,
  COLOR_HOVER,
  COLOR_LOCATE,
  COLOR_LOCATE_EDGE,
  COLOR_LOCATE_HALO,
  InstanceRenderItem,
  MeshAsset,
} from './types';

export function PartMesh({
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
        <mesh geometry={asset.geometry} scale={[1.018, 1.018, 1.018]}>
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
