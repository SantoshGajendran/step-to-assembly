import React from 'react';
import type { AssemblyStep } from '../../types';

export interface StaticSheetOptionsProps {
  scope: 'all' | 'step' | 'range';
  activeStep: AssemblyStep | null;
  pageRange: string;
  rangeError: string | null;
  onChangeScope: (scope: 'all' | 'step' | 'range') => void;
  onChangePageRange: (range: string) => void;
}

export const StaticSheetOptions: React.FC<StaticSheetOptionsProps> = ({
  scope,
  activeStep,
  pageRange,
  rangeError,
  onChangeScope,
  onChangePageRange,
}) => (
  <div className="space-y-2.5">
    <div>
      <div className="font-semibold text-slate-700 mb-1">Sheet Scope</div>
      <div className="flex gap-2">
        {(['all', 'step', 'range'] as const).map((sc) => (
          <button
            key={sc}
            type="button"
            onClick={() => onChangeScope(sc)}
            disabled={sc === 'step' && !activeStep}
            className={`flex-1 py-1.5 rounded border font-semibold disabled:opacity-40 ${
              scope === sc ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]' : 'bg-white border-slate-300'
            }`}
          >
            {sc === 'all' ? 'All Sheets' : sc === 'step' ? 'Current Step' : 'Page Range'}
          </button>
        ))}
      </div>
      {scope === 'range' && (
        <div className="mt-2 space-y-1">
          <input
            type="text"
            value={pageRange}
            onChange={(e) => onChangePageRange(e.target.value)}
            aria-label="Page range"
            placeholder="e.g. 1-5, 19"
            className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
          />
          {rangeError && <div className="text-[11px] text-red-600 font-semibold">{rangeError}</div>}
        </div>
      )}
      {scope !== 'range' && rangeError && (
        <div className="mt-1 text-[11px] text-red-600 font-semibold">{rangeError}</div>
      )}
    </div>
  </div>
);
