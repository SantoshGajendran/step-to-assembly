import React, { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Crosshair, Search } from 'lucide-react';
import type { AssemblyNode } from '../../types';
import { PartIcon } from '../PartIcon';

function collectLeafIds(node: AssemblyNode): string[] {
  if (node.node_type === 'part') return [node.id];
  return node.children.flatMap(collectLeafIds);
}

function matchesFilter(node: AssemblyNode, q: string): boolean {
  if (!q) return true;
  const low = q.toLowerCase();
  if (
    (node.part_no || '').toLowerCase().includes(low) ||
    (node.step_name || '').toLowerCase().includes(low)
  ) {
    return true;
  }
  return node.children.some((c) => matchesFilter(c, q));
}

const RecordTreeNode: React.FC<{
  node: AssemblyNode;
  depth: number;
  search: string;
  sequencedLeafIds: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  onHighlightIn3D: (node: AssemblyNode) => void;
  onAddNode: (node: AssemblyNode) => void;
}> = ({
  node,
  depth,
  search,
  sequencedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  onHighlightIn3D,
  onAddNode,
}) => {
  const [open, setOpen] = useState(false);
  const visible = useMemo(() => matchesFilter(node, search), [node, search]);
  const leafIds = useMemo(() => collectLeafIds(node), [node]);
  const seqCount = useMemo(
    () => leafIds.reduce((acc, lid) => acc + (sequencedLeafIds.has(lid) ? 1 : 0), 0),
    [leafIds, sequencedLeafIds]
  );

  if (!visible || leafIds.length === 0) return null;

  const isSub = node.node_type === 'subassembly';
  const isFull = seqCount === leafIds.length;
  const isPartial = seqCount > 0 && seqCount < leafIds.length;
  const isExpanded = search.length > 0 || isPartial || open;

  return (
    <div>
      <div
        className={`px-2 py-1 flex items-center justify-between gap-1 hover:bg-slate-50 ${
          isFull ? 'opacity-55' : ''
        }`}
        style={{ paddingLeft: `${depth * 12 + 6}px` }}
      >
        <div
          className="flex items-center gap-1 min-w-0 flex-1 cursor-pointer"
          onClick={() => isSub && setOpen((o) => !o)}
        >
          {isSub ? (
            <span className="text-slate-400 shrink-0">
              {isExpanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
            </span>
          ) : null}
          {isSub ? (
            <span
              className={`px-1 py-0.2 rounded text-[10px] font-bold shrink-0 ${
                isFull
                  ? 'bg-emerald-100 text-emerald-800'
                  : isPartial
                  ? 'bg-amber-100 text-amber-800'
                  : 'bg-[#8FA9D0]/40 text-[#0B2A4A]'
              }`}
            >
              {seqCount}/{leafIds.length}
            </span>
          ) : (
            <PartIcon
              meshId={node.mesh_id}
              leafIds={[node.id]}
              partThumbnails={partThumbnails}
              leafMeshIdByLeafId={leafMeshIdByLeafId}
              size={18}
              label={node.part_no || node.step_name}
            />
          )}
          <span className="truncate font-medium text-slate-800">{node.part_no || node.step_name}</span>
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <button
            onClick={() => onHighlightIn3D(node)}
            className="px-1.5 py-0.5 rounded border border-slate-300 text-[11px] hover:bg-slate-100 flex items-center gap-0.5"
            title="Locate in 3D"
          >
            <Crosshair size={11} />
            3D
          </button>
          {!isFull && (
            <button
              onClick={() => onAddNode(node)}
              className="px-1.5 py-0.5 rounded bg-[#3F7CCB] text-white text-[11px] font-semibold"
              title={isSub ? 'Add remaining leaves of sub-assembly' : 'Add part to active step'}
            >
              +Add
            </button>
          )}
        </div>
      </div>

      {isSub && isExpanded && (
        <div>
          {node.children.map((c) => (
            <RecordTreeNode
              key={c.id}
              node={c}
              depth={depth + 1}
              search={search}
              sequencedLeafIds={sequencedLeafIds}
              partThumbnails={partThumbnails}
              leafMeshIdByLeafId={leafMeshIdByLeafId}
              onHighlightIn3D={onHighlightIn3D}
              onAddNode={onAddNode}
            />
          ))}
        </div>
      )}
    </div>
  );
};

export const PartsTreeTab: React.FC<{
  rootTree: AssemblyNode;
  visibleChildren: AssemblyNode[];
  treeLimit: number;
  treeSearch: string;
  totalLeafCount: number;
  remainingLeafCount: number;
  sequencedLeafIds: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  onSearchChange: (q: string) => void;
  onHighlightIn3D: (node: AssemblyNode) => void;
  onAddNode: (node: AssemblyNode) => void;
}> = ({
  rootTree,
  visibleChildren,
  treeLimit,
  treeSearch,
  totalLeafCount,
  remainingLeafCount,
  sequencedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  onSearchChange,
  onHighlightIn3D,
  onAddNode,
}) => (
  <div className="rounded-lg border border-slate-200 bg-white overflow-hidden">
    <div className="p-1.5 border-b border-slate-100 relative">
      <Search size={12} className="absolute left-3 top-3 text-slate-400" />
      <input
        type="text"
        value={treeSearch}
        onChange={(e) => onSearchChange(e.target.value)}
        placeholder="Filter parts or sub-assemblies..."
        aria-label="Filter parts or sub-assemblies"
        className="w-full pl-6 pr-2 py-1 text-[11px] bg-slate-50 border border-slate-200 rounded focus:outline-none focus:border-[#3F7CCB]"
      />
    </div>
    <div className="divide-y divide-slate-100">
      {visibleChildren.map((node) => (
        <RecordTreeNode
          key={node.id}
          node={node}
          depth={0}
          search={treeSearch}
          sequencedLeafIds={sequencedLeafIds}
          partThumbnails={partThumbnails}
          leafMeshIdByLeafId={leafMeshIdByLeafId}
          onHighlightIn3D={onHighlightIn3D}
          onAddNode={onAddNode}
        />
      ))}
      {rootTree.children.length > treeLimit && (
        <div className="p-2 text-center text-[11px] text-slate-500">
          Showing first {treeLimit} of {rootTree.children.length} units — use filter to locate parts.
        </div>
      )}
      {remainingLeafCount === 0 && (
        <div className="p-2 text-center text-[11px] text-emerald-700 font-semibold">
          All {totalLeafCount} parts sequenced!
        </div>
      )}
    </div>
  </div>
);
