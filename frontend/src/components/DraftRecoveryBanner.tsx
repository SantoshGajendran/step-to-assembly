import React from 'react';
import { AlertTriangle } from 'lucide-react';
import type { AssemblyStep, ProjectDraft } from '../types';
import { formatDate, pluralize } from '../utils/format';
import { Badge, Button } from './ui';

export interface DraftRecoveryBannerProps {
  pendingDraft: {
    draft: ProjectDraft;
    savedUpdatedAt: string | null;
    savedIsNewer?: boolean;
    isBackup?: boolean;
  };
  activeSteps: AssemblyStep[];
  onRestoreDraft: () => void;
  onDiscardDraft: () => void;
}

export const DraftRecoveryBanner: React.FC<DraftRecoveryBannerProps> = ({
  pendingDraft,
  activeSteps,
  onRestoreDraft,
  onDiscardDraft,
}) => {
  const d = pendingDraft.draft;
  const dSteps = d.sequence_source === 'recorded' && d.recorded_steps.length > 0 ? d.recorded_steps : d.steps;
  const dParts = new Set(dSteps.flatMap((s) => s.parts.flatMap((p) => p.leaf_ids))).size;
  const cParts = new Set(activeSteps.flatMap((s) => s.parts.flatMap((p) => p.leaf_ids))).size;
  const savedNewer =
    Boolean(pendingDraft.savedUpdatedAt) &&
    (pendingDraft.savedIsNewer || new Date(pendingDraft.savedUpdatedAt!) > new Date(d.saved_at));

  return (
    <div className="bg-[var(--color-warning-soft)] border-b border-[var(--color-warning-border)] px-4 py-2 flex items-center justify-between gap-3 text-xs text-[var(--color-warning-text)]">
      <div className="flex items-center gap-2 flex-wrap">
        <AlertTriangle size={14} className="shrink-0" aria-hidden="true" />
        <span>
          <strong>{pendingDraft.isBackup ? 'Backup draft found' : 'Unsaved draft found'}</strong> (
          {formatDate(d.saved_at)}).
          <Badge tone="neutral" className="ml-1.5 bg-white/80">
            Draft: {pluralize(dSteps.length, 'step')} ({pluralize(dParts, 'part')}) · Saved:{' '}
            {pluralize(activeSteps.length, 'step')} ({pluralize(cParts, 'part')})
          </Badge>
          {savedNewer && pendingDraft.savedUpdatedAt && (
            <span className="ml-1.5 font-semibold text-[var(--color-danger)]">
              Saved project ({formatDate(pendingDraft.savedUpdatedAt)}) is newer.
            </span>
          )}
        </span>
      </div>
      <div className="flex items-center gap-2 shrink-0">
        <Button variant="primary" size="sm" onClick={onRestoreDraft}>
          Restore draft
        </Button>
        <Button variant="secondary" size="sm" onClick={onDiscardDraft}>
          Keep saved
        </Button>
      </div>
    </div>
  );
};
