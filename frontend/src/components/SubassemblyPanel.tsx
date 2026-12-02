import React from 'react';
import type { SubassemblySpec } from '../types';

export const SubassemblyPanel: React.FC<{
  subassemblies: SubassemblySpec[];
  singlePartSubassemblies: string[];
  activeSubassembly: SubassemblySpec | null;
  explodeFactor: number;
  onSelectSubassembly: (sub: SubassemblySpec | null) => void;
  onExplodeChange: (val: number) => void;
}> = ({
  subassemblies,
  singlePartSubassemblies,
  activeSubassembly,
  explodeFactor,
  onSelectSubassembly,
  onExplodeChange,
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
        const isActive = activeSubassembly?.part_no === sub.part_no;
        return (
          <div
            key={sub.part_no}
            onClick={() => onSelectSubassembly(sub)}
            className={`p-2.5 rounded-lg border cursor-pointer transition-all ${
              isActive
                ? 'border-[#3F7CCB] bg-blue-50/70 shadow-sm'
                : 'border-slate-200 bg-white hover:border-slate-300'
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-[#0B2A4A]">
                Sheet {idx + 2}: {sub.part_no}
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
          </div>
        );
      })}

      {singlePartSubassemblies.length > 0 && (
        <div className="p-2.5 rounded-lg bg-[#FBF3D5] border border-[#0B2A4A]/40 text-[11px] text-[#0B2A4A]">
          <div className="font-bold mb-0.5">Single-part sub-assemblies (no exploded sheet)</div>
          <div>{singlePartSubassemblies.join(', ')}</div>
        </div>
      )}
    </div>
  );
};
