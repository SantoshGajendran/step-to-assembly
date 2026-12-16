import type { AssemblyNode } from '../types';

/** Collect all leaf `'part'` node IDs under an assembly subtree. */
export function collectLeafIds(node: AssemblyNode): string[] {
  if (node.node_type === 'part') return [node.id];
  return node.children.flatMap(collectLeafIds);
}

/** Collect all leaf `'part'` nodes under an assembly subtree. */
export function collectLeaves(node: AssemblyNode): AssemblyNode[] {
  if (node.node_type === 'part') return [node];
  return node.children.flatMap(collectLeaves);
}

/** Find an AssemblyNode anywhere in `root` by its `id`. */
export function findNodeById(root: AssemblyNode, targetId: string): AssemblyNode | null {
  if (root.id === targetId) return root;
  for (const child of root.children) {
    const found = findNodeById(child, targetId);
    if (found) return found;
  }
  return null;
}

/** Determine whether a subtree contains a target node ID. */
export function containsNodeId(node: AssemblyNode, targetId: string | null): boolean {
  if (!targetId) return false;
  if (node.id === targetId) return true;
  return node.children.some((child) => containsNodeId(child, targetId));
}

/** Resolve the direct child unit ID of `root` that owns `leafOrUnitId`. */
export function findOwningUnit(root: AssemblyNode, leafOrUnitId: string): AssemblyNode | null {
  for (const unit of root.children) {
    if (unit.id === leafOrUnitId || containsNodeId(unit, leafOrUnitId)) {
      return unit;
    }
  }
  return null;
}
