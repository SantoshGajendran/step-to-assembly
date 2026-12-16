import React from 'react';
import { ShieldCheck, X } from 'lucide-react';
import type { AssemblyStep, JobStatus, SimulationBadge, SimulationReport } from '../types';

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
}) => (
  <div className="mx-3 mb-2 rounded-lg border border-slate-300 bg-white/95 p-2.5 text-xs shadow-md">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="flex items-center gap-2">
        <ShieldCheck size={14} className="text-[#0B2A4A]" />
        <strong className="text-[#0B2A4A]">Build Simulation</strong>
        {simBadge && (
          <span
            className={`px-2 py-0.5 rounded font-semibold ${
              simBadge.status === 'passed' || simBadge.status === 'passed_with_unchecked'
                ? 'bg-emerald-100 text-emerald-800'
                : simBadge.status === 'stale'
                  ? 'bg-amber-100 text-amber-800'
                  : simBadge.status === 'not_simulated'
                    ? 'bg-slate-100 text-slate-700'
                    : 'bg-red-100 text-red-800'
            }`}
            title={simBadge.assumptions.join(' | ')}
          >
            {simBadge.label} ({simBadge.step_state_hash || simBadge.saved_state_hash})
          </span>
        )}
        {simReport && (
          <span className="text-slate-600">
            Sequence: {simReport.sequence_complete === false ? 'Incomplete' : 'Complete'} • Physical:{' '}
            {simReport.physical_verification_complete ? 'Verified' : 'Not verified'} • {simReport.green_count}G /{' '}
            {simReport.amber_count}A / {simReport.red_count}R • {simReport.total_elapsed_s}s • Held est. (info):{' '}
            {simReport.max_parts_held_estimate ?? 0}
          </span>
        )}
      </div>
      <div className="flex items-center gap-2">
        {simJob && simJob.status !== 'error' && (
          <>
            <span className="text-slate-600">{simJob.stage}</span>
            <button
              type="button"
              onClick={onCancelSimulation}
              className="px-2 py-0.5 rounded bg-red-100 text-red-700 font-semibold cursor-pointer"
            >
              Cancel
            </button>
          </>
        )}
        {simJob?.status === 'error' && (
          <span className="text-red-700 font-semibold">{simJob.error || simJob.stage}</span>
        )}
        {simReport && (
          <>
            <label className="flex items-center gap-1 cursor-pointer text-slate-700">
              <input
                type="checkbox"
                checked={colorByVerdict}
                onChange={(e) => onChangeColorByVerdict(e.target.checked)}
              />
              Verdict Colors
            </label>
            <label className="flex items-center gap-1 cursor-pointer text-slate-700">
              <input
                type="checkbox"
                checked={pauseOnViolation}
                onChange={(e) => onChangePauseOnViolation(e.target.checked)}
              />
              Pause on Violation
            </label>
            <label className="flex items-center gap-1 cursor-pointer text-slate-700">
              <input
                type="checkbox"
                checked={showToleranceAmbers}
                onChange={(e) => onChangeShowToleranceAmbers(e.target.checked)}
              />
              Show tolerance ambers
            </label>
          </>
        )}
        <button
          type="button"
          onClick={onClose}
          className="p-0.5 text-slate-500 hover:text-slate-800 cursor-pointer"
          title="Hide simulation panel"
          aria-label="Hide simulation panel"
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
                    ? 'border-red-300 bg-red-50 text-red-800'
                    : 'border-amber-300 bg-amber-50 text-amber-800'
                }`}
                title={pr.reason}
              >
                Show 3D: Step {sr.step_number} {pr.part_no} ({pr.verdict.toUpperCase()} •{' '}
                {pr.confidence ?? 'heuristic'})
              </button>
            ))
        )}
      </div>
    )}
  </div>
);
