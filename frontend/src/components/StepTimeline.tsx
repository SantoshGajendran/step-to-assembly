import React from 'react';
import { ChevronLeft, ChevronRight, Pause, Play } from 'lucide-react';
import type { AssemblyStep } from '../types';

export const StepTimeline: React.FC<{
  steps: AssemblyStep[];
  activeStepId: string | null; // null = full overview
  isPlaying: boolean;
  explodeFactor: number;
  prevMode: 'grey' | 'transparent' | 'hidden';
  onSelectStep: (stepId: string | null) => void;
  onTogglePlay: () => void;
  onExplodeChange: (val: number) => void;
  onPrevModeChange: (mode: 'grey' | 'transparent' | 'hidden') => void;
}> = ({
  steps,
  activeStepId,
  isPlaying,
  explodeFactor,
  prevMode,
  onSelectStep,
  onTogglePlay,
  onExplodeChange,
  onPrevModeChange,
}) => {
  if (steps.length === 0) return null;
  const activeIdx = activeStepId ? steps.findIndex((s) => s.step_id === activeStepId) : -1;

  return (
    <div className="h-14 bg-white border-t border-slate-200 px-3 flex items-center gap-3 shrink-0">
      <div className="flex items-center gap-1">
        <button
          onClick={() =>
            onSelectStep(activeIdx <= 0 ? null : (steps[activeIdx - 1]?.step_id ?? null))
          }
          className="p-1.5 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
          title="Previous step"
        >
          <ChevronLeft size={15} />
        </button>
        <button
          onClick={onTogglePlay}
          className="p-1.5 rounded bg-[#0B2A4A] text-white hover:bg-[#133b66]"
          title={isPlaying ? 'Pause' : 'Play sequence'}
        >
          {isPlaying ? <Pause size={15} /> : <Play size={15} />}
        </button>
        <button
          onClick={() => {
            const nextIdx = Math.min(steps.length - 1, activeIdx + 1);
            onSelectStep(steps[nextIdx]?.step_id ?? null);
          }}
          className="p-1.5 rounded border border-slate-200 hover:bg-slate-100 text-[#0B2A4A]"
          title="Next step"
        >
          <ChevronRight size={15} />
        </button>
      </div>

      <div className="flex-1 flex items-center gap-1 overflow-x-auto py-1">
        <button
          onClick={() => onSelectStep(null)}
          className={`px-2 py-1 rounded text-[11px] font-semibold shrink-0 border ${
            activeStepId === null
              ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
              : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
          }`}
        >
          Overview
        </button>
        {steps.map((s, idx) => (
          <button
            key={s.step_id ?? `step-${s.step_number}-${idx}`}
            onClick={() => onSelectStep(s.step_id ?? null)}
            className={`px-2 py-1 rounded text-[11px] font-semibold shrink-0 border ${
              activeStepId !== null && s.step_id === activeStepId
                ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]'
                : activeIdx >= 0 && idx < activeIdx
                ? 'bg-slate-200 text-slate-700 border-slate-300'
                : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'
            }`}
            title={s.title}
          >
            S{idx + 1}
          </button>
        ))}
      </div>

      <div className="flex items-center gap-3 text-xs shrink-0">
        <label className="flex items-center gap-1.5 text-slate-600">
          <span className="font-medium">Explode</span>
          <input
            type="range"
            min={0}
            max={2}
            step={0.05}
            value={explodeFactor}
            onChange={(e) => onExplodeChange(parseFloat(e.target.value))}
            className="w-20 accent-[#E4572E]"
          />
        </label>
        <button
          onClick={() =>
            onPrevModeChange(
              prevMode === 'grey' ? 'transparent' : prevMode === 'transparent' ? 'hidden' : 'grey'
            )
          }
          className="px-2 py-1 rounded border border-slate-300 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
        >
          Prev: {prevMode === 'grey' ? 'Grey' : prevMode === 'transparent' ? 'Ghost' : 'Hidden'}
        </button>
      </div>
    </div>
  );
};
