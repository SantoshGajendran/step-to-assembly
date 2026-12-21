import React from 'react';
import type { ExportReadinessReport } from '../../types';

export interface ExportReadinessBannerProps {
  readiness: ExportReadinessReport | null;
  readinessError: string | null;
  hasHardBlockers: boolean;
  hasReviewWarnings: boolean;
  warningsAcknowledged: boolean;
  onAcknowledgeWarnings: (ack: boolean) => void;
  onRetryReadiness: () => void;
  onJumpToStep?: (stepNumber: number, partNo?: string) => void;
  onCloseModal: () => void;
}

export const ExportReadinessBanner: React.FC<ExportReadinessBannerProps> = ({
  readiness,
  readinessError,
  hasHardBlockers,
  hasReviewWarnings,
  warningsAcknowledged,
  onAcknowledgeWarnings,
  onRetryReadiness,
  onJumpToStep,
  onCloseModal,
}) => (
  <>
    {readinessError && (
      <div className="px-3 py-2 rounded-lg border border-[var(--color-danger-border)] bg-[var(--color-danger-soft)] text-[11px] text-[var(--color-danger)] flex items-center justify-between gap-2">
        <span>{readinessError} Exports are paused until readiness is verified.</span>
        <button type="button" onClick={onRetryReadiness} className="shrink-0 underline font-semibold cursor-pointer">
          Retry
        </button>
      </div>
    )}
    {readiness && (
      <div
        className={`px-3 py-2 rounded border text-[11px] space-y-1 ${
          hasHardBlockers
            ? 'bg-red-50 border-red-300 text-red-950'
            : readiness.ready
              ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
              : 'bg-amber-50 border-amber-300 text-amber-950'
        }`}
      >
        <div className="font-semibold flex items-center justify-between">
          <span>
            {readiness.ready
              ? `Pre-Export Check Passed (${readiness.sequenced_leaf_count}/${readiness.active_leaf_count} parts sequenced)`
              : `Pre-Export Check (${readiness.sequenced_leaf_count}/${readiness.active_leaf_count} parts sequenced)`}
          </span>
          <span
            className={`text-[10px] font-bold uppercase tracking-wide ${
              hasHardBlockers ? 'text-red-800' : readiness.ready ? 'text-emerald-700' : 'text-amber-800'
            }`}
          >
            {hasHardBlockers ? 'Export Blocked' : readiness.ready ? 'Ready' : 'Warnings Present'}
          </span>
        </div>
        {!readiness.ready && (
          <ul className="list-disc pl-4 space-y-0.5 text-[10px]">
            {(readiness.blockers ?? []).map((b, idx) => (
              <li key={`blk-${idx}`} className="font-semibold text-red-800">
                Blocker: {b}
              </li>
            ))}
            {readiness.suppressed_leaf_count > 0 && (
              <li>{readiness.suppressed_leaf_count} duplicate/suppressed part(s) excluded cleanly</li>
            )}
            {readiness.unsequenced_leaf_ids.length > 0 && (
              <li>
                {readiness.unsequenced_leaf_ids.length} unsequenced leaf part(s):{' '}
                {readiness.unsequenced_part_nos.slice(0, 6).join(', ')}
                {readiness.unsequenced_part_nos.length > 6 ? '...' : ''}
              </li>
            )}
            {readiness.duplicate_leaf_ids.length > 0 && (
              <li className="font-semibold text-red-800">
                Duplicate sequence entries: {readiness.duplicate_leaf_ids.length}
              </li>
            )}
            {readiness.unresolved_unit_ids.length > 0 && (
              <li className="font-semibold text-red-800">
                Unresolved assembly references: {readiness.unresolved_unit_ids.length}
              </li>
            )}
            {readiness.collision_warning_steps.length > 0 && (
              <li>
                Path/clearance warning(s):{' '}
                {readiness.collision_warning_steps.map((s, idx) => (
                  <React.Fragment key={`col-${s.step_number}-${idx}`}>
                    {idx > 0 ? '; ' : ''}
                    {onJumpToStep ? (
                      <button
                        type="button"
                        onClick={() => {
                          onJumpToStep(s.step_number, s.parts?.[0]);
                          onCloseModal();
                        }}
                        className="underline font-semibold hover:text-[#3F7CCB]"
                      >
                        S{s.step_number} ({s.parts.slice(0, 3).join(', ')}
                        {s.parts.length > 3 ? '…' : ''})
                      </button>
                    ) : (
                      `S${s.step_number} (${s.parts.slice(0, 3).join(', ')}${s.parts.length > 3 ? '…' : ''})`
                    )}
                  </React.Fragment>
                ))}
              </li>
            )}
            {readiness.unchecked_steps.length > 0 && (
              <li>
                Fresh validation required for unchecked path(s):{' '}
                {readiness.unchecked_steps.slice(0, 5).map((s, idx) => (
                  <React.Fragment key={`unchk-${s.step_number}-${idx}`}>
                    {idx > 0 ? '; ' : ''}
                    {onJumpToStep ? (
                      <button
                        type="button"
                        onClick={() => {
                          onJumpToStep(s.step_number, s.parts?.[0]);
                          onCloseModal();
                        }}
                        className="underline font-semibold hover:text-[#3F7CCB]"
                      >
                        S{s.step_number} ({s.parts.slice(0, 2).join(', ')})
                      </button>
                    ) : (
                      `S${s.step_number} (${s.parts.slice(0, 2).join(', ')})`
                    )}
                  </React.Fragment>
                ))}
              </li>
            )}
            {readiness.blank_title_steps.length > 0 && (
              <li>
                Blank step title in{' '}
                {readiness.blank_title_steps.map((s, idx) => (
                  <React.Fragment key={`blktitle-${s.step_number}-${idx}`}>
                    {idx > 0 ? ', ' : ''}
                    {onJumpToStep ? (
                      <button
                        type="button"
                        onClick={() => {
                          onJumpToStep(s.step_number);
                          onCloseModal();
                        }}
                        className="underline font-semibold hover:text-[#3F7CCB]"
                      >
                        S{s.step_number}
                      </button>
                    ) : (
                      `S${s.step_number}`
                    )}
                  </React.Fragment>
                ))}{' '}
                (auto-named on export)
              </li>
            )}
          </ul>
        )}
        {hasReviewWarnings && !hasHardBlockers && (
          <label className="mt-1.5 pt-1.5 border-t border-amber-300/70 flex items-center gap-2 font-semibold text-[#0B2A4A] cursor-pointer">
            <input
              type="checkbox"
              checked={warningsAcknowledged}
              onChange={(e) => onAcknowledgeWarnings(e.target.checked)}
            />
            <span>Acknowledge warnings and export anyway (recorded in PDF metadata)</span>
          </label>
        )}
      </div>
    )}
  </>
);
