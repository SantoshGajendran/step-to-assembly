import React from 'react';

export const HardwareClusterCard: React.FC<{
  clusters: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  onGroupFastener: (partNo: string) => void;
}> = ({ clusters, onGroupFastener }) => {
  if (clusters.length === 0) return null;
  return (
    <div className="space-y-1">
      {clusters.slice(0, 2).map((cluster) => (
        <div
          key={`${cluster.part_no}-${cluster.mesh_id}`}
          className="flex items-center justify-between gap-2 px-2 py-1 rounded-md border border-amber-200 bg-amber-50/80 text-[10.5px]"
        >
          <span className="text-amber-950 font-medium truncate" title={`${cluster.count} × ${cluster.part_no} spread across steps`}>
            {cluster.count}× {cluster.part_no} ungrouped
          </span>
          <button
            type="button"
            onClick={() => onGroupFastener(cluster.part_no)}
            className="px-2 py-0.5 rounded bg-white border border-amber-300 hover:bg-amber-100 font-bold text-[#0B2A4A] shrink-0"
            title="Move identical loose fasteners into one sequence step"
          >
            Group
          </button>
        </div>
      ))}
    </div>
  );
};
