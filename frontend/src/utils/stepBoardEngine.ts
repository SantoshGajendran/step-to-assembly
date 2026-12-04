import type { AssemblyNode, AssemblyStep, BomLine, StepPart } from '../types';

export interface MoveTargetPosition {
  mode: 'top' | 'bottom' | 'before' | 'after';
  anchorUnitId?: string;
}

export interface BoardHistoryEntry {
  id: string;
  label: string;
  timestamp: string;
  steps: AssemblyStep[];
}

export interface IdenticalGroupInfo {
  unitIds: string[];
  partNo: string;
  isMirroredPair: boolean;
}

export function recomputeStepBom(parts: StepPart[]): BomLine[] {
  const counts = new Map<string, BomLine>();
  for (const p of parts) {
    const key = `${p.part_no}::${p.step_name}`;
    const prev = counts.get(key);
    if (prev) {
      prev.qty += 1;
    } else {
      counts.set(key, {
        part_no: p.part_no,
        qty: 1,
        step_name: p.step_name,
        node_type: p.node_type === 'subassembly' ? 'subassembly' : 'part',
        volume_mm3: 0,
      });
    }
  }
  return Array.from(counts.values());
}

export function normalizeSteps(steps: AssemblyStep[]): AssemblyStep[] {
  return steps.map((s, idx) => {
    const num = idx + 1;
    let title = s.title;
    if (!s.custom_title) {
      const rest = s.title.replace(/^Step\s+\d+\s*[-–:]\s*/i, '').trim();
      title = rest ? `Step ${num} - ${rest}` : `Step ${num} - Assembly group`;
    }
    return {
      ...s,
      step_number: num,
      title,
      bom: recomputeStepBom(s.parts),
    };
  });
}

/** Assert invariant: no unit_id appears more than once across all steps. */
export function assertBoardInvariant(steps: AssemblyStep[]): void {
  const seen = new Set<string>();
  for (const s of steps) {
    for (const p of s.parts) {
      if (seen.has(p.unit_id)) {
        throw new Error(`Board invariant violated: duplicate unit_id ${p.unit_id}`);
      }
      seen.add(p.unit_id);
    }
  }
}

export function getUnsequencedUnits(
  allUnits: AssemblyNode[],
  steps: AssemblyStep[]
): AssemblyNode[] {
  const seq = new Set<string>();
  for (const s of steps) {
    for (const p of s.parts) seq.add(p.unit_id);
  }
  return allUnits.filter((u) => !seq.has(u.id));
}

export function findIdenticalAndMirroredInSteps(
  steps: AssemblyStep[],
  unitId: string
): IdenticalGroupInfo {
  let targetPart: StepPart | null = null;
  const allParts: StepPart[] = [];
  for (const s of steps) {
    for (const p of s.parts) {
      allParts.push(p);
      if (p.unit_id === unitId) targetPart = p;
    }
  }
  if (!targetPart) {
    return { unitIds: [unitId], partNo: '', isMirroredPair: false };
  }
  const samePn = allParts.filter((p) => p.part_no === targetPart!.part_no);
  let isMirroredPair = false;
  if (samePn.length === 2) {
    const [a, b] = samePn;
    const symX = Math.abs(a.center[0] + b.center[0]) < 15 && Math.abs(a.center[0] - b.center[0]) > 20;
    const symZ = Math.abs(a.center[2] + b.center[2]) < 15 && Math.abs(a.center[2] - b.center[2]) > 20;
    isMirroredPair = symX || symZ;
  }
  return {
    unitIds: samePn.map((p) => p.unit_id),
    partNo: targetPart.part_no,
    isMirroredPair,
  };
}

/** Reorder a single part inside a step to 0-based `targetIndex`. */
export function reorderPartInStep(
  steps: AssemblyStep[],
  stepIdx: number,
  unitId: string,
  targetIndex: number
): AssemblyStep[] {
  const next = steps.map((s) => ({ ...s, parts: [...s.parts] }));
  const step = next[stepIdx];
  if (!step || step.locked) return steps;

  const curIdx = step.parts.findIndex((p) => p.unit_id === unitId);
  if (curIdx < 0) return steps;
  const clamped = Math.max(0, Math.min(step.parts.length - 1, targetIndex));
  if (curIdx === clamped) return steps;

  const [moved] = step.parts.splice(curIdx, 1);
  step.parts.splice(clamped, 0, moved);
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

/** Move one or more parts (preserving their relative order) to `toStepIdx` at `position`. */
export function movePartsToStep(
  steps: AssemblyStep[],
  unitIds: string[],
  toStepIdx: number,
  position: MoveTargetPosition = { mode: 'bottom' }
): AssemblyStep[] {
  if (unitIds.length === 0 || toStepIdx < 0 || toStepIdx >= steps.length) return steps;
  if (steps[toStepIdx]?.locked) return steps;

  const idSet = new Set(unitIds);
  for (const s of steps) {
    if (s.locked && s.parts.some((p) => idSet.has(p.unit_id))) {
      return steps;
    }
  }

  const collected: StepPart[] = [];
  const next = steps.map((s) => {
    const kept: StepPart[] = [];
    for (const p of s.parts) {
      if (idSet.has(p.unit_id)) collected.push(p);
      else kept.push(p);
    }
    return { ...s, parts: kept };
  });

  if (collected.length === 0) return steps;
  const targetParts = next[toStepIdx].parts;
  let insertIdx = targetParts.length;
  if (position.mode === 'top') {
    insertIdx = 0;
  } else if (position.mode === 'before' && position.anchorUnitId) {
    const aIdx = targetParts.findIndex((p) => p.unit_id === position.anchorUnitId);
    insertIdx = aIdx >= 0 ? aIdx : 0;
  } else if (position.mode === 'after' && position.anchorUnitId) {
    const aIdx = targetParts.findIndex((p) => p.unit_id === position.anchorUnitId);
    insertIdx = aIdx >= 0 ? aIdx + 1 : targetParts.length;
  }
  targetParts.splice(insertIdx, 0, ...collected);

  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

/** Remove parts from steps back into the Unsequenced pool (never deletes from model). */
export function removePartsToUnsequenced(
  steps: AssemblyStep[],
  unitIds: string[]
): AssemblyStep[] {
  if (unitIds.length === 0) return steps;
  const idSet = new Set(unitIds);
  for (const s of steps) {
    if (s.locked && s.parts.some((p) => idSet.has(p.unit_id))) return steps;
  }
  const next = steps.map((s) => ({
    ...s,
    parts: s.parts.filter((p) => !idSet.has(p.unit_id)),
  }));
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

/** Add parts from Unsequenced / Finder / 3D into `toStepIdx` without creating duplicates. */
export function addPartsToStep(
  steps: AssemblyStep[],
  partsToAdd: StepPart[],
  toStepIdx: number,
  insertAt?: number
): AssemblyStep[] {
  if (partsToAdd.length === 0) return steps;
  const existing = new Set<string>();
  for (const s of steps) {
    for (const p of s.parts) existing.add(p.unit_id);
  }
  const fresh = partsToAdd.filter((p) => !existing.has(p.unit_id));
  if (fresh.length === 0) return steps;

  const next = steps.map((s) => ({ ...s, parts: [...s.parts] }));
  if (next.length === 0) {
    next.push({
      step_number: 1,
      title: 'Step 1 - Base frame',
      notes: '',
      bom: [],
      parts: [],
    });
  }
  const idx = Math.max(0, Math.min(next.length - 1, toStepIdx));
  if (next[idx].locked) return steps;
  if (insertAt !== undefined) {
    const pos = Math.max(0, Math.min(next[idx].parts.length, insertAt));
    next[idx].parts.splice(pos, 0, ...fresh);
  } else {
    next[idx].parts.push(...fresh);
  }
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

/** Revert a single step to its automatic-sequencer parts while preserving the board invariant. */
export function revertStepToAutomatic(
  steps: AssemblyStep[],
  stepIdx: number,
  autoSteps: AssemblyStep[]
): AssemblyStep[] {
  const cur = steps[stepIdx];
  const autoMatch = autoSteps[stepIdx];
  if (!cur || cur.locked || !autoMatch) return steps;

  const autoIds = new Set(autoMatch.parts.map((p) => p.unit_id));
  const lockedIds = new Set<string>();
  for (let i = 0; i < steps.length; i++) {
    if (i !== stepIdx && steps[i].locked) {
      for (const p of steps[i].parts) lockedIds.add(p.unit_id);
    }
  }
  const next = steps.map((s, i) => {
    if (i === stepIdx) {
      return {
        ...s,
        parts: autoMatch.parts.filter((p) => !lockedIds.has(p.unit_id)),
      };
    }
    if (s.locked) return s;
    return {
      ...s,
      parts: s.parts.filter((p) => !autoIds.has(p.unit_id)),
    };
  });
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

/** Auto-fill unsequenced parts into a new unlocked step without touching locked steps. */
export function autoFillRespectingLocks(
  steps: AssemblyStep[],
  remainingParts: StepPart[]
): AssemblyStep[] {
  const existing = new Set<string>();
  for (const s of steps) {
    for (const p of s.parts) existing.add(p.unit_id);
  }
  const fresh = remainingParts.filter((p) => !existing.has(p.unit_id));
  if (fresh.length === 0) return steps;

  const n = steps.length + 1;
  const next = [
    ...steps.map((s) => ({ ...s, parts: [...s.parts] })),
    {
      step_number: n,
      title: `Step ${n} - Suggested remaining`,
      notes: 'Auto-filled suggested parts; review before release.',
      bom: recomputeStepBom(fresh),
      parts: fresh,
      locked: false,
      custom_title: false,
    },
  ];
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

// --- B2: Step-level editing & live validation ---

export function reorderStep(
  steps: AssemblyStep[],
  fromIdx: number,
  toIdx: number
): AssemblyStep[] {
  if (fromIdx < 0 || fromIdx >= steps.length) return steps;
  const clamped = Math.max(0, Math.min(steps.length - 1, toIdx));
  if (fromIdx === clamped) return steps;
  const next = steps.map((s) => ({ ...s, parts: [...s.parts] }));
  const [moved] = next.splice(fromIdx, 1);
  next.splice(clamped, 0, moved);
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

export function addStep(steps: AssemblyStep[], insertAtIdx?: number): AssemblyStep[] {
  const next = steps.map((s) => ({ ...s, parts: [...s.parts] }));
  const idx = insertAtIdx !== undefined ? Math.max(0, Math.min(next.length, insertAtIdx)) : next.length;
  next.splice(idx, 0, {
    step_number: idx + 1,
    title: `Step ${idx + 1} - Assembly group`,
    notes: '',
    bom: [],
    parts: [],
    locked: false,
    custom_title: false,
  });
  return normalizeSteps(next);
}

export function renameStep(steps: AssemblyStep[], stepIdx: number, newTitle: string): AssemblyStep[] {
  if (stepIdx < 0 || stepIdx >= steps.length) return steps;
  const trimmed = newTitle.trim();
  if (!trimmed) return steps;
  const next = steps.map((s, i) =>
    i === stepIdx ? { ...s, title: trimmed, custom_title: true } : { ...s, parts: [...s.parts] }
  );
  return normalizeSteps(next);
}

export function toggleLockStep(steps: AssemblyStep[], stepIdx: number): AssemblyStep[] {
  return steps.map((s, i) => (i === stepIdx ? { ...s, locked: !s.locked } : s));
}

export function splitStepBySelection(
  steps: AssemblyStep[],
  stepIdx: number,
  unitIdsForNewStep: string[]
): AssemblyStep[] {
  const cur = steps[stepIdx];
  if (!cur || cur.locked || unitIdsForNewStep.length === 0) return steps;
  const moveSet = new Set(unitIdsForNewStep);
  const stay = cur.parts.filter((p) => !moveSet.has(p.unit_id));
  const moved = cur.parts.filter((p) => moveSet.has(p.unit_id));
  if (moved.length === 0 || stay.length === 0) return steps;

  const next = steps.map((s) => ({ ...s, parts: [...s.parts] }));
  next[stepIdx] = { ...cur, parts: stay };
  next.splice(stepIdx + 1, 0, {
    step_number: stepIdx + 2,
    title: `${cur.title} (split)`,
    notes: cur.notes,
    bom: [],
    parts: moved,
    locked: false,
    custom_title: cur.custom_title,
  });
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

export function mergeSteps(steps: AssemblyStep[], firstIdx: number, secondIdx: number): AssemblyStep[] {
  if (
    firstIdx < 0 ||
    secondIdx < 0 ||
    firstIdx >= steps.length ||
    secondIdx >= steps.length ||
    firstIdx === secondIdx
  ) {
    return steps;
  }
  const [keepIdx, dropIdx] = firstIdx < secondIdx ? [firstIdx, secondIdx] : [secondIdx, firstIdx];
  if (steps[keepIdx].locked || steps[dropIdx].locked) return steps;

  const next = steps.map((s) => ({ ...s, parts: [...s.parts] }));
  next[keepIdx].parts.push(...next[dropIdx].parts);
  next.splice(dropIdx, 1);
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

export function duplicateStepShell(steps: AssemblyStep[], stepIdx: number): AssemblyStep[] {
  const cur = steps[stepIdx];
  if (!cur) return steps;
  const next = steps.map((s) => ({ ...s, parts: [...s.parts] }));
  next.splice(stepIdx + 1, 0, {
    step_number: stepIdx + 2,
    title: `${cur.title} (copy)`,
    notes: cur.notes,
    bom: [],
    parts: [],
    locked: false,
    custom_title: true,
  });
  return normalizeSteps(next);
}

export function deleteStepWithReassign(
  steps: AssemblyStep[],
  stepIdx: number,
  targetStepIdx: number | null
): AssemblyStep[] {
  const cur = steps[stepIdx];
  if (!cur || cur.locked) return steps;
  const next = steps.map((s) => ({ ...s, parts: [...s.parts] }));
  if (
    targetStepIdx !== null &&
    targetStepIdx !== stepIdx &&
    next[targetStepIdx] &&
    !next[targetStepIdx].locked
  ) {
    next[targetStepIdx].parts.push(...cur.parts);
  }
  next.splice(stepIdx, 1);
  const out = normalizeSteps(next);
  assertBoardInvariant(out);
  return out;
}

export interface BoardValidationWarning {
  id: string;
  kind:
    | 'earlier_than_support'
    | 'floating'
    | 'collision'
    | 'empty_step'
    | 'over_limit'
    | 'unsequenced';
  severity: 'warn' | 'info';
  message: string;
  stepIdx?: number;
  unitId?: string;
  suggestedFix?: {
    label: string;
    targetStepIdx?: number;
    deleteEmptyIdx?: number;
  };
}

function boxesOverlapXZ(
  aMin: [number, number, number],
  aMax: [number, number, number],
  bMin: [number, number, number],
  bMax: [number, number, number],
  tol = 2.0
): boolean {
  return (
    aMin[0] <= bMax[0] + tol &&
    aMax[0] >= bMin[0] - tol &&
    aMin[2] <= bMax[2] + tol &&
    aMax[2] >= bMin[2] - tol
  );
}

function boxesTouchOrOverlap(
  aMin: [number, number, number],
  aMax: [number, number, number],
  bMin: [number, number, number],
  bMax: [number, number, number],
  tol = 4.0
): boolean {
  return (
    aMin[0] <= bMax[0] + tol &&
    aMax[0] >= bMin[0] - tol &&
    aMin[1] <= bMax[1] + tol &&
    aMax[1] >= bMin[1] - tol &&
    aMin[2] <= bMax[2] + tol &&
    aMax[2] >= bMin[2] - tol
  );
}

export function validateBoardSteps(
  steps: AssemblyStep[],
  allUnits: AssemblyNode[],
  maxPartsPerStep: number
): BoardValidationWarning[] {
  const warnings: BoardValidationWarning[] = [];
  const unitMap = new Map(allUnits.map((u) => [u.id, u]));

  let modelMinY = Infinity;
  for (const u of allUnits) {
    if (u.bbox) modelMinY = Math.min(modelMinY, u.bbox.min[1]);
  }
  if (!Number.isFinite(modelMinY)) modelMinY = 0;

  const unitStepIdx = new Map<string, number>();
  steps.forEach((s, sIdx) => {
    for (const p of s.parts) unitStepIdx.set(p.unit_id, sIdx);
  });

  const placedSoFar: Array<{ unit: AssemblyNode; stepIdx: number }> = [];

  steps.forEach((step, sIdx) => {
    if (step.parts.length === 0) {
      warnings.push({
        id: `empty_${sIdx}`,
        kind: 'empty_step',
        severity: 'warn',
        message: `Step ${step.step_number} is empty.`,
        stepIdx: sIdx,
        suggestedFix: { label: 'Delete empty step', deleteEmptyIdx: sIdx },
      });
    }
    if (step.parts.length > maxPartsPerStep) {
      warnings.push({
        id: `over_${sIdx}`,
        kind: 'over_limit',
        severity: 'warn',
        message: `Step ${step.step_number} has ${step.parts.length} parts (limit ${maxPartsPerStep}).`,
        stepIdx: sIdx,
      });
    }

    for (const sp of step.parts) {
      const u = unitMap.get(sp.unit_id);
      if (!u?.bbox) continue;

      if (sp.collision_checked && !sp.collision_free) {
        warnings.push({
          id: `col_${sp.unit_id}`,
          kind: 'collision',
          severity: 'warn',
          message: `${sp.part_no} in Step ${step.step_number} has an install-path collision.`,
          stepIdx: sIdx,
          unitId: sp.unit_id,
        });
      }

      let laterSupportStepIdx: number | null = null;
      for (const other of allUnits) {
        if (other.id === u.id || !other.bbox) continue;
        const oStep = unitStepIdx.get(other.id);
        if (oStep === undefined || oStep <= sIdx) continue;
        const restsOn =
          boxesOverlapXZ(u.bbox.min, u.bbox.max, other.bbox.min, other.bbox.max) &&
          Math.abs(u.bbox.min[1] - other.bbox.max[1]) <= 6.0;
        if (restsOn) {
          laterSupportStepIdx = oStep;
          break;
        }
      }
      if (laterSupportStepIdx !== null) {
        warnings.push({
          id: `support_${sp.unit_id}`,
          kind: 'earlier_than_support',
          severity: 'warn',
          message: `${sp.part_no} (Step ${step.step_number}) rests on a part placed later in Step ${laterSupportStepIdx + 1}.`,
          stepIdx: sIdx,
          unitId: sp.unit_id,
          suggestedFix: {
            label: `Move to Step ${laterSupportStepIdx + 1}`,
            targetStepIdx: laterSupportStepIdx,
          },
        });
      }

      const isBaseLevel = u.bbox.min[1] <= modelMinY + 25.0;
      if (!isBaseLevel) {
        const hasContact =
          placedSoFar.some(
            (prev) =>
              prev.unit.bbox &&
              boxesTouchOrOverlap(u.bbox!.min, u.bbox!.max, prev.unit.bbox.min, prev.unit.bbox.max)
          ) ||
          step.parts.some((peer) => {
            if (peer.unit_id === u.id) return false;
            const pu = unitMap.get(peer.unit_id);
            return pu?.bbox && boxesTouchOrOverlap(u.bbox!.min, u.bbox!.max, pu.bbox.min, pu.bbox.max);
          });
        if (!hasContact && placedSoFar.length > 0) {
          warnings.push({
            id: `float_${sp.unit_id}`,
            kind: 'floating',
            severity: 'info',
            message: `${sp.part_no} (Step ${step.step_number}) has no touching/supporting part placed yet.`,
            stepIdx: sIdx,
            unitId: sp.unit_id,
          });
        }
      }
    }

    for (const sp of step.parts) {
      const u = unitMap.get(sp.unit_id);
      if (u) placedSoFar.push({ unit: u, stepIdx: sIdx });
    }
  });

  const unseq = getUnsequencedUnits(allUnits, steps);
  if (unseq.length > 0) {
    warnings.push({
      id: 'unseq_remaining',
      kind: 'unsequenced',
      severity: 'info',
      message: `${unseq.length} part(s) remain in Unsequenced.`,
    });
  }

  return warnings;
}
