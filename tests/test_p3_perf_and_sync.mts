import test from 'node:test';
import assert from 'node:assert/strict';
import { performance } from 'node:perf_hooks';
import {
  buildComponentIndex,
  filterAndSortComponents,
} from '../frontend/src/utils/componentIndex.ts';
import type { AssemblyNode, AssemblyStep } from '../frontend/src/types.ts';

function generate5000PartAssembly(): AssemblyNode {
  const subs: AssemblyNode[] = [];
  let leafCounter = 0;
  for (let s = 0; s < 50; s++) {
    const children: AssemblyNode[] = [];
    for (let p = 0; p < 100; p++) {
      const id = `leaf_${leafCounter++}`;
      const pn = `PN-${String(s).padStart(2, '0')}-${String(p % 25).padStart(3, '0')}`;
      children.push({
        id,
        instance_name: `Part_${pn}_${p}`,
        step_name: `Bracket_Rail_${pn}`,
        part_no: pn,
        instance_path: `root/sub_${s}/${pn}#${p}`,
        node_type: 'part',
        transform: [1, 0, 0, p * 10, 0, 1, 0, s * 40, 0, 0, 1, 0, 0, 0, 0, 1],
        volume_mm3: 10000 + p * 500,
        bbox: { min: [p * 10, s * 40, 0], max: [p * 10 + 8, s * 40 + 30, 20] },
        mesh_id: `mesh_${p % 25}`,
        children: [],
      });
    }
    subs.push({
      id: `sub_${s}`,
      instance_name: `Sub_${s}`,
      step_name: `Subassembly_${s}`,
      part_no: `SUB-${String(s).padStart(2, '0')}`,
      instance_path: `root/sub_${s}#0`,
      node_type: 'subassembly',
      transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
      volume_mm3: 1000000,
      bbox: { min: [0, s * 40, 0], max: [1000, s * 40 + 30, 20] },
      mesh_id: null,
      children,
    });
  }
  return {
    id: 'root_5000',
    instance_name: 'Generated_5000',
    step_name: 'Generated_5000',
    part_no: 'GEN-5000',
    node_type: 'assembly',
    transform: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    volume_mm3: 50000000,
    children: subs,
  };
}

test('5,000-part assembly: index build, ID-to-row lookup, and search < 100ms', () => {
  const tree = generate5000PartAssembly();
  const steps: AssemblyStep[] = [
    {
      step_number: 1,
      title: 'Step 1',
      notes: '',
      bom: [],
      parts: [
        {
          unit_id: 'sub_0',
          leaf_ids: tree.children[0].children.map((c) => c.id),
          part_no: 'SUB-00',
          step_name: 'Subassembly_0',
          node_type: 'subassembly',
          center: [0, 0, 0],
          remove_dir: [0, 1, 0],
          explode_dist: 100,
          collision_checked: true,
          collision_free: true,
        },
      ],
    },
  ];

  const tIdx0 = performance.now();
  const index = buildComponentIndex(tree, steps);
  const idxMs = performance.now() - tIdx0;
  assert.equal(index.entries.length, 5050); // 50 subassemblies + 5,000 parts

  // ID-to-row mapping
  const leafHit = index.byLeafId.get('leaf_1234');
  assert.ok(leafHit);
  assert.equal(leafHit.unitId, 'sub_12');

  const tSearch0 = performance.now();
  const res = filterAndSortComponents(index, {
    query: 'pn:PN12* rail',
    status: 'all',
    subassemblyId: 'all',
    role: 'all',
    size: 'all',
    sortBy: 'part_no',
    includeSubChildren: true,
  });
  const searchMs = performance.now() - tSearch0;
  console.log(`5000-PART BENCHMARK -> index=${idxMs.toFixed(1)}ms, search=${searchMs.toFixed(1)}ms, hits=${res.length}`);
  assert.equal(res.length, 100);
  assert.ok(searchMs < 100, `Expected search < 100ms, got ${searchMs.toFixed(1)}ms`);
});
