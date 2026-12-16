import React from 'react';
import { Save, Copy, AlertTriangle, Trash2, RotateCcw, Download } from 'lucide-react';
import { ModalShell } from './ui/ModalShell';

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
        danger ? (
          <AlertTriangle size={18} className="shrink-0 text-red-600" />
        ) : (
          <AlertTriangle size={18} className="shrink-0 text-amber-600" />
        )
      }
      onClose={onClose}
      closeLabel="Close"
      maxWidthClass="max-w-md"
      bodyClassName="p-4 space-y-4 overflow-y-auto flex-1"
      footer={
        <div className="flex gap-2 w-full">
          <button
            type="button"
            onClick={onClose}
            className="flex-1 px-3 py-2 rounded-lg border border-slate-300 bg-white text-slate-700 font-semibold text-sm hover:bg-slate-50 transition-colors"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => {
              onConfirm();
              onClose();
            }}
            className={`flex-1 px-3 py-2 rounded-lg font-semibold text-sm text-white transition-colors ${
              danger
                ? 'bg-red-600 hover:bg-red-700 border-red-600'
                : 'bg-slate-800 hover:bg-slate-900 border-slate-800'
            }`}
          >
            {confirmLabel}
          </button>
        </div>
      }
    >
      <div className="text-sm text-slate-700">{scopeSummary}</div>

      {consequences.length > 0 && (
        <div className="bg-slate-50 rounded-lg p-3 space-y-2">
          <p className="text-xs font-semibold text-slate-600 uppercase tracking-wide">What will happen:</p>
          <ul className="space-y-1">
            {consequences.map((consequence, idx) => (
              <li key={idx} className="flex items-start gap-2 text-xs text-slate-700">
                <span className="flex-shrink-0 mt-0.5 w-1.5 h-1.5 rounded-full bg-slate-400" />
                {consequence}
              </li>
            ))}
          </ul>
        </div>
      )}

      {showSecondaryAction && secondaryAction && (
        <button
          type="button"
          onClick={() => {
            secondaryAction.onClick();
            onClose();
          }}
          className="w-full px-3 py-2 rounded-lg border border-slate-300 bg-white text-slate-700 font-semibold text-sm hover:bg-slate-50 transition-colors flex items-center justify-center gap-2"
        >
          {secondaryAction.icon}
          {secondaryAction.label}
        </button>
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