import React from 'react';
import { ShieldCheck, X } from 'lucide-react';
import type { JobStatus, SimulationBadge, SimulationReport } from '../types';
import { Badge, Button } from './ui';
import type { BadgeTone } from './ui';

export interface SimulationDrawerProps {
  simJob: JobStatus | null;
  simReport: SimulationReport | null;
  simBadge: SimulationBadge | null;
  colorByVerdict: boolean;
  pauseOnViolation: boolean;
  showToleranceAmbers: boolean;
  onChangeColorByVerdict: (checked: boolean) => void;
  onChangePauseOnViolation: (checked: boolean) => void;
  onChangeShowToleranceAmbers: (checked: boolean) => void;
  onCancelSimulation: () => void;
  onJumpToPart: (stepIdx: number, unitId: string) => void;
  onClose: () => void;
}

export const SimulationDrawer: React.FC<SimulationDrawerProps> = ({
  simJob,
  simReport,
  simBadge,
  colorByVerdict,
  pauseOnViolation,
  showToleranceAmbers,
  onChangeColorByVerdict,
  onChangePauseOnViolation,
  onChangeShowToleranceAmbers,
  onCancelSimulation,
  onJumpToPart,
  onClose,
}) => {
  const isSimRunning = Boolean(
    simJob &&
      simJob.status !== 'done' &&
      simJob.status !== 'error' &&
      simJob.status !== 'cancelled'
  );

  const badgeTone: BadgeTone =
    simBadge?.status === 'passed' || simBadge?.status === 'passed_with_unchecked'
      ? 'success'
      : simBadge?.status === 'stale'
        ? 'warning'
        : simBadge?.status === 'not_simulated'
          ? 'neutral'
          : 'danger';

  return (
    <div className="mx-3 mb-2 rounded-lg border border-[var(--color-border-strong)] bg-white/95 p-2.5 text-xs shadow-md">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 flex-wrap">
          <ShieldCheck size={14} className="text-[var(--color-brand)]" aria-hidden="true" />
          <strong className="text-[var(--color-brand)]">Build simulation</strong>
          {simBadge && (
            <Badge tone={badgeTone} title={simBadge.assumptions.join(' | ')}>
              {simBadge.label}
            </Badge>
          )}
          {simReport && (
            <span className="text-[var(--color-text-muted)]">
              {simReport.sequence_complete === false ? 'Incomplete' : 'Complete'} ·{' '}
              {simReport.physical_verification_complete ? 'Verified' : 'Not verified'} ·{' '}
              {simReport.green_count} passed / {simReport.amber_count} warnings / {simReport.red_count} issues ·{' '}
              {simReport.total_elapsed_s}s
            </span>
          )}
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          {isSimRunning && (
            <>
              <span className="text-[var(--color-text-subtle)]">{simJob?.stage}</span>
              <Button variant="danger" size="sm" onClick={onCancelSimulation}>
                Cancel
              </Button>
            </>
          )}
          {simJob?.status === 'error' && (
            <span className="text-[var(--color-danger)] font-semibold">{simJob.error || simJob.stage}</span>
          )}
          {simReport && (
            <>
              <label className="flex items-center gap-1 cursor-pointer text-[var(--color-text-muted)]">
                <input
                  type="checkbox"
                  checked={colorByVerdict}
                  onChange={(e) => onChangeColorByVerdict(e.target.checked)}
                  className="accent-[var(--color-brand)]"
                />
                Highlight status
              </label>
              <label className="flex items-center gap-1 cursor-pointer text-[var(--color-text-muted)]">
                <input
                  type="checkbox"
                  checked={pauseOnViolation}
                  onChange={(e) => onChangePauseOnViolation(e.target.checked)}
                  className="accent-[var(--color-brand)]"
                />
                Pause on issue
              </label>
              <label className="flex items-center gap-1 cursor-pointer text-[var(--color-text-muted)]">
                <input
                  type="checkbox"
                  checked={showToleranceAmbers}
                  onChange={(e) => onChangeShowToleranceAmbers(e.target.checked)}
                  className="accent-[var(--color-brand)]"
                />
                Show minor warnings
              </label>
            </>
          )}
          <button
            type="button"
            onClick={onClose}
            className="p-1 rounded hover:bg-[var(--color-surface-muted)] text-[var(--color-text-subtle)] hover:text-[var(--color-brand)] cursor-pointer"
            title="Hide simulation details"
            aria-label="Hide simulation details"
          >
            <X size={14} />
          </button>
        </div>
      </div>
      {simReport && (
        <div className="mt-1.5 flex flex-wrap gap-1.5 max-h-20 overflow-y-auto">
          {simReport.steps.flatMap((sr, sIdx) =>
            sr.parts
              .filter(
                (pr) =>
                  pr.verdict === 'red' ||
                  (pr.verdict === 'amber' &&
                    (showToleranceAmbers ||
                      !pr.supported ||
                      !pr.fastener_after_host_ok ||
                      !pr.tool_access_ok))
              )
              .map((pr) => (
                <button
                  key={`${sr.step_number}_${pr.unit_id}`}
                  type="button"
                  onClick={() => onJumpToPart(sIdx, pr.unit_id)}
                  className={`px-2 py-0.5 rounded border text-[11px] font-semibold cursor-pointer ${
                    pr.verdict === 'red'
                      ? 'border-[var(--color-danger-border)] bg-[var(--color-danger-soft)] text-[var(--color-danger)]'
                      : 'border-[var(--color-warning-border)] bg-[var(--color-warning-soft)] text-[var(--color-warning-text)]'
                  }`}
                  title={pr.reason}
                >
                  Step {sr.step_number} · {pr.part_no} ({pr.verdict === 'red' ? 'Issue' : 'Warning'})
                </button>
              ))
          )}
        </div>
      )}
    </div>
  );
};
