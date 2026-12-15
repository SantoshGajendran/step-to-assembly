import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, ArrowDown, ArrowUp, Camera, CheckCircle2, ChevronDown, ChevronRight, ChevronUp, CircleDot, Eye, Lock, Merge, Plus, Redo2, RotateCcw, Scissors, ShieldCheck, Sparkles, Trash2, Undo2, Unlock, Wrench, X } from 'lucide-react';
import type { AssemblyStep, JointSpec, SequenceConstraint, SequenceDiagnosticIssue, SequenceStrategyChoice, StepCamera, StepPart, UnitChoice } from '../types';
import { formatDim } from '../utils/units';
import { SEQUENCE_STRATEGIES } from '../constants/strategies';
import { PartIcon } from './PartIcon';

export const SequenceTriagePanel: React.FC<{
  validationNote?: string | null;
  actionWarnings?: string[];
  diagnostics?: SequenceDiagnosticIssue[];
  rungSummary?: string[];
  rawWarningsCount?: number;
  acceptedManualCount?: number;
  reachableNextCount?: number;
  autoFixing?: boolean;
  onHighlightReachable?: () => void;
  onAutoFixSequence?: () => void;
  onAcceptManual?: (stepNumber: number, unitId: string, reason?: string | null) => void;
  onJumpToDiagnostic?: (stepNumber: number, partNo?: string, blockedByIds?: string[]) => void;
  onDismissWarnings?: () => void;
  joints?: JointSpec[];
  onConfirmJointGroup?: (groupKey: string, confirmed: boolean) => void;
  learnedRules?: SequenceConstraint[];
  onSaveLearnedRule?: (earlierPart: string, laterPart: string) => void;
  onRemoveLearnedRule?: (idx: number) => void;
  forcedPrecedence?: [string, string, string][];
  deadlockSccs?: string[][];
  advancedMode?: boolean;
}> = ({
  validationNote,
  actionWarnings = [],
  diagnostics = [],
  rungSummary = [],
  rawWarningsCount = 0,
  acceptedManualCount = 0,
  reachableNextCount = 0,
  autoFixing = false,
  onHighlightReachable,
  onAutoFixSequence,
  onAcceptManual,
  onJumpToDiagnostic,
  onDismissWarnings,
  joints = [],
  onConfirmJointGroup,
  learnedRules = [],
  onSaveLearnedRule,
  onRemoveLearnedRule,
  forcedPrecedence = [],
  deadlockSccs = [],
  advancedMode = false,
}) => {
  const [showAllDiags, setShowAllDiags] = useState(false);
  const [showRungs, setShowRungs] = useState(false);
  const [showJoints, setShowJoints] = useState(false);
  const [showBlocking, setShowBlocking] = useState(false);
  const [showAdvDiagnostics, setShowAdvDiagnostics] = useState(false);

  const jointGroups = React.useMemo(() => {
    const map = new Map<string, { groupKey: string; partNo: string; hostPartNo: string; count: number; confirmed: boolean }>();
    for (const j of joints) {
      const k = j.group_key || `${j.part_no}::${j.host_part_no}`;
      const cur = map.get(k);
      if (cur) {
        cur.count += j.count || 1;
        cur.confirmed = cur.confirmed && j.confirmed;
      } else {
        map.set(k, {
          groupKey: k,
          partNo: j.part_no,
          hostPartNo: j.host_part_no || 'Host',
          count: j.count || 1,
          confirmed: j.confirmed,
        });
      }
    }
    return Array.from(map.values());
  }, [joints]);
  const confirmedJointsCount = joints.filter((j) => j.confirmed).length;

  const unresolved = diagnostics.filter((d) => d.severity !== 'info');
  const hasContent =
    Boolean(validationNote) ||
    actionWarnings.length > 0 ||
    diagnostics.length > 0 ||
    rungSummary.length > 0 ||
    acceptedManualCount > 0 ||
    joints.length > 0 ||
    learnedRules.length > 0 ||
    forcedPrecedence.length > 0 ||
    deadlockSccs.length > 0;

  if (!hasContent) return null;

  const isClean = unresolved.length === 0 && actionWarnings.length === 0;
  const visibleDiags = showAllDiags ? diagnostics : diagnostics.slice(0, 6);
  const hasAdvancedData =
    rungSummary.length > 0 ||
    learnedRules.length > 0 ||
    forcedPrecedence.length > 0 ||
    deadlockSccs.length > 0;
  const showAdvancedContent = advancedMode || showAdvDiagnostics;

  return (
    <div
      className={`text-[11px] rounded border px-2 py-1.5 space-y-1.5 ${
        isClean
          ? 'bg-emerald-50/60 border-emerald-200 text-emerald-950'
          : 'bg-amber-50/70 border-amber-300 text-amber-950'
      }`}
    >
      <div className="flex items-center justify-between gap-1.5 flex-wrap">
        <div className="flex items-center gap-1 font-semibold min-w-0">
          {isClean ? (
            <CheckCircle2 size={12} className="text-emerald-600 shrink-0" />
          ) : (
            <AlertTriangle size={12} className="text-amber-600 shrink-0" />
          )}
          <span className="truncate" title={validationNote || undefined}>
            {unresolved.length > 0
              ? `${unresolved.length} root issue${unresolved.length === 1 ? '' : 's'}${
                  rawWarningsCount > unresolved.length ? ` (from ${rawWarningsCount} alerts)` : ''
                }`
              : validationNote || 'All checks clear'}
            {acceptedManualCount > 0 && ` • ${acceptedManualCount} manual`}
          </span>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          {unresolved.length > 0 && onAutoFixSequence && (
            <button
              type="button"
              disabled={autoFixing}
              onClick={onAutoFixSequence}
              className="px-1.5 py-0.5 rounded bg-emerald-600 hover:bg-emerald-700 text-white font-semibold disabled:opacity-50"
            >
              Auto-Fix
            </button>
          )}
          {reachableNextCount > 0 && onHighlightReachable && (
            <button
              type="button"
              onClick={onHighlightReachable}
              className="px-1.5 py-0.5 rounded bg-white border border-emerald-300 text-emerald-900 font-semibold hover:bg-emerald-100"
            >
              Next ({reachableNextCount})
            </button>
          )}
          {onDismissWarnings && (actionWarnings.length > 0 || rungSummary.length > 0) && (
            <button
              type="button"
              onClick={onDismissWarnings}
              className="px-1.5 py-0.5 text-[11px] text-slate-600 hover:underline"
            >
              Dismiss
            </button>
          )}
        </div>
      </div>

      {validationNote && unresolved.length > 0 && (
        <div className="text-[11px] text-slate-700 leading-tight">{validationNote}</div>
      )}

      {actionWarnings.length > 0 && (
        <div className="space-y-0.5 pt-0.5 border-t border-amber-200/80">
          {actionWarnings.slice(0, 3).map((msg, idx) => (
            <div key={idx} className="leading-tight truncate" title={msg}>
              • {msg}
            </div>
          ))}
        </div>
      )}



      {visibleDiags.length > 0 && (
        <div className="max-h-48 overflow-auto space-y-1 pt-1 border-t border-amber-200/70">
          {visibleDiags.map((d, idx) => {
            const isErr = d.severity === 'error';
            const sevClass = isErr
              ? 'bg-red-100 text-red-800 border-red-200'
              : d.severity === 'info'
              ? 'bg-slate-100 text-slate-700 border-slate-200'
              : 'bg-amber-100 text-amber-900 border-amber-300';
            const kindLabel =
              d.kind === 'support'
                ? 'Support'
                : d.kind === 'intra_step'
                ? 'Same-Step'
                : d.kind === 'joint'
                ? 'Joint'
                : d.kind === 'access'
                ? 'Tool Access'
                : d.kind === 'process'
                ? 'Process'
                : d.kind === 'coverage'
                ? 'Sequence Coverage'
                : d.severity;
            return (
              <div
                key={`${d.issue_id || d.unit_id}-${idx}`}
                className="bg-white rounded border border-slate-200/90 p-1.5 space-y-1"
              >
                <div className="flex items-center justify-between gap-1">
                  <div className="flex items-center gap-1 min-w-0">
                    <span className={`px-1 py-0.2 rounded text-[8.5px] font-bold uppercase border shrink-0 ${sevClass}`}>
                      {kindLabel}
                    </span>
                    {d.confidence && (
                      <span className="text-[8.5px] font-semibold uppercase text-slate-500 shrink-0">
                        {d.confidence}
                      </span>
                    )}
                    <span className="font-bold text-[#0B2A4A] truncate">
                      S{d.step_number} {d.part_no}
                    </span>
                    {d.instance_count > 1 && (
                      <span className="px-1 rounded bg-slate-100 text-slate-600 text-[8.5px] font-semibold shrink-0">
                        ×{d.instance_count}
                      </span>
                    )}
                    {d.knock_on_count > 0 && (
                      <span
                        className="px-1 rounded bg-purple-100 text-purple-800 text-[8.5px] font-semibold shrink-0"
                        title="Downstream issues referencing this part"
                      >
                        +{d.knock_on_count} knock-on
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-1 shrink-0">
                    {onJumpToDiagnostic && (
                      <button
                        type="button"
                        onClick={() => onJumpToDiagnostic(d.step_number, d.part_no, d.blocked_by_ids)}
                        className="px-1.5 py-0.5 rounded border border-slate-300 bg-slate-50 hover:bg-blue-50 text-[#0B2A4A] text-[11px] font-semibold flex items-center gap-0.5"
                        title="Focus part and blocker(s) in 3D viewport"
                      >
                        <Eye size={11} />
                        3D
                      </button>
                    )}
                    {d.can_accept_manual && onAcceptManual && (
                      <button
                        type="button"
                        onClick={() => onAcceptManual(d.step_number, d.unit_id, d.manual_reason)}
                        className="px-1.5 py-0.5 rounded border border-emerald-300 bg-emerald-50 hover:bg-emerald-100 text-emerald-900 text-[11px] font-semibold"
                        title="Accept angled/2-segment manual installation and document in SOP notes"
                      >
                        Accept Manual
                      </button>
                    )}
                    {onSaveLearnedRule && d.blocked_by && d.blocked_by.length > 0 && d.kind !== 'support' && (
                      <button
                        type="button"
                        onClick={() =>
                          d.kind === 'joint'
                            ? onSaveLearnedRule(d.blocked_by[0], d.part_no)
                            : onSaveLearnedRule(d.part_no, d.blocked_by[0])
                        }
                        className="px-1.5 py-0.5 rounded border border-blue-200 bg-blue-50 hover:bg-blue-100 text-[#0B2A4A] text-[11px] font-semibold"
                        title={
                          d.kind === 'joint'
                            ? `Always install ${d.blocked_by[0]} before ${d.part_no} on future Auto-Records`
                            : `Always install ${d.part_no} before ${d.blocked_by[0]} on future Auto-Records`
                        }
                      >
                        Save rule
                      </button>
                    )}
                  </div>
                </div>
                {d.blocked_by && d.blocked_by.length > 0 && (
                  <div className="text-[11px] text-red-700 font-medium">
                    Blocked by: {d.blocked_by.join(', ')}
                  </div>
                )}
                {d.suggestion && (
                  <div className="text-[11px] text-slate-600 leading-tight">{d.suggestion}</div>
                )}
              </div>
            );
          })}
          {diagnostics.length > 6 && (
            <button
              type="button"
              onClick={() => setShowAllDiags((v) => !v)}
              className="w-full py-0.5 text-[11px] font-semibold text-[#3F7CCB] hover:underline"
            >
              {showAllDiags ? 'Show fewer issues' : `Show all ${diagnostics.length} issues`}
            </button>
          )}
        </div>
      )}

      {joints.length > 0 && (
        <div className="pt-0.5 border-t border-slate-200/70">
          <button
            type="button"
            onClick={() => setShowJoints((v) => !v)}
            className="text-[11px] font-semibold text-[#0B2A4A] hover:underline flex items-center gap-1"
          >
            {showJoints ? <ChevronUp size={11} /> : <ChevronDown size={11} />}
            Joints confirmed: {confirmedJointsCount} / {joints.length} ({jointGroups.length} groups)
          </button>
          {showJoints && onConfirmJointGroup && (
            <div className="mt-1 max-h-32 overflow-auto space-y-1 bg-white/80 rounded p-1 border border-slate-200">
              {jointGroups.map((jg) => (
                <div key={jg.groupKey} className="flex items-center justify-between gap-1 text-[11px]">
                  <span className="truncate" title={`${jg.partNo} → ${jg.hostPartNo}`}>
                    {jg.count}× {jg.partNo} → {jg.hostPartNo}
                  </span>
                  <button
                    type="button"
                    onClick={() => onConfirmJointGroup(jg.groupKey, !jg.confirmed)}
                    className={`px-1.5 py-0.5 rounded border text-[11px] font-semibold shrink-0 ${
                      jg.confirmed
                        ? 'bg-emerald-100 border-emerald-300 text-emerald-900'
                        : 'bg-slate-50 border-slate-300 text-slate-700 hover:bg-blue-50'
                    }`}
                  >
                    {jg.confirmed ? 'Confirmed ✓' : 'Confirm'}
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {hasAdvancedData && !advancedMode && (
        <div className="pt-0.5 border-t border-slate-200/70">
          <button
            type="button"
            onClick={() => setShowAdvDiagnostics((v) => !v)}
            className="text-[11px] font-semibold text-[#0B2A4A] hover:underline flex items-center gap-1"
            aria-expanded={showAdvDiagnostics}
          >
            {showAdvDiagnostics ? <ChevronUp size={11} /> : <ChevronDown size={11} />}
            Advanced Diagnostics &amp; Solver
          </button>
        </div>
      )}

      {showAdvancedContent && rungSummary.length > 0 && (
        <div className="pt-0.5 border-t border-slate-200/70">
          <button
            type="button"
            onClick={() => setShowRungs((v) => !v)}
            className="text-[11px] font-semibold text-[#0B2A4A] hover:underline flex items-center gap-0.5"
          >
            {showRungs ? <ChevronUp size={11} /> : <ChevronDown size={11} />}
            Escalation report ({rungSummary.length} steps)
          </button>
          {showRungs && (
            <div className="mt-0.5 space-y-0.5 text-[11px] text-slate-700 bg-white/80 rounded p-1.5 border border-slate-200">
              {rungSummary.map((line, i) => (
                <div key={i} className="leading-tight">
                  • {line}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {showAdvancedContent && learnedRules.length > 0 && (
        <div className="pt-0.5 border-t border-slate-200/70 space-y-0.5">
          <div className="text-[11px] font-semibold text-[#0B2A4A]">Learned project rules ({learnedRules.length})</div>
          <div className="flex flex-wrap gap-1">
            {learnedRules.map((lr, i) => (
              <span
                key={i}
                className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-white border border-slate-300 text-[11px] text-slate-700"
              >
                {lr.a_part_or_unit} → {lr.b_part_or_unit}
                {onRemoveLearnedRule && (
                  <button
                    type="button"
                    onClick={() => onRemoveLearnedRule(i)}
                    aria-label={`Remove learned rule ${lr.a_part_or_unit} to ${lr.b_part_or_unit}`}
                    className="text-red-600 hover:text-red-800 font-bold px-0.5"
                    title="Remove learned rule"
                  >
                    ×
                  </button>
                )}
              </span>
            ))}
          </div>
        </div>
      )}

      {showAdvancedContent && (forcedPrecedence.length > 0 || deadlockSccs.length > 0) && (
        <div className="pt-0.5 border-t border-slate-200/70">
          <button
            type="button"
            onClick={() => setShowBlocking((v) => !v)}
            className="text-[11px] font-semibold text-[#0B2A4A] hover:underline flex items-center gap-1"
          >
            {showBlocking ? <ChevronUp size={11} /> : <ChevronDown size={11} />}
            <span>
              Blocking graph (inferred): {forcedPrecedence.length} forced edge{forcedPrecedence.length === 1 ? '' : 's'}
              {deadlockSccs.length > 0 ? ` • ${deadlockSccs.length} deadlock cycle${deadlockSccs.length === 1 ? '' : 's'}` : ''}
            </span>
          </button>
          {showBlocking && (
            <div className="mt-1 max-h-32 overflow-auto space-y-1 bg-white/80 rounded p-1.5 border border-slate-200 text-[11px]">
              {deadlockSccs.map((scc, i) => (
                <div key={`scc-${i}`} className="text-red-800 bg-red-50 border border-red-200 rounded px-1.5 py-0.5">
                  <span className="font-bold">Deadlock cycle (inferred):</span> {scc.join(' ↔ ')}
                </div>
              ))}
              {forcedPrecedence.slice(0, 12).map(([beforeId, afterId, reason], i) => (
                <div key={`fp-${i}`} className="text-slate-700 flex items-center justify-between gap-1">
                  <span className="truncate" title={`${beforeId} before ${afterId} (${reason})`}>
                    {beforeId} → {afterId}
                  </span>
                  <span className="text-[11px] text-slate-500 shrink-0">{reason}</span>
                </div>
              ))}
              {forcedPrecedence.length > 12 && (
                <div className="text-[11px] text-slate-500">+{forcedPrecedence.length - 12} more forced edges</div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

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
  onStartNewStep?: () => void;
  onRequestClearSequence?: () => void;
  onSelectStep: (idx: number) => void;
  onMovePart: (fromStepIdx: number, unitId: string, toStepIdx: number) => void;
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
}> = ({
  steps,
  activeStepIdx,
  canUndo = false,
  canRedo = false,
  validating = false,
  autoFixing = false,
  validationNote,
  actionWarnings = [],
  onDismissWarnings,
  reachableNextCount = 0,
  hasRecordedSteps = false,
  autoRecordRunning = false,
  diagnostics = [],
  rungSummary = [],
  rawWarningsCount = 0,
  acceptedManualCount = 0,
  joints = [],
  onConfirmJointGroup,
  learnedRules = [],
  onSaveLearnedRule,
  onRemoveLearnedRule,
  forcedPrecedence = [],
  deadlockSccs = [],
  strategy = 'auto',
  onChangeStrategy,
  onAcceptManual,
  onJumpToDiagnostic,
  onHighlightReachable,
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
      {!compact && (onUndo || onOpenReviewStage || onEnterRecordMode || onRerunSelectedSteps || onResetToAuto || onStartNewStep || onRequestClearSequence) && (
        <div className="p-1.5 rounded bg-slate-50 border border-slate-200 space-y-1.5">
          <div className="flex items-center justify-between gap-1 flex-wrap">
            <div className="flex items-center gap-1 flex-wrap">
              {onUndo && (
                <button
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
                  onClick={onStartNewStep}
                  className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[#0B2A4A] text-[11px] font-semibold flex items-center gap-1"
                  title="Add a new step"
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
                  title={recordMode ? 'Stop adding parts on 3D click' : 'Click parts in 3D to add them to the active step'}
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
                <div className="flex items-center gap-1 text-[11px]">
                  <span className="text-slate-600 font-semibold shrink-0">Range strategy:</span>
                  <select
                    value={strategy}
                    onChange={(e) => onChangeStrategy(e.target.value as SequenceStrategyChoice)}
                    aria-label="Step range strategy"
                    className="flex-1 px-1 py-0.5 rounded border border-slate-300 bg-white text-[11px] font-semibold text-[#0B2A4A]"
                  >
                    {SEQUENCE_STRATEGIES.filter((s) => !s.isAdvanced).map((s) => (
                      <option key={s.value} value={s.value}>{s.label}</option>
                    ))}
                    {advancedMode && (
                      <optgroup label="Advanced">
                        {SEQUENCE_STRATEGIES.filter((s) => s.isAdvanced).map((s) => (
                          <option key={s.value} value={s.value}>{s.label}</option>
                        ))}
                      </optgroup>
                    )}
                  </select>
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
            className="text-[10px] font-semibold text-slate-500 hover:text-[#0B2A4A]"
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
              const { fromIdx, unitId } = JSON.parse(raw);
              if (fromIdx !== idx && !steps[fromIdx]?.locked) onMovePart(fromIdx, unitId, idx);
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
                <span className="text-xs font-semibold text-[#0B2A4A] truncate">{s.title.replace(/^Step\s+\d+\s*[-:]\s*/i, '')}</span>
                <span className="text-[10px] text-slate-400 shrink-0">({s.parts.length})</span>
                {s.operation && s.operation !== 'place' && (
                  <span className="px-1 py-0.2 rounded bg-blue-100 text-[#0B2A4A] text-[8.5px] font-bold uppercase shrink-0">
                    {s.operation.replace('_', ' ')}
                  </span>
                )}
                {s.requires_loose_fit && (
                  <span
                    className="px-1 py-0.2 rounded bg-amber-100 text-amber-900 text-[8.5px] font-semibold shrink-0"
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
                {onToggleLock && (
                  <button
                    onClick={() => onToggleLock(idx)}
                    aria-label={s.locked ? `Unlock step ${s.step_number}` : `Lock step ${s.step_number}`}
                    className={`p-0.5 rounded ${s.locked ? 'text-violet-800 hover:bg-violet-100' : 'text-slate-500 hover:bg-slate-200'}`}
                    title={s.locked ? 'Unlock step' : 'Lock step against Auto-Record'}
                  >
                    {s.locked ? <Lock size={12} /> : <Unlock size={12} />}
                  </button>
                )}
                <button
                  onClick={() => onReorderStep(idx, -1)}
                  disabled={idx === 0 || s.locked || !!steps[idx - 1]?.locked}
                  className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30 disabled:cursor-not-allowed"
                  title="Move step up"
                >
                  <ArrowUp size={12} />
                </button>
                <button
                  onClick={() => onReorderStep(idx, 1)}
                  disabled={idx === steps.length - 1 || s.locked || !!steps[idx + 1]?.locked}
                  className="p-0.5 rounded hover:bg-slate-200 disabled:opacity-30 disabled:cursor-not-allowed"
                  title="Move step down"
                >
                  <ArrowDown size={12} />
                </button>
                {s.parts.length >= 2 && (
                  <button
                    onClick={() => onSplitStep(idx)}
                    disabled={s.locked}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600 disabled:opacity-30 disabled:cursor-not-allowed"
                    title="Split step"
                  >
                    <Scissors size={12} />
                  </button>
                )}
                {idx < steps.length - 1 && (
                  <button
                    onClick={() => onMergeNext(idx)}
                    disabled={s.locked || !!steps[idx + 1]?.locked}
                    className="p-0.5 rounded hover:bg-slate-200 text-slate-600 disabled:opacity-30 disabled:cursor-not-allowed"
                    title="Merge with next step"
                  >
                    <Merge size={12} />
                  </button>
                )}
              </div>
            </div>

            {isStepExpanded && (() => {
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
                <div className="flex flex-wrap gap-1 mt-1.5">
                  {partGroups.map((grp) => {
                    const groupId = `${idx}:${grp.key}`;
                    const anyLocated = grp.items.some(
                      (p) =>
                        (locateUnitId && p.unit_id === locateUnitId) ||
                        p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
                    );
                    const isGroupExpanded = grp.items.length === 1 || anyLocated || !!expandedPartGroups[groupId];

                    if (!isGroupExpanded) {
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
                            onSelectPart?.(first.leaf_ids[0] ?? null);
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
                          <span className="px-1 rounded bg-[#0B2A4A]/10 text-[#0B2A4A] text-[9px] font-bold shrink-0">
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
                              draggable
                              onMouseEnter={() => onHoverPart?.(p.leaf_ids[0] ?? null)}
                              onMouseLeave={() => onHoverPart?.(null)}
                              onClick={(e) => {
                                e.stopPropagation();
                                onSelectStep(idx);
                                onSelectPart?.(p.leaf_ids[0] ?? null);
                              }}
                              onDragStart={(e) => {
                                e.stopPropagation();
                                e.dataTransfer.setData(
                                  'application/json',
                                  JSON.stringify({ fromIdx: idx, unitId: p.unit_id })
                                );
                              }}
                              className={`inline-flex items-center gap-1.5 px-1.5 py-0.5 rounded border text-[10px] font-semibold cursor-grab active:cursor-grabbing max-w-full ${
                                isPartLocated
                                  ? 'bg-orange-100 border-orange-400 text-orange-950 ring-1 ring-orange-300 shadow-sm'
                                  : p.collision_free === false
                                  ? 'bg-amber-100 border-amber-500 text-amber-900'
                                  : 'bg-[#FBF3D5] border-[#0B2A4A]/30 text-[#0B2A4A] hover:border-[#3F7CCB]'
                              }`}
                              title={p.role ? `${p.role}${p.confidence ? ` (${Math.round(p.confidence * 100)}%)` : ''} — click to locate in 3D` : 'Drag to another step or click to locate in 3D'}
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
                                  aria-label={`Remove ${p.part_no} from step ${s.step_number}`}
                                  title="Remove from step"
                                  className="ml-0.5 p-0.5 rounded text-slate-400 hover:text-red-600 hover:bg-red-50 shrink-0"
                                >
                                  <X size={10} />
                                </button>
                              )}
                            </span>
                          );
                        })}
                        {grp.items.length >= 2 && !anyLocated && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setExpandedPartGroups((prev) => ({ ...prev, [groupId]: false }));
                            }}
                            className="px-1.5 py-0.5 rounded border border-slate-200 bg-white text-[9.5px] font-semibold text-slate-500 hover:text-[#0B2A4A]"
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

export const ActiveStepInspector: React.FC<{
  step: AssemblyStep;
  modelDiagMm: number;
  units: UnitChoice;
  defaultPartByUnitId?: Map<string, StepPart>;
  selectedGizmoUnitId?: string | null;
  gizmoCollisionFree?: boolean | null;
  gizmoBlockingParts?: string[];
  locateUnitId?: string | null;
  locatedLeafIds?: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  onSelectPart?: (leafId: string | null) => void;
  onSelectGizmoUnit?: (unitId: string | null) => void;
  onCaptureCamera?: () => StepCamera | null;
  onUpdateStep: (updated: AssemblyStep) => void;
  onApplyIdenticalAllSteps?: (
    templates: Record<string, { remove_dir: [number, number, number]; explode_dist: number }>
  ) => void;
  docked?: boolean;
}> = ({
  step,
  modelDiagMm,
  units,
  defaultPartByUnitId,
  selectedGizmoUnitId,
  gizmoCollisionFree = null,
  gizmoBlockingParts = [],
  locateUnitId,
  locatedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  onSelectPart,
  onSelectGizmoUnit,
  onCaptureCamera,
  onUpdateStep,
  onApplyIdenticalAllSteps,
  docked = false,
}) => {
  const [showShopMeta, setShowShopMeta] = useState(
    Boolean(
      (step.tools_required && step.tools_required.length > 0) ||
        step.torque_spec ||
        step.safety_warning ||
        step.estimated_minutes
    )
  );
  const [minimized, setMinimized] = useState(false);
  const [expandedPartId, setExpandedPartId] = useState<string | null>(step.parts[0]?.unit_id ?? null);
  const [selectedPartIds, setSelectedPartIds] = useState<Set<string>>(new Set());
  const [bulkDistance, setBulkDistance] = useState<number | null>(null);
  const partRowRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    setExpandedPartId(step.parts[0]?.unit_id ?? null);
    setSelectedPartIds(new Set());
    setBulkDistance(null);
  }, [step.step_number]);

  useEffect(() => {
    if (!locateUnitId && (!locatedLeafIds || locatedLeafIds.size === 0)) return;
    const match = step.parts.find(
      (p) =>
        (locateUnitId && p.unit_id === locateUnitId) ||
        p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
    );
    if (match) {
      setMinimized(false);
      setExpandedPartId(match.unit_id);
      const rowEl = partRowRefs.current[match.unit_id];
      if (rowEl) {
        requestAnimationFrame(() => rowEl.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
      }
    }
  }, [locateUnitId, locatedLeafIds, step.parts]);

  const isLocked = Boolean(step.locked);
  const updatePart = (unitId: string, patch: Partial<StepPart>, overrideFlag = true) => {
    if (isLocked) return;
    const revokesManual = patch.remove_dir !== undefined;
    onUpdateStep({
      ...step,
      source: 'manual',
      parts: step.parts.map((p) =>
        p.unit_id === unitId
          ? {
              ...p,
              ...patch,
              explode_override: overrideFlag,
              collision_checked: false,
              ...(revokesManual ? { manual_insertion: false, manual_fingerprint: null } : {}),
            }
          : p
      ),
    });
  };

  const maxDist = Math.max(400, Math.round(modelDiagMm * 1.2));
  const stepDist = Math.max(5, Math.round(maxDist / 60));
  const selectedParts = step.parts.filter((part) => selectedPartIds.has(part.unit_id));

  const updateSelectedParts = (
    getPatch: (part: StepPart) => Partial<StepPart>,
    includeIdentical = false
  ) => {
    if (isLocked || selectedParts.length === 0) return;
    const selectedByPartNo = new Map<string, StepPart>();
    for (const part of selectedParts) {
      if (!selectedByPartNo.has(part.part_no)) selectedByPartNo.set(part.part_no, part);
    }
    onUpdateStep({
      ...step,
      source: 'manual',
      parts: step.parts.map((part) => {
        const source = selectedPartIds.has(part.unit_id)
          ? part
          : includeIdentical
          ? selectedByPartNo.get(part.part_no)
          : undefined;
        if (!source) return part;
        const patch = getPatch(source);
        const revokesManual = patch.remove_dir !== undefined;
        return {
          ...part,
          ...patch,
          explode_override: true,
          collision_checked: false,
          ...(revokesManual ? { manual_insertion: false, manual_fingerprint: null } : {}),
        };
      }),
    });
  };

  return (
    <div
      className={
        docked
          ? 'w-72 border-l border-slate-200 bg-white p-2.5 text-xs overflow-auto shrink-0 h-full'
          : 'absolute top-3 left-3 bg-white/95 backdrop-blur border border-slate-200 rounded-xl p-2.5 shadow-lg text-xs w-72 max-h-[68vh] overflow-auto'
      }
    >
      <div className="flex items-center justify-between mb-1.5 gap-1">
        <button
          onClick={() => setMinimized((m) => !m)}
          className="flex items-center gap-1 font-bold text-[11px] text-[#0B2A4A] hover:text-[#3F7CCB]"
        >
          {minimized ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
          Step {step.step_number} Inspector
        </button>
        <div className="flex items-center gap-1">
          {onCaptureCamera && (
            <button
              disabled={isLocked}
              onClick={() => {
                if (isLocked) return;
                if (step.camera) {
                  onUpdateStep({ ...step, camera: null });
                } else {
                  const cam = onCaptureCamera();
                  if (cam) onUpdateStep({ ...step, camera: cam });
                }
              }}
              className={`px-1.5 py-0.5 rounded text-[9px] font-semibold flex items-center gap-0.5 border disabled:opacity-50 disabled:cursor-not-allowed ${
                step.camera
                  ? 'bg-emerald-50 border-emerald-400 text-emerald-800'
                  : 'bg-white border-slate-300 text-slate-700 hover:bg-slate-100'
              }`}
              title={isLocked ? 'Unlock step to edit camera' : step.camera ? 'Clear saved custom sheet camera' : 'Save current 3D view as sheet camera'}
            >
              <Camera size={10} />
              {step.camera ? 'Cam ✓' : 'Cam'}
            </button>
          )}
          {isLocked && (
            <span
              className="px-1.5 py-0.5 rounded text-[9px] font-bold bg-amber-100 text-amber-800 border border-amber-300 flex items-center gap-0.5 uppercase"
              title="Step is locked; unlock to edit"
            >
              <Lock size={9} />
              Locked
            </span>
          )}
          {step.source && (
            <span className="px-1.5 py-0.5 rounded text-[9px] font-bold bg-slate-100 text-slate-600 uppercase">
              {step.source}
            </span>
          )}
        </div>
      </div>

      {!minimized && (
        <>
          <input
            type="text"
            value={step.title}
            disabled={isLocked}
            onChange={(e) => onUpdateStep({ ...step, source: 'manual', title: e.target.value })}
            aria-label="Step title"
            className="w-full px-2 py-1 text-xs font-bold text-[#0B2A4A] border border-slate-200 rounded-md mb-1.5 focus:outline-none focus:border-[#3F7CCB] disabled:bg-slate-100 disabled:text-slate-500"
          />
          <textarea
            rows={2}
            value={step.notes}
            disabled={isLocked}
            onChange={(e) => onUpdateStep({ ...step, source: 'manual', notes: e.target.value })}
            aria-label="Step notes"
            className="w-full px-2 py-1 text-[11px] text-slate-700 border border-slate-200 rounded-md mb-1.5 focus:outline-none focus:border-[#3F7CCB] disabled:bg-slate-100 disabled:text-slate-500"
          />

          {/* Shop-Floor SOP Metadata (D1) */}
          <div className="mb-2 border border-slate-200 rounded-md bg-slate-50/70 px-2 py-1">
            <button
              onClick={() => setShowShopMeta((v) => !v)}
              className="w-full flex items-center justify-between text-[10px] font-semibold text-[#0B2A4A]"
            >
              <span className="flex items-center gap-1">
                <Wrench size={10} />
                SOP Details (Tools / Torque / Safety)
              </span>
              <span>{showShopMeta ? 'Hide' : 'Edit'}</span>
            </button>
            {showShopMeta && (
              <div className="mt-1.5 space-y-1 text-[10px]">
                <input
                  type="text"
                  disabled={isLocked}
                  placeholder="Tools (comma-separated, e.g. 10mm socket, Hex 4)"
                  value={(step.tools_required ?? []).join(', ')}
                  onChange={(e) =>
                    onUpdateStep({
                      ...step,
                      source: 'manual',
                      tools_required: e.target.value
                        .split(',')
                        .map((t) => t.trim())
                        .filter(Boolean),
                    })
                  }
                  className="w-full px-1.5 py-0.5 border border-slate-300 rounded bg-white disabled:bg-slate-100"
                />
                <div className="grid grid-cols-2 gap-1">
                  <input
                    type="text"
                    disabled={isLocked}
                    placeholder="Torque (e.g. 12 Nm)"
                    value={step.torque_spec ?? ''}
                    onChange={(e) => onUpdateStep({ ...step, source: 'manual', torque_spec: e.target.value || null })}
                    className="px-1.5 py-0.5 border border-slate-300 rounded bg-white disabled:bg-slate-100"
                  />
                  <input
                    type="number"
                    disabled={isLocked}
                    min={1}
                    placeholder="Est. mins"
                    value={step.estimated_minutes ?? ''}
                    onChange={(e) => {
                      const n = parseInt(e.target.value, 10);
                      onUpdateStep({ ...step, source: 'manual', estimated_minutes: Number.isNaN(n) ? null : Math.max(1, n) });
                    }}
                    className="px-1.5 py-0.5 border border-slate-300 rounded bg-white disabled:bg-slate-100"
                  />
                </div>
                <input
                  type="text"
                  disabled={isLocked}
                  placeholder="Safety warning (optional)"
                  value={step.safety_warning ?? ''}
                  onChange={(e) => onUpdateStep({ ...step, source: 'manual', safety_warning: e.target.value || null })}
                  className="w-full px-1.5 py-0.5 border border-red-200 rounded bg-white disabled:bg-slate-100"
                />
              </div>
            )}
          </div>

          <div className="font-bold text-[10px] uppercase text-slate-500 mb-1">
            Parts &amp; Explode Vectors ({step.parts.length})
          </div>
          {selectedParts.length > 0 && !isLocked && (
            <div className="mb-1.5 p-1.5 rounded border border-blue-200 bg-blue-50/70 space-y-1">
              <div className="flex items-center justify-between gap-1">
                <span className="text-[10px] font-semibold text-[#0B2A4A]">
                  Bulk edit ({selectedParts.length})
                </span>
                <button
                  type="button"
                  onClick={() => setSelectedPartIds(new Set())}
                  className="text-[9px] text-slate-600 underline"
                >
                  Clear
                </button>
              </div>
              <div className="flex items-center gap-1 flex-wrap">
                {AXES.map((axis) => (
                  <button
                    key={`bulk-${axis.label}`}
                    type="button"
                    onClick={() => updateSelectedParts(() => ({ remove_dir: axis.vec }))}
                    className="px-1.5 py-0.5 rounded text-[9px] font-semibold border bg-white border-slate-300 hover:bg-[#3F7CCB] hover:text-white"
                  >
                    {axis.label}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() =>
                    updateSelectedParts((part) => ({
                      remove_dir: [-part.remove_dir[0], -part.remove_dir[1], -part.remove_dir[2]],
                    }))
                  }
                  className="px-1.5 py-0.5 rounded text-[9px] font-semibold border bg-white border-slate-300 hover:bg-slate-100"
                  title="Reverse the removal direction for selected parts"
                >
                  Flip
                </button>
              </div>
              <label className="flex items-center gap-1.5 text-[9px] text-slate-700">
                <span>Distance</span>
                <input
                  type="range"
                  min={0}
                  max={maxDist}
                  step={stepDist}
                  value={Math.min(maxDist, bulkDistance ?? selectedParts[0]?.explode_dist ?? 0)}
                  onChange={(e) => setBulkDistance(parseFloat(e.target.value))}
                  className="flex-1 accent-[#E4572E]"
                />
                <span>{formatDim(Math.min(maxDist, bulkDistance ?? selectedParts[0]?.explode_dist ?? 0), units)}</span>
                <button
                  type="button"
                  onClick={() =>
                    updateSelectedParts(() => ({
                      explode_dist: Math.min(maxDist, bulkDistance ?? selectedParts[0]?.explode_dist ?? 0),
                    }))
                  }
                  className="px-1.5 py-0.5 rounded text-[9px] font-semibold border bg-white border-slate-300 hover:bg-slate-100"
                >
                  Apply
                </button>
              </label>
              <button
                type="button"
                onClick={() => updateSelectedParts((part) => ({
                  remove_dir: part.remove_dir,
                  explode_dist: part.explode_dist,
                }), true)}
                className="w-full px-1.5 py-0.5 rounded text-[9px] font-semibold border border-blue-200 bg-white hover:bg-blue-100 text-[#0B2A4A]"
                title="Copy each selected part's direction and distance to matching part numbers in this step"
              >
                Apply to identical parts in this step
              </button>
              {onApplyIdenticalAllSteps && (
                <button
                  type="button"
                  onClick={() => {
                    const templates: Record<
                      string,
                      { remove_dir: [number, number, number]; explode_dist: number }
                    > = {};
                    for (const part of selectedParts) {
                      if (!templates[part.part_no]) {
                        templates[part.part_no] = {
                          remove_dir: part.remove_dir,
                          explode_dist: part.explode_dist,
                        };
                      }
                    }
                    if (Object.keys(templates).length > 0) {
                      onApplyIdenticalAllSteps(templates);
                    }
                  }}
                  className="w-full px-1.5 py-0.5 rounded text-[9px] font-semibold border border-[#3F7CCB]/40 bg-white hover:bg-blue-100 text-[#0B2A4A]"
                  title="Copy each selected part's direction and distance to matching part numbers across all unlocked steps"
                >
                  Apply to identical across all unlocked steps
                </button>
              )}
            </div>
          )}
          <div className="space-y-1">
            {step.parts.map((p) => {
              const isExpanded = expandedPartId === p.unit_id;
              const isGizmoActive = selectedGizmoUnitId === p.unit_id;
              const isPartLocated = Boolean(
                (locateUnitId && p.unit_id === locateUnitId) ||
                  p.leaf_ids.some((lid) => locatedLeafIds?.has(lid))
              );
              const activeAxisLabel =
                AXES.find((ax) => p.remove_dir[0] * ax.vec[0] + p.remove_dir[1] * ax.vec[1] + p.remove_dir[2] * ax.vec[2] > 0.99)
                  ?.label ?? 'Custom';
              return (
                <div
                  key={p.unit_id}
                  ref={(el) => {
                    partRowRefs.current[p.unit_id] = el;
                  }}
                  className={`rounded-md border transition-colors ${
                    isPartLocated
                      ? 'bg-orange-100/90 border-orange-400 ring-1 ring-orange-300'
                      : isGizmoActive
                      ? 'bg-blue-50 border-[#3F7CCB]'
                      : 'bg-slate-50/70 border-slate-200'
                  }`}
                >
                  <div
                    role="button"
                    tabIndex={0}
                    onClick={() => {
                      setExpandedPartId(isExpanded ? null : p.unit_id);
                      onSelectPart?.(p.leaf_ids[0] ?? null);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setExpandedPartId(isExpanded ? null : p.unit_id);
                        onSelectPart?.(p.leaf_ids[0] ?? null);
                      }
                    }}
                    className="w-full px-2 py-1.5 flex items-center justify-between gap-1.5 text-left cursor-pointer"
                  >
                    <div className="flex items-center gap-1.5 min-w-0">
                      <input
                        type="checkbox"
                        disabled={isLocked}
                        checked={selectedPartIds.has(p.unit_id)}
                        onChange={(e) => {
                          const checked = e.target.checked;
                          setSelectedPartIds((current) => {
                            const next = new Set(current);
                            if (checked) next.add(p.unit_id);
                            else next.delete(p.unit_id);
                            return next;
                          });
                          setBulkDistance(null);
                        }}
                        onClick={(e) => e.stopPropagation()}
                        aria-label={`Select ${p.part_no} for bulk edit`}
                        className="shrink-0"
                      />
                      <PartIcon
                        leafIds={p.leaf_ids}
                        partThumbnails={partThumbnails}
                        leafMeshIdByLeafId={leafMeshIdByLeafId}
                        size={24}
                        isLocated={isPartLocated}
                        label={p.part_no}
                      />
                      <span className={`font-semibold truncate ${isPartLocated ? 'text-orange-950' : 'text-[#0B2A4A]'}`}>
                        {p.part_no}
                      </span>
                      {p.manual_insertion ? (
                        <span
                          className="px-1 py-0.2 rounded bg-emerald-100 text-emerald-800 text-[8.5px] font-semibold shrink-0"
                          title={p.manual_reason || 'Accepted manual insertion'}
                        >
                          Manual
                        </span>
                      ) : p.collision_checked === false ? (
                        <span
                          className="px-1 py-0.2 rounded bg-slate-200 text-slate-600 text-[8.5px] font-semibold shrink-0"
                          title="Edited since last validation — click Validate to re-check clearance"
                        >
                          Unchecked
                        </span>
                      ) : p.collision_free === false ? (
                        <AlertTriangle size={11} className="text-amber-600 shrink-0" />
                      ) : null}
                    </div>
                    <span className="text-[10px] text-slate-500 shrink-0">
                      {activeAxisLabel} • {formatDim(p.explode_dist, units)}
                    </span>
                  </div>
                  {isExpanded && (
                    <div className="px-2 pb-1.5 pt-0.5 space-y-1 border-t border-slate-200/70">
                      <div className="flex items-center justify-between gap-1">
                        {p.role && (
                          <span className="px-1 py-0.2 rounded text-[9px] font-semibold bg-slate-200 text-slate-700">
                            {p.role}
                          </span>
                        )}
                        {onSelectGizmoUnit && (
                          <button
                            disabled={isLocked}
                            onClick={() => onSelectGizmoUnit(isGizmoActive ? null : p.unit_id)}
                            className={`px-1.5 py-0.5 rounded text-[9px] font-semibold border disabled:opacity-50 disabled:cursor-not-allowed ${
                              isGizmoActive
                                ? 'bg-[#E4572E] text-white border-[#E4572E]'
                                : 'bg-white border-slate-300 text-slate-600 hover:bg-slate-100'
                            }`}
                          >
                            {isGizmoActive ? '3D Gizmo On' : 'Drag 3D Arrow'}
                          </button>
                        )}
                      </div>
                      {p.manual_reason && (
                        <div
                          className={`px-1.5 py-0.5 rounded text-[9px] font-medium border ${
                            p.manual_insertion
                              ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
                              : 'bg-amber-50 border-amber-200 text-amber-900'
                          }`}
                        >
                          {p.manual_insertion ? 'Accepted 2-segment / manual: ' : 'Suggested route: '}
                          {p.manual_reason}
                        </div>
                      )}
                      {isGizmoActive && gizmoCollisionFree !== null && (
                        <div
                          className={`px-1.5 py-0.5 rounded text-[9px] font-semibold border ${
                            gizmoCollisionFree
                              ? 'bg-emerald-50 border-emerald-300 text-emerald-800'
                              : 'bg-red-50 border-red-300 text-red-800'
                          }`}
                        >
                          {gizmoCollisionFree
                            ? 'Live clearance: Clear'
                            : `Blocked by: ${gizmoBlockingParts.join(', ') || 'obstacle'}`}
                        </div>
                      )}
                      <div className="flex items-center gap-1 flex-wrap">
                        {AXES.map((ax) => {
                          const dot =
                            p.remove_dir[0] * ax.vec[0] +
                            p.remove_dir[1] * ax.vec[1] +
                            p.remove_dir[2] * ax.vec[2];
                          const isActiveAxis = dot > 0.99;
                          return (
                            <button
                              key={ax.label}
                              disabled={isLocked}
                              onClick={() => updatePart(p.unit_id, { remove_dir: ax.vec })}
                              className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border disabled:opacity-50 disabled:cursor-not-allowed ${
                                isActiveAxis
                                  ? 'bg-[#3F7CCB] text-white border-[#3F7CCB]'
                                  : 'bg-white border-slate-300 hover:bg-[#3F7CCB] hover:text-white'
                              }`}
                            >
                              {ax.label}
                            </button>
                          );
                        })}
                        <input
                          type="range"
                          disabled={isLocked}
                          min={0}
                          max={maxDist}
                          step={stepDist}
                          value={Math.min(maxDist, p.explode_dist)}
                          onChange={(e) => updatePart(p.unit_id, { explode_dist: parseFloat(e.target.value) })}
                          className="flex-1 min-w-[60px] accent-[#E4572E] disabled:opacity-50"
                        />
                        {p.explode_override && defaultPartByUnitId?.get(p.unit_id) && (
                          <button
                            disabled={isLocked}
                            onClick={() => {
                              const def = defaultPartByUnitId.get(p.unit_id)!;
                              updatePart(
                                p.unit_id,
                                { remove_dir: def.remove_dir, explode_dist: def.explode_dist },
                                false
                              );
                            }}
                            className="px-1 py-0.5 rounded text-[9px] font-semibold bg-slate-200 hover:bg-slate-300 text-slate-700 disabled:opacity-50 disabled:cursor-not-allowed"
                          >
                            Reset
                          </button>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
};
