import { useEffect } from 'react';
import type { ImportResult } from '../types';
import type { GlobalUndoEntry } from '../hooks/useVariantEditor';

export interface KeyboardShortcutDeps {
  result: ImportResult | null;
  selectedId: string | null;
  undoStack: GlobalUndoEntry[];
  redoStack: GlobalUndoEntry[];
  onClearSelection: () => void;
  onCloseHelp: () => void;
  onToggleHelp: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onFitSelected: () => void;
  onHideSelected: (id: string) => void;
  onIsolateSelected: (id: string) => void;
  onShowAll: () => void;
}

export function useKeyboardShortcuts({
  result,
  selectedId,
  undoStack,
  redoStack,
  onClearSelection,
  onCloseHelp,
  onToggleHelp,
  onUndo,
  onRedo,
  onFitSelected,
  onHideSelected,
  onIsolateSelected,
  onShowAll,
}: KeyboardShortcutDeps) {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClearSelection();
        onCloseHelp();
        return;
      }
      const target = e.target as HTMLElement | null;
      const typing =
        !!target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable);
      if (typing) return;

      if (e.key === '?') {
        e.preventDefault();
        onToggleHelp();
        return;
      }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey) {
        if (undoStack.length > 0) {
          e.preventDefault();
          onUndo();
        }
        return;
      }
      if (
        ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'y') ||
        ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === 'z')
      ) {
        if (redoStack.length > 0) {
          e.preventDefault();
          onRedo();
        }
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey || !result) return;

      const k = e.key.toLowerCase();
      if (k === 'f') {
        e.preventDefault();
        onFitSelected();
      } else if (k === 'h' && selectedId) {
        e.preventDefault();
        onHideSelected(selectedId);
      } else if (k === 'i' && selectedId) {
        e.preventDefault();
        onIsolateSelected(selectedId);
      } else if (k === 'u') {
        e.preventDefault();
        onShowAll();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    result,
    selectedId,
    undoStack,
    redoStack,
    onClearSelection,
    onCloseHelp,
    onToggleHelp,
    onUndo,
    onRedo,
    onFitSelected,
    onHideSelected,
    onIsolateSelected,
    onShowAll,
  ]);
}
