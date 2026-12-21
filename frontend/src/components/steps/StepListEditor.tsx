import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  CircleDot,
  Lock,
  Merge,
  Plus,
  Redo2,
  RotateCcw,
  Scissors,
  ShieldCheck,
  Sparkles,
  Trash2,
  Undo2,
  Unlock,
  X,
} from 'lucide-react';
import { SEQUENCE_STRATEGIES } from '../../constants/strategies';
import { Select } from '../ui';
import type {
  AssemblyStep,
  JointSpec,
  SequenceConstraint,
  SequenceDiagnosticIssue,
  SequenceStrategyChoice,
  StepPart,
} from '../../types';
import { PartIcon } from '../PartIcon';

export interface StepListEditorProps {
  steps: AssemblyStep[];
  activeStepIdx: number | null;
  canUndo?: boolean;
  canRedo?: boolean;
  validating?: boolean;
  autoFixing?: boolean;
  validationNote?: string | null;
  actionWarnings?: string[];
  onDismissWarnings?: () => void;
  reachableNextCount?: number;
  hasRecordedSteps?: boolean;
  autoRecordRunning?: boolean;
  diagnostics?: SequenceDiagnosticIssue[];
  rungSummary?: string[];
  rawWarningsCount?: number;
  acceptedManualCount?: number;
  joints?: JointSpec[];
  onConfirmJointGroup?: (groupKey: string, confirmed: boolean) => void;
  learnedRules?: SequenceConstraint[];
  onSaveLearnedRule?: (earlierPart: string, laterPart: string) => void;
  onRemoveLearnedRule?: (idx: number) => void;
  forcedPrecedence?: [string, string, string][];
  deadlockSccs?: string[][];
  strategy?: SequenceStrategyChoice;
  onChangeStrategy?: (s: SequenceStrategyChoice) => void;
  onAcceptManual?: (stepNumber: number, unitId: string, reason?: string | null) => void;
  onJumpToDiagnostic?: (stepNumber: number, partNo?: string, blockedByIds?: string[]) => void;
  onHighlightReachable?: () => void;
  onUndo?: () => void;
  onRedo?: () => void;
  onOpenReviewStage?: () => void;
  onResetToAuto?: () => void;
  onRerunSelectedSteps?: (stepNumbers: number[], strategyOverride?: SequenceStrategyChoice) => void;
  recordMode?: boolean;
  onEnterRecordMode?: () => void;
  onStartNewStep?: (insertAt?: number) => void;
  onRequestClearSequence?: () => void;
  onSelectStep: (idx: number) => void;
  onMovePart: (fromStepIdx: number, unitId: string, toStepIdx: number, toPartIdx?: number) => void;
  onReorderStep: (idx: number, delta: -1 | 1) => void;
  onToggleLock?: (idx: number) => void;
  onSplitStep: (idx: number) => void;
  onMergeNext: (idx: number) => void;
  onRemovePart?: (stepIdx: number, unitId: string) => void;
  onHoverPart?: (leafId: string | null) => void;
  onSelectPart?: (leafId: string | null) => void;
  onFitSelected?: () => void;
  locateUnitId?: string | null;
  locatedLeafIds?: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  compact?: boolean;
  advancedMode?: boolean;
}

export const StepListEditor: React.FC<StepListEditorProps> = ({
  steps,
  activeStepIdx,
  canUndo = false,
  canRedo = false,
  autoRecordRunning = false,
  validationNote,
  diagnostics = [],
  strategy = 'auto',
  onChangeStrategy,
  hasRecordedSteps = false,
  onUndo,
  onRedo,
  onOpenReviewStage,
  onResetToAuto,
  onRerunSelectedSteps,
  recordMode = false,
  onEnterRecordMode,
  onStartNewStep,
  onRequestClearSequence,
  onSelectStep,
  onMovePart,
  onReorderStep,
  onToggleLock,
  onSplitStep,
  onMergeNext,
  onRemovePart,
  onHoverPart,
  onSelectPart,
  locateUnitId,
  locatedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  compact = false,
  advancedMode = false,
}) => {
  const [selectedStepNums, setSelectedStepNums] = useState<Set<number>>(new Set());
  const [expandedSteps, setExpandedSteps] = useState<Record<number, boolean>>({});
  const [expandedPartGroups, setExpandedPartGroups] = useState<Record<string, boolean>>({});
  const stepCardRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const partPillRefs = useRef<Record<string, HTMLSpanElement | null>>({});
  const reviewIssueCount = diagnostics.filter((issue) => issue.severity !== 'info').length;

  useEffect(() => {
    if (!locateUnitId && (!locatedLeafIds || locatedLeafIds.size === 0)) return;
    for (let idx = 0; idx < steps.length; idx++) {
      const s = steps[idx];
      const matchedPart = s.parts.find(
        (p) =>
          (locateUnitId && p.unit_id === locateUnitId) ||
          p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
      );
      if (matchedPart) {
        setExpandedSteps((prev) => ({ ...prev, [s.step_number]: true }));
        const pillEl = partPillRefs.current[`${idx}:${matchedPart.unit_id}`];
        const cardEl = stepCardRefs.current[idx];
        (pillEl ?? cardEl)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        break;
      }
    }
  }, [locateUnitId, locatedLeafIds, steps]);

  const unlockedSelectedStepNums = steps
    .filter((s) => !s.locked && selectedStepNums.has(s.step_number))
    .map((s) => s.step_number);

  const isRowExpanded = (s: AssemblyStep, idx: number) => {
    const isActive = activeStepIdx === idx;
    const isStepLocated = Boolean(
      (locateUnitId || (locatedLeafIds && locatedLeafIds.size > 0)) &&
        s.parts.some(
          (p) =>
            (locateUnitId && p.unit_id === locateUnitId) ||
            p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
        )
    );
    return expandedSteps[s.step_number] ?? (isActive || isStepLocated);
  };
  const allStepsExpanded = steps.length > 0 && steps.every((s, idx) => isRowExpanded(s, idx));

  return (
    <div className={compact ? 'p-2 space-y-1.5' : 'p-2.5 space-y-2'}>
      {!compact &&
        (onUndo ||
          onOpenReviewStage ||
          onEnterRecordMode ||
          onRerunSelectedSteps ||
          onResetToAuto ||
          onStartNewStep ||
          onRequestClearSequence) && (
          <div className="p-1.5 rounded bg-slate-50 border border-slate-200 space-y-1.5">
            <div className="flex items-center justify-between gap-1 flex-wrap">
              <div className="flex items-center gap-1 flex-wrap">
                {onUndo && (
                  <button
                    type="button"
                    onClick={onUndo}
                    disabled={!canUndo}
                    aria-label="Global Undo"
                    className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-35"
                    title="Global Undo (Ctrl+Z)"
                  >
                    <Undo2 size={12} />
                  </button>
                )}
                {onRedo && (
                  <button
                    type="button"
                    onClick={onRedo}
                    disabled={!canRedo}
                    aria-label="Global Redo"
                    className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 disabled:opacity-35"
                    title="Global Redo (Ctrl+Y)"
                  >
                    <Redo2 size={12} />
                  </button>
                )}
                {onRequestClearSequence && (
                  <button
                    type="button"
                    onClick={onRequestClearSequence}
                    disabled={steps.length === 0}
                    aria-label="Clear sequence"
                    className="p-1 rounded border border-slate-300 bg-white hover:bg-red-50 text-red-600 disabled:opacity-35"
                    title="Clear sequence"
                  >
                    <Trash2 size={12} />
                  </button>
                )}
                {onResetToAuto && hasRecordedSteps && (
                  <button
                    type="button"
                    onClick={onResetToAuto}
                    className="px-1.5 py-1 rounded border border-slate-300 bg-white hover:bg-amber-50 text-slate-700 text-[11px] font-semibold flex items-center gap-1"
                    title="Restore baseline Auto sequence (undoable with Ctrl+Z)"
                  >
                    <RotateCcw size={11} />
                    Reset Auto
                  </button>
                )}
              </div>
              <div className="flex items-center gap-1">
                {onStartNewStep && (
                  <button
                    type="button"
                    onClick={() => onStartNewStep()}
                    className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[#0B2A4A] text-[11px] font-semibold flex items-center gap-1"
                    title="Add a new step at the end"
                  >
                    <Plus size={11} />
                    New Step
                  </button>
                )}
                {onEnterRecordMode && (
                  <button
                    type="button"
                    onClick={onEnterRecordMode}
                    aria-pressed={recordMode}
                    className={`px-2 py-1 rounded text-[11px] font-semibold flex items-center gap-1 border transition-colors ${
                      recordMode
                        ? 'bg-orange-500 border-orange-600 text-white shadow-sm'
                        : 'bg-[#0B2A4A] border-[#0B2A4A] hover:bg-[#133b66] text-white'
                    }`}
                    title={
                      recordMode
                        ? 'Stop adding parts on 3D click'
                        : 'Click parts in 3D to add them to the active step'
                    }
                  >
                    <CircleDot size={11} />
                    {recordMode ? 'Picking 3D' : 'Pick 3D'}
                  </button>
                )}
              </div>
            </div>
            {onOpenReviewStage && (
              <div className="flex items-center justify-between gap-2 px-2 py-1 rounded border border-slate-200 bg-white text-[11px]">
                <span className={reviewIssueCount > 0 ? 'font-semibold text-amber-800' : 'text-slate-600 truncate'}>
                  {reviewIssueCount > 0
                    ? `${reviewIssueCount} issue${reviewIssueCount === 1 ? '' : 's'} need review`
                    : validationNote || 'Not validated yet'}
                </span>
                <button
                  type="button"
                  onClick={onOpenReviewStage}
                  className="px-2 py-0.5 rounded border border-slate-300 bg-slate-50 hover:bg-blue-50 font-semibold text-[#0B2A4A] shrink-0 flex items-center gap-1"
                >
                  <ShieldCheck size={11} />
                  Review →
                </button>
              </div>
            )}
            {onRerunSelectedSteps && unlockedSelectedStepNums.length > 0 && (
              <div className="space-y-1 pt-0.5 border-t border-slate-200/80">
                {onChangeStrategy && (
                  <div className="flex items-center gap-1.5 text-[11px]">
                    <span className="text-[var(--color-text-muted)] font-semibold shrink-0">Order:</span>
                    <Select
                      selectSize="sm"
                      value={strategy}
                      onChange={(e) => onChangeStrategy(e.target.value as SequenceStrategyChoice)}
                      aria-label="Step range order"
                      className="flex-1 font-semibold text-[var(--color-brand)]"
                    >
                      {SEQUENCE_STRATEGIES.filter((s) => !s.isAdvanced).map((s) => (
                        <option key={s.value} value={s.value}>
                          {s.label}
                        </option>
                      ))}
                      {advancedMode && (
                        <optgroup label="Advanced">
                          {SEQUENCE_STRATEGIES.filter((s) => s.isAdvanced).map((s) => (
                            <option key={s.value} value={s.value}>
                              {s.label}
                            </option>
                          ))}
                        </optgroup>
                      )}
                    </Select>
                  </div>
                )}
                <div className="flex items-center justify-between gap-1.5">
                  <button
                    type="button"
                    disabled={autoRecordRunning}
                    onClick={() => {
                      onRerunSelectedSteps(unlockedSelectedStepNums, strategy);
                      setSelectedStepNums(new Set());
                    }}
                    className="flex-1 px-2 py-1 rounded bg-[#3F7CCB] hover:bg-[#356bb3] text-white text-[11px] font-semibold flex items-center justify-center gap-1 disabled:opacity-50"
                  >
                    <Sparkles size={11} />
                    {autoRecordRunning
                      ? 'Re-running...'
                      : `Re-run Selected (${unlockedSelectedStepNums.length})`}
                  </button>
                  <button
                    type="button"
                    onClick={() => setSelectedStepNums(new Set())}
                    className="px-1.5 py-1 rounded border border-slate-300 bg-white text-[11px] text-slate-600 hover:bg-slate-100"
                  >
                    Clear
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

      {steps.length === 0 && (
        <div className="p-4 rounded-lg border border-dashed border-slate-300 bg-slate-50 text-center space-y-1.5">
          <div className="text-xs font-semibold text-[#0B2A4A]">No assembly steps yet</div>
          <div className="text-[11px] text-slate-500">
            Click <strong>Auto-Record</strong> above to generate steps automatically, or switch to{' '}
            <strong>Pick 3D</strong> to add parts manually.
          </div>
        </div>
      )}

      {steps.length > 1 && (
        <div className="flex items-center justify-end">
          <button
            type="button"
            onClick={() => {
              const next: Record<number, boolean> = {};
              steps.forEach((st) => {
                next[st.step_number] = !allStepsExpanded;
              });
              setExpandedSteps(next);
            }}
            className="text-[11px] font-semibold text-slate-600 hover:text-[#0B2A4A]"
          >
            {allStepsExpanded ? 'Collapse all steps' : 'Expand all steps'}
          </button>
        </div>
      )}

      {steps.map((s, idx) => {
        const isActive = activeStepIdx === idx;
        const isStepLocated = Boolean(
          (locateUnitId || (locatedLeafIds && locatedLeafIds.size > 0)) &&
            s.parts.some(
              (p) =>
                (locateUnitId && p.unit_id === locateUnitId) ||
                p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
            )
        );
        const hasLowConfidence = s.parts.some(
          (p) =>
            (p.confidence !== null && p.confidence !== undefined && p.confidence < 0.6) ||
            (p.collision_free === false && !p.manual_insertion)
        );
        const isStepExpanded = expandedSteps[s.step_number] ?? (isActive || isStepLocated);
        return (
          <div
            key={`${s.step_number}-${idx}`}
            ref={(el) => {
              stepCardRefs.current[idx] = el;
            }}
            onClick={() => onSelectStep(idx)}
            onDragOver={(e) => {
              if (!s.locked) e.preventDefault();
            }}
            onDrop={(e) => {
              e.preventDefault();
              if (s.locked) return;
              const raw = e.dataTransfer.getData('application/json');
              if (!raw) return;
              try {
                const parsed = JSON.parse(raw) as { fromIdx?: unknown; unitId?: unknown };
                if (typeof parsed.fromIdx !== 'number' || typeof parsed.unitId !== 'string') return;
                if (!steps[parsed.fromIdx]?.locked) {
                  onMovePart(parsed.fromIdx, parsed.unitId, idx);
                }
              } catch {
                // Ignore non-JSON drag payloads
              }
            }}
            className={`p-2 rounded-lg border cursor-pointer transition-all ${
              isStepLocated
                ? 'border-orange-400 bg-orange-50/90 ring-1 ring-orange-300 shadow-sm'
                : isActive
                  ? 'border-[#3F7CCB] bg-blue-50/70 shadow-sm'
                  : s.locked
                    ? 'border-violet-300 bg-violet-50/40 hover:border-violet-400'
                    : hasLowConfidence
                      ? 'border-amber-300 bg-amber-50/40 hover:border-amber-400'
                      : 'border-slate-200 bg-white hover:border-slate-300'
            }`}
          >
            <div className="flex items-center justify-between gap-1">
              <div className="flex items-center gap-1 min-w-0">
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setExpandedSteps((prev) => ({
                      ...prev,
                      [s.step_number]: !isStepExpanded,
                    }));
                  }}
                  className="p-0.5 rounded hover:bg-slate-200/70 text-slate-500 shrink-0"
                  title={isStepExpanded ? `Collapse Step ${s.step_number}` : `Expand Step ${s.step_number}`}
                  aria-expanded={isStepExpanded}
                  aria-label={isStepExpanded ? `Collapse Step ${s.step_number}` : `Expand Step ${s.step_number}`}
                >
                  {isStepExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                </button>
                {onRerunSelectedSteps && (
                  <input
                    type="checkbox"
                    disabled={!!s.locked}
                    checked={!s.locked && selectedStepNums.has(s.step_number)}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => {
                      const checked = e.target.checked;
                      setSelectedStepNums((prev) => {
                        const next = new Set(prev);
                        if (checked) next.add(s.step_number);
                        else next.delete(s.step_number);
                        return next;
                      });
                    }}
                    aria-label={`Select step ${s.step_number} for Auto-Record`}
                    title={s.locked ? 'Locked steps are kept untouched' : 'Select step to re-run Auto-Record'}
                    className="shrink-0"
                  />
                )}
                <span
                  className={`px-1.5 py-0.5 rounded text-[10px] font-bold shrink-0 ${
                    isStepLocated
                      ? 'bg-orange-500 text-white'
                      : isActive
                        ? 'bg-[#3F7CCB] text-white'
                        : 'bg-slate-100 text-[#0B2A4A]'
                  }`}
                >
                  S{s.step_number}
                </span>
                <span className="text-xs font-semibold text-[#0B2A4A] truncate">
                  {s.title.replace(/^Step\s+\d+\s*[-:]\s*/i, '')}
                </span>
                <span className="text-[10px] text-slate-500 shrink-0">({s.parts.length})</span>
                {s.operation && s.operation !== 'place' && (
                  <span className="px-1 py-0.2 rounded bg-blue-100 text-[#0B2A4A] text-[10px] font-bold uppercase shrink-0">
                    {s.operation.replace('_', ' ')}
                  </span>
                )}
                {s.requires_loose_fit && (
                  <span
                    className="px-1 py-0.2 rounded bg-amber-100 text-amber-900 text-[10px] font-semibold shrink-0"
                    title="Step relies on loose-fit frame clearance before final closure"
                  >
                    Loose-fit
                  </span>
                )}
                {hasLowConfidence && (
                  <span title="Contains low-confidence role or clearance interlock warning" className="inline-flex shrink-0">
                    <AlertTriangle size={12} className="text-amber-600" />
                  </span>
                )}
              </div>
              <div className="flex items-center gap-0.5 shrink-0" onClick={(e) => e.stopPropagation()}>
                {onStartNewStep && !compact && (
                  <button
                    type="button"
                    onClick={() => onStartNewStep(idx)}
                    disabled={!!s.locked}
                    className="px-1 py-0.5 rounded hover:bg-blue-50 text-[#0B2A4A] text-[10px] font-semibold disabled:opacity-30"
                    title="Insert new empty step before this step"
                    aria-label={`Insert new step before Step ${s.step_number}`}
                  >
                    +Before
                  </button>
                )}
                {onToggleLock && (
                  <button
                    type="button"
                    onClick={() => onToggleLock(idx)}
                    aria-label={s.locked ? `Unlock step ${s.step_number}` : `Lock step ${s.step_number}`}
                    className={`p-0.5 rounded ${
                      s.locked ? 'text-violet-800 hover:bg-violet-100' : 'text-slate-500 hover:bg-slate-200'
                    }`}
                    title={s.locked ? 'Unlock step' : 'Lock step against Auto-Record'}
                  >
                    {s.locked ? <Lock size={12} /> : <Unlock size={12} />}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onReorderStep(idx, -1)}
                  disabled={idx === 0 || s.locked || !!steps[idx - 1]?.locked}
                  className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30 disabled:cursor-not-allowed"
                  title="Move step up"
                  aria-label={`Move Step ${s.step_number} up`}
                >
                  <ArrowUp size={12} />
                </button>
                <button
                  type="button"
                  onClick={() => onReorderStep(idx, 1)}
                  disabled={idx === steps.length - 1 || s.locked || !!steps[idx + 1]?.locked}
                  className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30 disabled:cursor-not-allowed"
                  title="Move step down"
                  aria-label={`Move Step ${s.step_number} down`}
                >
                  <ArrowDown size={12} />
                </button>
                {s.parts.length >= 2 && (
                  <button
                    type="button"
                    onClick={() => onSplitStep(idx)}
                    disabled={s.locked}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600 disabled:opacity-30 disabled:cursor-not-allowed"
                    title="Split step"
                    aria-label={`Split Step ${s.step_number}`}
                  >
                    <Scissors size={12} />
                  </button>
                )}
                {idx < steps.length - 1 && (
                  <button
                    type="button"
                    onClick={() => onMergeNext(idx)}
                    disabled={s.locked || !!steps[idx + 1]?.locked}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600 disabled:opacity-30 disabled:cursor-not-allowed"
                    title="Merge with next step"
                    aria-label={`Merge Step ${s.step_number} with next step`}
                  >
                    <Merge size={12} />
                  </button>
                )}
              </div>
            </div>

            {isStepExpanded &&
              (() => {
                const partGroups: Array<{ key: string; partNo: string; items: StepPart[] }> = [];
                const groupMap = new Map<string, { key: string; partNo: string; items: StepPart[] }>();
                for (const p of s.parts) {
                  const gk = p.part_no || p.unit_id;
                  let grp = groupMap.get(gk);
                  if (!grp) {
                    grp = { key: gk, partNo: p.part_no, items: [] };
                    groupMap.set(gk, grp);
                    partGroups.push(grp);
                  }
                  grp.items.push(p);
                }
                return (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {partGroups.map((grp) => {
                      const groupId = `${s.step_number}:${grp.key}`;
                      const anyLocated = grp.items.some(
                        (p) =>
                          (locateUnitId && p.unit_id === locateUnitId) ||
                          p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
                      );
                      const isGroupExpanded = Boolean(expandedPartGroups[groupId]) || anyLocated;

                      if (grp.items.length >= 4 && !isGroupExpanded) {
                        const first = grp.items[0];
                        const anyBlocked = grp.items.some((p) => p.collision_free === false);
                        return (
                          <span
                            key={groupId}
                            onMouseEnter={() => onHoverPart?.(first.leaf_ids[0] ?? null)}
                            onMouseLeave={() => onHoverPart?.(null)}
                            onClick={(e) => {
                              e.stopPropagation();
                              onSelectStep(idx);
                              onSelectPart?.(first.unit_id);
                            }}
                            className={`inline-flex items-center gap-1.5 px-1.5 py-0.5 rounded border text-[10px] font-semibold cursor-pointer max-w-full ${
                              anyBlocked
                                ? 'bg-amber-100 border-amber-500 text-amber-900'
                                : 'bg-[#FBF3D5] border-[#0B2A4A]/30 text-[#0B2A4A] hover:border-[#3F7CCB]'
                            }`}
                            title={`${grp.items.length}× ${grp.partNo} — click to locate or expand`}
                          >
                            <PartIcon
                              leafIds={first.leaf_ids}
                              partThumbnails={partThumbnails}
                              leafMeshIdByLeafId={leafMeshIdByLeafId}
                              size={18}
                              isLocated={false}
                              label={grp.partNo}
                            />
                            <span className="px-1 rounded bg-[#0B2A4A]/10 text-[#0B2A4A] text-[10px] font-bold shrink-0">
                              {grp.items.length}×
                            </span>
                            <span className="truncate max-w-[140px]">{grp.partNo}</span>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setExpandedPartGroups((prev) => ({ ...prev, [groupId]: true }));
                              }}
                              aria-label={`Expand ${grp.items.length} ${grp.partNo} parts`}
                              title="Expand individual instances"
                              className="p-0.5 rounded text-slate-500 hover:text-[#0B2A4A] hover:bg-white/70 shrink-0"
                            >
                              <ChevronDown size={10} />
                            </button>
                          </span>
                        );
                      }

                      return (
                        <React.Fragment key={groupId}>
                          {grp.items.map((p) => {
                            const partIdx = s.parts.findIndex((sp) => sp.unit_id === p.unit_id);
                            const isPartLocated = Boolean(
                              (locateUnitId && p.unit_id === locateUnitId) ||
                                p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
                            );
                            return (
                              <span
                                key={p.unit_id}
                                ref={(el) => {
                                  partPillRefs.current[`${idx}:${p.unit_id}`] = el;
                                }}
                                draggable={!s.locked}
                                onMouseEnter={() => onHoverPart?.(p.leaf_ids[0] ?? null)}
                                onMouseLeave={() => onHoverPart?.(null)}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onSelectStep(idx);
                                  onSelectPart?.(p.unit_id);
                                }}
                                onDragStart={(e) => {
                                  e.stopPropagation();
                                  e.dataTransfer.setData(
                                    'application/json',
                                    JSON.stringify({ fromIdx: idx, unitId: p.unit_id })
                                  );
                                }}
                                onDragOver={(e) => {
                                  if (!s.locked) {
                                    e.preventDefault();
                                    e.stopPropagation();
                                  }
                                }}
                                onDrop={(e) => {
                                  e.preventDefault();
                                  e.stopPropagation();
                                  if (s.locked) return;
                                  const raw = e.dataTransfer.getData('application/json');
                                  if (!raw) return;
                                  try {
                                    const parsed = JSON.parse(raw) as { fromIdx?: unknown; unitId?: unknown };
                                    if (typeof parsed.fromIdx !== 'number' || typeof parsed.unitId !== 'string') return;
                                    if (!steps[parsed.fromIdx]?.locked && partIdx >= 0) {
                                      onMovePart(parsed.fromIdx, parsed.unitId, idx, partIdx);
                                    }
                                  } catch {
                                    // Ignore non-JSON drag payloads
                                  }
                                }}
                                className={`inline-flex items-center gap-1.5 px-1.5 py-0.5 rounded border text-[10px] font-semibold cursor-grab active:cursor-grabbing max-w-full ${
                                  isPartLocated
                                    ? 'bg-orange-100 border-orange-400 text-orange-950 ring-1 ring-orange-300 shadow-sm'
                                    : p.collision_free === false
                                      ? 'bg-amber-100 border-amber-500 text-amber-900'
                                      : 'bg-[#FBF3D5] border-[#0B2A4A]/30 text-[#0B2A4A] hover:border-[#3F7CCB]'
                                }`}
                                title={
                                  p.role
                                    ? `${p.role}${p.confidence ? ` (${Math.round(p.confidence * 100)}%)` : ''} — click to locate in 3D`
                                    : 'Drag to another step or click to locate in 3D'
                                }
                              >
                                <PartIcon
                                  leafIds={p.leaf_ids}
                                  partThumbnails={partThumbnails}
                                  leafMeshIdByLeafId={leafMeshIdByLeafId}
                                  size={18}
                                  isLocated={isPartLocated}
                                  label={p.part_no}
                                />
                                <span className="truncate max-w-[165px]">{p.part_no}</span>
                                {onRemovePart && !s.locked && (
                                  <button
                                    type="button"
                                    onClick={(e) => {
                                      e.stopPropagation();
                                      onRemovePart(idx, p.unit_id);
                                    }}
                                    className="text-slate-500 hover:text-red-600 ml-0.5 shrink-0"
                                    title="Remove part from step"
                                    aria-label={`Remove ${p.part_no} from Step ${s.step_number}`}
                                  >
                                    <X size={10} />
                                  </button>
                                )}
                              </span>
                            );
                          })}
                          {grp.items.length >= 4 && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setExpandedPartGroups((prev) => ({ ...prev, [groupId]: false }));
                              }}
                              className="px-1.5 py-0.5 rounded border border-slate-200 bg-white text-[10px] font-semibold text-slate-600 hover:text-[#0B2A4A]"
                              title={`Group ${grp.items.length}× ${grp.partNo}`}
                            >
                              Collapse {grp.items.length}×
                            </button>
                          )}
                        </React.Fragment>
                      );
                    })}
                  </div>
                );
              })()}
          </div>
        );
      })}
    </div>
  );
};
