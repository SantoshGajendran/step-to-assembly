import React from 'react';
import type { MountingTree } from '../../types';

export const MountingTreeTab: React.FC<{
  mountingTree: MountingTree | null;
}> = ({ mountingTree }) => (
  <div className="rounded-lg border border-slate-200 bg-white p-2 space-y-2">
    {!mountingTree ? (
      <div className="text-[11px] text-slate-500">Mounting tree has not been generated for this state.</div>
    ) : (
      <>
        <div className="text-[11px] text-slate-600">
          Physical mounting tree root: <span className="font-semibold">{mountingTree.root_unit_id}</span>
        </div>
        {mountingTree.warnings.map((warning) => (
          <div key={warning} className="rounded border border-amber-200 bg-amber-50 px-2 py-1 text-[11px] text-amber-800">
            {warning}
          </div>
        ))}
        <div className="space-y-1">
          {mountingTree.nodes.map((node) => (
            <div key={node.unit_id} className="flex items-center justify-between rounded border border-slate-100 px-2 py-1 text-[11px]">
              <span className="font-semibold text-slate-800">{node.unit_id}</span>
              <span className={node.unsupported ? 'text-amber-700' : 'text-slate-500'}>
                parent: {node.parent_unit_id ?? 'root'} · {node.parent_reason} · {Math.round(node.confidence * 100)}%
              </span>
            </div>
          ))}
        </div>
        {mountingTree.cross_edges.length > 0 && (
          <div className="pt-1 border-t border-slate-200 space-y-1">
            <div className="text-[11px] font-semibold text-slate-700">Cross-edges</div>
            {mountingTree.cross_edges.map((edge) => (
              <div key={`${edge.before_unit_id}-${edge.after_unit_id}-${edge.reason}`} className="text-[11px] text-slate-600">
                {edge.before_unit_id} → {edge.after_unit_id} · {edge.reason} · {edge.confirmed ? 'confirmed' : 'heuristic'}
              </div>
            ))}
          </div>
        )}
      </>
    )}
  </div>
);
