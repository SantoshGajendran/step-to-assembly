import React, { useState } from 'react';
import { AlertTriangle, ArrowDown, ArrowUp, FileDown, Merge, RefreshCw, Scissors } from 'lucide-react';
import type { AssemblyStep, StepPart } from '../types';

export interface WhyOrderData {
  violations: Array<{ unit_ids: string[]; part_nos: string[]; rules: string[] }>;
  disagreements: Array<{ unit_id: string; part_no: string; forward_free: boolean; reverse_free: boolean }>;
  by_unit_id: Record<
    string,
    {
      unit_id: string;
      part_no: string;
      role: string;
      holders: string[];
      holder_ids: string[];
      grounded: boolean;
      rule: string;
      violation: boolean;
    }
  >;
}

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
  activeStepId: string | null;
  hasManualOrLocked?: boolean;
  whyOrder?: WhyOrderData | null;
  onSelectStep: (stepId: string) => void;
  onMovePart: (fromStepId: string, unitId: string, toStepId: string) => void;
  onReorderStep: (stepId: string, delta: -1 | 1) => void;
  onSplitStep: (stepId: string) => void;
  onMergeNext: (stepId: string) => void;
  onExportStep?: (stepId: string) => void;
  onRegenerateSequence?: (mode: 'all' | 'unlocked_only') => void;
  onJumpToPart?: (unitId: string) => void;
}> = ({
  steps,
  activeStepId,
  hasManualOrLocked,
  whyOrder,
  onSelectStep,
  onMovePart,
  onReorderStep,
  onSplitStep,
  onMergeNext,
  onExportStep,
  onRegenerateSequence,
  onJumpToPart,
}) => {
  const [confirmRegen, setConfirmRegen] = useState(false);

  if (steps.length === 0) {
    return (
      <div className="p-4 text-center text-xs text-slate-500 border border-dashed border-slate-300 rounded-lg m-2.5 bg-slate-50 space-y-2">
        <div>
          No steps yet. Create a step first using <strong>Record Sequence</strong> or{' '}
          <strong>Step Board</strong>.
        </div>
        {onRegenerateSequence && (
          <button
            onClick={() => onRegenerateSequence('all')}
            className="px-2.5 py-1 rounded bg-[#0B2A4A] text-white text-[11px] font-semibold inline-flex items-center gap-1"
          >
            <RefreshCw size={11} /> Regenerate suggested sequence
          </button>
        )}
      </div>
    );
  }
  return (
    <div className="p-2.5 space-y-2">
      {onRegenerateSequence && (
        <div className="space-y-1.5">
          <button
            onClick={() => {
              if (hasManualOrLocked) setConfirmRegen((v) => !v);
              else onRegenerateSequence('all');
            }}
            className="w-full py-1.5 px-2 rounded border border-slate-300 bg-slate-50 hover:bg-slate-100 text-[#0B2A4A] text-[11px] font-semibold flex items-center justify-center gap-1.5"
          >
            <RefreshCw size={12} /> Regenerate suggested sequence
          </button>
          {confirmRegen && (
            <div className="p-2 rounded bg-amber-50 border border-amber-300 text-[10px] text-amber-900 space-y-1.5">
              <div className="font-semibold">
                Manual or locked steps detected. Choose how to regenerate:
              </div>
              <div className="flex flex-wrap gap-1">
                <button
                  onClick={() => {
                    setConfirmRegen(false);
                    onRegenerateSequence('unlocked_only');
                  }}
                  className="px-2 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold"
                >
                  Regenerate only unlocked steps
                </button>
                <button
                  onClick={() => {
                    setConfirmRegen(false);
                    onRegenerateSequence('all');
                  }}
                  className="px-2 py-0.5 rounded border border-amber-600 bg-white font-semibold"
                >
                  Overwrite all
                </button>
                <button
                  onClick={() => setConfirmRegen(false)}
                  className="px-2 py-0.5 rounded border border-slate-300 bg-white"
                >
                  Cancel
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {whyOrder && whyOrder.violations.length > 0 && (
        <div
          data-testid="sequence-violations-box"
          className="p-2 rounded bg-amber-50 border border-amber-300 text-[10px] text-amber-900 space-y-1"
        >
          <div className="font-bold flex items-center gap-1">
            <AlertTriangle size={11} className="text-amber-600" />
            {whyOrder.violations.length} sequence warning(s)
          </div>
          <div className="max-h-24 overflow-y-auto space-y-1">
            {whyOrder.violations.slice(0, 6).map((v, idx) => (
              <div key={idx} className="flex items-center justify-between gap-1">
                <span className="truncate" title={v.rules.join('; ')}>
                  <strong>{v.part_nos[0]}</strong>: {v.rules[0]}
                </span>
                {onJumpToPart && v.unit_ids[0] && (
                  <button
                    onClick={() => onJumpToPart(v.unit_ids[0])}
                    className="px-1.5 py-0.5 rounded bg-white border border-amber-400 text-[9px] font-semibold shrink-0 hover:bg-amber-100"
                  >
                    Jump
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
      {steps.map((s, idx) => {
        const sid = s.step_id ?? String(idx);
        const isActive = activeStepId !== null && s.step_id === activeStepId;
        return (
          <div
            key={sid}
            data-step-id={sid}
            onClick={() => onSelectStep(sid)}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              const raw = e.dataTransfer.getData('application/json');
              if (!raw) return;
              const { fromStepId, unitId } = JSON.parse(raw);
              if (fromStepId && fromStepId !== sid) onMovePart(fromStepId, unitId, sid);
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
                {onExportStep && (
                  <button
                    onClick={() => onExportStep(sid)}
                    className="p-0.5 rounded hover:bg-slate-200 text-[#1657B4]"
                    title="Export this step"
                  >
                    <FileDown size={12} />
                  </button>
                )}
                <button
                  onClick={() => onReorderStep(sid, -1)}
                  disabled={idx === 0}
                  className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                  title="Move step up"
                >
                  <ArrowUp size={12} />
                </button>
                <button
                  onClick={() => onReorderStep(sid, 1)}
                  disabled={idx === steps.length - 1}
                  className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                  title="Move step down"
                >
                  <ArrowDown size={12} />
                </button>
                {s.parts.length >= 2 && (
                  <button
                    onClick={() => onSplitStep(sid)}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600"
                    title="Split step"
                  >
                    <Scissors size={12} />
                  </button>
                )}
                {idx < steps.length - 1 && (
                  <button
                    onClick={() => onMergeNext(sid)}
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
                      JSON.stringify({ fromStepId: sid, unitId: p.unit_id })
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
