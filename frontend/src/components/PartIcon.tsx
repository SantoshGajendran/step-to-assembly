import React from 'react';
import { Box } from 'lucide-react';

interface PartIconProps {
  leafIds?: string[];
  meshId?: string | null;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  size?: number;
  isLocated?: boolean;
  label?: string;
}

export const PartIcon: React.FC<PartIconProps> = ({
  leafIds,
  meshId,
  partThumbnails,
  leafMeshIdByLeafId,
  size = 18,
  isLocated = false,
  label = 'Part preview',
}) => {
  const resolvedMeshId =
    meshId ??
    (leafIds && leafMeshIdByLeafId
      ? leafIds.map((lid) => leafMeshIdByLeafId[lid]).find(Boolean) ?? null
      : null);
  const src = resolvedMeshId && partThumbnails ? partThumbnails[resolvedMeshId] : undefined;

  return (
    <span
      className={`inline-flex items-center justify-center rounded border shrink-0 overflow-hidden bg-white ${
        isLocated ? 'border-orange-400 bg-orange-50' : 'border-slate-200'
      }`}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      {src ? (
        <img
          src={src}
          alt={label}
          className="w-full h-full object-contain pointer-events-none select-none"
          draggable={false}
        />
      ) : (
        <Box
          size={Math.max(10, Math.round(size * 0.62))}
          className={isLocated ? 'text-orange-600' : 'text-slate-400'}
        />
      )}
    </span>
  );
};
