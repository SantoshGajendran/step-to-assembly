import React, { useEffect, useState } from 'react';
import { Check } from 'lucide-react';
import type { UpAxisChoice } from '../../types';
import { Button, Select } from '../ui';

export interface BaseSuggestion {
  unit_id: string | null;
  part_no?: string;
  step_name?: string;
  instance_path?: string;
  volume_mm3?: number;
}

const UP_AXIS_OPTIONS: ReadonlyArray<{ value: UpAxisChoice; label: string }> = [
  { value: '+Y', label: '+Y Up' },
  { value: '+Z', label: '+Z Up' },
  { value: '-Y', label: '-Y Up' },
  { value: '-Z', label: '-Z Up' },
];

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
  const [selectedAxis, setSelectedAxis] = useState<UpAxisChoice>(upAxisSuggested || upAxis);

  useEffect(() => {
    setSelectedAxis(upAxisSuggested || upAxis);
  }, [upAxis, upAxisSuggested]);

  if (anchorConfirmed || !baseSuggestion?.unit_id) return null;

  return (
    <div className="p-2.5 rounded-lg bg-[var(--color-warning-soft)] border border-[var(--color-warning-border)] space-y-2">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-[12px] font-bold text-[var(--color-brand)] truncate">
            Confirm base &amp; up direction
          </div>
          <div className="text-[11px] text-[var(--color-warning-text)] truncate mt-0.5">
            Suggested base: <strong>{baseSuggestion.part_no}</strong>
          </div>
        </div>
        {onConfirmBaseAndAxis ? (
          <Button
            variant="primary"
            size="sm"
            data-testid="confirm-base-btn"
            leftIcon={<Check size={12} aria-hidden="true" />}
            onClick={() => onConfirmBaseAndAxis(selectedAxis)}
          >
            Confirm
          </Button>
        ) : (
          <Button
            variant="primary"
            size="sm"
            data-testid="confirm-base-btn"
            leftIcon={<Check size={12} aria-hidden="true" />}
            onClick={onConfirmBase}
          >
            Confirm
          </Button>
        )}
      </div>

      {onConfirmBaseAndAxis && (
        <label className="flex items-center justify-between gap-2 text-[11px] text-[var(--color-text-muted)]">
          <span>Up direction</span>
          <Select
            selectSize="sm"
            aria-label="Up direction"
            value={selectedAxis}
            onChange={(e) => setSelectedAxis(e.target.value as UpAxisChoice)}
            className="w-24"
          >
            {UP_AXIS_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </Select>
        </label>
      )}
    </div>
  );
};
