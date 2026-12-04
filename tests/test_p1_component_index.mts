import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildComponentIndex,
  filterAndSortComponents,
  findHighlightSegments,
  groupIdenticalEntries,
} from '../frontend/src/utils/componentIndex.ts';
import type { AssemblyNode, AssemblyStep } from '../frontend/src/types.ts';

function makeNode(
  id: string,
  partNo: string,
  stepName: string,
  opts: {
    nodeType?: 'assembly' | 'subassembly' | 'part';
    vol?: number;
    yMin?: number;
    yMax?: number;
    children?: AssemblyNode[];
  } = {}
): AssemblyNode {
  const yMin = opts.yMin ?? 0;
  const yMax = opts.yMax ?? yMin + 50;
  return {
    id,
    instance_name: `${stepName}_inst`,
    step_name: stepName,
    part_no: partNo,
    instance_path: `root/${partNo}#0`,
    node_type: opts.nodeType ?? 'part',
    transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    volume_mm3: opts.vol ?? 100000,
    bbox: { min: [0, yMin, 0], max: [100, yMax, 100] },
    mesh_id: `mesh_${partNo}`,
    children: opts.children ?? [],
  };
}

const sampleTree: AssemblyNode = makeNode('root', 'ASM-01', 'Main Assembly', {
  nodeType: 'assembly',
  children: [
    makeNode('u1', 'FR-1359', 'Base_Frame_Weldment', { vol: 900000, yMin: 0, yMax: 40 }),
    makeNode('u2', 'RL-4469', 'Side_Rail_Left', { vol: 200000, yMin: 100, yMax: 900 }),
    makeNode('u3', 'RL-4469', 'Side_Rail_Right', { vol: 200000, yMin: 100, yMax: 900 }),
    makeNode('u4', 'RL-1947-2', 'Cross_Rail_1', { vol: 120000, yMin: 400, yMax: 440 }),
    makeNode('u5', 'RL-1947-2', 'Cross_Rail_2', { vol: 120000, yMin: 800, yMax: 840 }),
    makeNode('u6', 'SUB-DOOR', 'Front_Door_Sub', {
      nodeType: 'subassembly',
      vol: 450000,
      yMin: 50,
      yMax: 1000,
      children: [makeNode('u6_1', 'HG-001', 'Door_Hinge_Top', { vol: 12000, yMin: 800, yMax: 830 })],
    }),
  ],
});

const sampleSteps: AssemblyStep[] = [
  {
    step_number: 1,
    title: 'Step 1 - Base',
    notes: '',
    bom: [],
    parts: [
      {
        unit_id: 'u1',
        leaf_ids: ['u1'],
        part_no: 'FR-1359',
        step_name: 'Base_Frame_Weldment',
        node_type: 'part',
        center: [50, 20, 50],
        remove_dir: [0, 1, 0],
        explode_dist: 100,
        collision_checked: true,
        collision_free: true,
      },
      {
        unit_id: 'u2',
        leaf_ids: ['u2'],
        part_no: 'RL-4469',
        step_name: 'Side_Rail_Left',
        node_type: 'part',
        center: [50, 500, 50],
        remove_dir: [0, 1, 0],
        explode_dist: 100,
        collision_checked: true,
        collision_free: true,
      },
    ],
  },
  {
    step_number: 2,
    title: 'Step 2 - Rails',
    notes: '',
    bom: [],
    parts: [
      {
        unit_id: 'u4',
        leaf_ids: ['u4'],
        part_no: 'RL-1947-2',
        step_name: 'Cross_Rail_1',
        node_type: 'part',
        center: [50, 420, 50],
        remove_dir: [0, 1, 0],
        explode_dist: 100,
        collision_checked: true,
        collision_free: true,
      },
    ],
  },
];

const baseOpts = {
  query: '',
  status: 'all' as const,
  subassemblyId: 'all',
  role: 'all',
  size: 'all' as const,
  sortBy: 'part_no' as const,
  includeSubChildren: true,
};

test('search ignores separators (-, _, space) and supports wildcards & multi-word', () => {
  const idx = buildComponentIndex(sampleTree, sampleSteps);

  const sepHits = filterAndSortComponents(idx, { ...baseOpts, query: 'rl4469' });
  assert.equal(sepHits.length, 2);

  const wildHits = filterAndSortComponents(idx, { ...baseOpts, query: 'RL-19*' });
  assert.equal(wildHits.length, 2);

  const multiHits = filterAndSortComponents(idx, { ...baseOpts, query: 'door hinge' });
  assert.equal(multiHits.length, 1);
  assert.equal(multiHits[0].partNo, 'HG-001');
});

test('field filters pn:, name:, step:, seq:1-2 work accurately', () => {
  const idx = buildComponentIndex(sampleTree, sampleSteps);

  assert.equal(filterAndSortComponents(idx, { ...baseOpts, query: 'pn:FR1359' }).length, 1);
  assert.equal(filterAndSortComponents(idx, { ...baseOpts, query: 'name:Side_Rail_Right' }).length, 1);
  assert.equal(filterAndSortComponents(idx, { ...baseOpts, query: 'step:2' })[0].unitId, 'u4');

  const seqHits = filterAndSortComponents(idx, { ...baseOpts, query: 'seq:1-2' });
  assert.deepEqual(
    seqHits.map((e) => e.unitId).sort(),
    ['u1', 'u2']
  );
});

test('sorting modes and identical grouping work', () => {
  const idx = buildComponentIndex(sampleTree, sampleSteps);
  const topOnly = filterAndSortComponents(idx, {
    ...baseOpts,
    includeSubChildren: false,
    sortBy: 'volume',
  });
  assert.equal(topOnly[0].unitId, 'u1');

  const groups = groupIdenticalEntries(topOnly);
  const rl4469 = groups.find((g) => g.partNo === 'RL-4469');
  assert.ok(rl4469);
  assert.equal(rl4469.qty, 2);
  assert.equal(rl4469.sequencedCount, 1);
});

test('highlight segments mark matched terms', () => {
  const segs = findHighlightSegments('Side_Rail_Left', ['Rail']);
  assert.equal(segs.some((s) => s.match && s.text === 'Rail'), true);
});
