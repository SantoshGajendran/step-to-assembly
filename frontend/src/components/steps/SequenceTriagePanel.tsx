import React, { useMemo, useState } from 'react';
import { AlertTriangle, CheckCircle2, ChevronDown, ChevronUp, Eye } from 'lucide-react';
import { Button, Select } from '../ui';
import type { JointSpec, SequenceConstraint, SequenceDiagnosticIssue } from '../../types';

export interface SequenceTriagePanelProps {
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
  onIgnoreDiagnostic?: (issueKey: string) => void;
  onMoveDiagnosticPart?: (fromStepNumber: number, unitId: string, targetStepNumber: number | 'new_after') => void;
  onSetDiagnosticPartDir?: (stepNumber: number, unitId: string, dir: [number, number, number]) => void;
  availableStepNumbers?: number[];
  ignoredIssueKeys?: string[];
  onRestoreIgnoredIssue?: (issueKey: string) => void;
  onDismissWarnings?: () => void;
  joints?: JointSpec[];
  onConfirmJointGroup?: (groupKey: string, confirmed: boolean) => void;
  learnedRules?: SequenceConstraint[];
  onSaveLearnedRule?: (earlierPart: string, laterPart: string) => void;
  onRemoveLearnedRule?: (idx: number) => void;
  forcedPrecedence?: [string, string, string][];
  deadlockSccs?: string[][];
  advancedMode?: boolean;
}

export const SequenceTriagePanel: React.FC<SequenceTriagePanelProps> = ({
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
  onIgnoreDiagnostic,
  onMoveDiagnosticPart,
  onSetDiagnosticPartDir,
  availableStepNumbers = [],
  ignoredIssueKeys = [],
  onRestoreIgnoredIssue,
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
  const [showIgnored, setShowIgnored] = useState(false);
  const [showRungs, setShowRungs] = useState(false);
  const [showJoints, setShowJoints] = useState(false);
  const [showBlocking, setShowBlocking] = useState(false);
  const [showAdvDiagnostics, setShowAdvDiagnostics] = useState(false);

  const jointGroups = useMemo(() => {
    const map = new Map<
      string,
      { groupKey: string; partNo: string; hostPartNo: string; count: number; confirmed: boolean }
    >();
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

  const ignoredSet = useMemo(() => new Set(ignoredIssueKeys), [ignoredIssueKeys]);
  const issueKeyOf = (d: SequenceDiagnosticIssue) =>
    `issue:${d.issue_id || `${d.kind}:${d.step_number}:${d.unit_id || d.part_no}`}`;
  const activeDiagnostics = useMemo(
    () => diagnostics.filter((d) => !ignoredSet.has(issueKeyOf(d))),
    [diagnostics, ignoredSet]
  );
  const ignoredDiagnostics = useMemo(
    () => diagnostics.filter((d) => ignoredSet.has(issueKeyOf(d))),
    [diagnostics, ignoredSet]
  );
  const unresolved = activeDiagnostics.filter((d) => d.severity !== 'info');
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
  const visibleDiags = showAllDiags ? activeDiagnostics : activeDiagnostics.slice(0, 6);
  const dirButtons: { label: string; dir: [number, number, number] }[] = [
    { label: '+X', dir: [1, 0, 0] },
    { label: '-X', dir: [-1, 0, 0] },
    { label: '+Y', dir: [0, 1, 0] },
    { label: '-Y', dir: [0, -1, 0] },
    { label: '+Z', dir: [0, 0, 1] },
    { label: '-Z', dir: [0, 0, -1] },
  ];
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
                className="bg-white rounded-md border border-[var(--color-border)] hover:border-[var(--color-accent)] p-2 space-y-1.5 transition-colors"
              >
                <div
                  role={onJumpToDiagnostic ? 'button' : undefined}
                  tabIndex={onJumpToDiagnostic ? 0 : undefined}
                  onClick={() => onJumpToDiagnostic?.(d.step_number, d.part_no, d.blocked_by_ids)}
                  onKeyDown={(e) => {
                    if ((e.key === 'Enter' || e.key === ' ') && onJumpToDiagnostic) {
                      e.preventDefault();
                      onJumpToDiagnostic(d.step_number, d.part_no, d.blocked_by_ids);
                    }
                  }}
                  className={`flex items-center gap-1.5 flex-wrap min-w-0 ${onJumpToDiagnostic ? 'cursor-pointer' : ''}`}
                  title={onJumpToDiagnostic ? 'Click to preview part and blocker(s) in 3D' : undefined}
                >
                  <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold uppercase border shrink-0 ${sevClass}`}>
                    {kindLabel}
                  </span>
                  {d.confidence && (
                    <span className="text-[10px] font-semibold uppercase text-[var(--color-text-subtle)] shrink-0">
                      {d.confidence}
                    </span>
                  )}
                  <span className="font-bold text-[var(--color-brand)] break-all" title={`S${d.step_number} ${d.part_no}`}>
                    S{d.step_number} {d.part_no}
                  </span>
                  {d.instance_count > 1 && (
                    <span className="px-1 rounded bg-[var(--color-surface-muted)] text-[var(--color-text-muted)] text-[10px] font-semibold shrink-0">
                      ×{d.instance_count}
                    </span>
                  )}
                  {d.knock_on_count > 0 && (
                    <span
                      className="px-1 rounded bg-purple-100 text-purple-800 text-[10px] font-semibold shrink-0"
                      title="Downstream issues referencing this part"
                    >
                      +{d.knock_on_count} more
                    </span>
                  )}
                </div>
                {d.blocked_by && d.blocked_by.length > 0 && (
                  <div className="text-[11px] text-[var(--color-danger)] font-medium leading-snug">
                    Blocked by: {d.blocked_by.join(', ')}
                  </div>
                )}
                {d.suggestion && (
                  <div className="text-[11px] text-[var(--color-text-muted)] leading-snug">{d.suggestion}</div>
                )}
                <div className="flex items-center gap-1.5 flex-wrap pt-0.5">
                  {onJumpToDiagnostic && (
                    <button
                      type="button"
                      onClick={() => onJumpToDiagnostic(d.step_number, d.part_no, d.blocked_by_ids)}
                      className="px-2 py-0.5 rounded border border-[var(--color-border-strong)] bg-[var(--color-surface-subtle)] hover:bg-[var(--color-accent-soft)] text-[var(--color-brand)] text-[11px] font-semibold flex items-center gap-1 cursor-pointer"
                      title="Focus part and blocker(s) in 3D view"
                    >
                      <Eye size={11} />
                      Show 3D
                    </button>
                  )}
                  {d.can_accept_manual && onAcceptManual && (
                    <button
                      type="button"
                      onClick={() => onAcceptManual(d.step_number, d.unit_id, d.manual_reason)}
                      className="px-2 py-0.5 rounded border border-[var(--color-success-border)] bg-[var(--color-success-soft)] hover:bg-emerald-100 text-[var(--color-success-text)] text-[11px] font-semibold cursor-pointer"
                      title="Accept manual angled installation and record in notes"
                    >
                      Accept manual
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
                      className="px-2 py-0.5 rounded border border-[var(--color-info-border)] bg-[var(--color-info-soft)] hover:bg-blue-100 text-[var(--color-brand)] text-[11px] font-semibold cursor-pointer"
                      title={
                        d.kind === 'joint'
                          ? `Always install ${d.blocked_by[0]} before ${d.part_no}`
                          : `Always install ${d.part_no} before ${d.blocked_by[0]}`
                      }
                    >
                      Save rule
                    </button>
                  )}
                  {onIgnoreDiagnostic && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => onIgnoreDiagnostic(issueKeyOf(d))}
                      className="!h-auto !px-2 !py-0.5 !text-[11px]"
                      title="Ignore this warning (can be restored below)"
                    >
                      Ignore
                    </Button>
                  )}
                </div>
                {(onSetDiagnosticPartDir || onMoveDiagnosticPart) && d.unit_id && (
                  <div className="flex items-center justify-between gap-1.5 flex-wrap pt-1 border-t border-[var(--color-border)]">
                    {onSetDiagnosticPartDir && (
                      <div className="flex items-center gap-0.5" title="Change insertion direction and check live in 3D">
                        {dirButtons.map((btn) => (
                          <Button
                            key={btn.label}
                            variant="secondary"
                            size="sm"
                            onClick={() => {
                              onJumpToDiagnostic?.(d.step_number, d.part_no, d.blocked_by_ids);
                              onSetDiagnosticPartDir(d.step_number, d.unit_id, btn.dir);
                            }}
                            className="!h-auto !px-1.5 !py-0.5 !text-[10px]"
                          >
                            {btn.label}
                          </Button>
                        ))}
                      </div>
                    )}
                    {onMoveDiagnosticPart && availableStepNumbers.length > 0 && (
                      <Select
                        selectSize="sm"
                        aria-label={`Move ${d.part_no} to step`}
                        value=""
                        onChange={(e) => {
                          const val = e.target.value;
                          if (!val) return;
                          onMoveDiagnosticPart(
                            d.step_number,
                            d.unit_id,
                            val === 'new_after' ? 'new_after' : Number(val)
                          );
                        }}
                        className="min-w-[120px] !text-[10px]"
                        title="Move this part to another step or split into a new step"
                      >
                        <option value="">Move to step...</option>
                        <option value="new_after">+ New step after S{d.step_number}</option>
                        {availableStepNumbers
                          .filter((sn) => sn !== d.step_number)
                          .map((sn) => (
                            <option key={sn} value={sn}>
                              Move to S{sn}
                            </option>
                          ))}
                      </Select>
                    )}
                  </div>
                )}
              </div>
            );
          })}
          {activeDiagnostics.length > 6 && (
            <button
              type="button"
              onClick={() => setShowAllDiags((v) => !v)}
              className="w-full py-0.5 text-[11px] font-semibold text-[#3F7CCB] hover:underline"
            >
              {showAllDiags ? 'Show fewer issues' : `Show all ${activeDiagnostics.length} issues`}
            </button>
          )}
          {ignoredDiagnostics.length > 0 && (
            <div className="pt-1 border-t border-slate-200">
              <button
                type="button"
                onClick={() => setShowIgnored((v) => !v)}
                className="text-[11px] font-semibold text-slate-600 hover:underline flex items-center gap-1"
              >
                {showIgnored ? <ChevronUp size={11} /> : <ChevronDown size={11} />}
                {ignoredDiagnostics.length} ignored warning{ignoredDiagnostics.length === 1 ? '' : 's'}
              </button>
              {showIgnored && (
                <div className="mt-1 space-y-1">
                  {ignoredDiagnostics.map((d, idx) => (
                    <div
                      key={`ign-${d.issue_id || d.unit_id}-${idx}`}
                      className="flex items-center justify-between gap-2 text-[10px] bg-slate-50 rounded px-2 py-1 border border-slate-200"
                    >
                      <span className="truncate">
                        S{d.step_number} {d.part_no} ({d.kind})
                      </span>
                      {onRestoreIgnoredIssue && (
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => onRestoreIgnoredIssue(issueKeyOf(d))}
                          className="!h-auto !px-1.5 !py-0.5 !text-[10px] shrink-0"
                        >
                          Restore
                        </Button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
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
