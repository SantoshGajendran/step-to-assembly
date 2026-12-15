import React, { useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronRight, Lock, X } from 'lucide-react';
import type { AssemblyStep, StepPart, UnitChoice } from '../../types';
import { formatDim, fromDisplayUnits, toDisplayUnits } from '../../utils/units';
import { PartIcon } from '../PartIcon';

const AXES: { label: string; vec: [number, number, number] }[] = [
  { label: '+X', vec: [1, 0, 0] },
  { label: '-X', vec: [-1, 0, 0] },
  { label: '+Y', vec: [0, 1, 0] },
  { label: '-Y', vec: [0, -1, 0] },
  { label: '+Z', vec: [0, 0, 1] },
  { label: '-Z', vec: [0, 0, -1] },
];

export const SequenceStepsTab: React.FC<{
  recordedSteps: AssemblyStep[];
  activeStepIdx: number;
  selectedSeqUnitId: string | null;
  editingDirUnitId: string | null;
  customAxisByUnit: Record<string, string>;
  insertTarget: { stepIdx: number; index: number } | null;
  units: UnitChoice;
  modelDiagMm: number;
  locatedLeafIds?: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  onSelectStep: (idx: number) => void;
  onRenameStep: (idx: number, title: string) => void;
  onSelectSeqPart: (unitId: string | null) => void;
  onRemoveSeqPart: (stepIdx: number, unitId: string) => void;
  onMoveSeqPart: (fromStepIdx: number, unitId: string, toStepIdx: number, toIndex?: number) => void;
  onUpdatePartDir: (stepIdx: number, unitId: string, dir: [number, number, number], dist?: number) => void;
  onSetEditingDirUnitId: (unitId: string | null) => void;
  onSetCustomAxisByUnit: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  onSetInsertTarget: (target: { stepIdx: number; index: number } | null) => void;
}> = ({
  recordedSteps,
  activeStepIdx,
  selectedSeqUnitId,
  editingDirUnitId,
  customAxisByUnit,
  insertTarget,
  units,
  modelDiagMm,
  locatedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  onSelectStep,
  onRenameStep,
  onSelectSeqPart,
  onRemoveSeqPart,
  onMoveSeqPart,
  onUpdatePartDir,
  onSetEditingDirUnitId,
  onSetCustomAxisByUnit,
  onSetInsertTarget,
}) => {
  const [collapsedStepNums, setCollapsedStepNums] = useState<Record<number, boolean>>({});
  const toggleStep = (stepNumber: number) =>
    setCollapsedStepNums((prev) => ({ ...prev, [stepNumber]: !prev[stepNumber] }));
  const allCollapsed =
    recordedSteps.length > 0 && recordedSteps.every((st) => Boolean(collapsedStepNums[st.step_number]));

  let globalCounter = 0;
  return (
    <>
      {recordedSteps.length > 1 && (
        <div className="flex items-center justify-end text-[10px]">
          <button
            type="button"
            onClick={() => {
              const next: Record<number, boolean> = {};
              if (!allCollapsed) {
                recordedSteps.forEach((st) => {
                  next[st.step_number] = true;
                });
              }
              setCollapsedStepNums(next);
            }}
            className="text-slate-500 hover:text-[#0B2A4A] font-semibold"
          >
            {allCollapsed ? 'Expand all steps' : 'Collapse all steps'}
          </button>
        </div>
      )}
      {recordedSteps.map((st, sIdx) => {
        const isTarget = sIdx === activeStepIdx;
        const isCollapsed = Boolean(collapsedStepNums[st.step_number]);
        const baseCounter = globalCounter;
        globalCounter += st.parts.length;
        const stepHasWarning = st.parts.some(
          (p) =>
            (p.confidence !== null && p.confidence !== undefined && p.confidence < 0.6) ||
            (p.collision_free === false && !p.manual_insertion)
        );
        const isLocked = Boolean(st.locked);
        return (
          <div
            key={`${st.step_number}-${sIdx}`}
            onDragOver={(e) => {
              if (!isLocked) e.preventDefault();
            }}
            onDrop={(e) => {
              if (isLocked) return;
              e.preventDefault();
              const raw = e.dataTransfer.getData('application/json');
              if (!raw) return;
              const d = JSON.parse(raw);
              if (d.unitId) onMoveSeqPart(d.fromStepIdx, d.unitId, sIdx);
            }}
            className={`rounded-lg border p-2 ${
              isLocked
                ? 'border-amber-200 bg-slate-50/80'
                : isTarget
                ? 'border-[#3F7CCB] bg-blue-50/40'
                : stepHasWarning
                ? 'border-amber-300 bg-amber-50/30'
                : 'border-slate-200 bg-white'
            }`}
          >
            <div className={`flex items-center gap-1 ${isCollapsed ? '' : 'mb-1.5'}`}>
              <button
                type="button"
                onClick={() => toggleStep(st.step_number)}
                className="p-0.5 rounded hover:bg-slate-200/70 text-slate-500 shrink-0"
                title={isCollapsed ? `Expand Step ${st.step_number}` : `Collapse Step ${st.step_number}`}
                aria-expanded={!isCollapsed}
                aria-label={isCollapsed ? `Expand Step ${st.step_number}` : `Collapse Step ${st.step_number}`}
              >
                {isCollapsed ? <ChevronRight size={13} /> : <ChevronDown size={13} />}
              </button>
              <button
                disabled={isLocked}
                onClick={() => onSelectStep(sIdx)}
                className={`px-1.5 py-0.5 rounded text-[11px] font-bold shrink-0 disabled:opacity-50 disabled:cursor-not-allowed ${
                  isTarget ? 'bg-[#3F7CCB] text-white' : 'bg-slate-200 text-slate-700'
                }`}
                title={isLocked ? 'Locked step cannot accept parts' : 'Add clicked parts to this step'}
              >
                S{st.step_number}
              </button>
              <input
                type="text"
                value={st.title}
                disabled={isLocked}
                onChange={(e) => onRenameStep(sIdx, e.target.value)}
                aria-label={`Step ${st.step_number} title`}
                className="flex-1 min-w-0 px-1.5 py-0.5 text-[11px] font-bold text-[#0B2A4A] bg-transparent border border-transparent hover:border-slate-300 focus:border-[#3F7CCB] focus:bg-white rounded focus:outline-none disabled:opacity-70"
              />
              {isLocked && (
                <span
                  className="px-1 py-0.2 rounded bg-amber-100 text-amber-800 border border-amber-300 text-[9px] font-bold uppercase inline-flex items-center gap-0.5 shrink-0"
                  title="Step locked"
                >
                  <Lock size={9} />
                  Locked
                </span>
              )}
              <span className="text-[10px] text-slate-400 shrink-0">({st.parts.length})</span>
              {st.source && (
                <span className="px-1 py-0.2 rounded bg-slate-100 text-slate-500 text-[10px] font-semibold uppercase shrink-0">
                  {st.source}
                </span>
              )}
            </div>

            {!isCollapsed && (
              <div className="space-y-1">
                {st.parts.map((p: StepPart, pIdx: number) => {
                  const itemNum = baseCounter + pIdx + 1;
                  const isSel = selectedSeqUnitId === p.unit_id;
                const isPartLocated = Boolean(
                  p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
                );
                const isEditingDir = editingDirUnitId === p.unit_id;
                const customAxisVal =
                  customAxisByUnit[p.unit_id] ?? p.remove_dir.map((v) => v.toFixed(2)).join(',');
                const dispDist = Math.round(toDisplayUnits(p.explode_dist, units) * 100) / 100;
                return (
                  <div
                    key={p.unit_id}
                    draggable={!isLocked}
                    onDragStart={(e) => {
                      if (isLocked) {
                        e.preventDefault();
                        return;
                      }
                      e.dataTransfer.setData(
                        'application/json',
                        JSON.stringify({ fromStepIdx: sIdx, unitId: p.unit_id })
                      );
                    }}
                    onDragOver={(e) => {
                      if (!isLocked) e.preventDefault();
                    }}
                    onDrop={(e) => {
                      if (isLocked) return;
                      e.preventDefault();
                      e.stopPropagation();
                      const raw = e.dataTransfer.getData('application/json');
                      if (!raw) return;
                      const d = JSON.parse(raw);
                      if (d.unitId && d.unitId !== p.unit_id) {
                        onMoveSeqPart(d.fromStepIdx, d.unitId, sIdx, pIdx);
                      }
                    }}
                    onClick={() => onSelectSeqPart(p.unit_id)}
                    className={`p-1.5 rounded border text-[11px] cursor-pointer ${
                      isPartLocated
                        ? 'bg-orange-100 border-orange-400 ring-1 ring-orange-300'
                        : isSel
                        ? 'bg-[#FBF3D5] border-[#0B2A4A]'
                        : p.collision_free === false && !p.manual_insertion
                        ? 'bg-amber-50 border-amber-300'
                        : 'bg-slate-50 border-slate-200 hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="font-bold text-slate-500 w-5 shrink-0">{itemNum}.</span>
                        <PartIcon
                          leafIds={p.leaf_ids}
                          partThumbnails={partThumbnails}
                          leafMeshIdByLeafId={leafMeshIdByLeafId}
                          size={20}
                          isLocated={isPartLocated || isSel}
                          label={p.part_no}
                        />
                        <span className={`font-semibold truncate ${isPartLocated ? 'text-orange-950' : 'text-[#0B2A4A]'}`}>
                          {p.part_no}
                        </span>
                        {p.role && (
                          <span
                            className={`px-1 py-0.2 rounded text-[10px] font-semibold shrink-0 ${
                              p.confidence !== null && p.confidence !== undefined && p.confidence < 0.6
                                ? 'bg-amber-100 text-amber-800'
                                : 'bg-slate-200 text-slate-700'
                            }`}
                            title={p.confidence ? `Confidence ${Math.round(p.confidence * 100)}%` : undefined}
                          >
                            {p.role}
                          </span>
                        )}
                        {p.manual_insertion ? (
                          <span
                            title={p.manual_reason || 'Accepted manual insertion'}
                            className="px-1 rounded bg-emerald-100 text-emerald-800 text-[10px] font-semibold shrink-0"
                          >
                            Manual
                          </span>
                        ) : p.collision_checked === false ? (
                          <span
                            title="Edited since last validation — click Validate to re-check clearance"
                            className="px-1 rounded bg-slate-200 text-slate-600 text-[10px] font-semibold shrink-0"
                          >
                            Unchecked
                          </span>
                        ) : p.collision_free === false ? (
                          <span title="Clearance interlock warning" className="inline-flex shrink-0">
                            <AlertTriangle size={11} className="text-amber-600" />
                          </span>
                        ) : null}
                      </div>
                      <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                        <button
                          disabled={isLocked}
                          onClick={() => onSetInsertTarget({ stepIdx: sIdx, index: pIdx })}
                          className="px-1 rounded text-[11px] text-slate-500 hover:bg-slate-200 disabled:opacity-40 disabled:cursor-not-allowed"
                          title={isLocked ? 'Locked step' : 'Insert next clicked/selected part before this'}
                        >
                          +Before
                        </button>
                        <button
                          disabled={isLocked}
                          onClick={() => onSetEditingDirUnitId(isEditingDir ? null : p.unit_id)}
                          className="px-1 rounded text-[11px] text-[#3F7CCB] hover:bg-blue-100 font-semibold disabled:opacity-40 disabled:cursor-not-allowed"
                          title={isLocked ? 'Locked step' : 'Override install direction'}
                        >
                          Dir
                        </button>
                        <button
                          disabled={isLocked}
                          onClick={() => onRemoveSeqPart(sIdx, p.unit_id)}
                          aria-label={`Remove ${p.part_no} from step ${st.step_number}`}
                          className="p-0.5 rounded text-red-600 hover:bg-red-100 disabled:opacity-40 disabled:cursor-not-allowed"
                          title={isLocked ? 'Locked step' : 'Remove from sequence'}
                        >
                          <X size={11} />
                        </button>
                      </div>
                    </div>

                    {isEditingDir && !isLocked && (
                      <div className="mt-1.5 pt-1.5 border-t border-slate-200 space-y-1" onClick={(e) => e.stopPropagation()}>
                        <div className="flex items-center gap-1 flex-wrap">
                          {AXES.map((ax) => {
                            const dot =
                              p.remove_dir[0] * ax.vec[0] +
                              p.remove_dir[1] * ax.vec[1] +
                              p.remove_dir[2] * ax.vec[2];
                            const activeAx = dot > 0.99;
                            return (
                              <button
                                key={ax.label}
                                onClick={() => {
                                  onSetCustomAxisByUnit((prev) => {
                                    const next = { ...prev };
                                    delete next[p.unit_id];
                                    return next;
                                  });
                                  onUpdatePartDir(sIdx, p.unit_id, ax.vec);
                                }}
                                className={`px-1.5 py-0.5 rounded text-[11px] font-semibold border ${
                                  activeAx
                                    ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]'
                                    : 'bg-white border-slate-300 hover:bg-[#3F7CCB] hover:text-white'
                                }`}
                              >
                                {ax.label}
                              </button>
                            );
                          })}
                          <input
                            type="number"
                            min={0}
                            step="any"
                            value={dispDist}
                            onChange={(e) => {
                              const valMm = fromDisplayUnits(parseFloat(e.target.value) || 0, units);
                              onUpdatePartDir(
                                sIdx,
                                p.unit_id,
                                p.remove_dir,
                                Math.max(0, Math.min(Math.max(1200, modelDiagMm * 2), valMm))
                              );
                            }}
                            aria-label={`Travel distance for ${p.part_no}`}
                            className="w-16 px-1 py-0.5 text-[11px] border border-slate-300 rounded bg-white"
                            title={`Travel distance (${formatDim(p.explode_dist, units)})`}
                          />
                        </div>
                        <div className="flex items-center gap-1">
                          <input
                            type="text"
                            value={customAxisVal}
                            onChange={(e) =>
                              onSetCustomAxisByUnit((prev) => ({ ...prev, [p.unit_id]: e.target.value }))
                            }
                            placeholder="dx,dy,dz"
                            aria-label={`Custom direction vector for ${p.part_no}`}
                            className="flex-1 px-1.5 py-0.5 text-[11px] border border-slate-300 rounded bg-white"
                          />
                          <button
                            onClick={() => {
                              const parts = customAxisVal.split(',').map((v) => parseFloat(v.trim()));
                              if (parts.length === 3 && parts.every((n) => !Number.isNaN(n))) {
                                const len = Math.hypot(parts[0], parts[1], parts[2]);
                                if (len > 1e-6) {
                                  onUpdatePartDir(sIdx, p.unit_id, [parts[0] / len, parts[1] / len, parts[2] / len]);
                                  onSetCustomAxisByUnit((prev) => {
                                    const next = { ...prev };
                                    delete next[p.unit_id];
                                    return next;
                                  });
                                }
                              }
                            }}
                            className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white text-[11px] font-semibold"
                          >
                            Set Axis
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
              </div>
            )}
          </div>
        );
      })}

      {insertTarget && (
        <div className="p-1.5 rounded bg-blue-50 border border-[#3F7CCB] text-[11px] flex items-center justify-between">
          <span>
            Inserting before item #{insertTarget.index + 1} in S{insertTarget.stepIdx + 1}
          </span>
          <button onClick={() => onSetInsertTarget(null)} className="text-slate-600 font-bold">
            Cancel
          </button>
        </div>
      )}
    </>
  );
};
