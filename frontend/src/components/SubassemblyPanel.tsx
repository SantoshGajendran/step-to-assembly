import React from 'react';
import { Camera, Layers } from 'lucide-react';
import type { StepCamera, SubassemblySpec } from '../types';

export const SubassemblyPanel: React.FC<{
  subassemblies: SubassemblySpec[];
  singlePartSubassemblies: string[];
  activeSubassembly: SubassemblySpec | null;
  explodeFactor: number;
  subassemblyCameras?: Record<string, StepCamera>;
  hardwareClusters?: Array<{ part_no: string; mesh_id: string; count: number; leaf_ids: string[] }>;
  onSelectSubassembly: (sub: SubassemblySpec | null) => void;
  onExplodeChange: (val: number) => void;
  onSetSubCamera?: (subKey: string) => void;
  onClearSubCamera?: (subKey: string) => void;
  onFlattenSub?: (subKey: string) => void;
  onGroupCluster?: (partNo: string, leafIds: string[]) => void;
}> = ({
  subassemblies,
  singlePartSubassemblies,
  activeSubassembly,
  explodeFactor,
  subassemblyCameras = {},
  hardwareClusters = [],
  onSelectSubassembly,
  onExplodeChange,
  onSetSubCamera,
  onClearSubCamera,
  onFlattenSub,
  onGroupCluster,
}) => {
  return (
    <div className="flex flex-col h-full overflow-auto p-2.5 space-y-2.5">
      <div className="flex items-center justify-between">
        <button
          onClick={() => onSelectSubassembly(null)}
          className={`px-2.5 py-1 rounded text-xs font-semibold border ${
            !activeSubassembly
              ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
              : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-50'
          }`}
        >
          Full Assembly
        </button>
        {activeSubassembly && (
          <div className="flex items-center gap-2 text-xs">
            <span className="text-slate-600 font-medium">Explode</span>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={explodeFactor}
              onChange={(e) => onExplodeChange(parseFloat(e.target.value))}
              className="w-20 accent-[#3F7CCB]"
            />
          </div>
        )}
      </div>

      {subassemblies.map((sub, idx) => {
        const subKey = sub.subassembly_id || sub.representative_id || `${sub.part_no}-${idx}`;
        const activeKey = activeSubassembly
          ? activeSubassembly.subassembly_id || activeSubassembly.representative_id || activeSubassembly.part_no
          : null;
        const isActive = activeKey === subKey;
        const hasCam = !!subassemblyCameras[subKey];
        return (
          <div
            key={subKey}
            role="button"
            tabIndex={0}
            aria-pressed={isActive}
            onClick={() => onSelectSubassembly(sub)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                onSelectSubassembly(sub);
              }
            }}
            className={`p-2.5 rounded-lg border cursor-pointer transition-all focus:outline-none focus-visible:ring-2 focus-visible:ring-[#3F7CCB] ${
              isActive
                ? 'border-[#3F7CCB] bg-blue-50/70 shadow-sm'
                : 'border-slate-200 bg-white hover:border-slate-300'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-[#0B2A4A]">
                Sub #{idx + 1}: {sub.part_no}
              </span>
              <span className="px-1.5 py-0.5 text-[10px] font-bold rounded bg-[#8FA9D0] text-[#0B2A4A]">
                Build {sub.qty_per_top_level}
              </span>
            </div>
            <div className="text-[11px] text-slate-500 truncate mt-0.5">{sub.step_name}</div>
            <div className="mt-1.5 text-[11px] text-slate-700 flex items-center justify-between">
              <span>
                Base: <strong className="text-[#0B2A4A]">{sub.base_part_no}</strong>
              </span>
              <span className="text-slate-500">{sub.part_count} parts</span>
            </div>
            {(onSetSubCamera || onFlattenSub) && (
              <div className="mt-2 pt-1.5 border-t border-slate-100 flex items-center gap-1.5" onClick={(e) => e.stopPropagation()}>
                {onSetSubCamera && (
                  <button
                    onClick={() => (hasCam && onClearSubCamera ? onClearSubCamera(subKey) : onSetSubCamera(subKey))}
                    className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold flex items-center gap-1 ${
                      hasCam ? 'bg-emerald-50 border-emerald-400 text-emerald-800' : 'bg-white border-slate-300 text-slate-700 hover:bg-slate-50'
                    }`}
                  >
                    <Camera size={10} />
                    {hasCam ? 'Custom Cam ✓' : 'Set Sheet Cam'}
                  </button>
                )}
                {onFlattenSub && (
                  <button
                    onClick={() => onFlattenSub(subKey)}
                    className="px-1.5 py-0.5 rounded border border-slate-300 bg-white hover:bg-slate-50 text-[10px] font-semibold text-slate-600"
                    title="Flatten this sub-assembly back into loose parts"
                  >
                    Flatten
                  </button>
                )}
              </div>
            )}
          </div>
        );
      })}

      {hardwareClusters.length > 0 && onGroupCluster && (
        <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-200 space-y-1.5 text-[11px]">
          <div className="font-bold text-[#0B2A4A] flex items-center gap-1">
            <Layers size={12} />
            Repeated Hardware Clusters ({hardwareClusters.length})
          </div>
          {hardwareClusters.slice(0, 6).map((cl) => (
            <div key={`${cl.part_no}-${cl.mesh_id}`} className="flex items-center justify-between gap-2">
              <span className="truncate text-slate-700">
                {cl.part_no} ×{cl.count}
              </span>
              <button
                onClick={() => onGroupCluster(cl.part_no, cl.leaf_ids)}
                className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white text-[10px] font-semibold shrink-0"
              >
                Group
              </button>
            </div>
          ))}
        </div>
      )}

      {singlePartSubassemblies.length > 0 && (
        <div className="p-2.5 rounded-lg bg-[#FBF3D5] border border-[#0B2A4A]/40 text-[11px] text-[#0B2A4A]">
          <div className="font-bold mb-0.5">Single-part sub-assemblies (no exploded sheet)</div>
          <div>{singlePartSubassemblies.join(', ')}</div>
        </div>
      )}
    </div>
  );
};
