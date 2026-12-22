import React from 'react';
import { SequenceTriagePanel } from './StepEditorPanel';
import { Button } from './ui';
import type {
  JobStatus,
  JointSpec,
  SequenceConstraint,
  SequenceDiagnosticIssue,
  SimulationBadge,
} from '../types';

export interface ReviewStagePanelProps {
  activeStepsCount: number;
  strategyStatusLabel: string;
  physicalStatusLabel: string;
  simBadge: SimulationBadge | null;
  simJob: JobStatus | null;
  showSimPanel: boolean;
  validatingSeq: boolean;
  autoFixing: boolean;
  reviewIssueCount: number;
  validationNote: string | null;
  actionWarnings: string[];
  diagnostics: SequenceDiagnosticIssue[];
  rungSummary: string[];
  rawWarningsCount: number;
  acceptedManualCount: number;
  joints: JointSpec[];
  learnedRules: SequenceConstraint[];
  forcedPrecedence: [string, string, string][];
  deadlockSccs: string[][];
  advancedMode: boolean;
  onRunValidation: () => void;
  onRunSimulation: () => void;
  onToggleSimPanel: () => void;
  onAutoFixSequence: () => void;
  onAcceptManual: (stepNumber: number, unitId: string, reason?: string | null) => void;
  onJumpToDiagnostic: (stepNumber: number, partNo?: string, blockedByIds?: string[]) => void;
  onIgnoreDiagnostic?: (issueKey: string) => void;
  onMoveDiagnosticPart?: (fromStepNumber: number, unitId: string, targetStepNumber: number | 'new_after') => void;
  onSetDiagnosticPartDir?: (stepNumber: number, unitId: string, dir: [number, number, number]) => void;
  availableStepNumbers?: number[];
  ignoredIssueKeys?: string[];
  onRestoreIgnoredIssue?: (issueKey: string) => void;
  onDismissWarnings: () => void;
  onConfirmJointGroup: (groupKey: string, confirmed: boolean) => void;
  onSaveLearnedRule: (earlierPart: string, laterPart: string) => void;
  onRemoveLearnedRule: (idx: number) => void;
  onOpenStepsStage?: () => void;
}

export const ReviewStagePanel: React.FC<ReviewStagePanelProps> = ({
  activeStepsCount,
  strategyStatusLabel,
  physicalStatusLabel,
  simBadge,
  simJob,
  showSimPanel,
  validatingSeq,
  autoFixing,
  reviewIssueCount,
  validationNote,
  actionWarnings,
  diagnostics,
  rungSummary,
  rawWarningsCount,
  acceptedManualCount,
  joints,
  learnedRules,
  forcedPrecedence,
  deadlockSccs,
  advancedMode,
  onRunValidation,
  onRunSimulation,
  onToggleSimPanel,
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
  onConfirmJointGroup,
  onSaveLearnedRule,
  onRemoveLearnedRule,
  onOpenStepsStage,
}) => {
  const isSimRunning = Boolean(
    simJob &&
      simJob.status !== 'done' &&
      simJob.status !== 'error' &&
      simJob.status !== 'cancelled'
  );
  const needsRepair = reviewIssueCount > 0 || simBadge?.status === 'failed';

  return (
    <div className="stage-panel-content flex-1 overflow-auto space-y-3">
      <div className="stage-status-grid">
        <div className="stage-status-card">
          <span>Order check</span>
          <strong>{strategyStatusLabel}</strong>
        </div>
        <div className="stage-status-card">
          <span>Clearance</span>
          <strong>{physicalStatusLabel}</strong>
        </div>
        <div className="stage-status-card">
          <span>Simulation</span>
          <strong title={simBadge?.label}>
            {simBadge?.status === 'not_simulated'
              ? 'Not run'
              : simBadge?.status === 'passed'
              ? 'Passed'
              : simBadge?.status === 'passed_with_unchecked'
              ? 'Partial'
              : simBadge?.label ?? 'Not run'}
          </strong>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2">
        <Button
          variant="primary"
          size="sm"
          loading={validatingSeq}
          disabled={validatingSeq || activeStepsCount === 0}
          onClick={onRunValidation}
          className="w-full"
        >
          {validatingSeq ? 'Checking...' : 'Check steps'}
        </Button>
        <Button
          variant="secondary"
          size="sm"
          loading={isSimRunning}
          disabled={activeStepsCount === 0 || isSimRunning}
          onClick={onRunSimulation}
          title="Run full build simulation to check support and clearance"
          className="w-full"
        >
          {isSimRunning ? `Simulating ${Math.round(simJob?.progress ?? 0)}%` : 'Run simulation'}
        </Button>
      </div>

      {simBadge && simBadge.status !== 'not_simulated' && (
        <Button variant="secondary" size="sm" onClick={onToggleSimPanel} className="w-full">
          {showSimPanel ? 'Hide simulation details' : 'Show simulation details'}
        </Button>
      )}

      {needsRepair && (
        <div className="rounded-lg border border-[var(--color-warning-border)] bg-[var(--color-warning-soft)] p-2.5 text-[11px] text-[var(--color-warning-text)] space-y-2">
          <div className="font-bold text-[var(--color-brand)]">How to fix these issues</div>
          <ol className="list-decimal pl-4 space-y-1 leading-snug">
            <li>
              Click <strong>Fix eligible issues</strong> to auto-adjust directions and split blocked parts using both validation and simulation data.
            </li>
            <li>
              Run <strong>Check steps</strong> first (fast), then re-run <strong>Run simulation</strong> once clear.
            </li>
            <li>
              Use <strong>Edit steps</strong> to split crowded steps, drag arrows in 3D, or accept valid manual moves below.
            </li>
          </ol>
          <div className="flex items-center gap-2 pt-0.5">
            <Button
              variant="primary"
              size="sm"
              loading={autoFixing}
              disabled={autoFixing || validatingSeq}
              onClick={onAutoFixSequence}
              className="flex-1"
            >
              {autoFixing ? 'Fixing...' : 'Fix eligible issues'}
            </Button>
            {onOpenStepsStage && (
              <Button variant="secondary" size="sm" onClick={onOpenStepsStage}>
                Edit steps
              </Button>
            )}
          </div>
        </div>
      )}

      {diagnostics.length > 0 || actionWarnings.length > 0 || joints.length > 0 || validationNote !== null ? (
        <SequenceTriagePanel
          validationNote={validationNote}
          actionWarnings={actionWarnings}
          diagnostics={diagnostics}
          rungSummary={rungSummary}
          rawWarningsCount={rawWarningsCount}
          acceptedManualCount={acceptedManualCount}
          autoFixing={autoFixing}
          onAutoFixSequence={onAutoFixSequence}
          onAcceptManual={onAcceptManual}
          onJumpToDiagnostic={onJumpToDiagnostic}
          onIgnoreDiagnostic={onIgnoreDiagnostic}
          onMoveDiagnosticPart={onMoveDiagnosticPart}
          onSetDiagnosticPartDir={onSetDiagnosticPartDir}
          availableStepNumbers={availableStepNumbers}
          ignoredIssueKeys={ignoredIssueKeys}
          onRestoreIgnoredIssue={onRestoreIgnoredIssue}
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
      ) : (
        <div className="stage-empty-state">
          Run checks to verify part support, clearance, and step coverage.
        </div>
      )}
    </div>
  );
};
