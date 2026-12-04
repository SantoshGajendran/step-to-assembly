import test from 'node:test';
import assert from 'node:assert/strict';
import {
  addPartsToStep,
  assertBoardInvariant,
  autoFillRespectingLocks,
  findIdenticalAndMirroredInSteps,
  getUnsequencedUnits,
  movePartsToStep,
  removePartsToUnsequenced,
  reorderPartInStep,
  revertStepToAutomatic,
} from '../frontend/src/utils/stepBoardEngine.ts';
import type { AssemblyNode, AssemblyStep, StepPart } from '../frontend/src/types.ts';

function mkPart(uid: string, pn: string, x = 0): StepPart {
  return {
    unit_id: uid,
    leaf_ids: [uid],
    part_no: pn,
    step_name: `${pn}_node`,
    instance_path: `asm/${pn}#${uid}`,
    node_type: 'part',
    center: [x, 0, 0],
    remove_dir: [0, 1, 0],
    explode_dist: 100,
    collision_checked: true,
    collision_free: true,
  };
}

function mkUnit(uid: string, pn: string): AssemblyNode {
  return {
    id: uid,
    instance_name: pn,
    step_name: `${pn}_node`,
    part_no: pn,
    node_type: 'part',
    transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    volume_mm3: 1000,
    children: [],
  };
}

const initialSteps: AssemblyStep[] = [
  {
    step_number: 1,
    title: 'Step 1 - Frame',
    notes: '',
    bom: [],
    parts: [mkPart('u1', 'P-01'), mkPart('u2', 'P-02', -100), mkPart('u3', 'P-02', 100)],
  },
  {
    step_number: 2,
    title: 'Step 2 - Rails',
    notes: '',
    bom: [],
    parts: [mkPart('u4', 'P-03'), mkPart('u5', 'P-04')],
  },
];

test('reorder within step, move group between steps, remove to unsequenced & re-add', () => {
  // Reorder inside Step 1: move u3 to position 0
  const reordered = reorderPartInStep(initialSteps, 0, 'u3', 0);
  assert.deepEqual(
    reordered[0].parts.map((p) => p.unit_id),
    ['u3', 'u1', 'u2']
  );

  // Move group [u1, u2] to Step 2 before u5, keeping relative order
  const moved = movePartsToStep(reordered, ['u1', 'u2'], 1, {
    mode: 'before',
    anchorUnitId: 'u5',
  });
  assert.deepEqual(
    moved[1].parts.map((p) => p.unit_id),
    ['u4', 'u1', 'u2', 'u5']
  );

  // Remove u4 to Unsequenced and re-add to Step 1
  const removed = removePartsToUnsequenced(moved, ['u4']);
  const allUnits = [mkUnit('u1', 'P-01'), mkUnit('u2', 'P-02'), mkUnit('u3', 'P-02'), mkUnit('u4', 'P-03'), mkUnit('u5', 'P-04')];
  const unseq = getUnsequencedUnits(allUnits, removed);
  assert.deepEqual(unseq.map((u) => u.id), ['u4']);

  const readded = addPartsToStep(removed, [mkPart('u4', 'P-03')], 0);
  assertBoardInvariant(readded);
  assert.equal(getUnsequencedUnits(allUnits, readded).length, 0);
});

test('mirrored pair detection, revert to automatic, and locked step protection', () => {
  const info = findIdenticalAndMirroredInSteps(initialSteps, 'u2');
  assert.deepEqual(info.unitIds, ['u2', 'u3']);
  assert.equal(info.isMirroredPair, true);

  const lockedSteps = initialSteps.map((s, i) => (i === 0 ? { ...s, locked: true } : s));
  const afterLockedAutoFill = autoFillRespectingLocks(lockedSteps, [mkPart('u6', 'P-05')]);
  assert.equal(afterLockedAutoFill[0].parts.length, 3);
  assert.equal(afterLockedAutoFill.length, 3);

  const edited = removePartsToUnsequenced(initialSteps, ['u2']);
  const reverted = revertStepToAutomatic(edited, 0, initialSteps);
  assert.equal(reverted[0].parts.length, 3);
});
