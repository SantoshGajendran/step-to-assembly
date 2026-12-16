import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Search } from 'lucide-react';
import type { AssemblyNode } from '../types';
import { collectLeafIds, containsNodeId } from '../utils/tree';
import { PartIcon } from './PartIcon';

function matchesSearch(node: AssemblyNode, q: string): boolean {
  if (!q) return true;
  const low = q.toLowerCase();
  if (
    node.part_no.toLowerCase().includes(low) ||
    node.step_name.toLowerCase().includes(low)
  ) {
    return true;
  }
  return node.children.some((c) => matchesSearch(c, q));
}

const TreeNode: React.FC<{
  node: AssemblyNode;
  depth: number;
  search: string;
  hoveredId: string | null;
  selectedId: string | null;
  locatedLeafIds?: Set<string>;
  sequencedLeafIds?: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
  onAddNode?: (node: AssemblyNode) => void;
}> = ({
  node,
  depth,
  search,
  hoveredId,
  selectedId,
  locatedLeafIds,
  sequencedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  onHover,
  onSelect,
  onAddNode,
}) => {
  const [open, setOpen] = useState(depth < 1);
  const rowRef = useRef<HTMLDivElement>(null);
  const visible = useMemo(() => matchesSearch(node, search), [node, search]);
  const hasSelectedDescendant = useMemo(
    () => !!selectedId && node.id !== selectedId && containsNodeId(node, selectedId),
    [node, selectedId]
  );
  const leafIds = useMemo(() => collectLeafIds(node), [node]);
  const hasUnsequenced = useMemo(
    () => (sequencedLeafIds ? leafIds.some((lid) => !sequencedLeafIds.has(lid)) : false),
    [leafIds, sequencedLeafIds]
  );

  useEffect(() => {
    if (hasSelectedDescendant) setOpen(true);
  }, [hasSelectedDescendant]);

  const isHovered = hoveredId === node.id;
  const isSelected = selectedId === node.id || Boolean(locatedLeafIds?.has(node.id));

  useEffect(() => {
    if (isSelected && rowRef.current) {
      rowRef.current.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }, [isSelected]);

  if (!visible) return null;

  const hasChildren = node.children.length > 0;
  const isExpanded = search.length > 0 || open;

  const badgeCls =
    node.node_type === 'assembly'
      ? 'bg-[#0B2A4A] text-white'
      : node.node_type === 'subassembly'
      ? 'bg-[#8FA9D0] text-[#0B2A4A]'
      : 'bg-slate-200 text-slate-700';

  return (
    <div>
      <div
        ref={rowRef}
        role="button"
        tabIndex={0}
        aria-expanded={hasChildren ? isExpanded : undefined}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            if (hasChildren) setOpen(!open);
            if (node.node_type === 'part') onSelect(node.id);
          }
        }}
        className={`flex items-center gap-1.5 px-2 py-1 rounded cursor-pointer text-xs transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-[#3F7CCB] ${
          isSelected
            ? 'bg-orange-100 ring-1 ring-orange-400 text-orange-950'
            : isHovered
            ? 'bg-orange-50 ring-1 ring-orange-300'
            : 'hover:bg-slate-100'
        }`}
        style={{ paddingLeft: `${depth * 14 + 6}px` }}
        onMouseEnter={() => node.node_type === 'part' && onHover(node.id)}
        onMouseLeave={() => node.node_type === 'part' && onHover(null)}
        onClick={() => {
          if (hasChildren) setOpen(!open);
          if (node.node_type === 'part') onSelect(node.id);
        }}
      >
        {hasChildren ? (
          <span className="text-slate-400 shrink-0">
            {isExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          </span>
        ) : (
          <span className="w-[13px] shrink-0" />
        )}
        {node.node_type === 'part' ? (
          <PartIcon
            meshId={node.mesh_id}
            leafIds={[node.id]}
            partThumbnails={partThumbnails}
            leafMeshIdByLeafId={leafMeshIdByLeafId}
            size={18}
            isLocated={isSelected}
            label={node.part_no || node.step_name}
          />
        ) : (
          <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold shrink-0 ${badgeCls}`}>
            {node.node_type === 'assembly' ? 'ASM' : 'SUB'}
          </span>
        )}
        <span className="font-semibold text-slate-900 truncate flex-1">{node.part_no || '(unnamed)'}</span>
        {node.step_name !== node.part_no && (
          <span className="text-[11px] text-slate-400 truncate max-w-[110px]">{node.step_name}</span>
        )}
        {onAddNode && hasUnsequenced && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onAddNode(node);
            }}
            className="px-1.5 py-0.5 rounded bg-[#3F7CCB] hover:bg-[#356bb3] text-white text-[10px] font-semibold shrink-0"
            title="Add unsequenced part(s) to the active step"
          >
            +Add
          </button>
        )}
      </div>
      {hasChildren && isExpanded && (
        <div>
          {node.children.map((c) => (
            <TreeNode
              key={c.id}
              node={c}
              depth={depth + 1}
              search={search}
              hoveredId={hoveredId}
              selectedId={selectedId}
              locatedLeafIds={locatedLeafIds}
              sequencedLeafIds={sequencedLeafIds}
              partThumbnails={partThumbnails}
              leafMeshIdByLeafId={leafMeshIdByLeafId}
              onHover={onHover}
              onSelect={onSelect}
              onAddNode={onAddNode}
            />
          ))}
        </div>
      )}
    </div>
  );
};

export const AssemblyTree: React.FC<{
  tree: AssemblyNode;
  hoveredId: string | null;
  selectedId: string | null;
  locatedLeafIds?: Set<string>;
  sequencedLeafIds?: Set<string>;
  partThumbnails?: Record<string, string>;
  leafMeshIdByLeafId?: Record<string, string>;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
  onAddNode?: (node: AssemblyNode) => void;
}> = ({
  tree,
  hoveredId,
  selectedId,
  locatedLeafIds,
  sequencedLeafIds,
  partThumbnails,
  leafMeshIdByLeafId,
  onHover,
  onSelect,
  onAddNode,
}) => {
  const [search, setSearch] = useState('');

  return (
    <div className="flex flex-col h-full">
      <div className="p-2 border-b border-slate-200">
        <div className="relative">
          <Search size={14} className="absolute left-2.5 top-2 text-slate-400" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search part no. or STEP name..."
            className="w-full pl-8 pr-2.5 py-1.5 text-xs bg-slate-50 border border-slate-200 rounded focus:outline-none focus:border-[#3F7CCB]"
          />
        </div>
      </div>
      <div className="flex-1 overflow-auto p-1.5">
        <TreeNode
          node={tree}
          depth={0}
          search={search}
          hoveredId={hoveredId}
          selectedId={selectedId}
          locatedLeafIds={locatedLeafIds}
          sequencedLeafIds={sequencedLeafIds}
          partThumbnails={partThumbnails}
          leafMeshIdByLeafId={leafMeshIdByLeafId}
          onHover={onHover}
          onSelect={onSelect}
          onAddNode={onAddNode}
        />
      </div>
    </div>
  );
};
