import type { AssemblyNode, AssemblyStep, BomLine, StepPart } from '../types';
import { collectLeafIds, findNodeById } from './tree';

/** Rebuild BOM lines directly from a step's `parts` list using `tree` metadata when available. */
export function recomputeStepBom(parts: StepPart[], tree?: AssemblyNode | null): BomLine[] {
  const grouped = new Map<string, BomLine>();
  for (const sp of parts) {
    const key = `${sp.part_no}::${sp.step_name}`;
    let vol = 0;
    if (tree) {
      const unitNode = findNodeById(tree, sp.unit_id);
      if (unitNode) {
        vol = unitNode.volume_mm3;
      } else {
        for (const lid of sp.leaf_ids) {
          vol += findNodeById(tree, lid)?.volume_mm3 ?? 0;
        }
      }
    }
    const existing = grouped.get(key);
    const qty = Math.max(1, sp.node_type === 'part' ? 1 : (sp.leaf_ids.length > 0 ? 1 : 1));
    if (existing) {
      existing.qty += qty;
      existing.volume_mm3 += vol;
    } else {
      grouped.set(key, {
        part_no: sp.part_no,
        qty,
        step_name: sp.step_name,
        node_type: sp.node_type === 'subassembly' ? 'subassembly' : 'part',
        volume_mm3: vol,
        item_no: sp.item_no ?? null,
      });
    }
  }
  return Array.from(grouped.values());
}

/** Merge string lists cleanly while preserving order and removing duplicates/blanks. */
function mergeUniqueStrings(a?: string[], b?: string[]): string[] | undefined {
  const combined = [...(a ?? []), ...(b ?? [])].map((s) => s.trim()).filter(Boolean);
  if (combined.length === 0) return undefined;
  return Array.from(new Set(combined));
}

export function createStepListOps(
  stepsList: AssemblyStep[],
  currentIdx: number | null,
  setCurrentIdx: (idx: number) => void,
  commitSteps: (next: AssemblyStep[], recordUndo?: boolean) => void,
  filterEmptySteps = false,
  tree?: AssemblyNode | null,
) {
  return {
    movePart: (fromIdx: number, unitId: string, toIdx: number, toPartIdx?: number) => {
      if (stepsList[fromIdx]?.locked || stepsList[toIdx]?.locked) return;
      const next = stepsList.map((s) => ({ ...s, parts: [...s.parts] }));
      const pIdx = next[fromIdx]?.parts.findIndex((p) => p.unit_id === unitId) ?? -1;
      if (pIdx < 0) return;
      if (fromIdx === toIdx) {
        const targetPos =
          toPartIdx !== undefined
            ? Math.max(0, Math.min(toPartIdx, next[toIdx].parts.length - 1))
            : next[toIdx].parts.length - 1;
        if (pIdx === targetPos) return;
        const [moved] = next[fromIdx].parts.splice(pIdx, 1);
        next[toIdx].parts.splice(targetPos, 0, moved);
        next[toIdx].bom = recomputeStepBom(next[toIdx].parts, tree);
        commitSteps(next, true);
        return;
      }
      const targetStepRef = next[toIdx];
      const activeStepRef = currentIdx !== null ? next[currentIdx] : null;
      const [moved] = next[fromIdx].parts.splice(pIdx, 1);
      const resetMoved = {
        ...moved,
        manual_insertion: false,
        manual_fingerprint: null,
        collision_checked: false,
      };
      if (toPartIdx !== undefined) {
        const insertAt = Math.max(0, Math.min(toPartIdx, next[toIdx].parts.length));
        next[toIdx].parts.splice(insertAt, 0, resetMoved);
      } else {
        next[toIdx].parts.push(resetMoved);
      }
      next[fromIdx].bom = recomputeStepBom(next[fromIdx].parts, tree);
      next[toIdx].bom = recomputeStepBom(next[toIdx].parts, tree);
      const filtered = filterEmptySteps
        ? next.filter((s, idx) => idx === toIdx || s.parts.length > 0)
        : next.filter((s) => s.parts.length > 0);
      commitSteps(filtered, true);
      if (activeStepRef) {
        const keptIdx = filtered.indexOf(activeStepRef);
        setCurrentIdx(keptIdx >= 0 ? keptIdx : Math.max(0, filtered.indexOf(targetStepRef)));
      }
    },

    reorderStep: (idx: number, delta: -1 | 1) => {
      const target = idx + delta;
      if (target < 0 || target >= stepsList.length) return;
      if (stepsList[idx]?.locked || stepsList[target]?.locked) return;
      const next = [...stepsList];
      [next[idx], next[target]] = [next[target], next[idx]];
      commitSteps(next, true);
      setCurrentIdx(target);
    },

    splitStep: (idx: number) => {
      const cur = stepsList[idx];
      if (!cur || cur.locked || cur.parts.length < 2) return;
      const mid = Math.ceil(cur.parts.length / 2);
      const p1 = cur.parts.slice(0, mid);
      const p2 = cur.parts.slice(mid);
      const s1: AssemblyStep = {
        ...cur,
        source: 'manual',
        parts: p1,
        bom: recomputeStepBom(p1, tree),
      };
      const s2: AssemblyStep = {
        ...cur,
        source: 'manual',
        title: `${cur.title} (part 2)`,
        camera: null,
        parts: p2,
        bom: recomputeStepBom(p2, tree),
      };
      const next = [...stepsList];
      next.splice(idx, 1, s1, s2);
      commitSteps(next, true);
    },

    mergeNext: (idx: number) => {
      if (idx >= stepsList.length - 1) return;
      const first = stepsList[idx];
      const second = stepsList[idx + 1];
      if (!first || !second || first.locked || second.locked) return;
      const combinedParts = [...first.parts, ...second.parts];
      const mergedNotes = [first.notes?.trim(), second.notes?.trim()]
        .filter((n): n is string => Boolean(n))
        .filter((v, i, arr) => arr.indexOf(v) === i)
        .join(' ');
      const merged: AssemblyStep = {
        ...first,
        source: 'manual',
        notes: mergedNotes,
        parts: combinedParts,
        bom: recomputeStepBom(combinedParts, tree),
        tools_required: mergeUniqueStrings(first.tools_required, second.tools_required),
        sub_operations: mergeUniqueStrings(first.sub_operations, second.sub_operations),
        joint_ids: mergeUniqueStrings(first.joint_ids, second.joint_ids),
        safety_warning: [first.safety_warning, second.safety_warning].filter(Boolean).join(' / ') || null,
        torque_spec: first.torque_spec || second.torque_spec || null,
        requires_loose_fit: Boolean(first.requires_loose_fit || second.requires_loose_fit),
        estimated_minutes:
          first.estimated_minutes != null || second.estimated_minutes != null
            ? (first.estimated_minutes ?? 0) + (second.estimated_minutes ?? 0)
            : null,
      };
      const next = [...stepsList];
      next.splice(idx, 2, merged);
      commitSteps(next, true);
    },

    toggleLock: (idx: number) => {
      const next = stepsList.map((step, index) =>
        index === idx ? { ...step, locked: !step.locked } : step,
      );
      commitSteps(next, true);
    },

    removePart: (stepIdx: number, unitId: string) => {
      if (stepsList[stepIdx]?.locked) return;
      const next = stepsList
        .map((s, i) => {
          if (i !== stepIdx) return s;
          const remaining = s.parts.filter((p) => p.unit_id !== unitId);
          return { ...s, parts: remaining, bom: recomputeStepBom(remaining, tree) };
        })
        .filter((s) => s.parts.length > 0);
      commitSteps(next, true);
      const baseIdx = currentIdx ?? 0;
      setCurrentIdx(Math.max(0, Math.min(baseIdx, Math.max(0, next.length - 1))));
    },
  };
}

/** Expand leaf IDs covered by a StepPart list. */
export function collectStepLeafIds(steps: AssemblyStep[]): Set<string> {
  const out = new Set<string>();
  for (const st of steps) {
    for (const sp of st.parts) {
      for (const lid of sp.leaf_ids) out.add(lid);
    }
  }
  return out;
}

/** Build a StepPart payload from an AssemblyNode with safe defaults. */
export function buildStepPartFromNode(node: AssemblyNode, leafIds?: string[]): StepPart {
  const c = node.bbox
    ? [
        (node.bbox.min[0] + node.bbox.max[0]) / 2,
        (node.bbox.min[1] + node.bbox.max[1]) / 2,
        (node.bbox.min[2] + node.bbox.max[2]) / 2,
      ]
    : [0, 0, 0];
  return {
    unit_id: node.id,
    leaf_ids: leafIds ?? collectLeafIds(node),
    part_no: node.part_no || node.step_name,
    step_name: node.step_name,
    instance_path: node.instance_path,
    node_type: node.node_type,
    center: c as [number, number, number],
    remove_dir: [0, 1, 0],
    explode_dist: 80,
    collision_checked: false,
    collision_free: false,
  };
}
