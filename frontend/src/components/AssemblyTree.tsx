import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Search } from 'lucide-react';
import type { AssemblyNode } from '../types';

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

function containsNodeId(node: AssemblyNode, targetId: string | null): boolean {
  if (!targetId) return false;
  if (node.id === targetId) return true;
  return node.children.some((c) => containsNodeId(c, targetId));
}

const TreeNode: React.FC<{
  node: AssemblyNode;
  depth: number;
  search: string;
  hoveredId: string | null;
  selectedId: string | null;
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
}> = ({ node, depth, search, hoveredId, selectedId, onHover, onSelect }) => {
  const [open, setOpen] = useState(depth < 1);
  const rowRef = useRef<HTMLDivElement>(null);
  const visible = useMemo(() => matchesSearch(node, search), [node, search]);
  const hasSelectedDescendant = useMemo(
    () => !!selectedId && node.id !== selectedId && containsNodeId(node, selectedId),
    [node, selectedId]
  );

  useEffect(() => {
    if (hasSelectedDescendant) setOpen(true);
  }, [hasSelectedDescendant]);

  const isHovered = hoveredId === node.id;
  const isSelected = selectedId === node.id;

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
        className={`flex items-center gap-1.5 px-2 py-1 rounded cursor-pointer text-xs transition-colors ${
          isHovered
            ? 'bg-[#FBF3D5] ring-1 ring-[#E4572E]'
            : isSelected
            ? 'bg-blue-50 ring-1 ring-[#3F7CCB]'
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
        <span className={`px-1.5 py-0.5 rounded text-[10px] font-bold shrink-0 ${badgeCls}`}>
          {node.node_type === 'assembly' ? 'ASM' : node.node_type === 'subassembly' ? 'SUB' : 'PART'}
        </span>
        <span className="font-semibold text-slate-900 truncate">{node.part_no || '(unnamed)'}</span>
        {node.step_name !== node.part_no && (
          <span className="text-[11px] text-slate-400 truncate">{node.step_name}</span>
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
              onHover={onHover}
              onSelect={onSelect}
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
  onHover: (id: string | null) => void;
  onSelect: (id: string | null) => void;
}> = ({ tree, hoveredId, selectedId, onHover, onSelect }) => {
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
          onHover={onHover}
          onSelect={onSelect}
        />
      </div>
    </div>
  );
};
