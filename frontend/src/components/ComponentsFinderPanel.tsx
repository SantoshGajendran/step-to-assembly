import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Box,
  Check,
  ChevronDown,
  ChevronRight,
  CornerDownRight,
  Eye,
  FolderTree,
  Layers,
  List,
  Plus,
  Search,
  Sparkles,
  X,
} from 'lucide-react';
import type { AssemblyNode, AssemblyStep } from '../types';
import {
  buildComponentIndex,
  filterAndSortComponents,
  findHighlightSegments,
  groupIdenticalEntries,
  parseSearchQuery,
  type ComponentEntry,
  type IdenticalGroup,
  type SizeFilter,
  type SortMode,
  type StatusFilter,
} from '../utils/componentIndex';
import { getCachedThumbnail, startBackgroundThumbnails } from '../utils/thumbnailCache';

interface DuplicatePrompt {
  entries: ComponentEntry[];
  action: 'end' | 'insert_after' | 'current_step';
  conflicts: Array<{ entry: ComponentEntry; stepNumber: number; seqPos: number }>;
}

const HighlightText: React.FC<{ text: string; terms: string[] }> = ({ text, terms }) => {
  const segs = useMemo(() => findHighlightSegments(text, terms), [text, terms]);
  return (
    <>
      {segs.map((s, i) =>
        s.match ? (
          <mark key={i} className="bg-yellow-200 text-slate-900 rounded px-0.5">
            {s.text}
          </mark>
        ) : (
          <React.Fragment key={i}>{s.text}</React.Fragment>
        )
      )}
    </>
  );
};

export const ComponentsFinderPanel: React.FC<{
  fileHash: string;
  glbFiles: Record<string, string>;
  tree: AssemblyNode | null;
  recordedSteps: AssemblyStep[];
  activeStepIdx: number;
  selectedSeqUnitId: string | null;
  selectedUnitIds: Set<string>;
  hoveredUnitId: string | null;
  onSelectUnitIds: (unitIds: Set<string>, primaryUnitId: string | null) => void;
  onHoverUnitId: (unitId: string | null) => void;
  onAddUnits: (unitIds: string[], mode: 'end' | 'insert_after' | 'current_step', allowMove?: boolean) => void;
  onPreviewEntry: (entry: ComponentEntry, resultsList: ComponentEntry[], pin?: boolean) => void;
  onSelectIn3D: (entry: ComponentEntry) => void;
  onSearchMatchesChange?: (leafIds: Set<string> | null) => void;
}> = ({
  fileHash,
  glbFiles,
  tree,
  recordedSteps,
  activeStepIdx,
  selectedSeqUnitId,
  selectedUnitIds,
  hoveredUnitId,
  onSelectUnitIds,
  onHoverUnitId,
  onAddUnits,
  onPreviewEntry,
  onSelectIn3D,
  onSearchMatchesChange,
}) => {
  const [rawQuery, setRawQuery] = useState('');
  const [debouncedQuery, setDebouncedQuery] = useState('');
  const [viewMode, setViewMode] = useState<'tree' | 'flat'>('tree');
  const [groupIdentical, setGroupIdentical] = useState(true);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [subFilter, setSubFilter] = useState<string>('all');
  const [roleFilter, setRoleFilter] = useState<string>('all');
  const [sizeFilter, setSizeFilter] = useState<SizeFilter>('all');
  const [sortBy, setSortBy] = useState<SortMode>('part_no');
  const [collapsedSubs, setCollapsedSubs] = useState<Set<string>>(new Set());
  const [expandedGroups, setExpandedGroups] = useState<Set<string>>(new Set());
  const [focusedRowIdx, setFocusedRowIdx] = useState<number>(-1);
  const [lastAnchorId, setLastAnchorId] = useState<string | null>(null);
  const [dupPrompt, setDupPrompt] = useState<DuplicatePrompt | null>(null);
  const [showThumbs, setShowThumbs] = useState(true);
  const [thumbs, setThumbs] = useState<Record<string, string>>({});
  const [thumbProgress, setThumbProgress] = useState<{ done: number; total: number }>({
    done: 0,
    total: 0,
  });

  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const rowRefs = useRef<Map<string, HTMLDivElement>>(new Map());
  const hoverPreviewTimerRef = useRef<number | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(rawQuery), 60);
    return () => clearTimeout(t);
  }, [rawQuery]);

  // Global Ctrl+F focuses search inside Sequence Builder; Esc clears search/selection
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') {
        e.preventDefault();
        searchInputRef.current?.focus();
        searchInputRef.current?.select();
      } else if (e.key === 'Escape') {
        if (rawQuery) {
          setRawQuery('');
          setDebouncedQuery('');
        } else if (selectedUnitIds.size > 0) {
          onSelectUnitIds(new Set(), null);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [rawQuery, selectedUnitIds.size, onSelectUnitIds]);

  const index = useMemo(() => buildComponentIndex(tree, recordedSteps), [tree, recordedSteps]);
  const parsedQuery = useMemo(() => parseSearchQuery(debouncedQuery), [debouncedQuery]);

  // Background thumbnail generation per file_hash
  useEffect(() => {
    if (!showThumbs || !fileHash || index.entries.length === 0) return;
    const meshIds = index.entries.map((e) => e.meshId).filter((m): m is string => !!m);
    const cancel = startBackgroundThumbnails(fileHash, meshIds, glbFiles, (map, done, total) => {
      setThumbs(map);
      setThumbProgress({ done, total });
    });
    return () => {
      cancel();
      if (hoverPreviewTimerRef.current) window.clearTimeout(hoverPreviewTimerRef.current);
    };
  }, [fileHash, glbFiles, index.entries, showThumbs]);

  const filteredEntries = useMemo(
    () =>
      filterAndSortComponents(index, {
        query: debouncedQuery,
        status: statusFilter,
        subassemblyId: subFilter,
        role: roleFilter,
        size: sizeFilter,
        sortBy,
        includeSubChildren: debouncedQuery.trim().length > 0 || viewMode === 'flat',
      }),
    [index, debouncedQuery, statusFilter, subFilter, roleFilter, sizeFilter, sortBy, viewMode]
  );

  // Deduplicate top-level results vs sub-children for display counts
  const displayEntries = useMemo(() => {
    if (debouncedQuery.trim().length > 0) return filteredEntries;
    return filteredEntries.filter((e) => e.isTopUnit);
  }, [filteredEntries, debouncedQuery]);

  const treeGroups = useMemo(() => {
    const map = new Map<string, { subId: string; subName: string; entries: ComponentEntry[] }>();
    for (const e of displayEntries) {
      const sid = e.subassemblyId || '__top__';
      const sname = e.subassemblyName || 'Top-level parts';
      let g = map.get(sid);
      if (!g) {
        g = { subId: sid, subName: sname, entries: [] };
        map.set(sid, g);
      }
      g.entries.push(e);
    }
    return Array.from(map.values());
  }, [displayEntries]);

  const flatGrouped = useMemo(
    () => (groupIdentical ? groupIdenticalEntries(displayEntries) : null),
    [displayEntries, groupIdentical]
  );

  const totalCount = index.topEntries.length;

  // Report search-matched leaf IDs to 3D viewer for "Only search" and yellow tint
  useEffect(() => {
    if (!onSearchMatchesChange) return;
    const hasFilter =
      debouncedQuery.trim().length > 0 ||
      statusFilter !== 'all' ||
      subFilter !== 'all' ||
      roleFilter !== 'all' ||
      sizeFilter !== 'all';
    if (!hasFilter) {
      onSearchMatchesChange(null);
      return;
    }
    const leaves = new Set<string>();
    for (const e of displayEntries) {
      for (const lid of e.leafIds) leaves.add(lid);
    }
    onSearchMatchesChange(leaves);
  }, [
    debouncedQuery,
    statusFilter,
    subFilter,
    roleFilter,
    sizeFilter,
    displayEntries,
    onSearchMatchesChange,
  ]);

  // Two-way sync: when selection changes (e.g. from 3D click), expand tree/group and scroll row into view
  useEffect(() => {
    const targetUnitId = Array.from(selectedUnitIds)[0] ?? selectedSeqUnitId;
    if (!targetUnitId) return;
    const entry = index.topEntries.find((e) => e.unitId === targetUnitId);
    if (!entry) return;
    if (entry.subassemblyId) {
      setCollapsedSubs((prev) => {
        if (!prev.has(entry.subassemblyId!)) return prev;
        const n = new Set(prev);
        n.delete(entry.subassemblyId!);
        return n;
      });
    }
    if (entry.identicalCount > 1) {
      setExpandedGroups((prev) => {
        if (prev.has(entry.partNo)) return prev;
        const n = new Set(prev);
        n.add(entry.partNo);
        return n;
      });
    }
    const timer = window.setTimeout(() => {
      const el = rowRefs.current.get(entry.id);
      if (el) el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }, 40);
    return () => clearTimeout(timer);
  }, [selectedUnitIds, selectedSeqUnitId, index.topEntries]);

  const attemptAdd = (entriesToAdd: ComponentEntry[], action: 'end' | 'insert_after' | 'current_step') => {
    if (entriesToAdd.length === 0) return;
    const uniqueByUnit = new Map<string, ComponentEntry>();
    for (const e of entriesToAdd) {
      if (!uniqueByUnit.has(e.unitId)) uniqueByUnit.set(e.unitId, e);
    }
    const deduped = Array.from(uniqueByUnit.values());
    const conflicts = deduped
      .filter((e) => e.seqPos !== null && e.stepNumber !== null)
      .map((e) => ({ entry: e, stepNumber: e.stepNumber!, seqPos: e.seqPos! }));

    if (conflicts.length > 0) {
      setDupPrompt({ entries: deduped, action, conflicts });
      return;
    }
    onAddUnits(
      deduped.map((e) => e.unitId),
      action,
      false
    );
  };

  const handleRowClick = (entry: ComponentEntry, e: React.MouseEvent, visibleList: ComponentEntry[]) => {
    if (e.shiftKey && lastAnchorId) {
      const a = visibleList.findIndex((x) => x.id === lastAnchorId);
      const b = visibleList.findIndex((x) => x.id === entry.id);
      if (a >= 0 && b >= 0) {
        const [lo, hi] = a < b ? [a, b] : [b, a];
        const next = new Set(selectedUnitIds);
        for (let i = lo; i <= hi; i++) next.add(visibleList[i].unitId);
        onSelectUnitIds(next, entry.unitId);
        return;
      }
    }
    if (e.ctrlKey || e.metaKey) {
      const next = new Set(selectedUnitIds);
      if (next.has(entry.unitId)) next.delete(entry.unitId);
      else next.add(entry.unitId);
      onSelectUnitIds(next, entry.unitId);
      setLastAnchorId(entry.id);
      return;
    }
    onSelectUnitIds(new Set([entry.unitId]), entry.unitId);
    setLastAnchorId(entry.id);
  };

  const handleSearchKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (displayEntries.length === 0) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      const next = Math.min(displayEntries.length - 1, focusedRowIdx + 1);
      setFocusedRowIdx(next);
      const item = displayEntries[next];
      if (item) onSelectUnitIds(new Set([item.unitId]), item.unitId);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      const prev = Math.max(0, focusedRowIdx - 1);
      setFocusedRowIdx(prev);
      const item = displayEntries[prev];
      if (item) onSelectUnitIds(new Set([item.unitId]), item.unitId);
    } else if (e.key === 'Enter' && focusedRowIdx >= 0 && displayEntries[focusedRowIdx]) {
      e.preventDefault();
      const item = displayEntries[focusedRowIdx];
      onSelectUnitIds(new Set([item.unitId]), item.unitId);
      onSelectIn3D(item);
    }
  };

  const renderEntryRow = (entry: ComponentEntry, idx: number, visibleList: ComponentEntry[], indent = false) => {
    const isSelected = selectedUnitIds.has(entry.unitId) || selectedSeqUnitId === entry.unitId;
    const isHovered = hoveredUnitId === entry.unitId;
    const isSeq = entry.seqPos !== null;
    const thumbUrl = entry.meshId
      ? thumbs[entry.meshId] ?? getCachedThumbnail(fileHash, entry.meshId)
      : null;

    return (
      <div
        key={`${entry.id}_${idx}`}
        ref={(el) => {
          if (el) rowRefs.current.set(entry.id, el);
          else rowRefs.current.delete(entry.id);
        }}
        data-testid={`component-row-${entry.partNo}`}
        data-unit-id={entry.unitId}
        data-selected={isSelected ? 'true' : 'false'}
        onClick={(ev) => handleRowClick(entry, ev, visibleList)}
        onMouseEnter={() => {
          onHoverUnitId(entry.unitId);
          if (hoverPreviewTimerRef.current) window.clearTimeout(hoverPreviewTimerRef.current);
          hoverPreviewTimerRef.current = window.setTimeout(() => {
            onPreviewEntry(entry, visibleList, false);
          }, 350);
        }}
        onMouseLeave={() => {
          onHoverUnitId(null);
          if (hoverPreviewTimerRef.current) {
            window.clearTimeout(hoverPreviewTimerRef.current);
            hoverPreviewTimerRef.current = null;
          }
        }}
        className={`group flex items-start gap-2 px-2 py-1.5 rounded border text-xs cursor-pointer transition-colors ${
          indent ? 'ml-3' : ''
        } ${
          isSelected
            ? 'bg-orange-50 border-orange-400 ring-1 ring-orange-300'
            : isHovered
            ? 'bg-sky-50 border-sky-300'
            : debouncedQuery.trim()
            ? 'bg-yellow-50/40 border-slate-200 hover:bg-slate-50'
            : 'bg-white border-slate-200 hover:bg-slate-50'
        }`}
      >
        {/* Thumbnail slot (cached isometric PNG by default) */}
        {showThumbs && (
          <div
            className="w-8 h-8 shrink-0 rounded bg-slate-100 border border-slate-200 flex items-center justify-center text-slate-400 overflow-hidden"
            title="Part thumbnail"
          >
            {thumbUrl ? (
              <img src={thumbUrl} alt={entry.partNo} className="w-full h-full object-contain" />
            ) : (
              <Box size={14} />
            )}
          </div>
        )}

        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1 flex-wrap">
            <span className="font-mono font-bold text-slate-900 truncate">
              <HighlightText text={entry.partNo} terms={parsedQuery.highlightTerms} />
            </span>
            {entry.identicalCount > 1 && (
              <span className="px-1 py-0.2 rounded bg-slate-200 text-slate-700 text-[10px] font-semibold">
                ×{entry.identicalCount}
              </span>
            )}
            <span className="px-1 rounded bg-slate-100 text-slate-600 text-[10px] uppercase">
              {entry.role}
            </span>
          </div>

          <div className="text-[11px] text-slate-500 truncate">
            <HighlightText text={entry.stepName} terms={parsedQuery.highlightTerms} />
          </div>

          <div className="mt-0.5 flex items-center justify-between gap-1">
            {isSeq ? (
              <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-800 text-[10px] font-semibold">
                <Check size={9} /> Seq #{entry.seqPos} · Step {entry.stepNumber}
              </span>
            ) : (
              <span className="px-1.5 py-0.5 rounded bg-amber-50 text-amber-700 border border-amber-200 text-[10px]">
                Not sequenced
              </span>
            )}

            <div className="flex items-center gap-0.5 opacity-80 group-hover:opacity-100">
              <button
                type="button"
                title="Preview part"
                onClick={(ev) => {
                  ev.stopPropagation();
                  onPreviewEntry(entry, visibleList, true);
                }}
                className="p-1 rounded hover:bg-slate-200 text-slate-600"
              >
                <Eye size={12} />
              </button>
              <button
                type="button"
                title="Select in 3D"
                onClick={(ev) => {
                  ev.stopPropagation();
                  onSelectUnitIds(new Set([entry.unitId]), entry.unitId);
                  onSelectIn3D(entry);
                }}
                className="p-1 rounded hover:bg-sky-100 text-sky-700 text-[10px] font-semibold"
              >
                3D
              </button>
              <button
                type="button"
                title="Add to current step"
                onClick={(ev) => {
                  ev.stopPropagation();
                  attemptAdd([entry], 'current_step');
                }}
                className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white hover:bg-[#133d68] text-[10px] font-semibold inline-flex items-center gap-0.5"
              >
                <Plus size={10} /> Add
              </button>
              <button
                type="button"
                title="Insert after selected sequence item"
                onClick={(ev) => {
                  ev.stopPropagation();
                  attemptAdd([entry], 'insert_after');
                }}
                className="p-1 rounded hover:bg-slate-200 text-slate-600"
              >
                <CornerDownRight size={11} />
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  };

  const renderGroupedRow = (grp: IdenticalGroup, visibleList: ComponentEntry[]) => {
    const isExp = expandedGroups.has(grp.key);
    if (grp.qty === 1) {
      return renderEntryRow(grp.entries[0], 0, visibleList);
    }
    return (
      <div key={grp.key} className="rounded border border-slate-200 bg-white overflow-hidden">
        <div
          onClick={() => {
            setExpandedGroups((prev) => {
              const n = new Set(prev);
              if (n.has(grp.key)) n.delete(grp.key);
              else n.add(grp.key);
              return n;
            });
          }}
          className="flex items-center justify-between gap-2 px-2 py-1.5 bg-slate-50 hover:bg-slate-100 cursor-pointer text-xs"
        >
          <div className="flex items-center gap-1.5 min-w-0">
            {isExp ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
            <span className="font-mono font-bold text-slate-900 truncate">
              <HighlightText text={grp.partNo} terms={parsedQuery.highlightTerms} />
            </span>
            <span className="px-1.5 py-0.2 rounded bg-blue-100 text-blue-800 text-[10px] font-bold">
              ×{grp.qty}
            </span>
            <span className="text-[10px] text-slate-500">
              ({grp.sequencedCount}/{grp.qty} seq)
            </span>
          </div>
          <div className="flex items-center gap-1 shrink-0">
            <button
              type="button"
              title={`Highlight all ${grp.qty} identical instances in 3D`}
              onClick={(ev) => {
                ev.stopPropagation();
                onSelectUnitIds(
                  new Set(grp.entries.map((e) => e.unitId)),
                  grp.entries[0]?.unitId ?? null
                );
              }}
              className="px-1.5 py-0.5 rounded border border-orange-300 bg-orange-50 text-orange-800 hover:bg-orange-100 text-[10px] font-semibold"
            >
              3D ×{grp.qty}
            </button>
            <button
              type="button"
              title={`Add all ${grp.qty} identical instances`}
              onClick={(ev) => {
                ev.stopPropagation();
                attemptAdd(grp.entries, 'current_step');
              }}
              className="px-1.5 py-0.5 rounded bg-[#0B2A4A] text-white hover:bg-[#133d68] text-[10px] font-semibold shrink-0"
            >
              + All ×{grp.qty}
            </button>
          </div>
        </div>
        {isExp && (
          <div className="p-1.5 space-y-1 bg-slate-50/50 border-t border-slate-200">
            {grp.entries.map((e, i) => renderEntryRow(e, i, visibleList, false))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="w-[330px] shrink-0 bg-white border-r border-slate-200 flex flex-col min-h-0">
      {/* Header */}
      <div className="px-3 py-2 border-b border-slate-200 flex items-center justify-between bg-slate-50">
        <div className="flex items-center gap-1.5">
          <Layers size={14} className="text-[#0B2A4A]" />
          <span className="text-xs font-bold text-slate-800 uppercase tracking-wide">
            Components
          </span>
          <span className="text-[11px] font-semibold text-slate-500" data-testid="component-count">
            {displayEntries.length} of {totalCount}
          </span>
        </div>
        <div className="flex items-center gap-1">
          {showThumbs && thumbProgress.total > 0 && thumbProgress.done < thumbProgress.total && (
            <span className="text-[10px] text-slate-400 mr-1" title="Rendering thumbnails">
              {thumbProgress.done}/{thumbProgress.total}
            </span>
          )}
          <button
            type="button"
            onClick={() => setShowThumbs((t) => !t)}
            title="Toggle part thumbnails"
            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
              showThumbs
                ? 'bg-blue-50 border-blue-300 text-blue-700'
                : 'bg-white border-slate-300 text-slate-600'
            }`}
          >
            Img
          </button>
          <button
            type="button"
            onClick={() => setGroupIdentical((g) => !g)}
            title="Group identical instances"
            className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
              groupIdentical
                ? 'bg-blue-50 border-blue-300 text-blue-700'
                : 'bg-white border-slate-300 text-slate-600'
            }`}
          >
            ×N
          </button>
          <button
            type="button"
            onClick={() => setViewMode((m) => (m === 'tree' ? 'flat' : 'tree'))}
            title={viewMode === 'tree' ? 'Switch to flat list' : 'Switch to sub-assembly tree'}
            className="p-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-slate-700"
          >
            {viewMode === 'tree' ? <FolderTree size={12} /> : <List size={12} />}
          </button>
        </div>
      </div>

      {/* Search */}
      <div className="p-2 border-b border-slate-200 space-y-1.5">
        <div className="relative">
          <Search size={13} className="absolute left-2 top-2 text-slate-400" />
          <input
            ref={searchInputRef}
            type="text"
            value={rawQuery}
            onChange={(e) => {
              setRawQuery(e.target.value);
              setFocusedRowIdx(-1);
            }}
            onKeyDown={handleSearchKeyDown}
            placeholder="Search pn:, name:, step:, seq:10-20, RL44* (Ctrl+F)"
            className="w-full pl-7 pr-7 py-1 text-xs border border-slate-300 rounded focus:outline-none focus:border-[#0B2A4A]"
          />
          {rawQuery && (
            <button
              type="button"
              onClick={() => {
                setRawQuery('');
                setDebouncedQuery('');
              }}
              className="absolute right-1.5 top-1.5 text-slate-400 hover:text-slate-700"
            >
              <X size={13} />
            </button>
          )}
        </div>

        {/* Status pills */}
        <div className="flex flex-wrap gap-1 text-[10px]">
          {(
            [
              ['all', 'All'],
              ['unsequenced', 'Unsequenced'],
              ['sequenced', 'Sequenced'],
              ['next_unsequenced', 'Next unseq.'],
            ] as const
          ).map(([val, label]) => (
            <button
              key={val}
              type="button"
              onClick={() => setStatusFilter(val)}
              className={`px-1.5 py-0.5 rounded font-semibold border ${
                statusFilter === val
                  ? 'bg-[#0B2A4A] text-white border-[#0B2A4A]'
                  : 'bg-slate-50 text-slate-600 border-slate-200 hover:bg-slate-100'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {/* Sub-assembly, Role, Size, Sort */}
        <div className="grid grid-cols-2 gap-1 text-[11px]">
          <select
            value={subFilter}
            onChange={(e) => setSubFilter(e.target.value)}
            className="px-1.5 py-1 border border-slate-200 rounded bg-white text-slate-700 truncate"
          >
            <option value="all">All sub-assemblies</option>
            {index.subassemblies.map((sa) => (
              <option key={sa.id} value={sa.id}>
                {sa.name} ({sa.count})
              </option>
            ))}
          </select>

          <select
            value={roleFilter}
            onChange={(e) => setRoleFilter(e.target.value)}
            className="px-1.5 py-1 border border-slate-200 rounded bg-white text-slate-700"
          >
            <option value="all">All roles</option>
            {index.roles.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>

          <select
            value={sizeFilter}
            onChange={(e) => setSizeFilter(e.target.value as SizeFilter)}
            className="px-1.5 py-1 border border-slate-200 rounded bg-white text-slate-700"
          >
            <option value="all">Any size</option>
            <option value="small">Small (&lt; 50 cm³)</option>
            <option value="medium">Medium (50–1000 cm³)</option>
            <option value="large">Large (&gt; 1000 cm³)</option>
          </select>

          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as SortMode)}
            className="px-1.5 py-1 border border-slate-200 rounded bg-white text-slate-700"
          >
            <option value="part_no">Sort: Part No</option>
            <option value="name_az">Sort: Name A–Z</option>
            <option value="seq_order">Sort: Sequence</option>
            <option value="qty">Sort: Quantity</option>
            <option value="volume">Sort: Volume</option>
            <option value="height">Sort: Height (Y)</option>
          </select>
        </div>
      </div>

      {/* Multi-select batch bar */}
      {selectedUnitIds.size > 1 && (
        <div className="px-2.5 py-1.5 bg-orange-50 border-b border-orange-200 flex items-center justify-between text-[11px]">
          <span className="font-semibold text-orange-900">
            {selectedUnitIds.size} selected
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => {
                const selEntries = index.topEntries.filter((e) => selectedUnitIds.has(e.unitId));
                attemptAdd(selEntries, 'end');
              }}
              className="px-2 py-0.5 rounded bg-[#0B2A4A] text-white font-semibold"
            >
              Add as group
            </button>
            <button
              type="button"
              onClick={() => onSelectUnitIds(new Set(), null)}
              className="px-1.5 py-0.5 rounded border border-orange-300 text-orange-800"
            >
              Clear
            </button>
          </div>
        </div>
      )}

      {/* Duplicate move/cancel confirmation */}
      {dupPrompt && (
        <div className="p-2.5 bg-amber-50 border-b border-amber-300 text-xs space-y-1.5">
          <div className="font-semibold text-amber-900 flex items-center gap-1">
            <Sparkles size={13} /> Already in sequence
          </div>
          <p className="text-[11px] text-amber-800">
            {dupPrompt.conflicts.length === 1
              ? `${dupPrompt.conflicts[0].entry.partNo} is already in Step ${dupPrompt.conflicts[0].stepNumber} (#${dupPrompt.conflicts[0].seqPos}).`
              : `${dupPrompt.conflicts.length} selected parts are already sequenced.`}{' '}
            Move to Step {activeStepIdx + 1} or cancel?
          </p>
          <div className="flex gap-1.5">
            <button
              type="button"
              onClick={() => {
                onAddUnits(
                  dupPrompt.entries.map((e) => e.unitId),
                  dupPrompt.action,
                  true
                );
                setDupPrompt(null);
              }}
              className="px-2 py-1 rounded bg-amber-600 text-white text-[11px] font-semibold"
            >
              Move here
            </button>
            <button
              type="button"
              onClick={() => setDupPrompt(null)}
              className="px-2 py-1 rounded border border-amber-300 bg-white text-amber-900 text-[11px]"
            >
              Cancel
            </button>
          </div>
        </div>
      )}

      {/* Results list */}
      <div ref={listRef} className="flex-1 min-h-0 overflow-y-auto p-2 space-y-1.5">
        {displayEntries.length === 0 ? (
          <div className="p-4 text-center text-xs text-slate-400">
            No components match the current search/filter.
          </div>
        ) : viewMode === 'flat' ? (
          groupIdentical && flatGrouped ? (
            flatGrouped.map((g) => renderGroupedRow(g, displayEntries))
          ) : (
            displayEntries.map((e, i) => renderEntryRow(e, i, displayEntries))
          )
        ) : (
          treeGroups.map((tg) => {
            const isCollapsed = collapsedSubs.has(tg.subId);
            const grouped = groupIdentical ? groupIdenticalEntries(tg.entries) : null;
            return (
              <div key={tg.subId} className="space-y-1">
                <button
                  type="button"
                  onClick={() =>
                    setCollapsedSubs((prev) => {
                      const n = new Set(prev);
                      if (n.has(tg.subId)) n.delete(tg.subId);
                      else n.add(tg.subId);
                      return n;
                    })
                  }
                  className="w-full flex items-center justify-between px-2 py-1 rounded bg-slate-100 hover:bg-slate-200 text-[11px] font-bold text-slate-700"
                >
                  <span className="flex items-center gap-1 truncate">
                    {isCollapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                    {tg.subName}
                  </span>
                  <span className="text-slate-500 font-semibold">{tg.entries.length}</span>
                </button>
                {!isCollapsed && (
                  <div className="space-y-1 pl-1">
                    {groupIdentical && grouped
                      ? grouped.map((g) => renderGroupedRow(g, displayEntries))
                      : tg.entries.map((e, i) => renderEntryRow(e, i, displayEntries))}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
