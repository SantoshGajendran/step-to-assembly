import React, { useEffect, useState } from 'react';
import { AlertTriangle, ArrowDown, ArrowUp, Camera, CheckCircle2, ChevronDown, ChevronUp, CircleDot, Eye, Lock, Merge, Redo2, RotateCcw, Scissors, ShieldCheck, Sparkles, Undo2, Unlock, Wrench } from 'lucide-react';
import type { AssemblyStep, JointSpec, SequenceConstraint, SequenceDiagnosticIssue, SequenceStrategyChoice, StepCamera, StepPart, UnitChoice } from '../types';
import { formatDim } from '../utils/units';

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
  onValidateSequence?: () => void;
  onAutoFixSequence?: () => void;
  onResetToAuto?: () => void;
  onRerunSelectedSteps?: (stepNumbers: number[], strategyOverride?: SequenceStrategyChoice) => void;
  onEnterRecordMode?: () => void;
  onSelectStep: (idx: number) => void;
  onMovePart: (fromStepIdx: number, unitId: string, toStepIdx: number) => void;
  onReorderStep: (idx: number, delta: -1 | 1) => void;
  onToggleLock?: (idx: number) => void;
  onSplitStep: (idx: number) => void;
  onMergeNext: (idx: number) => void;
  onHoverPart?: (leafId: string | null) => void;
  onSelectPart?: (leafId: string | null) => void;
  onFitSelected?: () => void;
  locateUnitId?: string | null;
  locatedLeafIds?: Set<string>;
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
  onValidateSequence,
  onAutoFixSequence,
  onResetToAuto,
  onRerunSelectedSteps,
  onEnterRecordMode,
  onSelectStep,
  onMovePart,
  onReorderStep,
  onToggleLock,
  onSplitStep,
  onMergeNext,
  onHoverPart,
  onSelectPart,
  advancedMode = false,
}) => {
  const [selectedStepNums, setSelectedStepNums] = useState<Set<number>>(new Set());
  const reviewIssueCount = diagnostics.filter((issue) => issue.severity !== 'info').length;

  const unlockedSelectedStepNums = steps
    .filter((s) => !s.locked && selectedStepNums.has(s.step_number))
    .map((s) => s.step_number);

  return (
    <div className="p-2.5 space-y-2">
      {(onUndo || onValidateSequence || onEnterRecordMode || onRerunSelectedSteps || onResetToAuto) && (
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
              {onValidateSequence && (
                <button
                  onClick={onValidateSequence}
                  disabled={validating || autoFixing || steps.length === 0}
                  className="px-2 py-1 rounded border border-slate-300 bg-white hover:bg-blue-50 text-[#0B2A4A] text-[11px] font-semibold flex items-center gap-1 disabled:opacity-45"
                  title="Validate support dependencies & swept collisions without changing step order"
                >
                  <ShieldCheck size={12} />
                  Validate
                </button>
              )}
              {onAutoFixSequence && (
                <button
                  type="button"
                  onClick={onAutoFixSequence}
                  disabled={autoFixing || validating || steps.length === 0}
                  className="px-2 py-1 rounded border border-emerald-300 bg-emerald-50 hover:bg-emerald-100 text-emerald-900 text-[11px] font-semibold flex items-center gap-1 disabled:opacity-45"
                  title="Diagnose blocked vectors & misordered unlocked steps and auto-fix cleanly"
                >
                  <Wrench size={11} />
                  Auto-Fix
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
                  Reset to Auto
                </button>
              )}
            </div>
            {onEnterRecordMode && (
              <button
                onClick={onEnterRecordMode}
                className="px-2 py-1 rounded bg-[#0B2A4A] hover:bg-[#133b66] text-white text-[11px] font-semibold flex items-center gap-1"
                title="Switch to 3D Click-to-Sequence picker"
              >
                <CircleDot size={11} />
                Pick 3D
              </button>
            )}
          </div>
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
                    <option value="auto">Auto (Best)</option>
                    <option value="outside_in">Reverse Disassembly</option>
                    <option value="bottom_up">Bottom-Up</option>
                    <option value="exposure_peel">Exposure Peel</option>
                    <option value="line_sweep">Line Sweep</option>
                    {advancedMode && (
                      <optgroup label="Advanced">
                        <option value="inside_out">Inside-Out</option>
                        <option value="subassembly_first">Sub-assembly First</option>
                        <option value="axial_stack">Axial Stack</option>
                        <option value="beam">Beam Search</option>
                        <option value="mounting_tree_dfs">Mounting Tree (DFS)</option>
                        <option value="mounting_tree_bfs">Mounting Tree (BFS)</option>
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
          <details className="rounded border border-slate-200 bg-white">
            <summary className="flex min-h-9 cursor-pointer list-none items-center justify-between gap-2 px-2 text-[12px] font-semibold text-slate-700 hover:bg-slate-50">
              <span>Review &amp; diagnostics</span>
              <span className={reviewIssueCount > 0 ? 'text-amber-800' : 'text-emerald-700'}>
                {reviewIssueCount > 0 ? `${reviewIssueCount} issue${reviewIssueCount === 1 ? '' : 's'}` : 'No issues'}
              </span>
            </summary>
            <div className="border-t border-slate-200 p-1.5">
              <SequenceTriagePanel
                validationNote={validationNote}
                actionWarnings={actionWarnings}
                diagnostics={diagnostics}
                rungSummary={rungSummary}
                rawWarningsCount={rawWarningsCount}
                acceptedManualCount={acceptedManualCount}
                reachableNextCount={reachableNextCount}
                autoFixing={autoFixing}
                onHighlightReachable={onHighlightReachable}
                onAutoFixSequence={onAutoFixSequence}
                onAcceptManual={onAcceptManual}
                onJumpToDiagnostic={onJumpToDiagnostic}
                onDismissWarnings={onDismissWarnings}
                joints={joints}
                onConfirmJointGroup={onConfirmJointGroup}
                learnedRules={learnedRules}
                onSaveLearnedRule={onSaveLearnedRule}
                onRemoveLearnedRule={onRemoveLearnedRule}
                forcedPrecedence={forcedPrecedence}
                deadlockSccs={deadlockSccs}
                advancedMode={advancedMode}
              />
            </div>
          </details>
        </div>
      )}
      {steps.map((s, idx) => {
        const isActive = activeStepIdx === idx;
        const hasLowConfidence = s.parts.some(
          (p) =>
            (p.confidence !== null && p.confidence !== undefined && p.confidence < 0.6) ||
            (p.collision_free === false && !p.manual_insertion)
        );
        return (
          <div
            key={`${s.step_number}-${idx}`}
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
              isActive
                ? 'border-[#3F7CCB] bg-blue-50/70 shadow-sm'
                : s.locked
                ? 'border-violet-300 bg-violet-50/40 hover:border-violet-400'
                : hasLowConfidence
                ? 'border-amber-300 bg-amber-50/40 hover:border-amber-400'
                : 'border-slate-200 bg-white hover:border-slate-300'
            }`}
          >
            <div className="flex items-center justify-between gap-1">
              <div className="flex items-center gap-1.5 min-w-0">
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
                <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold shrink-0 ${isActive ? 'bg-[#3F7CCB] text-white' : 'bg-slate-100 text-[#0B2A4A]'}`}>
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

            <div className="flex flex-wrap gap-1 mt-1.5">
              {(isActive ? s.parts : s.parts.slice(0, 3)).map((p) => (
                <span
                  key={p.unit_id}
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
                  className={`px-1.5 py-0.5 rounded border text-[10px] font-semibold cursor-grab active:cursor-grabbing ${
                    p.collision_free === false
                      ? 'bg-amber-100 border-amber-500 text-amber-900'
                      : 'bg-[#FBF3D5] border-[#0B2A4A]/30 text-[#0B2A4A] hover:border-[#3F7CCB]'
                  }`}
                  title={p.role ? `${p.role}${p.confidence ? ` (${Math.round(p.confidence * 100)}%)` : ''} — click to locate in 3D` : 'Drag to another step or click to locate in 3D'}
                >
                  {p.part_no}
                </span>
              ))}
              {!isActive && s.parts.length > 3 && (
                <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-500 text-[10px] font-semibold">
                  +{s.parts.length - 3} more
                </span>
              )}
            </div>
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
  onSelectGizmoUnit?: (unitId: string | null) => void;
  onCaptureCamera?: () => StepCamera | null;
  onUpdateStep: (updated: AssemblyStep) => void;
  onApplyIdenticalAllSteps?: (
    templates: Record<string, { remove_dir: [number, number, number]; explode_dist: number }>
  ) => void;
}> = ({
  step,
  modelDiagMm,
  units,
  defaultPartByUnitId,
  selectedGizmoUnitId,
  gizmoCollisionFree = null,
  gizmoBlockingParts = [],
  onSelectGizmoUnit,
  onCaptureCamera,
  onUpdateStep,
  onApplyIdenticalAllSteps,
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

  useEffect(() => {
    setExpandedPartId(step.parts[0]?.unit_id ?? null);
    setSelectedPartIds(new Set());
    setBulkDistance(null);
  }, [step.step_number]);

  const updatePart = (unitId: string, patch: Partial<StepPart>, overrideFlag = true) => {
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
    if (selectedParts.length === 0) return;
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
    <div className="absolute top-3 left-3 bg-white/95 backdrop-blur border border-slate-200 rounded-xl p-2.5 shadow-lg text-xs w-72 max-h-[68vh] overflow-auto">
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
              onClick={() => {
                if (step.camera) {
                  onUpdateStep({ ...step, camera: null });
                } else {
                  const cam = onCaptureCamera();
                  if (cam) onUpdateStep({ ...step, camera: cam });
                }
              }}
              className={`px-1.5 py-0.5 rounded text-[9px] font-semibold flex items-center gap-0.5 border ${
                step.camera
                  ? 'bg-emerald-50 border-emerald-400 text-emerald-800'
                  : 'bg-white border-slate-300 text-slate-700 hover:bg-slate-100'
              }`}
              title={step.camera ? 'Clear saved custom sheet camera' : 'Save current 3D view as sheet camera'}
            >
              <Camera size={10} />
              {step.camera ? 'Cam ✓' : 'Cam'}
            </button>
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
            onChange={(e) => onUpdateStep({ ...step, source: 'manual', title: e.target.value })}
            aria-label="Step title"
            className="w-full px-2 py-1 text-xs font-bold text-[#0B2A4A] border border-slate-200 rounded-md mb-1.5 focus:outline-none focus:border-[#3F7CCB]"
          />
          <textarea
            rows={2}
            value={step.notes}
            onChange={(e) => onUpdateStep({ ...step, source: 'manual', notes: e.target.value })}
            aria-label="Step notes"
            className="w-full px-2 py-1 text-[11px] text-slate-700 border border-slate-200 rounded-md mb-1.5 focus:outline-none focus:border-[#3F7CCB]"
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
                  className="w-full px-1.5 py-0.5 border border-slate-300 rounded bg-white"
                />
                <div className="grid grid-cols-2 gap-1">
                  <input
                    type="text"
                    placeholder="Torque (e.g. 12 Nm)"
                    value={step.torque_spec ?? ''}
                    onChange={(e) => onUpdateStep({ ...step, source: 'manual', torque_spec: e.target.value || null })}
                    className="px-1.5 py-0.5 border border-slate-300 rounded bg-white"
                  />
                  <input
                    type="number"
                    min={1}
                    placeholder="Est. mins"
                    value={step.estimated_minutes ?? ''}
                    onChange={(e) => {
                      const n = parseInt(e.target.value, 10);
                      onUpdateStep({ ...step, source: 'manual', estimated_minutes: Number.isNaN(n) ? null : Math.max(1, n) });
                    }}
                    className="px-1.5 py-0.5 border border-slate-300 rounded bg-white"
                  />
                </div>
                <input
                  type="text"
                  placeholder="Safety warning (optional)"
                  value={step.safety_warning ?? ''}
                  onChange={(e) => onUpdateStep({ ...step, source: 'manual', safety_warning: e.target.value || null })}
                  className="w-full px-1.5 py-0.5 border border-red-200 rounded bg-white"
                />
              </div>
            )}
          </div>

          <div className="font-bold text-[10px] uppercase text-slate-500 mb-1">
            Parts &amp; Explode Vectors ({step.parts.length})
          </div>
          {selectedParts.length > 0 && (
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
              const activeAxisLabel =
                AXES.find((ax) => p.remove_dir[0] * ax.vec[0] + p.remove_dir[1] * ax.vec[1] + p.remove_dir[2] * ax.vec[2] > 0.99)
                  ?.label ?? 'Custom';
              return (
                <div
                  key={p.unit_id}
                  className={`rounded-md border transition-colors ${
                    isGizmoActive ? 'bg-blue-50 border-[#3F7CCB]' : 'bg-slate-50/70 border-slate-200'
                  }`}
                >
                  <div
                    role="button"
                    tabIndex={0}
                    onClick={() => setExpandedPartId(isExpanded ? null : p.unit_id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setExpandedPartId(isExpanded ? null : p.unit_id);
                      }
                    }}
                    className="w-full px-2 py-1 flex items-center justify-between gap-1 text-left cursor-pointer"
                  >
                    <div className="flex items-center gap-1 min-w-0">
                      <input
                        type="checkbox"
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
                      <span className="font-semibold text-[#0B2A4A] truncate">{p.part_no}</span>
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
                            onClick={() => onSelectGizmoUnit(isGizmoActive ? null : p.unit_id)}
                            className={`px-1.5 py-0.5 rounded text-[9px] font-semibold border ${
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
                              onClick={() => updatePart(p.unit_id, { remove_dir: ax.vec })}
                              className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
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
                          min={0}
                          max={maxDist}
                          step={stepDist}
                          value={Math.min(maxDist, p.explode_dist)}
                          onChange={(e) => updatePart(p.unit_id, { explode_dist: parseFloat(e.target.value) })}
                          className="flex-1 min-w-[60px] accent-[#E4572E]"
                        />
                        {p.explode_override && defaultPartByUnitId?.get(p.unit_id) && (
                          <button
                            onClick={() => {
                              const def = defaultPartByUnitId.get(p.unit_id)!;
                              updatePart(
                                p.unit_id,
                                { remove_dir: def.remove_dir, explode_dist: def.explode_dist },
                                false
                              );
                            }}
                            className="px-1 py-0.5 rounded text-[9px] font-semibold bg-slate-200 hover:bg-slate-300 text-slate-700"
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
