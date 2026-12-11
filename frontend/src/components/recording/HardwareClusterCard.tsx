import React from 'react';

export const HardwareClusterCard: React.FC<{
  clusters: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  onGroupFastener: (partNo: string) => void;
}> = ({ clusters, onGroupFastener }) => {
  if (clusters.length === 0) return null;
  return (
    <div className="p-1.5 rounded border border-amber-200 bg-amber-50/70 space-y-1">
      <div className="text-[11px] font-semibold text-amber-950">Repeated fasteners to group</div>
      {clusters.slice(0, 3).map((cluster) => (
        <button
          key={`${cluster.part_no}-${cluster.mesh_id}`}
          type="button"
          onClick={() => onGroupFastener(cluster.part_no)}
          className="w-full px-1.5 py-1 rounded border border-amber-200 bg-white hover:bg-amber-100 text-left text-[11px] font-semibold text-[#0B2A4A]"
          title="Move identical loose fasteners into one sequence step; validate the result before export"
        >
          Group {cluster.count} x {cluster.part_no} into one step
        </button>
      ))}
    </div>
  );
};
