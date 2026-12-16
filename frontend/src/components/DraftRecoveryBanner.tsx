import React from 'react';
import { AlertTriangle } from 'lucide-react';
import type { AssemblyStep, ProjectDraft } from '../types';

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
    <div className="bg-amber-50 border-b border-amber-300 px-4 py-1.5 flex items-center justify-between gap-3 text-xs text-amber-950">
      <div className="flex items-center gap-2 flex-wrap">
        <AlertTriangle size={14} className="shrink-0 text-amber-600" />
        <span>
          <strong>{pendingDraft.isBackup ? 'Recoverable draft backup found' : 'Unsaved draft found'}</strong> (autosaved{' '}
          {new Date(d.saved_at).toLocaleString()}).
          <span className="ml-1.5 px-1.5 py-0.5 rounded bg-white/80 border border-amber-300 text-[11px] font-medium">
            Draft: {dSteps.length} steps ({dParts} parts) vs Saved: {activeSteps.length} steps ({cParts} parts)
          </span>
          {savedNewer && pendingDraft.savedUpdatedAt && (
            <span className="ml-1 font-semibold text-red-700">
              Note: Saved project ({new Date(pendingDraft.savedUpdatedAt).toLocaleString()}) is newer — keeping Saved Project is recommended!
            </span>
          )}
        </span>
      </div>
      <div className="flex items-center gap-2 shrink-0">
        <button
          type="button"
          onClick={onRestoreDraft}
          className="px-2.5 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold hover:bg-[#133b66]"
        >
          Restore Draft
        </button>
        <button
          type="button"
          onClick={onDiscardDraft}
          className="px-2.5 py-0.5 rounded border border-slate-300 bg-white hover:bg-slate-100 font-semibold text-slate-700"
        >
          Keep Saved Project
        </button>
      </div>
    </div>
  );
};
