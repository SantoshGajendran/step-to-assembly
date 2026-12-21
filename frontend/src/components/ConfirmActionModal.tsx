import React from 'react';
import { AlertTriangle } from 'lucide-react';
import { Button, ModalShell } from './ui';

export interface ConfirmActionModalProps {
  isOpen: boolean;
  onClose: () => void;
  onConfirm: () => void;
  title: string;
  scopeSummary: string;
  consequences: string[];
  confirmLabel: string;
  danger?: boolean;
  secondaryAction?: {
    label: string;
    onClick: () => void;
    icon?: React.ReactNode;
  };
  showSecondaryAction?: boolean;
}

export const ConfirmActionModal: React.FC<ConfirmActionModalProps> = ({
  isOpen,
  onClose,
  onConfirm,
  title,
  scopeSummary,
  consequences,
  confirmLabel,
  danger = false,
  secondaryAction,
  showSecondaryAction = false,
}) => {
  if (!isOpen) return null;

  return (
    <ModalShell
      title={title}
      icon={
        <AlertTriangle
          size={18}
          className={`shrink-0 ${danger ? 'text-[var(--color-danger)]' : 'text-[var(--color-warning-text)]'}`}
          aria-hidden="true"
        />
      }
      onClose={onClose}
      closeLabel="Close"
      maxWidthClass="max-w-md"
      bodyClassName="p-4 space-y-4 overflow-y-auto flex-1"
      footer={
        <div className="flex gap-2 w-full">
          <Button variant="secondary" onClick={onClose} className="flex-1">
            Cancel
          </Button>
          <Button
            variant={danger ? 'danger' : 'primary'}
            onClick={() => {
              onConfirm();
              onClose();
            }}
            className="flex-1"
          >
            {confirmLabel}
          </Button>
        </div>
      }
    >
      <div className="text-sm text-[var(--color-text-muted)]">{scopeSummary}</div>

      {consequences.length > 0 && (
        <div className="bg-[var(--color-surface-subtle)] border border-[var(--color-border)] rounded-lg p-3 space-y-2">
          <p className="text-[11px] font-semibold text-[var(--color-text-subtle)] uppercase tracking-wide">
            What will happen
          </p>
          <ul className="space-y-1">
            {consequences.map((consequence, idx) => (
              <li key={idx} className="flex items-start gap-2 text-xs text-[var(--color-text-muted)]">
                <span className="flex-shrink-0 mt-1.5 w-1.5 h-1.5 rounded-full bg-[var(--color-border-strong)]" />
                {consequence}
              </li>
            ))}
          </ul>
        </div>
      )}

      {showSecondaryAction && secondaryAction && (
        <Button
          variant="secondary"
          leftIcon={secondaryAction.icon}
          onClick={() => {
            secondaryAction.onClick();
            onClose();
          }}
          className="w-full"
        >
          {secondaryAction.label}
        </Button>
      )}
    </ModalShell>
  );
};

export interface TrashItem {
  file_hash: string;
  filename: string;
  assembly_name: string;
  deleted_at: string;
}

export interface TrashState {
  items: TrashItem[];
  showUndoToast: boolean;
  undoItem: TrashItem | null;
}
