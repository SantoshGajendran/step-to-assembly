import React from 'react';
import { ModalShell } from './ui/ModalShell';

export interface ShortcutsModalProps {
  onClose: () => void;
}

const SHORTCUTS: ReadonlyArray<[string, string]> = [
  ['F', 'Fit camera to selected part (or full model)'],
  ['H', 'Hide selected part'],
  ['I', 'Isolate selected part'],
  ['U', 'Show all hidden / isolated parts'],
  ['Shift + Drag', 'Box-select parts in Pick 3D mode'],
  ['Ctrl+Z / Ctrl+Y', 'Undo / Redo recorded steps'],
  ['Esc', 'Clear selection / close dialog'],
  ['?', 'Toggle this shortcuts guide'],
];

export const ShortcutsModal: React.FC<ShortcutsModalProps> = ({ onClose }) => (
  <ModalShell
    title="Keyboard Shortcuts"
    onClose={onClose}
    closeLabel="Close shortcuts guide"
    maxWidthClass="max-w-sm"
    bodyClassName="p-4 overflow-y-auto flex-1 text-xs"
  >
    <div className="divide-y divide-slate-100 text-[11px]">
      {SHORTCUTS.map(([keyLabel, desc]) => (
        <div key={keyLabel} className="py-1.5 flex items-center justify-between gap-3">
          <span className="text-slate-700">{desc}</span>
          <kbd className="px-1.5 py-0.5 rounded bg-[var(--color-surface-muted)] border border-[var(--color-border-strong)] font-mono text-[10px] font-semibold text-[var(--color-brand)] shrink-0">
            {keyLabel}
          </kbd>
        </div>
      ))}
    </div>
  </ModalShell>
);
