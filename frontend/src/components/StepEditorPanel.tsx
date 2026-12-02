import React from 'react';
import { ArrowDown, ArrowUp, Merge, Scissors } from 'lucide-react';
import type { AssemblyStep, StepPart } from '../types';

const AXES: { label: string; vec: [number, number, number] }[] = [
  { label: '+X', vec: [1, 0, 0] },
  { label: '-X', vec: [-1, 0, 0] },
  { label: '+Y', vec: [0, 1, 0] },
  { label: '-Y', vec: [0, -1, 0] },
  { label: '+Z', vec: [0, 0, 1] },
  { label: '-Z', vec: [0, 0, -1] },
];

export const StepListEditor: React.FC<{
  steps: AssemblyStep[];
  activeStepIdx: number | null;
  onSelectStep: (idx: number) => void;
  onMovePart: (fromStepIdx: number, unitId: string, toStepIdx: number) => void;
  onReorderStep: (idx: number, delta: -1 | 1) => void;
  onSplitStep: (idx: number) => void;
  onMergeNext: (idx: number) => void;
}> = ({
  steps,
  activeStepIdx,
  onSelectStep,
  onMovePart,
  onReorderStep,
  onSplitStep,
  onMergeNext,
}) => {
  return (
    <div className="p-2.5 space-y-2">
      {steps.map((s, idx) => {
        const isActive = activeStepIdx === idx;
        return (
          <div
            key={`${s.step_number}-${idx}`}
            onClick={() => onSelectStep(idx)}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              const raw = e.dataTransfer.getData('application/json');
              if (!raw) return;
              const { fromIdx, unitId } = JSON.parse(raw);
              if (fromIdx !== idx) onMovePart(fromIdx, unitId, idx);
            }}
            className={`p-2 rounded-lg border cursor-pointer transition-all ${
              isActive
                ? 'border-[#3F7CCB] bg-blue-50/70 shadow-sm'
                : 'border-slate-200 bg-white hover:border-slate-300'
            }`}
          >
            <div className="flex items-center justify-between gap-1">
              <span className="text-xs font-bold text-[#0B2A4A] truncate">{s.title}</span>
              <div className="flex items-center gap-0.5 shrink-0" onClick={(e) => e.stopPropagation()}>
                <button
                  onClick={() => onReorderStep(idx, -1)}
                  disabled={idx === 0}
                  className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                  title="Move step up"
                >
                  <ArrowUp size={12} />
                </button>
                <button
                  onClick={() => onReorderStep(idx, 1)}
                  disabled={idx === steps.length - 1}
                  className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                  title="Move step down"
                >
                  <ArrowDown size={12} />
                </button>
                {s.parts.length >= 2 && (
                  <button
                    onClick={() => onSplitStep(idx)}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600"
                    title="Split step"
                  >
                    <Scissors size={12} />
                  </button>
                )}
                {idx < steps.length - 1 && (
                  <button
                    onClick={() => onMergeNext(idx)}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600"
                    title="Merge with next step"
                  >
                    <Merge size={12} />
                  </button>
                )}
              </div>
            </div>

            <div className="flex flex-wrap gap-1 mt-1.5">
              {s.parts.map((p) => (
                <span
                  key={p.unit_id}
                  draggable
                  onDragStart={(e) => {
                    e.stopPropagation();
                    e.dataTransfer.setData(
                      'application/json',
                      JSON.stringify({ fromIdx: idx, unitId: p.unit_id })
                    );
                  }}
                  className="px-1.5 py-0.5 rounded bg-[#FBF3D5] border border-[#0B2A4A]/40 text-[10px] font-semibold text-[#0B2A4A] cursor-grab active:cursor-grabbing"
                  title="Drag to another step"
                >
                  {p.part_no}
                </span>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
};

export const ActiveStepInspector: React.FC<{
  step: AssemblyStep;
  onUpdateStep: (updated: AssemblyStep) => void;
}> = ({ step, onUpdateStep }) => {
  const updatePart = (unitId: string, patch: Partial<StepPart>) => {
    onUpdateStep({
      ...step,
      parts: step.parts.map((p) => (p.unit_id === unitId ? { ...p, ...patch } : p)),
    });
  };

  return (
    <div className="absolute top-3 left-3 bg-white/95 border border-[#0B2A4A] rounded-lg p-3 shadow-md text-xs w-80 max-h-[72vh] overflow-auto">
      <div className="font-bold text-[10px] uppercase text-slate-500 mb-1">Edit Step {step.step_number}</div>
      <input
        type="text"
        value={step.title}
        onChange={(e) => onUpdateStep({ ...step, title: e.target.value })}
        aria-label="Step title"
        className="w-full px-2 py-1 text-xs font-bold text-[#0B2A4A] border border-slate-300 rounded mb-1.5 focus:outline-none focus:border-[#3F7CCB]"
      />
      <textarea
        rows={2}
        value={step.notes}
        onChange={(e) => onUpdateStep({ ...step, notes: e.target.value })}
        aria-label="Step notes"
        className="w-full px-2 py-1 text-[11px] text-slate-700 border border-slate-300 rounded mb-2 focus:outline-none focus:border-[#3F7CCB]"
      />

      <div className="font-bold text-[10px] uppercase text-slate-500 mb-1">
        Install Direction &amp; Offset ({step.parts.length} parts)
      </div>
      <div className="space-y-1.5">
        {step.parts.map((p) => (
          <div key={p.unit_id} className="p-1.5 rounded bg-slate-50 border border-slate-200">
            <div className="flex items-center justify-between mb-1">
              <span className="font-semibold text-[#0B2A4A]">{p.part_no}</span>
              <span className="text-[10px] text-slate-500">{Math.round(p.explode_dist)} mm</span>
            </div>
            <div className="flex items-center gap-1 flex-wrap">
              {AXES.map((ax) => (
                <button
                  key={ax.label}
                  onClick={() => updatePart(p.unit_id, { remove_dir: ax.vec })}
                  className="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-white border border-slate-300 hover:bg-[#3F7CCB] hover:text-white"
                >
                  {ax.label}
                </button>
              ))}
              <input
                type="range"
                min={50}
                max={1200}
                step={25}
                value={p.explode_dist}
                onChange={(e) => updatePart(p.unit_id, { explode_dist: parseFloat(e.target.value) })}
                className="flex-1 min-w-[60px] accent-[#E4572E]"
              />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
