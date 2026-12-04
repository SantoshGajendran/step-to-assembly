import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowRightLeft,
  ArrowUp,
  Box,
  Copy,
  Edit3,
  History,
  Lock,
  Merge,
  Plus,
  Redo2,
  RotateCcw,
  Scissors,
  Trash2,
  Undo2,
  Unlock,
  X,
} from 'lucide-react';
import type { AssemblyNode, AssemblyStep, StepPart } from '../types';
import { getCachedThumbnail } from '../utils/thumbnailCache';
import {
  addPartsToStep,
  addStep,
  deleteStepWithReassign,
  duplicateStepShell,
  findIdenticalAndMirroredInSteps,
  getUnsequencedUnits,
  mergeSteps,
  movePartsToStep,
  removePartsToUnsequenced,
  renameStep,
  reorderPartInStep,
  reorderStep,
  revertStepToAutomatic,
  splitStepBySelection,
  toggleLockStep,
  validateBoardSteps,
  type BoardHistoryEntry,
  type MoveTargetPosition,
} from '../utils/stepBoardEngine';

interface IdenticalPromptState {
  action: 'move' | 'remove';
  unitIds: string[];
  partNo: string;
  isMirroredPair: boolean;
  toStepIdx?: number;
  position?: MoveTargetPosition;
}

interface MoveToStepDialogState {
  unitIds: string[];
  fromStepIdx: number;
}

export const StepBoardPanel: React.FC<{
  fileHash: string;
  allUnits: AssemblyNode[];
  steps: AssemblyStep[];
  autoSteps: AssemblyStep[];
  maxPartsPerStep?: number;
  selectedUnitIds: Set<string>;
  historyPast: BoardHistoryEntry[];
  historyFuture: BoardHistoryEntry[];
  makeStepPart: (u: AssemblyNode) => StepPart;
  onCommitSteps: (nextSteps: AssemblyStep[], label: string) => void;
  onUndo: () => void;
  onRedo: () => void;
  onSelectUnitIds: (ids: Set<string>, primary: string | null) => void;
  onClose: () => void;
}> = ({
  fileHash,
  allUnits,
  steps,
  autoSteps,
  maxPartsPerStep = 8,
  selectedUnitIds,
  historyPast,
  historyFuture,
  makeStepPart,
  onCommitSteps,
  onUndo,
  onRedo,
  onSelectUnitIds,
  onClose,
}) => {
  const [unseqQuery, setUnseqQuery] = useState('');
  const [targetAddStepIdx, setTargetAddStepIdx] = useState(0);
  const [toastMsg, setToastMsg] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);
  const [lastClickedId, setLastClickedId] = useState<string | null>(null);
  const [identicalPrompt, setIdenticalPrompt] = useState<IdenticalPromptState | null>(null);
  const [moveDialog, setMoveDialog] = useState<MoveToStepDialogState | null>(null);
  const [moveTargetStep, setMoveTargetStep] = useState(0);
  const [moveMode, setMoveMode] = useState<'top' | 'bottom' | 'before' | 'after'>('bottom');
  const [moveAnchorId, setMoveAnchorId] = useState<string>('');
  const [posPrompt, setPosPrompt] = useState<{ stepIdx: number; unitId: string; curPos: number } | null>(null);
  const [posInput, setPosInput] = useState('1');
  const [showWarnings, setShowWarnings] = useState(false);
  const [renamingIdx, setRenamingIdx] = useState<number | null>(null);
  const [renameText, setRenameText] = useState('');
  const [splitIdx, setSplitIdx] = useState<number | null>(null);
  const [splitSelectedIds, setSplitSelectedIds] = useState<Set<string>>(new Set());
  const [deleteStepIdx, setDeleteStepIdx] = useState<number | null>(null);
  const [deleteTargetIdx, setDeleteTargetIdx] = useState<string>('unseq');

  const warnings = useMemo(
    () => validateBoardSteps(steps, allUnits, maxPartsPerStep),
    [steps, allUnits, maxPartsPerStep]
  );

  const unitById = useMemo(() => new Map(allUnits.map((u) => [u.id, u])), [allUnits]);
  const unsequenced = useMemo(() => getUnsequencedUnits(allUnits, steps), [allUnits, steps]);
  const filteredUnseq = useMemo(() => {
    const q = unseqQuery.trim().toLowerCase();
    if (!q) return unsequenced;
    return unsequenced.filter(
      (u) =>
        (u.part_no || '').toLowerCase().includes(q) ||
        (u.step_name || '').toLowerCase().includes(q)
    );
  }, [unsequenced, unseqQuery]);

  const showToast = (msg: string) => {
    setToastMsg(msg);
    window.setTimeout(() => setToastMsg((cur) => (cur === msg ? null : cur)), 2500);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        if (e.shiftKey) onRedo();
        else onUndo();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') {
        e.preventDefault();
        onRedo();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onUndo, onRedo]);

  const firstMeshId = (u?: AssemblyNode): string | null => {
    if (!u) return null;
    if (u.mesh_id) return u.mesh_id;
    for (const c of u.children) {
      const m = firstMeshId(c);
      if (m) return m;
    }
    return null;
  };

  const executeMoveOrRemove = (
    action: 'move' | 'remove',
    unitIds: string[],
    toStepIdx?: number,
    position?: MoveTargetPosition,
    bypassGroupCheck = false
  ) => {
    if (!bypassGroupCheck && unitIds.length === 1) {
      const info = findIdenticalAndMirroredInSteps(steps, unitIds[0]);
      if (info.unitIds.length > 1) {
        setIdenticalPrompt({
          action,
          unitIds: info.unitIds,
          partNo: info.partNo,
          isMirroredPair: info.isMirroredPair,
          toStepIdx,
          position,
        });
        return;
      }
    }
    if (action === 'remove') {
      const next = removePartsToUnsequenced(steps, unitIds);
      onCommitSteps(next, `Removed ${unitIds.length} part(s) to Unsequenced`);
      showToast(`Moved ${unitIds.length} part(s) to Unsequenced`);
    } else if (toStepIdx !== undefined) {
      const next = movePartsToStep(steps, unitIds, toStepIdx, position);
      onCommitSteps(next, `Moved ${unitIds.length} part(s) to Step ${toStepIdx + 1}`);
      showToast(`Moved ${unitIds.length} part(s) to Step ${toStepIdx + 1}`);
    }
  };

  const handleSelectRow = (unitId: string, stepParts: StepPart[], e: React.MouseEvent) => {
    if (e.shiftKey && lastClickedId) {
      const a = stepParts.findIndex((p) => p.unit_id === lastClickedId);
      const b = stepParts.findIndex((p) => p.unit_id === unitId);
      if (a >= 0 && b >= 0) {
        const [lo, hi] = a < b ? [a, b] : [b, a];
        const next = new Set(selectedUnitIds);
        for (let i = lo; i <= hi; i++) next.add(stepParts[i].unit_id);
        onSelectUnitIds(next, unitId);
        return;
      }
    }
    if (e.ctrlKey || e.metaKey) {
      const next = new Set(selectedUnitIds);
      if (next.has(unitId)) next.delete(unitId);
      else next.add(unitId);
      onSelectUnitIds(next, unitId);
      setLastClickedId(unitId);
      return;
    }
    onSelectUnitIds(new Set([unitId]), unitId);
    setLastClickedId(unitId);
  };

  return (
    <div
      data-testid="step-board-panel"
      className="fixed inset-0 top-12 z-40 bg-slate-100 flex flex-col overflow-hidden"
    >
      {/* Top Bar */}
      <div className="px-4 py-2 bg-white border-b border-slate-200 flex items-center justify-between gap-3 shrink-0">
        <div className="flex items-center gap-3">
          <span className="text-sm font-bold text-[#0B2A4A]">Step Board</span>
          <span className="text-xs text-slate-500">
            {steps.length} steps • {steps.reduce((a, s) => a + s.parts.length, 0)} sequenced •{' '}
            {unsequenced.length} unsequenced
          </span>
          {toastMsg && (
            <span
              data-testid="board-toast"
              className="px-2.5 py-0.5 rounded bg-emerald-600 text-white text-xs font-semibold"
            >
              {toastMsg}
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 text-xs">
          {selectedUnitIds.size > 1 && (
            <div className="flex items-center gap-1 px-2 py-1 rounded bg-orange-50 border border-orange-200">
              <span className="font-semibold text-orange-900">{selectedUnitIds.size} selected</span>
              <button
                type="button"
                onClick={() => {
                  setMoveDialog({ unitIds: Array.from(selectedUnitIds), fromStepIdx: -1 });
                  setMoveTargetStep(0);
                }}
                className="px-2 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Move group...
              </button>
              <button
                type="button"
                onClick={() =>
                  executeMoveOrRemove('remove', Array.from(selectedUnitIds), undefined, undefined, true)
                }
                className="px-2 py-0.5 rounded border border-red-300 text-red-700"
              >
                Remove all
              </button>
            </div>
          )}

          <button
            type="button"
            onClick={() => {
              const next = addStep(steps);
              onCommitSteps(next, `Added Step ${next.length}`);
              showToast(`Added Step ${next.length}`);
            }}
            className="px-2.5 py-1 rounded bg-[#3F7CCB] text-white font-semibold inline-flex items-center gap-1"
          >
            <Plus size={12} /> Add Step
          </button>

          <button
            type="button"
            onClick={() => setShowWarnings((w) => !w)}
            data-testid="board-warnings-btn"
            className={`px-2.5 py-1 rounded border font-semibold inline-flex items-center gap-1 ${
              warnings.length > 0
                ? 'bg-amber-50 border-amber-300 text-amber-900'
                : 'bg-white border-slate-300 text-slate-600'
            }`}
          >
            <AlertTriangle size={12} /> Warnings ({warnings.length})
          </button>

          <button
            type="button"
            disabled={historyPast.length === 0}
            onClick={onUndo}
            title="Undo (Ctrl+Z)"
            className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-50 disabled:opacity-40 inline-flex items-center gap-1"
          >
            <Undo2 size={13} /> Undo
          </button>
          <button
            type="button"
            disabled={historyFuture.length === 0}
            onClick={onRedo}
            title="Redo (Ctrl+Shift+Z)"
            className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-50 disabled:opacity-40 inline-flex items-center gap-1"
          >
            <Redo2 size={13} /> Redo
          </button>

          <div className="relative">
            <button
              type="button"
              onClick={() => setShowHistory((h) => !h)}
              className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-50 inline-flex items-center gap-1"
            >
              <History size={13} /> History ({historyPast.length})
            </button>
            {showHistory && (
              <div className="absolute right-0 top-8 z-50 w-72 max-h-72 overflow-y-auto bg-white border border-slate-200 rounded-lg shadow-xl p-2 space-y-1">
                <div className="text-[10px] font-bold text-slate-400 uppercase px-1">
                  Board Edit History
                </div>
                {historyPast.length === 0 ? (
                  <div className="text-[11px] text-slate-400 p-2">No edits yet.</div>
                ) : (
                  [...historyPast].reverse().map((h) => (
                    <div key={h.id} className="px-2 py-1 rounded bg-slate-50 text-[11px] flex justify-between">
                      <span className="truncate font-medium text-slate-700">{h.label}</span>
                      <span className="text-[10px] text-slate-400 shrink-0 ml-2">
                        {new Date(h.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                      </span>
                    </div>
                  ))
                )}
              </div>
            )}
          </div>

          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1 rounded bg-[#0B2A4A] text-white font-semibold"
          >
            Back to 3D View
          </button>
        </div>
      </div>

      {/* B2 Validation Warnings Drawer */}
      {showWarnings && (
        <div
          data-testid="board-warnings-panel"
          className="px-4 py-2 bg-amber-50 border-b border-amber-200 max-h-40 overflow-y-auto space-y-1 text-xs shrink-0"
        >
          {warnings.length === 0 ? (
            <div className="text-emerald-700 font-semibold">No sequence validation warnings.</div>
          ) : (
            warnings.map((w) => (
              <div key={w.id} className="flex items-center justify-between gap-2 py-0.5">
                <span className="text-amber-950">{w.message}</span>
                <div className="flex items-center gap-1.5 shrink-0">
                  {w.unitId && (
                    <button
                      type="button"
                      onClick={() => onSelectUnitIds(new Set([w.unitId!]), w.unitId!)}
                      className="px-2 py-0.5 rounded border border-amber-300 bg-white text-amber-900 text-[11px] font-semibold"
                    >
                      Jump to part
                    </button>
                  )}
                  {w.suggestedFix && (
                    <button
                      type="button"
                      onClick={() => {
                        if (w.suggestedFix?.deleteEmptyIdx !== undefined) {
                          const next = deleteStepWithReassign(
                            steps,
                            w.suggestedFix.deleteEmptyIdx,
                            null
                          );
                          onCommitSteps(next, 'Deleted empty step');
                        } else if (w.unitId && w.suggestedFix?.targetStepIdx !== undefined) {
                          const next = movePartsToStep(
                            steps,
                            [w.unitId],
                            w.suggestedFix.targetStepIdx,
                            { mode: 'bottom' }
                          );
                          onCommitSteps(next, `Applied fix: ${w.suggestedFix.label}`);
                        }
                      }}
                      className="px-2 py-0.5 rounded bg-amber-600 text-white text-[11px] font-semibold"
                    >
                      {w.suggestedFix.label}
                    </button>
                  )}
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* Columns */}
      <div className="flex-1 flex gap-3 p-3 overflow-x-auto min-h-0">
        {steps.map((step, sIdx) => (
          <div
            key={`col-${step.step_number}-${sIdx}`}
            data-testid={`board-step-${step.step_number}`}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              const raw = e.dataTransfer.getData('application/json');
              if (!raw) return;
              const d = JSON.parse(raw);
              if (d.type === 'step_col' && typeof d.fromStepIdx === 'number') {
                const next = reorderStep(steps, d.fromStepIdx, sIdx);
                onCommitSteps(next, `Moved Step ${d.fromStepIdx + 1} to position ${sIdx + 1}`);
                return;
              }
              if (d.type === 'unseq') {
                const u = unitById.get(d.unitId);
                if (u) {
                  const next = addPartsToStep(steps, [makeStepPart(u)], sIdx);
                  onCommitSteps(next, `Added ${u.part_no} to Step ${step.step_number}`);
                  showToast(`Added to Step ${step.step_number}`);
                }
              } else if (d.type === 'step_part') {
                const ids: string[] = d.unitIds ?? [d.unitId];
                if (d.fromStepIdx === sIdx && ids.length === 1) {
                  const next = reorderPartInStep(steps, sIdx, ids[0], step.parts.length - 1);
                  onCommitSteps(next, `Reordered part in Step ${step.step_number}`);
                } else {
                  executeMoveOrRemove('move', ids, sIdx, { mode: 'bottom' }, ids.length > 1);
                }
              }
            }}
            className={`w-72 shrink-0 rounded-xl border bg-white flex flex-col min-h-0 shadow-sm ${
              step.locked ? 'border-amber-400' : 'border-slate-200'
            }`}
          >
            {/* Column Header */}
            <div
              draggable
              onDragStart={(e) => {
                e.dataTransfer.setData(
                  'application/json',
                  JSON.stringify({ type: 'step_col', fromStepIdx: sIdx })
                );
              }}
              className="p-2.5 border-b border-slate-200 bg-slate-50 rounded-t-xl space-y-1 cursor-grab"
            >
              <div className="flex items-center justify-between gap-1">
                {renamingIdx === sIdx ? (
                  <input
                    type="text"
                    value={renameText}
                    onChange={(e) => setRenameText(e.target.value)}
                    onBlur={() => {
                      const next = renameStep(steps, sIdx, renameText);
                      onCommitSteps(next, `Renamed Step ${step.step_number}`);
                      setRenamingIdx(null);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') {
                        const next = renameStep(steps, sIdx, renameText);
                        onCommitSteps(next, `Renamed Step ${step.step_number}`);
                        setRenamingIdx(null);
                      } else if (e.key === 'Escape') {
                        setRenamingIdx(null);
                      }
                    }}
                    className="flex-1 px-1.5 py-0.5 text-xs font-bold border border-[#0B2A4A] rounded bg-white"
                    autoFocus
                  />
                ) : (
                  <span className="text-xs font-bold text-[#0B2A4A] truncate flex items-center gap-1">
                    {step.locked && <Lock size={11} className="text-amber-600" />}
                    {step.title}
                  </span>
                )}
                <span className="px-1.5 py-0.5 rounded bg-blue-100 text-blue-800 text-[10px] font-bold shrink-0">
                  {step.parts.length}
                </span>
              </div>
              <div className="flex items-center justify-between text-[10px] gap-1">
                <div className="flex items-center gap-0.5">
                  <button
                    type="button"
                    disabled={sIdx === 0}
                    title="Move step left"
                    onClick={() => {
                      const next = reorderStep(steps, sIdx, sIdx - 1);
                      onCommitSteps(next, `Moved Step ${step.step_number} left`);
                    }}
                    className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                  >
                    <ArrowLeft size={11} />
                  </button>
                  <button
                    type="button"
                    disabled={sIdx === steps.length - 1}
                    title="Move step right"
                    onClick={() => {
                      const next = reorderStep(steps, sIdx, sIdx + 1);
                      onCommitSteps(next, `Moved Step ${step.step_number} right`);
                    }}
                    className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                  >
                    <ArrowRight size={11} />
                  </button>
                  <button
                    type="button"
                    title="Rename step"
                    onClick={() => {
                      setRenamingIdx(sIdx);
                      setRenameText(step.title);
                    }}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600"
                  >
                    <Edit3 size={10} />
                  </button>
                  <button
                    type="button"
                    title={step.locked ? 'Unlock step' : 'Lock step'}
                    onClick={() => {
                      const next = toggleLockStep(steps, sIdx);
                      onCommitSteps(
                        next,
                        `${step.locked ? 'Unlocked' : 'Locked'} Step ${step.step_number}`
                      );
                    }}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600"
                  >
                    {step.locked ? <Lock size={10} className="text-amber-600" /> : <Unlock size={10} />}
                  </button>
                  {step.parts.length >= 2 && !step.locked && (
                    <button
                      type="button"
                      title="Split step..."
                      onClick={() => {
                        setSplitIdx(sIdx);
                        setSplitSelectedIds(
                          new Set(step.parts.slice(Math.ceil(step.parts.length / 2)).map((p) => p.unit_id))
                        );
                      }}
                      className="p-0.5 rounded hover:bg-slate-200 text-slate-600"
                    >
                      <Scissors size={10} />
                    </button>
                  )}
                  {sIdx < steps.length - 1 && !step.locked && !steps[sIdx + 1].locked && (
                    <button
                      type="button"
                      title="Merge with next step"
                      onClick={() => {
                        const next = mergeSteps(steps, sIdx, sIdx + 1);
                        onCommitSteps(next, `Merged Step ${step.step_number} & ${step.step_number + 1}`);
                      }}
                      className="p-0.5 rounded hover:bg-slate-200 text-slate-600"
                    >
                      <Merge size={10} />
                    </button>
                  )}
                  <button
                    type="button"
                    title="Duplicate step"
                    onClick={() => {
                      const next = duplicateStepShell(steps, sIdx);
                      onCommitSteps(next, `Duplicated Step ${step.step_number}`);
                    }}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600"
                  >
                    <Copy size={10} />
                  </button>
                  {!step.locked && steps.length > 1 && (
                    <button
                      type="button"
                      title="Delete step"
                      onClick={() => {
                        if (step.parts.length === 0) {
                          const next = deleteStepWithReassign(steps, sIdx, null);
                          onCommitSteps(next, `Deleted empty Step ${step.step_number}`);
                        } else {
                          setDeleteStepIdx(sIdx);
                          setDeleteTargetIdx('unseq');
                        }
                      }}
                      className="p-0.5 rounded hover:bg-red-100 text-red-600"
                    >
                      <Trash2 size={10} />
                    </button>
                  )}
                </div>
                {autoSteps[sIdx] && !step.locked && (
                  <button
                    type="button"
                    onClick={() => {
                      const next = revertStepToAutomatic(steps, sIdx, autoSteps);
                      onCommitSteps(next, `Reverted Step ${step.step_number} to automatic`);
                      showToast(`Reverted Step ${step.step_number} to automatic`);
                    }}
                    className="text-slate-600 hover:text-[#0B2A4A] inline-flex items-center gap-0.5"
                    title="Revert this step to automatic"
                  >
                    <RotateCcw size={10} /> Auto
                  </button>
                )}
              </div>
            </div>

            {/* Parts inside Step */}
            <div className="flex-1 overflow-y-auto p-2 space-y-1.5">
              {step.parts.length === 0 ? (
                <div className="p-4 text-center text-[11px] text-slate-400 border border-dashed border-slate-200 rounded">
                  Drop parts here
                </div>
              ) : (
                step.parts.map((p, pIdx) => {
                  const isSel = selectedUnitIds.has(p.unit_id);
                  const meshId = firstMeshId(unitById.get(p.unit_id));
                  const thumb = meshId ? getCachedThumbnail(fileHash, meshId) : null;
                  return (
                    <div
                      key={p.unit_id}
                      data-testid={`board-part-${p.part_no}`}
                      draggable={!step.locked}
                      onDragStart={(e) => {
                        const dragIds =
                          selectedUnitIds.has(p.unit_id) && selectedUnitIds.size > 1
                            ? Array.from(selectedUnitIds)
                            : [p.unit_id];
                        e.dataTransfer.setData(
                          'application/json',
                          JSON.stringify({
                            type: 'step_part',
                            fromStepIdx: sIdx,
                            unitId: p.unit_id,
                            unitIds: dragIds,
                          })
                        );
                      }}
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        const raw = e.dataTransfer.getData('application/json');
                        if (!raw) return;
                        const d = JSON.parse(raw);
                        if (d.type === 'step_part') {
                          const ids: string[] = d.unitIds ?? [d.unitId];
                          if (d.fromStepIdx === sIdx && ids.length === 1) {
                            const next = reorderPartInStep(steps, sIdx, ids[0], pIdx);
                            onCommitSteps(next, `Reordered ${p.part_no} to #${pIdx + 1}`);
                          } else {
                            executeMoveOrRemove(
                              'move',
                              ids,
                              sIdx,
                              { mode: 'before', anchorUnitId: p.unit_id },
                              ids.length > 1
                            );
                          }
                        } else if (d.type === 'unseq') {
                          const u = unitById.get(d.unitId);
                          if (u) {
                            const next = addPartsToStep(steps, [makeStepPart(u)], sIdx, pIdx);
                            onCommitSteps(next, `Added ${u.part_no} to Step ${step.step_number}`);
                            showToast(`Added to Step ${step.step_number}`);
                          }
                        }
                      }}
                      onClick={(e) => handleSelectRow(p.unit_id, step.parts, e)}
                      className={`p-1.5 rounded border text-xs cursor-pointer space-y-1 ${
                        isSel
                          ? 'bg-orange-50 border-orange-400 ring-1 ring-orange-300'
                          : 'bg-white border-slate-200 hover:bg-slate-50'
                      }`}
                    >
                      <div className="flex items-center gap-2">
                        <span className="text-[10px] font-bold text-slate-400 w-4">#{pIdx + 1}</span>
                        <div className="w-7 h-7 rounded bg-slate-100 border border-slate-200 flex items-center justify-center shrink-0 overflow-hidden">
                          {thumb ? (
                            <img src={thumb} alt={p.part_no} className="w-full h-full object-contain" />
                          ) : (
                            <Box size={12} className="text-slate-400" />
                          )}
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="font-mono font-bold text-slate-900 truncate">{p.part_no}</div>
                          <div className="text-[10px] text-slate-500 truncate">{p.step_name}</div>
                        </div>
                      </div>

                      {!step.locked && (
                        <div
                          className="flex items-center justify-end gap-1 pt-0.5 text-[10px]"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <button
                            type="button"
                            disabled={pIdx === 0}
                            title="Move up"
                            onClick={() => {
                              const next = reorderPartInStep(steps, sIdx, p.unit_id, pIdx - 1);
                              onCommitSteps(next, `Moved ${p.part_no} up in Step ${step.step_number}`);
                            }}
                            className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                          >
                            <ArrowUp size={11} />
                          </button>
                          <button
                            type="button"
                            disabled={pIdx === step.parts.length - 1}
                            title="Move down"
                            onClick={() => {
                              const next = reorderPartInStep(steps, sIdx, p.unit_id, pIdx + 1);
                              onCommitSteps(next, `Moved ${p.part_no} down in Step ${step.step_number}`);
                            }}
                            className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30"
                          >
                            <ArrowDown size={11} />
                          </button>
                          <button
                            type="button"
                            title="Move to position N"
                            onClick={() => {
                              setPosPrompt({ stepIdx: sIdx, unitId: p.unit_id, curPos: pIdx + 1 });
                              setPosInput(String(pIdx + 1));
                            }}
                            className="px-1 rounded hover:bg-slate-200 text-slate-600"
                          >
                            #N
                          </button>
                          <button
                            type="button"
                            title="Move to step..."
                            onClick={() => {
                              setMoveDialog({ unitIds: [p.unit_id], fromStepIdx: sIdx });
                              setMoveTargetStep(sIdx);
                              setMoveMode('bottom');
                            }}
                            className="px-1 rounded hover:bg-blue-100 text-blue-700 inline-flex items-center gap-0.5"
                          >
                            <ArrowRightLeft size={10} /> Step
                          </button>
                          <button
                            type="button"
                            title="Move to Unsequenced"
                            onClick={() => executeMoveOrRemove('remove', [p.unit_id])}
                            className="p-0.5 rounded hover:bg-red-100 text-red-600"
                          >
                            <Trash2 size={11} />
                          </button>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>
        ))}

        {/* Unsequenced Column */}
        <div
          data-testid="board-unsequenced-col"
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            const raw = e.dataTransfer.getData('application/json');
            if (!raw) return;
            const d = JSON.parse(raw);
            if (d.type === 'step_part') {
              const ids: string[] = d.unitIds ?? [d.unitId];
              executeMoveOrRemove('remove', ids, undefined, undefined, ids.length > 1);
            }
          }}
          className="w-72 shrink-0 rounded-xl border border-amber-300 bg-amber-50/40 flex flex-col min-h-0"
        >
          <div className="p-2.5 border-b border-amber-200 bg-amber-100/70 rounded-t-xl space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-amber-950">Unsequenced</span>
              <span className="px-1.5 py-0.5 rounded bg-amber-200 text-amber-950 text-[10px] font-bold">
                {unsequenced.length}
              </span>
            </div>
            <input
              type="text"
              value={unseqQuery}
              onChange={(e) => setUnseqQuery(e.target.value)}
              placeholder="Filter unsequenced..."
              className="w-full px-2 py-1 text-[11px] border border-amber-300 rounded bg-white"
            />
            {steps.length > 0 && (
              <div className="flex items-center gap-1 text-[10px]">
                <span className="text-amber-900">Add target:</span>
                <select
                  value={targetAddStepIdx}
                  onChange={(e) => setTargetAddStepIdx(parseInt(e.target.value, 10))}
                  className="flex-1 px-1 py-0.5 border border-amber-300 rounded bg-white text-[10px]"
                >
                  {steps.map((s, i) => (
                    <option key={s.step_number} value={i}>
                      Step {s.step_number}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          <div className="flex-1 overflow-y-auto p-2 space-y-1">
            {filteredUnseq.length === 0 ? (
              <div className="p-4 text-center text-[11px] text-amber-700/70">
                All parts sequenced
              </div>
            ) : (
              <>
                {filteredUnseq.slice(0, 150).map((u) => (
                <div
                  key={u.id}
                  draggable
                  onDragStart={(e) => {
                    e.dataTransfer.setData(
                      'application/json',
                      JSON.stringify({ type: 'unseq', unitId: u.id })
                    );
                  }}
                  onClick={() => onSelectUnitIds(new Set([u.id]), u.id)}
                  className={`p-1.5 rounded border text-xs flex items-center justify-between gap-2 cursor-pointer ${
                    selectedUnitIds.has(u.id)
                      ? 'bg-orange-50 border-orange-400'
                      : 'bg-white border-amber-200 hover:bg-amber-50'
                  }`}
                >
                  <div className="min-w-0">
                    <div className="font-mono font-bold text-slate-900 truncate">{u.part_no}</div>
                    <div className="text-[10px] text-slate-500 truncate">{u.step_name}</div>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      const next = addPartsToStep(steps, [makeStepPart(u)], targetAddStepIdx);
                      onCommitSteps(next, `Added ${u.part_no} to Step ${targetAddStepIdx + 1}`);
                      showToast(`Added to Step ${targetAddStepIdx + 1}`);
                    }}
                    className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white text-[10px] font-semibold inline-flex items-center gap-0.5 shrink-0"
                  >
                    <Plus size={10} /> Add
                  </button>
                </div>
                ))}
                {filteredUnseq.length > 150 && (
                  <div className="p-2 text-center text-[10px] text-amber-800">
                    Showing first 150 of {filteredUnseq.length} — use filter to narrow.
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </div>

      {/* Identical / Mirrored Group Prompt */}
      {identicalPrompt && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-xl border border-slate-200 p-4 w-full max-w-sm space-y-3 text-xs">
            <div className="font-bold text-sm text-slate-800 flex items-center gap-1.5">
              <AlertTriangle size={15} className="text-amber-600" />
              Identical Instances ({identicalPrompt.partNo} ×{identicalPrompt.unitIds.length})
            </div>
            {identicalPrompt.isMirroredPair && (
              <div className="p-2 rounded bg-amber-50 border border-amber-200 text-amber-900 text-[11px]">
                Warning: This looks like a symmetric / mirrored pair. Splitting it may affect
                balance or symmetry.
              </div>
            )}
            <p className="text-slate-600">
              Apply this {identicalPrompt.action} to all {identicalPrompt.unitIds.length} identical
              instances or only this one?
            </p>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setIdenticalPrompt(null)}
                className="px-2.5 py-1.5 rounded border border-slate-300"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  const p = identicalPrompt;
                  setIdenticalPrompt(null);
                  executeMoveOrRemove(p.action, [p.unitIds[0]], p.toStepIdx, p.position, true);
                }}
                className="px-2.5 py-1.5 rounded border border-slate-300 font-semibold"
              >
                Only this one
              </button>
              <button
                type="button"
                onClick={() => {
                  const p = identicalPrompt;
                  setIdenticalPrompt(null);
                  executeMoveOrRemove(p.action, p.unitIds, p.toStepIdx, p.position, true);
                }}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Move all ×{identicalPrompt.unitIds.length}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Move to Step Dialog */}
      {moveDialog && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-xl border border-slate-200 p-4 w-full max-w-sm space-y-3 text-xs">
            <div className="flex items-center justify-between font-bold text-sm">
              <span>Move to Step</span>
              <button type="button" onClick={() => setMoveDialog(null)}>
                <X size={15} />
              </button>
            </div>
            <div>
              <label className="block font-semibold mb-1">Target Step</label>
              <select
                value={moveTargetStep}
                onChange={(e) => setMoveTargetStep(parseInt(e.target.value, 10))}
                className="w-full px-2 py-1.5 border border-slate-300 rounded"
              >
                {steps.map((s, i) => (
                  <option key={s.step_number} value={i}>
                    {s.title} ({s.parts.length})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block font-semibold mb-1">Position in Step</label>
              <select
                value={moveMode}
                onChange={(e) => setMoveMode(e.target.value as any)}
                className="w-full px-2 py-1.5 border border-slate-300 rounded"
              >
                <option value="bottom">Bottom of step</option>
                <option value="top">Top of step</option>
                <option value="before">Before part...</option>
                <option value="after">After part...</option>
              </select>
            </div>
            {(moveMode === 'before' || moveMode === 'after') && (
              <select
                value={moveAnchorId}
                onChange={(e) => setMoveAnchorId(e.target.value)}
                className="w-full px-2 py-1.5 border border-slate-300 rounded"
              >
                <option value="">Select anchor part...</option>
                {(steps[moveTargetStep]?.parts ?? []).map((p) => (
                  <option key={p.unit_id} value={p.unit_id}>
                    {p.part_no}
                  </option>
                ))}
              </select>
            )}
            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setMoveDialog(null)}
                className="px-3 py-1.5 rounded border border-slate-300"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  const dlg = moveDialog;
                  setMoveDialog(null);
                  executeMoveOrRemove(
                    'move',
                    dlg.unitIds,
                    moveTargetStep,
                    { mode: moveMode, anchorUnitId: moveAnchorId || undefined },
                    dlg.unitIds.length > 1
                  );
                }}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Move
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Move to Position N Dialog */}
      {posPrompt && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-xl border border-slate-200 p-4 w-full max-w-xs space-y-3 text-xs">
            <div className="font-bold text-sm">Move to Position (1-based)</div>
            <input
              type="number"
              min={1}
              max={steps[posPrompt.stepIdx]?.parts.length ?? 1}
              value={posInput}
              onChange={(e) => setPosInput(e.target.value)}
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
              autoFocus
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setPosPrompt(null)}
                className="px-3 py-1.5 rounded border border-slate-300"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  const target1Based = Math.max(1, parseInt(posInput, 10) || 1);
                  const next = reorderPartInStep(
                    steps,
                    posPrompt.stepIdx,
                    posPrompt.unitId,
                    target1Based - 1
                  );
                  onCommitSteps(next, `Moved part to position #${target1Based}`);
                  setPosPrompt(null);
                }}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Apply
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Split Step Modal */}
      {splitIdx !== null && steps[splitIdx] && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-xl border border-slate-200 p-4 w-full max-w-sm space-y-3 text-xs">
            <div className="font-bold text-sm">Split Step {steps[splitIdx].step_number}</div>
            <p className="text-slate-600">Select parts to move into the new step:</p>
            <div className="max-h-48 overflow-y-auto border border-slate-200 rounded divide-y divide-slate-100">
              {steps[splitIdx].parts.map((p) => (
                <label key={p.unit_id} className="flex items-center gap-2 px-2.5 py-1.5 cursor-pointer hover:bg-slate-50">
                  <input
                    type="checkbox"
                    checked={splitSelectedIds.has(p.unit_id)}
                    onChange={() => {
                      setSplitSelectedIds((prev) => {
                        const n = new Set(prev);
                        if (n.has(p.unit_id)) n.delete(p.unit_id);
                        else n.add(p.unit_id);
                        return n;
                      });
                    }}
                  />
                  <span className="font-mono font-bold">{p.part_no}</span>
                  <span className="text-slate-500 truncate">{p.step_name}</span>
                </label>
              ))}
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setSplitIdx(null)}
                className="px-3 py-1.5 rounded border border-slate-300"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  const next = splitStepBySelection(
                    steps,
                    splitIdx,
                    Array.from(splitSelectedIds)
                  );
                  onCommitSteps(next, `Split Step ${steps[splitIdx].step_number}`);
                  setSplitIdx(null);
                }}
                className="px-3 py-1.5 rounded bg-[#0B2A4A] text-white font-semibold"
              >
                Split Step
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Delete Step Reassignment Modal */}
      {deleteStepIdx !== null && steps[deleteStepIdx] && (
        <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-xl border border-slate-200 p-4 w-full max-w-sm space-y-3 text-xs">
            <div className="font-bold text-sm text-red-700">
              Delete Step {steps[deleteStepIdx].step_number}?
            </div>
            <p className="text-slate-600">
              Where should its {steps[deleteStepIdx].parts.length} part(s) go?
            </p>
            <select
              value={deleteTargetIdx}
              onChange={(e) => setDeleteTargetIdx(e.target.value)}
              className="w-full px-2.5 py-1.5 border border-slate-300 rounded"
            >
              <option value="unseq">Move parts to Unsequenced</option>
              {steps.map((s, i) =>
                i !== deleteStepIdx && !s.locked ? (
                  <option key={s.step_number} value={String(i)}>
                    Move to {s.title}
                  </option>
                ) : null
              )}
            </select>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteStepIdx(null)}
                className="px-3 py-1.5 rounded border border-slate-300"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  const tgt = deleteTargetIdx === 'unseq' ? null : parseInt(deleteTargetIdx, 10);
                  const next = deleteStepWithReassign(steps, deleteStepIdx, tgt);
                  onCommitSteps(next, `Deleted Step ${steps[deleteStepIdx].step_number}`);
                  setDeleteStepIdx(null);
                }}
                className="px-3 py-1.5 rounded bg-red-600 text-white font-semibold"
              >
                Delete Step
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
