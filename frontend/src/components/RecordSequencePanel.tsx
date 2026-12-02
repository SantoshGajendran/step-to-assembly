import React, { useMemo, useState } from 'react';
import {
  Check,
  ChevronDown,
  ChevronRight,
  Crosshair,
  Eye,
  EyeOff,
  Layers,
  Plus,
  Redo2,
  Sparkles,
  Trash2,
  Undo2,
  X,
} from 'lucide-react';
import type { AssemblyNode, AssemblyStep, SequenceMatchReport, StepPart } from '../types';

export type SelectionLevel = 'part' | 'subassembly' | 'identical';

const AXES: { label: string; vec: [number, number, number] }[] = [
  { label: '+X', vec: [1, 0, 0] },
  { label: '-X', vec: [-1, 0, 0] },
  { label: '+Y', vec: [0, 1, 0] },
  { label: '-Y', vec: [0, -1, 0] },
  { label: '+Z', vec: [0, 0, 1] },
  { label: '-Z', vec: [0, 0, -1] },
];

export interface BaseSuggestion {
  unit_id: string | null;
  part_no?: string;
  step_name?: string;
  instance_path?: string;
  volume_mm3?: number;
}

export const RecordSequencePanel: React.FC<{
  allUnits: AssemblyNode[];
  recordedSteps: AssemblyStep[];
  activeStepIdx: number;
  selectedSeqUnitId: string | null;
  selectionLevel: SelectionLevel;
  showGhosts: boolean;
  xrayMode: boolean;
  canUndo: boolean;
  canRedo: boolean;
  baseSuggestion: BaseSuggestion | null;
  matchReport: SequenceMatchReport | null;
  onChangeSelectionLevel: (lvl: SelectionLevel) => void;
  onToggleGhosts: () => void;
  onToggleXray: () => void;
  onHideSelected: () => void;
  onIsolateSelected: () => void;
  onUnhideAll: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onConfirmBase: () => void;
  onSelectStep: (idx: number) => void;
  onStartNewStep: () => void;
  onRenameStep: (idx: number, title: string) => void;
  onSelectSeqPart: (unitId: string | null) => void;
  onRemoveSeqPart: (stepIdx: number, unitId: string) => void;
  onMoveSeqPart: (fromStepIdx: number, unitId: string, toStepIdx: number, toIndex?: number) => void;
  onInsertUnsequenced: (unitId: string, stepIdx: number, insertAt?: number) => void;
  onUpdatePartDir: (stepIdx: number, unitId: string, dir: [number, number, number], dist?: number) => void;
  onAutofillRest: () => void;
  onClearSequence: () => void;
  onHighlightIn3D: (unit: AssemblyNode) => void;
}> = ({
  allUnits,
  recordedSteps,
  activeStepIdx,
  selectedSeqUnitId,
  selectionLevel,
  showGhosts,
  xrayMode,
  canUndo,
  canRedo,
  baseSuggestion,
  matchReport,
  onChangeSelectionLevel,
  onToggleGhosts,
  onToggleXray,
  onHideSelected,
  onIsolateSelected,
  onUnhideAll,
  onUndo,
  onRedo,
  onConfirmBase,
  onSelectStep,
  onStartNewStep,
  onRenameStep,
  onSelectSeqPart,
  onRemoveSeqPart,
  onMoveSeqPart,
  onInsertUnsequenced,
  onUpdatePartDir,
  onAutofillRest,
  onClearSequence,
  onHighlightIn3D,
}) => {
  const [showUnseq, setShowUnseq] = useState(true);
  const [confirmClear, setConfirmClear] = useState(false);
  const [editingDirUnitId, setEditingDirUnitId] = useState<string | null>(null);
  const [customAxis, setCustomAxis] = useState('0,1,0');
  const [insertTarget, setInsertTarget] = useState<{ stepIdx: number; index: number } | null>(null);

  const sequencedIds = useMemo(() => {
    const s = new Set<string>();
    for (const st of recordedSteps) {
      for (const p of st.parts) s.add(p.unit_id);
    }
    return s;
  }, [recordedSteps]);

  const unsequencedUnits = useMemo(
    () => allUnits.filter((u) => !sequencedIds.has(u.id)),
    [allUnits, sequencedIds]
  );

  const totalUnits = allUnits.length;
  const sequencedCount = sequencedIds.size;
  const pct = totalUnits > 0 ? Math.round((sequencedCount / totalUnits) * 100) : 0;

  let globalCounter = 0;

  return (
    <div className="flex flex-col h-full text-xs">
      {/* Progress & Toolbar */}
      <div className="p-2.5 border-b border-slate-200 space-y-2 bg-slate-50">
        <div className="flex items-center justify-between">
          <span className="font-bold text-[#0B2A4A]">
            {sequencedCount} of {totalUnits} parts sequenced
          </span>
          <div className="flex items-center gap-1">
            <button
              onClick={onUndo}
              disabled={!canUndo}
              className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-35"
              title="Undo"
            >
              <Undo2 size={13} />
            </button>
            <button
              onClick={onRedo}
              disabled={!canRedo}
              className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-35"
              title="Redo"
            >
              <Redo2 size={13} />
            </button>
            <button
              onClick={() => setConfirmClear(true)}
              disabled={sequencedCount === 0}
              className="p-1 rounded border border-slate-300 bg-white hover:bg-red-50 text-red-600 disabled:opacity-35"
              title="Clear sequence"
            >
              <Trash2 size={13} />
            </button>
          </div>
        </div>

        <div className="w-full h-1.5 bg-slate-200 rounded overflow-hidden">
          <div className="h-full bg-[#3F7CCB] transition-all" style={{ width: `${pct}%` }} />
        </div>

        {/* 3 Click-Selection Levels */}
        <div className="grid grid-cols-3 gap-1">
          {([
            ['part', 'Single part'],
            ['subassembly', 'Sub-asm'],
            ['identical', 'All identical'],
          ] as const).map(([lvl, lbl]) => (
            <button
              key={lvl}
              onClick={() => onChangeSelectionLevel(lvl)}
              className={`py-1 rounded border text-[11px] font-semibold ${
                selectionLevel === lvl
                  ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                  : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-100'
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>

        {/* Visibility / Reachability Controls */}
        <div className="flex items-center gap-1 flex-wrap">
          <button
            onClick={onToggleGhosts}
            className={`px-2 py-0.5 rounded border text-[10px] font-semibold flex items-center gap-1 ${
              showGhosts ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]' : 'bg-white border-slate-300 text-slate-500'
            }`}
          >
            {showGhosts ? <Eye size={11} /> : <EyeOff size={11} />}
            Ghosts
          </button>
          <button
            onClick={onToggleXray}
            className={`px-2 py-0.5 rounded border text-[10px] font-semibold flex items-center gap-1 ${
              xrayMode ? 'bg-blue-50 border-[#3F7CCB] text-[#0B2A4A]' : 'bg-white border-slate-300 text-slate-600'
            }`}
          >
            <Layers size={11} />
            X-Ray
          </button>
          <button
            onClick={onHideSelected}
            disabled={!selectedSeqUnitId}
            className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[10px] font-semibold disabled:opacity-40"
          >
            Hide
          </button>
          <button
            onClick={onIsolateSelected}
            disabled={!selectedSeqUnitId}
            className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[10px] font-semibold disabled:opacity-40"
          >
            Isolate
          </button>
          <button
            onClick={onUnhideAll}
            className="px-1.5 py-0.5 rounded border border-slate-300 bg-white text-[10px] font-semibold"
          >
            Show All
          </button>
        </div>
        <div className="text-[10px] text-slate-500">Tip: Shift+Drag in 3D for Box Select</div>
      </div>

      {/* Clear Confirmation */}
      {confirmClear && (
        <div className="p-2.5 bg-red-50 border-b border-red-200 flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold text-red-800">Clear entire recorded sequence?</span>
          <div className="flex gap-1">
            <button
              onClick={() => {
                onClearSequence();
                setConfirmClear(false);
              }}
              className="px-2 py-0.5 rounded bg-red-600 text-white font-semibold text-[11px]"
            >
              Confirm
            </button>
            <button
              onClick={() => setConfirmClear(false)}
              className="px-2 py-0.5 rounded bg-white border border-slate-300 text-[11px]"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Re-import Match Review Banner */}
      {matchReport && (matchReport.missing_parts.length > 0 || matchReport.new_parts.length > 0) && (
        <div className="p-2 bg-amber-50 border-b border-amber-200 text-[11px] text-amber-900">
          <strong>Re-import review:</strong> {matchReport.matched_count} matched,{' '}
          {matchReport.missing_parts.length} missing, {matchReport.new_parts.length} new parts.
        </div>
      )}

      {/* Base Plate Prompt */}
      {sequencedCount === 0 && baseSuggestion?.unit_id && (
        <div className="p-2.5 bg-[#FBF3D5] border-b border-[#0B2A4A]/30 space-y-1.5">
          <div className="font-bold text-[#0B2A4A]">1. Pick Base Plate</div>
          <div className="text-[11px] text-slate-700">
            Suggested (lowest, largest): <strong>{baseSuggestion.part_no}</strong>
          </div>
          <div className="flex gap-1.5">
            <button
              onClick={onConfirmBase}
              className="px-2.5 py-1 rounded bg-[#0B2A4A] text-white font-semibold text-[11px] flex items-center gap-1"
            >
              <Check size={12} />
              Confirm {baseSuggestion.part_no}
            </button>
            <span className="text-[10px] text-slate-500 self-center">or click in 3D</span>
          </div>
        </div>
      )}

      {/* Step Controls */}
      <div className="px-2.5 py-1.5 border-b border-slate-200 flex items-center justify-between bg-white">
        <span className="font-bold text-[#0B2A4A]">Steps ({recordedSteps.length})</span>
        <button
          onClick={onStartNewStep}
          className="px-2 py-1 rounded bg-[#3F7CCB] text-white font-semibold text-[11px] flex items-center gap-1"
        >
          <Plus size={12} />
          Start new step
        </button>
      </div>

      {/* Scrollable Steps + Unsequenced */}
      <div className="flex-1 overflow-auto p-2 space-y-2">
        {recordedSteps.map((st, sIdx) => {
          const isTarget = sIdx === activeStepIdx;
          return (
            <div
              key={`${st.step_number}-${sIdx}`}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const raw = e.dataTransfer.getData('application/json');
                if (!raw) return;
                const d = JSON.parse(raw);
                if (d.unitId) onMoveSeqPart(d.fromStepIdx, d.unitId, sIdx);
              }}
              className={`rounded-lg border p-2 ${
                isTarget ? 'border-[#3F7CCB] bg-blue-50/40' : 'border-slate-200 bg-white'
              }`}
            >
              <div className="flex items-center gap-1.5 mb-1.5">
                <button
                  onClick={() => onSelectStep(sIdx)}
                  className={`px-1.5 py-0.5 rounded text-[10px] font-bold shrink-0 ${
                    isTarget ? 'bg-[#3F7CCB] text-white' : 'bg-slate-200 text-slate-700'
                  }`}
                  title="Add clicked parts to this step"
                >
                  S{st.step_number}
                </button>
                <input
                  type="text"
                  value={st.title}
                  onChange={(e) => onRenameStep(sIdx, e.target.value)}
                  className="flex-1 min-w-0 px-1.5 py-0.5 text-[11px] font-bold text-[#0B2A4A] bg-transparent border border-transparent hover:border-slate-300 focus:border-[#3F7CCB] focus:bg-white rounded focus:outline-none"
                />
              </div>

              <div className="space-y-1">
                {st.parts.map((p: StepPart, pIdx: number) => {
                  globalCounter += 1;
                  const isSel = selectedSeqUnitId === p.unit_id;
                  const isEditingDir = editingDirUnitId === p.unit_id;
                  return (
                    <div
                      key={p.unit_id}
                      draggable
                      onDragStart={(e) => {
                        e.dataTransfer.setData(
                          'application/json',
                          JSON.stringify({ fromStepIdx: sIdx, unitId: p.unit_id })
                        );
                      }}
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={(e) => {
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
                        isSel
                          ? 'bg-[#FBF3D5] border-[#0B2A4A]'
                          : 'bg-slate-50 border-slate-200 hover:border-slate-300'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-1">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span className="font-bold text-slate-500 w-5 shrink-0">{globalCounter}.</span>
                          <span className="font-semibold text-[#0B2A4A] truncate">{p.part_no}</span>
                          {p.suggested && (
                            <span className="px-1 py-0.2 rounded bg-amber-100 text-amber-800 text-[9px] font-bold shrink-0">
                              Suggested
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                          <button
                            onClick={() => setInsertTarget({ stepIdx: sIdx, index: pIdx })}
                            className="px-1 rounded text-[10px] text-slate-500 hover:bg-slate-200"
                            title="Insert next clicked/selected part before this"
                          >
                            +Before
                          </button>
                          <button
                            onClick={() => setEditingDirUnitId(isEditingDir ? null : p.unit_id)}
                            className="px-1 rounded text-[10px] text-[#3F7CCB] hover:bg-blue-100 font-semibold"
                            title="Override install direction"
                          >
                            Dir
                          </button>
                          <button
                            onClick={() => onRemoveSeqPart(sIdx, p.unit_id)}
                            className="p-0.5 rounded text-red-600 hover:bg-red-100"
                            title="Remove from sequence"
                          >
                            <X size={11} />
                          </button>
                        </div>
                      </div>

                      {isEditingDir && (
                        <div className="mt-1.5 pt-1.5 border-t border-slate-200 space-y-1" onClick={(e) => e.stopPropagation()}>
                          <div className="flex items-center gap-1 flex-wrap">
                            {AXES.map((ax) => (
                              <button
                                key={ax.label}
                                onClick={() => onUpdatePartDir(sIdx, p.unit_id, ax.vec)}
                                className="px-1.5 py-0.5 rounded text-[10px] font-semibold bg-white border border-slate-300 hover:bg-[#3F7CCB] hover:text-white"
                              >
                                {ax.label}
                              </button>
                            ))}
                            <input
                              type="number"
                              value={Math.round(p.explode_dist)}
                              onChange={(e) =>
                                onUpdatePartDir(
                                  sIdx,
                                  p.unit_id,
                                  p.remove_dir,
                                  Math.max(20, parseFloat(e.target.value) || 200)
                                )
                              }
                              className="w-16 px-1 py-0.5 text-[10px] border border-slate-300 rounded bg-white"
                              title="Travel distance (mm)"
                            />
                          </div>
                          <div className="flex items-center gap-1">
                            <input
                              type="text"
                              value={customAxis}
                              onChange={(e) => setCustomAxis(e.target.value)}
                              placeholder="dx,dy,dz"
                              className="flex-1 px-1.5 py-0.5 text-[10px] border border-slate-300 rounded bg-white"
                            />
                            <button
                              onClick={() => {
                                const parts = customAxis.split(',').map((v) => parseFloat(v.trim()));
                                if (parts.length === 3 && parts.every((n) => !Number.isNaN(n))) {
                                  const len = Math.hypot(parts[0], parts[1], parts[2]) || 1;
                                  onUpdatePartDir(sIdx, p.unit_id, [parts[0] / len, parts[1] / len, parts[2] / len]);
                                }
                              }}
                              className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white text-[10px] font-semibold"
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
            </div>
          );
        })}

        {insertTarget && (
          <div className="p-1.5 rounded bg-blue-50 border border-[#3F7CCB] text-[10px] flex items-center justify-between">
            <span>
              Inserting before item #{insertTarget.index + 1} in S{insertTarget.stepIdx + 1}
            </span>
            <button onClick={() => setInsertTarget(null)} className="text-slate-600 font-bold">
              Cancel
            </button>
          </div>
        )}

        {/* Unsequenced Parts + Auto-fill */}
        <div className="rounded-lg border border-slate-200 bg-white overflow-hidden">
          <div
            onClick={() => setShowUnseq(!showUnseq)}
            className="px-2.5 py-1.5 bg-slate-100 flex items-center justify-between cursor-pointer"
          >
            <span className="font-bold text-slate-700 flex items-center gap-1">
              {showUnseq ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              Unsequenced ({unsequencedUnits.length})
            </span>
            {unsequencedUnits.length > 0 && (
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  onAutofillRest();
                }}
                className="px-2 py-0.5 rounded bg-[#0B2A4A] text-white text-[10px] font-semibold flex items-center gap-1 hover:bg-[#133b66]"
              >
                <Sparkles size={11} />
                Auto-fill the rest
              </button>
            )}
          </div>
          {showUnseq && (
            <div className="max-h-48 overflow-auto divide-y divide-slate-100">
              {unsequencedUnits.map((u) => (
                <div key={u.id} className="px-2 py-1 flex items-center justify-between gap-1 hover:bg-slate-50">
                  <span className="truncate font-medium text-slate-700">{u.part_no || u.step_name}</span>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      onClick={() => onHighlightIn3D(u)}
                      className="px-1.5 py-0.5 rounded border border-slate-300 text-[10px] hover:bg-slate-100 flex items-center gap-0.5"
                      title="Select in 3D"
                    >
                      <Crosshair size={10} />
                      3D
                    </button>
                    <button
                      onClick={() => {
                        if (insertTarget) {
                          onInsertUnsequenced(u.id, insertTarget.stepIdx, insertTarget.index);
                          setInsertTarget(null);
                        } else {
                          onInsertUnsequenced(u.id, activeStepIdx);
                        }
                      }}
                      className="px-1.5 py-0.5 rounded bg-[#3F7CCB] text-white text-[10px] font-semibold"
                    >
                      +Add
                    </button>
                  </div>
                </div>
              ))}
              {unsequencedUnits.length === 0 && (
                <div className="p-2 text-center text-[11px] text-emerald-700 font-semibold">
                  All parts sequenced!
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
