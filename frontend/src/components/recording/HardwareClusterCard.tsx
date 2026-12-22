import React from 'react';
import { Eye } from 'lucide-react';
import { Button } from '../ui';

export const HardwareClusterCard: React.FC<{
  clusters: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  onGroupFastener: (partNo: string) => void;
  onPreviewCluster?: (leafIds: string[]) => void;
}> = ({ clusters, onGroupFastener, onPreviewCluster }) => {
  if (clusters.length === 0) return null;
  return (
    <div className="space-y-1">
      {clusters.slice(0, 4).map((cluster) => (
        <div
          key={`${cluster.part_no}-${cluster.mesh_id}`}
          className="flex items-center justify-between gap-1.5 px-2 py-1 rounded-md border border-[var(--color-warning-border)] bg-[var(--color-warning-soft)] text-[10.5px]"
        >
          <span
            className={`text-[var(--color-warning-text)] font-medium truncate flex-1 ${onPreviewCluster ? 'cursor-pointer hover:underline' : ''}`}
            title={`${cluster.count} × ${cluster.part_no} spread across steps (click to highlight in 3D)`}
            onClick={() => onPreviewCluster?.(cluster.leaf_ids)}
          >
            {cluster.count}× {cluster.part_no} ungrouped
          </span>
          {onPreviewCluster && (
            <Button
              variant="secondary"
              size="sm"
              leftIcon={<Eye size={10} />}
              onClick={() => onPreviewCluster(cluster.leaf_ids)}
              className="!h-auto !px-1.5 !py-0.5 !text-[10px] shrink-0"
              title="Highlight these identical parts in 3D before grouping"
            >
              Show
            </Button>
          )}
          <Button
            variant="secondary"
            size="sm"
            onClick={() => onGroupFastener(cluster.part_no)}
            className="!h-auto !px-2 !py-0.5 !text-[10px] font-bold shrink-0"
            title="Move identical loose parts into one sequence step"
          >
            Group
          </Button>
        </div>
      ))}
    </div>
  );
};
