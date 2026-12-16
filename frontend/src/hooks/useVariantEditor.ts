import { useCallback, useState } from 'react';
import { listBuildVariants } from '../api';
import type {
  AssemblyStep,
  BuildVariant,
  ImportResult,
  ProjectSettings,
  SimulationBadge,
} from '../types';

export interface GlobalUndoEntry {
  sequenceSource: 'automatic' | 'recorded';
  autoSteps: AssemblyStep[];
  recordedSteps: AssemblyStep[];
  settings?: ProjectSettings;
  activeVariantId?: string | null;
  buildVariants?: BuildVariant[];
}

export function useVariantEditor() {
  const [sequenceSource, setSequenceSource] = useState<'automatic' | 'recorded'>('automatic');
  const [recordedSteps, setRecordedSteps] = useState<AssemblyStep[]>([]);
  const [undoStack, setUndoStack] = useState<GlobalUndoEntry[]>([]);
  const [redoStack, setRedoStack] = useState<GlobalUndoEntry[]>([]);
  const [activeVariantId, setActiveVariantId] = useState<string | null>(null);
  const [variantBadges, setVariantBadges] = useState<Record<string, SimulationBadge>>({});

  const refreshVariants = useCallback(async (fileHash: string) => {
    try {
      const r = await fetch(`/api/project/${fileHash}/variants`);
      if (r.ok) {
        const d = await r.json();
        if (d?.badges) setVariantBadges(d.badges);
      }
    } catch {
      // ignore non-fatal badge refresh failures
    }
  }, []);

  const syncVariantsOnSave = useCallback(
    (nextResult: ImportResult, nextRecorded: AssemblyStep[]): BuildVariant[] => {
      const nowIso = new Date().toISOString();
      return (nextResult.build_variants ?? []).map((bv) => {
        if (bv.is_baseline) {
          return { ...bv, steps: nextResult.steps, updated_at: nowIso };
        }
        if (bv.variant_id === (activeVariantId ?? nextResult.active_variant_id)) {
          return {
            ...bv,
            steps: nextRecorded.map((s, i) => ({ ...s, step_number: i + 1 })),
            raw_steps: nextResult.recorded_sequence?.raw_steps ?? bv.raw_steps ?? [],
            provenance: nextResult.recorded_sequence?.provenance ?? bv.provenance ?? null,
            sequence_strategy: nextResult.settings.sequence_strategy,
            category_profile: nextResult.settings.category_profile,
            fastener_order: nextResult.settings.fastener_order,
            line_axis: nextResult.settings.line_axis ?? null,
            exposure_band_margin: nextResult.settings.exposure_band_margin,
            updated_at: nowIso,
          };
        }
        return bv;
      });
    },
    [activeVariantId]
  );

  return {
    sequenceSource,
    setSequenceSource,
    recordedSteps,
    setRecordedSteps,
    undoStack,
    setUndoStack,
    redoStack,
    setRedoStack,
    activeVariantId,
    setActiveVariantId,
    variantBadges,
    setVariantBadges,
    refreshVariants,
    syncVariantsOnSave,
  };
}
