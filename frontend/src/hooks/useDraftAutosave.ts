import { useEffect } from 'react';
import { saveProjectDraft } from '../api';
import type { AssemblyStep, BuildVariant, ImportResult, ProjectDraft } from '../types';
import type { GlobalUndoEntry } from './useVariantEditor';

export interface DraftAutosaveDeps {
  result: ImportResult | null;
  dirty: boolean;
  hasPendingDraft: boolean;
  sequenceSource: 'automatic' | 'recorded';
  recordedSteps: AssemblyStep[];
  activeVariantId: string | null;
  syncVariantsOnSave: (result: ImportResult, recordedSteps: AssemblyStep[]) => BuildVariant[];
  undoStack: GlobalUndoEntry[];
  redoStack: GlobalUndoEntry[];
}

/** Debounce-save rolling draft state and bounded undo/redo history while dirty edits exist. */
export function useDraftAutosave({
  result,
  dirty,
  hasPendingDraft,
  sequenceSource,
  recordedSteps,
  activeVariantId,
  syncVariantsOnSave,
  undoStack,
  redoStack,
}: DraftAutosaveDeps) {
  useEffect(() => {
    if (!result || !dirty || hasPendingDraft) return;
    const targetHash = result.file_hash;
    const timer = window.setTimeout(() => {
      const draftBody: ProjectDraft = {
        draft_schema_version: 1,
        file_hash: targetHash,
        saved_at: new Date().toISOString(),
        base_project_updated_at: null,
        sequence_source: sequenceSource,
        steps: result.steps,
        recorded_steps: recordedSteps,
        build_variants: syncVariantsOnSave(result, recordedSteps),
        active_variant_id: activeVariantId,
        settings: result.settings,
        undo_stack: undoStack.slice(-30).map((s) => ({ ...s })),
        redo_stack: redoStack.slice(-30).map((s) => ({ ...s })),
      };
      void saveProjectDraft(targetHash, draftBody).catch((err) => {
        console.warn('Draft autosave failed:', err);
      });
    }, 2500);
    return () => window.clearTimeout(timer);
  }, [
    result,
    dirty,
    hasPendingDraft,
    sequenceSource,
    recordedSteps,
    activeVariantId,
    syncVariantsOnSave,
    undoStack,
    redoStack,
  ]);
}
