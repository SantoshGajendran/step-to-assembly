import test from 'node:test';
import assert from 'node:assert/strict';
import {
  addStep,
  deleteStepWithReassign,
  duplicateStepShell,
  mergeSteps,
  renameStep,
  reorderStep,
  splitStepBySelection,
  toggleLockStep,
  validateBoardSteps,
} from '../frontend/src/utils/stepBoardEngine.ts';
import type { AssemblyNode, AssemblyStep, StepPart } from '../frontend/src/types.ts';

function mkPart(uid: string, pn: string): StepPart {
  return {
    unit_id: uid,
    leaf_ids: [uid],
    part_no: pn,
    step_name: `${pn}_node`,
    instance_path: `asm/${pn}#${uid}`,
    node_type: 'part',
    center: [0, 50, 0],
    remove_dir: [0, 1, 0],
    explode_dist: 100,
    collision_checked: true,
    collision_free: true,
  };
}

function mkUnit(uid: string, pn: string, minY: number, maxY: number): AssemblyNode {
  return {
    id: uid,
    instance_name: pn,
    step_name: `${pn}_node`,
    part_no: pn,
    node_type: 'part',
    transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    volume_mm3: 1000,
    bbox: { min: [0, minY, 0], max: [100, maxY, 100] },
    children: [],
  };
}

test('step reorder, rename custom_title preservation, split, merge, duplicate & delete', () => {
  const s1: AssemblyStep = {
    step_number: 1,
    title: 'Step 1 - Base',
    notes: '',
    bom: [],
    parts: [mkPart('u1', 'P-01'), mkPart('u2', 'P-02')],
  };
  const s2: AssemblyStep = {
    step_number: 2,
    title: 'Step 2 - Top',
    notes: '',
    bom: [],
    parts: [mkPart('u3', 'P-03')],
  };

  const renamed = renameStep([s1, s2], 0, 'Custom Base Step');
  const reordered = reorderStep(renamed, 0, 1);
  // Custom title stays intact while auto-title updates step number
  assert.equal(reordered[1].title, 'Custom Base Step');
  assert.equal(reordered[0].title, 'Step 1 - Top');

  const split = splitStepBySelection(reordered, 1, ['u2']);
  assert.equal(split.length, 3);
  assert.equal(split[1].parts.length, 1);
  assert.equal(split[2].parts.length, 1);

  const merged = mergeSteps(split, 1, 2);
  assert.equal(merged.length, 2);
  assert.equal(merged[1].parts.length, 2);

  const dup = duplicateStepShell(merged, 0);
  assert.equal(dup.length, 3);
  assert.equal(dup[1].parts.length, 0);

  const deleted = deleteStepWithReassign(dup, 2, 0);
  assert.equal(deleted.length, 2);
  assert.equal(deleted[0].parts.length, 3);

  const locked = toggleLockStep(deleted, 0);
  assert.equal(locked[0].locked, true);
});

test('validation detects earlier_than_support, floating, empty_step, over_limit, unsequenced', () => {
  const units = [
    mkUnit('u_base', 'BASE', 0, 20),
    mkUnit('u_top', 'TOP', 20, 50),     // rests on u_base
    mkUnit('u_float', 'FLOAT', 200, 230), // floating far above
    mkUnit('u_unseq', 'UNSEQ', 0, 10),
  ];
  // Place u_top BEFORE u_base!
  const steps: AssemblyStep[] = [
    { step_number: 1, title: 'Step 1', notes: '', bom: [], parts: [mkPart('u_top', 'TOP')] },
    { step_number: 2, title: 'Step 2', notes: '', bom: [], parts: [mkPart('u_base', 'BASE'), mkPart('u_float', 'FLOAT')] },
    { step_number: 3, title: 'Step 3', notes: '', bom: [], parts: [] },
  ];
  const warns = validateBoardSteps(steps, units, 1);
  const kinds = new Set(warns.map((w) => w.kind));
  assert.equal(kinds.has('earlier_than_support'), true);
  assert.equal(kinds.has('floating'), true);
  assert.equal(kinds.has('empty_step'), true);
  assert.equal(kinds.has('over_limit'), true);
  assert.equal(kinds.has('unsequenced'), true);
});
