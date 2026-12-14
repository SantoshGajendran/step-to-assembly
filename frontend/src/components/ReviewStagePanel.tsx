import React from 'react';
import { SequenceTriagePanel } from './StepEditorPanel';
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
  onDismissWarnings: () => void;
  onConfirmJointGroup: (groupKey: string, confirmed: boolean) => void;
  onSaveLearnedRule: (earlierPart: string, laterPart: string) => void;
  onRemoveLearnedRule: (idx: number) => void;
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
  onDismissWarnings,
  onConfirmJointGroup,
  onSaveLearnedRule,
  onRemoveLearnedRule,
}) => (
  <div className="stage-panel-content flex-1 overflow-auto space-y-3">
    <div className="stage-status-grid">
      <div className="stage-status-card">
        <span>Conformance</span>
        <strong>{strategyStatusLabel}</strong>
      </div>
      <div className="stage-status-card">
        <span>Physical checks</span>
        <strong>{physicalStatusLabel}</strong>
      </div>
      <div className="stage-status-card">
        <span>Simulation</span>
        <strong title={simBadge?.label}>
          {simBadge?.status === 'not_simulated'
            ? 'Not simulated'
            : simBadge?.status === 'passed'
            ? 'Passed'
            : simBadge?.status === 'passed_with_unchecked'
            ? 'Partial'
            : simBadge?.label ?? 'Not simulated'}
        </strong>
      </div>
    </div>

    <div className="grid grid-cols-2 gap-2">
      <button
        type="button"
        onClick={onRunValidation}
        disabled={validatingSeq || activeStepsCount === 0}
        className="stage-primary-action w-full"
      >
        {validatingSeq ? 'Checking…' : 'Run validation'}
      </button>
      <button
        type="button"
        onClick={onRunSimulation}
        disabled={activeStepsCount === 0 || (simJob !== null && simJob.status !== 'error')}
        title="Run independent full-resolution kinematic & static build simulation"
        className="stage-secondary-action w-full"
      >
        {simJob && simJob.status !== 'error' ? `Simulating ${Math.round(simJob.progress)}%` : 'Run simulation'}
      </button>
    </div>
    {simBadge && simBadge.status !== 'not_simulated' && (
      <button
        type="button"
        onClick={onToggleSimPanel}
        className="stage-secondary-action w-full"
      >
        {showSimPanel ? 'Hide sim details' : 'View sim details'}
      </button>
    )}

    {reviewIssueCount > 0 && (
      <button
        type="button"
        onClick={onAutoFixSequence}
        disabled={autoFixing || validatingSeq}
        className="stage-secondary-action w-full"
      >
        {autoFixing ? 'Repairing…' : 'Auto-fix eligible issues'}
      </button>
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
        Run validation to check support, clearance, and sequence coverage.
      </div>
    )}
  </div>
);
