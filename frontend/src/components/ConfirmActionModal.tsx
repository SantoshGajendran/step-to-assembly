import React from 'react';
import { X, Save, Copy, AlertTriangle, Trash2, RotateCcw, Download } from 'lucide-react';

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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-sm" onClick={onClose}>
      <div className="w-full max-w-md mx-4 bg-white rounded-xl shadow-xl overflow-hidden" onClick={(e) => e.stopPropagation()}>
        <div className={`flex items-center gap-2 px-4 py-3 border-b ${danger ? 'bg-red-50 border-red-200' : 'bg-slate-50 border-slate-200'}`}>
          <div className={`flex-1 flex items-center gap-2 ${danger ? 'text-red-700' : 'text-slate-700'}`}>
            {danger ? <AlertTriangle size={20} className="shrink-0" /> : <AlertTriangle size={20} className="shrink-0 text-amber-600" />}
            <h3 className="font-semibold text-base">{title}</h3>
          </div>
          <button
            onClick={onClose}
            className="p-1 rounded hover:bg-slate-100 text-slate-400 hover:text-slate-600"
            aria-label="Close"
          >
            <X size={18} />
          </button>
        </div>

        <div className="p-4 space-y-4">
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

          <div className="flex gap-2 pt-2">
            <button
              onClick={onClose}
              className="flex-1 px-3 py-2 rounded-lg border border-slate-300 bg-white text-slate-700 font-semibold text-sm hover:bg-slate-50 transition-colors"
            >
              Cancel
            </button>
            <button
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
        </div>
      </div>
    </div>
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