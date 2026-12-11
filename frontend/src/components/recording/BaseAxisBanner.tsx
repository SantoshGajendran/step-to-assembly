import React from 'react';
import { Check } from 'lucide-react';
import type { UpAxisChoice } from '../../types';

export interface BaseSuggestion {
  unit_id: string | null;
  part_no?: string;
  step_name?: string;
  instance_path?: string;
  volume_mm3?: number;
}

export const BaseAxisBanner: React.FC<{
  anchorConfirmed: boolean;
  baseSuggestion: BaseSuggestion | null;
  upAxis: UpAxisChoice;
  upAxisSuggested: UpAxisChoice | null;
  onConfirmBaseAndAxis?: (axis: UpAxisChoice) => void;
  onConfirmBase: () => void;
}> = ({
  anchorConfirmed,
  baseSuggestion,
  upAxis,
  upAxisSuggested,
  onConfirmBaseAndAxis,
  onConfirmBase,
}) => {
  if (anchorConfirmed || !baseSuggestion?.unit_id) return null;
  return (
    <div className="px-2.5 py-1.5 bg-[#FBF3D5] border-b border-[#0B2A4A]/30 flex items-center justify-between gap-2">
      <div className="min-w-0">
        <div className="font-bold text-[#0B2A4A] truncate">Confirm base &amp; up axis</div>
        <div className="text-[11px] text-slate-700 truncate">
          {baseSuggestion.part_no} · {upAxisSuggested || upAxis}
        </div>
      </div>
      <div className="flex items-center gap-1 shrink-0">
        {upAxisSuggested && <span className="sr-only">Suggested up: {upAxisSuggested}</span>}
        {onConfirmBaseAndAxis ? (
          <button
            type="button"
            data-testid="confirm-base-btn"
            onClick={() => onConfirmBaseAndAxis(upAxisSuggested || upAxis)}
            className="px-2 py-1 rounded bg-[#0B2A4A] text-white font-semibold text-[11px] flex items-center gap-1 hover:bg-[#133b66]"
          >
            <Check size={12} />
            Confirm
          </button>
        ) : (
          <button
            type="button"
            data-testid="confirm-base-btn"
            onClick={onConfirmBase}
            className="px-2 py-1 rounded bg-[#0B2A4A] text-white font-semibold text-[11px] flex items-center gap-1"
          >
            <Check size={12} />
            Confirm
          </button>
        )}
      </div>
    </div>
  );
};
